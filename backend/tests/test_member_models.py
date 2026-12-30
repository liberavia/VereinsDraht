"""Unit and live-PostgreSQL tests for member, division, and auth token models."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType

import pytest
from pydantic import ValidationError
from sqlalchemy import UniqueConstraint, delete, inspect
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.db.base import Base
from app.db.session import check_db_connection, create_engine_from_url
from app.models.auth_token import AuthToken, TokenType
from app.models.division import Division, DivisionRole
from app.models.member import Member, MemberDivision, MemberStatus
from app.schemas.member import (
    DivisionCreate,
    DivisionMembershipSchema,
    DivisionRead,
    MemberCreate,
    MemberRead,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"
MIGRATION_0002_PATH = BACKEND_DIR / "alembic" / "versions" / "0002_members_divisions_auth.py"


def _load_migration_0002() -> ModuleType:
    """Load the 0002 Alembic migration module directly for metadata checks."""
    spec = importlib.util.spec_from_file_location("migration_0002", MIGRATION_0002_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_alembic(*args: str) -> None:
    """Run an Alembic CLI command in a subprocess to avoid nested event loops."""
    cmd = [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI_PATH), *args]
    result = subprocess.run(cmd, cwd=BACKEND_DIR, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise AssertionError(
            f"Alembic command {' '.join(args)} failed (code {result.returncode}):\n"
            f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )


def test_enum_values() -> None:
    """Verify domain enum values match the persistence contract."""
    assert [r.value for r in DivisionRole] == ["board", "division_head", "coach", "member"]
    assert [s.value for s in MemberStatus] == [
        "ACTIVE",
        "PENDING_APPROVAL",
        "SUSPENDED",
        "LEFT",
    ]
    assert [t.value for t in TokenType] == [
        "session",
        "refresh",
        "magic_link",
        "invite_qr",
        "join_otp",
        "qr_login",
    ]


def test_base_metadata_tables_columns_and_constraints() -> None:
    """Inspect Base.metadata for expected tables, columns, indexes, FKs, and constraints."""
    tables = Base.metadata.tables
    for table_name in ("divisions", "members", "member_divisions", "auth_tokens"):
        assert table_name in tables

    divisions = tables["divisions"]
    assert {
        "id",
        "slug",
        "name",
        "matrix_space_id",
        "announcements_room_id",
        "team_chat_room_id",
        "created_at",
        "updated_at",
    }.issubset(set(divisions.columns.keys()))
    assert divisions.c.slug.nullable is False
    assert any(idx.name == "ix_divisions_slug" and idx.unique for idx in divisions.indexes)

    members = tables["members"]
    assert {
        "id",
        "external_id",
        "display_name",
        "email",
        "matrix_user_id",
        "is_system_admin",
        "status",
        "created_at",
        "updated_at",
    }.issubset(set(members.columns.keys()))
    assert members.c.email.nullable is False
    assert any(idx.name == "ix_members_email" and idx.unique for idx in members.indexes)
    assert any(idx.name == "ix_members_status" and not idx.unique for idx in members.indexes)
    member_uq_cols = {
        tuple(col.name for col in con.columns)
        for con in members.constraints
        if isinstance(con, UniqueConstraint)
    }
    assert ("external_id",) in member_uq_cols
    assert ("matrix_user_id",) in member_uq_cols

    member_divisions = tables["member_divisions"]
    assert {"id", "member_id", "division_id", "role", "created_at"}.issubset(
        set(member_divisions.columns.keys())
    )
    md_uq_cols = {
        tuple(col.name for col in con.columns)
        for con in member_divisions.constraints
        if isinstance(con, UniqueConstraint)
    }
    assert ("member_id", "division_id") in md_uq_cols
    md_fks = {
        fk.column.table.name: fk.ondelete for fk in member_divisions.foreign_keys
    }
    assert md_fks == {"members": "CASCADE", "divisions": "CASCADE"}

    auth_tokens = tables["auth_tokens"]
    assert {
        "id",
        "member_id",
        "token_hash",
        "token_type",
        "expires_at",
        "revoked_at",
        "metadata",
        "created_at",
    }.issubset(set(auth_tokens.columns.keys()))
    assert auth_tokens.c.member_id.nullable is True
    assert auth_tokens.c.token_hash.nullable is False
    assert any(
        idx.name == "ix_auth_tokens_token_hash" and idx.unique
        for idx in auth_tokens.indexes
    )
    assert isinstance(
        auth_tokens.c.metadata.type.dialect_impl(postgresql.dialect()),
        postgresql.JSONB,
    )
    at_fks = {fk.column.table.name: fk.ondelete for fk in auth_tokens.foreign_keys}
    assert at_fks == {"members": "CASCADE"}


def test_migration_0002_revision_chain() -> None:
    """Verify migration 0002 links cleanly onto 0001_audit_logs."""
    mod = _load_migration_0002()
    assert mod.revision == "0002_members_divisions_auth"
    assert mod.down_revision == "0001_audit_logs"


def test_member_email_validator_normalizes_lowercase() -> None:
    """Verify Member.@validates('email') strips whitespace and lowercases emails."""
    member = Member(display_name="Erika Musterfrau", email="  Erika.Musterfrau@Verein.DE \n")
    assert member.email == "erika.musterfrau@verein.de"

    member.email = "  Vorstand@TSV-Musterstadt.ORG  "
    assert member.email == "vorstand@tsv-musterstadt.org"


def test_pydantic_schemas_valid_and_invalid() -> None:
    """Verify Pydantic schemas enforce slug regex, email normalization, and enum validation."""
    div = DivisionCreate(slug="tischtennis-jugend", name="  Tischtennis Jugend  ")
    assert div.slug == "tischtennis-jugend"
    assert div.name == "Tischtennis Jugend"

    div_read = DivisionRead(id=uuid.uuid4(), slug="fussball", name="Fußball")
    assert div_read.slug == "fussball"

    member_in = MemberCreate(
        external_id="EXT-42",
        display_name="  Max Mustermann ",
        email="  Max.Mustermann@Example.COM ",
        status=MemberStatus.ACTIVE,
        divisions=[DivisionMembershipSchema(slug="fussball", role=DivisionRole.BOARD)],
    )
    assert member_in.email == "max.mustermann@example.com"
    assert member_in.display_name == "Max Mustermann"
    assert member_in.divisions[0].role == DivisionRole.BOARD

    member_out = MemberRead(
        id=uuid.uuid4(),
        external_id="EXT-42",
        display_name="Max Mustermann",
        email="MAX@EXAMPLE.COM",
        matrix_user_id="@max:verein.localhost",
        is_system_admin=True,
        status=MemberStatus.ACTIVE,
        divisions=[DivisionMembershipSchema(slug="fussball", role=DivisionRole.COACH)],
    )
    assert member_out.email == "max@example.com"
    assert member_out.is_system_admin is True

    for invalid_slug in ("Fussball", "-fussball", "fussball-", "fuss--ball", "fuss_ball", ""):
        with pytest.raises(ValidationError):
            DivisionCreate(slug=invalid_slug, name="Valid Name")
        with pytest.raises(ValidationError):
            DivisionMembershipSchema(slug=invalid_slug, role=DivisionRole.MEMBER)

    for invalid_email in ("", "not-an-email", "missing@domain", "bad @example.com"):
        with pytest.raises(ValidationError):
            MemberCreate(display_name="Max", email=invalid_email)

    with pytest.raises(ValidationError):
        DivisionMembershipSchema(slug="fussball", role="invalid-role")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        MemberCreate(
            display_name="Max",
            email="max@example.com",
            status="UNKNOWN",  # type: ignore[arg-type]
        )


async def test_live_postgres_member_constraints_and_downgrade() -> None:
    """Verify Alembic upgrade/downgrade and unique constraints against live PostgreSQL."""
    settings = get_settings()
    engine = create_engine_from_url(settings.database_url)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    try:
        try:
            async with session_factory() as session:
                is_alive = await check_db_connection(session)
        except (OSError, TimeoutError) as exc:
            pytest.skip(f"PostgreSQL is not reachable at configured DATABASE_URL: {exc}")

        assert is_alive is True

        _run_alembic("upgrade", "head")

        async with session_factory() as session:
            suffix = uuid.uuid4().hex[:8]
            email_a = f"alice-{suffix}@verein.localhost"
            slug_a = f"fussball-{suffix}"

            member_a = Member(
                display_name="Alice",
                email=f"  {email_a.upper()} ",
                status=MemberStatus.ACTIVE,
            )
            division_a = Division(slug=slug_a, name="Fußball")
            session.add_all([member_a, division_a])
            await session.commit()
            member_id = member_a.id
            division_id = division_a.id

            # Duplicate email must violate unique index ix_members_email.
            session.add(Member(display_name="Alice Clone", email=email_a))
            with pytest.raises(IntegrityError):
                await session.commit()
            await session.rollback()

            # Duplicate division slug must violate unique index ix_divisions_slug.
            session.add(Division(slug=slug_a, name="Fußball Duplicate"))
            with pytest.raises(IntegrityError):
                await session.commit()
            await session.rollback()

            # Duplicate (member_id, division_id) must violate unique constraint.
            session.add(
                MemberDivision(
                    member_id=member_id,
                    division_id=division_id,
                    role=DivisionRole.BOARD,
                )
            )
            await session.commit()

            session.add(
                MemberDivision(
                    member_id=member_id,
                    division_id=division_id,
                    role=DivisionRole.MEMBER,
                )
            )
            with pytest.raises(IntegrityError):
                await session.commit()
            await session.rollback()

            # AuthToken insertion with JSONB metadata should succeed.
            token = AuthToken(
                member_id=member_id,
                token_hash=uuid.uuid4().hex * 2,
                token_type=TokenType.MAGIC_LINK,
                expires_at=datetime.now(UTC) + timedelta(minutes=15),
                metadata_json={"ip": "127.0.0.1"},
            )
            session.add(token)
            await session.commit()

            # Clean up test fixtures (relies on ON DELETE CASCADE for memberships/tokens).
            await session.execute(delete(Member).where(Member.id == member_id))
            await session.execute(delete(Division).where(Division.id == division_id))
            await session.commit()

        # Verify clean downgrade to 0001_audit_logs and re-upgrade to head.
        _run_alembic("downgrade", "0001_audit_logs")
        async with engine.connect() as conn:
            for table_name in ("auth_tokens", "member_divisions", "members", "divisions"):
                exists = await conn.run_sync(
                    lambda sync_conn, name=table_name: inspect(sync_conn).has_table(name)
                )
                assert exists is False

        _run_alembic("upgrade", "head")
        async with engine.connect() as conn:
            for table_name in ("divisions", "members", "member_divisions", "auth_tokens"):
                exists = await conn.run_sync(
                    lambda sync_conn, name=table_name: inspect(sync_conn).has_table(name)
                )
                assert exists is True
    finally:
        await engine.dispose()
