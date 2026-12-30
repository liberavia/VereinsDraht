"""Unit, ASGI, and live PostgreSQL tests for CSV bulk member import."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import Connection, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from alembic import command
from app.api.v1.members_import import MAX_CSV_IMPORT_BYTES
from app.api.v1.members_import import router as members_import_router
from app.core.config import get_settings
from app.db.session import check_db_connection, create_engine_from_url, get_db_session
from app.models.audit_log import AuditLog
from app.models.auth_token import AuthToken, TokenType
from app.models.division import Division, DivisionRole
from app.models.member import Member, MemberDivision, MemberStatus
from app.security.audit import verify_audit_chain, verify_audit_entries
from app.security.tokens import generate_raw_token, hash_token
from app.services.csv_import import detect_csv_delimiter

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"


def _create_test_app() -> FastAPI:
    """Build a standalone FastAPI test app mounting members_import.router under /api/v1."""
    test_app = FastAPI(title="VereinsDraht CSV Import Test App")
    test_app.include_router(members_import_router, prefix="/api/v1")
    return test_app


class _FakeScalarResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)


class _FakeResult:
    def __init__(self, *, scalar: Any = None, scalars: list[Any] | None = None) -> None:
        self._scalar = scalar
        self._scalars = scalars if scalars is not None else []

    def scalar_one_or_none(self) -> Any:
        return self._scalar

    def scalars(self) -> _FakeScalarResult:
        return _FakeScalarResult(self._scalars)


class _InMemoryCsvSession:
    """In-memory AsyncSession double supporting Division, Member, AuthToken, and AuditLog."""

    def __init__(
        self,
        *,
        divisions: list[Division] | None = None,
        members: list[Member] | None = None,
        tokens: list[AuthToken] | None = None,
    ) -> None:
        self.bind = SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))
        self.divisions: dict[uuid.UUID, Division] = {d.id: d for d in (divisions or [])}
        self.members: dict[uuid.UUID, Member] = {m.id: m for m in (members or [])}
        self.tokens: list[AuthToken] = list(tokens or [])
        self.audit_logs: list[AuditLog] = []
        self.added: list[Any] = []
        self.flushed = 0
        self.committed = 0

    def add(self, instance: Any) -> None:
        now = datetime.now(UTC)
        self.added.append(instance)
        if isinstance(instance, Member):
            if instance.id is None:
                instance.id = uuid.uuid4()
            if instance.created_at is None:
                instance.created_at = now
            if instance.updated_at is None:
                instance.updated_at = now
            for membership in instance.division_memberships:
                if membership.id is None:
                    membership.id = uuid.uuid4()
                membership.member_id = instance.id
                if membership.created_at is None:
                    membership.created_at = now
            self.members[instance.id] = instance
        elif isinstance(instance, AuditLog):
            if instance.id is None:
                instance.id = len(self.audit_logs) + 1
            self.audit_logs.append(instance)

    async def flush(self) -> None:
        self.flushed += 1
        now = datetime.now(UTC)
        for member in self.members.values():
            for membership in member.division_memberships:
                if membership.id is None:
                    membership.id = uuid.uuid4()
                membership.member_id = member.id
                if membership.created_at is None:
                    membership.created_at = now

    async def commit(self) -> None:
        self.committed += 1

    async def rollback(self) -> None:
        return None

    async def execute(self, statement: Any) -> _FakeResult:
        compiled = statement.compile()
        params = compiled.params
        sql = str(compiled).lower()

        if "from audit_logs" in sql:
            latest = self.audit_logs[-1].entry_hash if self.audit_logs else None
            return _FakeResult(scalar=latest)

        if "from auth_tokens" in sql:
            token_hash = next((v for k, v in params.items() if "token_hash" in k), None)
            token_type = next((v for k, v in params.items() if "token_type" in k), None)
            if token_hash is not None:
                for token in self.tokens:
                    if token.token_hash == token_hash and (
                        token_type is None or token.token_type == token_type
                    ):
                        return _FakeResult(scalar=token)
                return _FakeResult(scalar=None)

        if "from divisions" in sql:
            all_divs = sorted(self.divisions.values(), key=lambda d: d.slug)
            return _FakeResult(scalars=all_divs)

        if "from members" in sql:
            member_id = next((v for k, v in params.items() if k.startswith("id_")), None)
            if member_id is not None:
                return _FakeResult(scalar=self.members.get(member_id))
            return _FakeResult(scalars=list(self.members.values()))

        raise AssertionError(f"Unexpected SQL statement in _InMemoryCsvSession: {sql}")


def _make_division(slug: str, name: str) -> Division:
    now = datetime.now(UTC)
    return Division(
        id=uuid.uuid4(),
        slug=slug,
        name=name,
        created_at=now,
        updated_at=now,
    )


def _make_member(
    *,
    display_name: str,
    email: str,
    divisions: list[tuple[Division, DivisionRole]] | None = None,
    is_system_admin: bool = False,
    status: MemberStatus = MemberStatus.ACTIVE,
    external_id: str | None = None,
) -> Member:
    now = datetime.now(UTC)
    member_id = uuid.uuid4()
    member = Member(
        id=member_id,
        display_name=display_name,
        email=email,
        external_id=external_id,
        is_system_admin=is_system_admin,
        status=status,
        created_at=now,
        updated_at=now,
    )
    member.division_memberships = [
        MemberDivision(
            id=uuid.uuid4(),
            member_id=member_id,
            division_id=div.id,
            role=role,
            division=div,
            created_at=now,
        )
        for div, role in (divisions or [])
    ]
    return member


def _make_session_token(member: Member) -> tuple[str, AuthToken]:
    raw = generate_raw_token()
    now = datetime.now(UTC)
    token = AuthToken(
        id=uuid.uuid4(),
        member_id=member.id,
        token_hash=hash_token(raw),
        token_type=TokenType.SESSION,
        expires_at=now + timedelta(hours=2),
        metadata_json={},
        created_at=now,
    )
    return raw, token


def _build_fixture_session() -> tuple[_InMemoryCsvSession, dict[str, Any]]:
    div_fussball = _make_division("fussball", "Fußball")
    div_tennis = _make_division("tennis", "Tennis")

    board = _make_member(
        display_name="Vorstand Anna",
        email="vorstand@verein.de",
        divisions=[(div_fussball, DivisionRole.BOARD)],
    )
    coach = _make_member(
        display_name="Trainer Ben",
        email="coach@verein.de",
        divisions=[(div_fussball, DivisionRole.COACH)],
    )
    regular = _make_member(
        display_name="Mitglied Clara",
        email="clara@verein.de",
        divisions=[(div_tennis, DivisionRole.MEMBER)],
    )

    board_tok, board_auth = _make_session_token(board)
    coach_tok, coach_auth = _make_session_token(coach)
    regular_tok, regular_auth = _make_session_token(regular)

    session = _InMemoryCsvSession(
        divisions=[div_fussball, div_tennis],
        members=[board, coach, regular],
        tokens=[board_auth, coach_auth, regular_auth],
    )
    ctx = {
        "div_fussball": div_fussball,
        "div_tennis": div_tennis,
        "board": board,
        "coach": coach,
        "regular": regular,
        "board_headers": {"Authorization": f"Bearer {board_tok}"},
        "coach_headers": {"Authorization": f"Bearer {coach_tok}"},
        "regular_headers": {"Authorization": f"Bearer {regular_tok}"},
    }
    return session, ctx


def _mount_client_app(session: _InMemoryCsvSession) -> FastAPI:
    app = _create_test_app()

    async def _override_db() -> AsyncIterator[_InMemoryCsvSession]:
        yield session

    app.dependency_overrides[get_db_session] = _override_db
    return app


def test_detect_csv_delimiter_handles_semicolon_comma_and_bom() -> None:
    assert detect_csv_delimiter("\ufeffdisplay_name;email;divisions;role\n") == ";"
    assert detect_csv_delimiter("display_name,email,divisions,role\n") == ","
    assert detect_csv_delimiter("\n\n  display_name;email;divisions;role\n") == ";"
    assert detect_csv_delimiter("display_name\n") == ","


async def test_csv_import_utf8_umlaute_bom_semicolon_and_comma_delimiters() -> None:
    session, ctx = _build_fixture_session()
    app = _mount_client_app(session)

    # 1. German Excel UTF-8 with BOM + ';' delimiter + Umlaute + ',' inside divisions cell
    excel_csv = (
        "\ufeffDisplay_Name ; Email ; Divisions ; Role\n"
        "Jürgen Müller-Böhm;Juergen.Mueller@Verein.de;fussball, tennis;member\n"
        "Änne Weiß-Größer;aenne@verein.de;tennis;\n"
    ).encode("utf-8")

    # 2. Standard ',' delimiter + '|' inside divisions cell
    comma_csv = (
        "display_name,email,divisions,role\n"
        "Özgür Şahin,oezguer@verein.de,fussball|tennis,coach\n"
        "Club Freiwillige,freiwillige@verein.de,,\n"
    ).encode()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp_semi = await client.post(
            "/api/v1/members/import-csv",
            headers={**ctx["board_headers"], "Content-Type": "text/csv; charset=utf-8"},
            content=excel_csv,
        )
        assert resp_semi.status_code == 200
        body_semi = resp_semi.json()
        assert body_semi["delimiter"] == ";"
        assert body_semi["dry_run"] is False
        assert body_semi["total_rows"] == 2
        assert body_semi["created_count"] == 2
        assert body_semi["updated_count"] == 0
        assert body_semi["skipped_count"] == 0
        assert body_semi["errors"] == []

        resp_comma = await client.post(
            "/api/v1/members/import-csv",
            headers={**ctx["board_headers"], "Content-Type": "text/csv; charset=utf-8"},
            content=comma_csv,
        )
        assert resp_comma.status_code == 200
        body_comma = resp_comma.json()
        assert body_comma["delimiter"] == ","
        assert body_comma["total_rows"] == 2
        assert body_comma["created_count"] == 2
        assert body_comma["errors"] == []

    members_by_email = {m.email: m for m in session.members.values()}
    assert "juergen.mueller@verein.de" in members_by_email
    juergen = members_by_email["juergen.mueller@verein.de"]
    assert juergen.display_name == "Jürgen Müller-Böhm"
    assert juergen.status == MemberStatus.ACTIVE
    assert {m.division.slug: m.role for m in juergen.division_memberships} == {
        "fussball": DivisionRole.MEMBER,
        "tennis": DivisionRole.MEMBER,
    }

    aenne = members_by_email["aenne@verein.de"]
    assert aenne.display_name == "Änne Weiß-Größer"
    assert {m.division.slug: m.role for m in aenne.division_memberships} == {
        "tennis": DivisionRole.MEMBER,
    }

    oezguer = members_by_email["oezguer@verein.de"]
    assert {m.division.slug: m.role for m in oezguer.division_memberships} == {
        "fussball": DivisionRole.COACH,
        "tennis": DivisionRole.COACH,
    }

    freiwillige = members_by_email["freiwillige@verein.de"]
    assert freiwillige.division_memberships == []


async def test_csv_import_dry_run_preview_and_line_accurate_errors() -> None:
    session, ctx = _build_fixture_session()
    app = _mount_client_app(session)
    initial_member_count = len(session.members)

    csv_payload = (
        "display_name;email;divisions;role\n"
        "Neu Mitglied;neu@verein.de;fussball;member\n"  # line 2: create
        "Mitglied Clara Geändert;clara@verein.de;tennis|fussball;coach\n"  # line 3: update
        "Vorstand Anna;vorstand@verein.de;fussball;board\n"  # line 4: unchanged -> skip
        "Unbekannte Sparte;baddiv@verein.de;schach;member\n"  # line 5: unknown division
        "Falsche Rolle;badrole@verein.de;tennis;präsident\n"  # line 6: invalid role
        "Kaputte Mail;not-an-email;tennis;member\n"  # line 7: invalid email
        "Duplikat Neu;NEU@verein.de;fussball;member\n"  # line 8: duplicate email -> error + skip
        "  ;blankname@verein.de;tennis;member\n"  # line 9: blank display_name
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/members/import-csv?dry_run=true",
            headers={**ctx["board_headers"], "Content-Type": "text/csv; charset=utf-8"},
            content=csv_payload.encode("utf-8"),
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["dry_run"] is True
    assert data["delimiter"] == ";"
    assert data["total_rows"] == 8
    assert data["created_count"] == 1
    assert data["updated_count"] == 1
    assert data["skipped_count"] == 2  # 1 unchanged (line 4) + 1 duplicate email (line 8)

    errors_by_line = {(err["row_number"], err["field"]): err["message"] for err in data["errors"]}
    assert (5, "divisions") in errors_by_line
    assert "schach" in errors_by_line[(5, "divisions")]
    assert (6, "role") in errors_by_line
    assert (7, "email") in errors_by_line
    assert (8, "email") in errors_by_line
    assert "Duplicate" in errors_by_line[(8, "email")]
    assert (9, "display_name") in errors_by_line

    # Dry-run MUST NOT mutate DB or write AuditLog
    assert len(session.members) == initial_member_count
    assert ctx["regular"].display_name == "Mitglied Clara"
    assert len(ctx["regular"].division_memberships) == 1
    assert session.added == []
    assert session.flushed == 0
    assert session.committed == 0
    assert session.audit_logs == []


async def test_csv_import_commit_updates_skips_and_writes_audit_log() -> None:
    session, ctx = _build_fixture_session()
    app = _mount_client_app(session)

    csv_payload = (
        "display_name,email,divisions,role,external_id,status\n"
        "Max Mustermann,max@verein.de,fussball,member,EXT-100,ACTIVE\n"
        "Mitglied Clara Neu,clara@verein.de,fussball|tennis,coach,EXT-CLARA,\n"
        "Vorstand Anna,vorstand@verein.de,fussball,board,,\n"
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/members/import-csv?dry_run=false",
            headers={**ctx["board_headers"], "Content-Type": "text/csv; charset=utf-8"},
            content=csv_payload.encode("utf-8"),
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["dry_run"] is False
    assert data["total_rows"] == 3
    assert data["created_count"] == 1
    assert data["updated_count"] == 1
    assert data["skipped_count"] == 1
    assert data["errors"] == []

    assert session.committed == 1
    assert ctx["regular"].display_name == "Mitglied Clara Neu"
    assert ctx["regular"].external_id == "EXT-CLARA"
    assert {m.division.slug: m.role for m in ctx["regular"].division_memberships} == {
        "fussball": DivisionRole.COACH,
        "tennis": DivisionRole.COACH,
    }

    assert len(session.audit_logs) == 1
    audit = session.audit_logs[0]
    assert audit.action == "members.csv_imported"
    assert audit.target_resource == "members:bulk"
    assert audit.metadata_diff == {
        "total_rows": 3,
        "created_count": 1,
        "updated_count": 1,
        "skipped_count": 1,
        "error_count": 0,
    }
    assert verify_audit_entries(session.audit_logs).valid is True


async def test_csv_import_rbac_and_input_formats() -> None:
    session, ctx = _build_fixture_session()
    app = _mount_client_app(session)

    valid_csv = "display_name,email,divisions,role\nTest User,test@verein.de,fussball,member\n"

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Unauthenticated -> 401
        assert (
            await client.post(
                "/api/v1/members/import-csv",
                content=valid_csv.encode("utf-8"),
            )
        ).status_code == 401

        # Regular member -> 403
        assert (
            await client.post(
                "/api/v1/members/import-csv",
                headers=ctx["regular_headers"],
                content=valid_csv.encode("utf-8"),
            )
        ).status_code == 403

        # Coach -> 403 (require_board_or_admin)
        assert (
            await client.post(
                "/api/v1/members/import-csv",
                headers=ctx["coach_headers"],
                content=valid_csv.encode("utf-8"),
            )
        ).status_code == 403

        # JSON body {"csv_text": "..."} works
        json_resp = await client.post(
            "/api/v1/members/import-csv?dry_run=true",
            headers=ctx["board_headers"],
            json={"csv_text": valid_csv},
        )
        assert json_resp.status_code == 200
        assert json_resp.json()["created_count"] == 1

        # JSON missing csv_text -> 422
        assert (
            await client.post(
                "/api/v1/members/import-csv",
                headers=ctx["board_headers"],
                json={"wrong_key": valid_csv},
            )
        ).status_code == 422

        # Invalid UTF-8 raw bytes -> 400
        assert (
            await client.post(
                "/api/v1/members/import-csv",
                headers={**ctx["board_headers"], "Content-Type": "text/csv"},
                content=b"\xff\xfe\xfd",
            )
        ).status_code == 400

        # Empty CSV -> 400
        assert (
            await client.post(
                "/api/v1/members/import-csv",
                headers={**ctx["board_headers"], "Content-Type": "text/csv"},
                content=b"   \n  ",
            )
        ).status_code == 400

        # Missing required header columns -> 400
        assert (
            await client.post(
                "/api/v1/members/import-csv",
                headers={**ctx["board_headers"], "Content-Type": "text/csv"},
                content=b"display_name,email\nTest,test@verein.de\n",
            )
        ).status_code == 400

        # Payload > 5 MiB -> 413
        oversized = b"a" * (MAX_CSV_IMPORT_BYTES + 1)
        assert (
            await client.post(
                "/api/v1/members/import-csv",
                headers={**ctx["board_headers"], "Content-Type": "text/csv"},
                content=oversized,
            )
        ).status_code == 413


async def test_live_postgres_csv_import_dry_run_and_commit() -> None:
    """Verify dry-run, persisted members/divisions, idempotent re-import, and AuditLog on PG."""
    settings = get_settings()
    engine = create_engine_from_url(settings.database_url)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    created_member_ids: list[uuid.UUID] = []
    created_division_ids: list[uuid.UUID] = []
    audit_id_before = 0

    try:
        try:
            async with session_factory() as session:
                is_alive = await check_db_connection(session)
        except (OSError, TimeoutError) as exc:
            pytest.skip(f"PostgreSQL is not reachable at configured DATABASE_URL: {exc}")

        assert is_alive is True

        def _run_upgrade(sync_conn: Connection) -> None:
            alembic_cfg = Config(str(ALEMBIC_INI_PATH))
            alembic_cfg.attributes["connection"] = sync_conn
            command.upgrade(alembic_cfg, "head")

        async with engine.begin() as conn:
            await conn.run_sync(_run_upgrade)

        suffix = uuid.uuid4().hex[:8]
        slug_fb = f"csv-fb-{suffix}"
        slug_tn = f"csv-tn-{suffix}"

        async with session_factory() as setup_session:
            max_id_res = await setup_session.execute(
                text("SELECT COALESCE(MAX(id), 0) FROM audit_logs")
            )
            audit_id_before = int(max_id_res.scalar_one())

            div_fb = Division(slug=slug_fb, name=f"CSV Fußball {suffix}")
            div_tn = Division(slug=slug_tn, name=f"CSV Tennis {suffix}")
            setup_session.add_all([div_fb, div_tn])
            await setup_session.flush()

            board = Member(
                display_name="Live CSV Board",
                email=f"csv-board-{suffix}@verein.localhost",
                status=MemberStatus.ACTIVE,
            )
            setup_session.add(board)
            await setup_session.flush()

            setup_session.add(
                MemberDivision(
                    member_id=board.id,
                    division_id=div_fb.id,
                    role=DivisionRole.BOARD,
                )
            )
            board_raw = generate_raw_token()
            now = datetime.now(UTC)
            setup_session.add(
                AuthToken(
                    member_id=board.id,
                    token_hash=hash_token(board_raw),
                    token_type=TokenType.SESSION,
                    expires_at=now + timedelta(hours=2),
                    metadata_json={"test": "live-csv"},
                    created_at=now,
                )
            )
            await setup_session.commit()

            created_division_ids.extend([div_fb.id, div_tn.id])
            created_member_ids.append(board.id)

        async def _override_db() -> AsyncIterator[AsyncSession]:
            async with session_factory() as db_session:
                yield db_session

        test_app = _create_test_app()
        test_app.dependency_overrides[get_db_session] = _override_db
        board_headers = {"Authorization": f"Bearer {board_raw}"}

        email_1 = f"lukas.müller-{suffix}@verein.localhost"
        email_2 = f"sophie.weiß-{suffix}@verein.localhost"
        csv_bytes = (
            f"\ufeffdisplay_name;email;divisions;role\n"
            f"Lukas Müller;{email_1};{slug_fb}, {slug_tn};member\n"
            f"Sophie Weiß;{email_2};{slug_tn};coach\n"
            f"Fehler Zeile;bad-{suffix}@verein.localhost;unknown-{suffix};member\n"
        ).encode()

        transport = httpx.ASGITransport(app=test_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Dry-run preview must NOT write members or audit logs
            dry_resp = await client.post(
                "/api/v1/members/import-csv?dry_run=true",
                headers={**board_headers, "Content-Type": "text/csv; charset=utf-8"},
                content=csv_bytes,
            )
            assert dry_resp.status_code == 200
            dry_data = dry_resp.json()
            assert dry_data["dry_run"] is True
            assert dry_data["delimiter"] == ";"
            assert dry_data["created_count"] == 2
            assert len(dry_data["errors"]) == 1
            assert dry_data["errors"][0]["row_number"] == 4

            async with session_factory() as check_session:
                found = (
                    await check_session.execute(
                        select(Member).where(Member.email.in_([email_1, email_2]))
                    )
                ).scalars().all()
                assert found == []
                new_audits = (
                    await check_session.execute(
                        select(AuditLog).where(AuditLog.id > audit_id_before)
                    )
                ).scalars().all()
                assert new_audits == []

            # 2. Commit import
            commit_resp = await client.post(
                "/api/v1/members/import-csv?dry_run=false",
                headers={**board_headers, "Content-Type": "text/csv; charset=utf-8"},
                content=csv_bytes,
            )
            assert commit_resp.status_code == 200
            commit_data = commit_resp.json()
            assert commit_data["dry_run"] is False
            assert commit_data["created_count"] == 2
            assert commit_data["updated_count"] == 0
            assert commit_data["skipped_count"] == 0
            assert len(commit_data["errors"]) == 1

            async with session_factory() as verify_session:
                imported = (
                    await verify_session.execute(
                        select(Member)
                        .options(
                            selectinload(Member.division_memberships).selectinload(
                                MemberDivision.division
                            )
                        )
                        .where(Member.email.in_([email_1, email_2]))
                    )
                ).scalars().all()
                assert len(imported) == 2
                for m in imported:
                    created_member_ids.append(m.id)
                by_email = {m.email: m for m in imported}
                assert by_email[email_1].display_name == "Lukas Müller"
                roles_1 = {
                    d.division.slug: d.role for d in by_email[email_1].division_memberships
                }
                assert roles_1 == {
                    slug_fb: DivisionRole.MEMBER,
                    slug_tn: DivisionRole.MEMBER,
                }
                roles_2 = {
                    d.division.slug: d.role for d in by_email[email_2].division_memberships
                }
                assert roles_2 == {
                    slug_tn: DivisionRole.COACH,
                }

            # 3. Re-importing same valid rows yields skipped_count == 2
            reimport_csv = (
                f"display_name;email;divisions;role\n"
                f"Lukas Müller;{email_1};{slug_fb}, {slug_tn};member\n"
                f"Sophie Weiß;{email_2};{slug_tn};coach\n"
            )
            reimport_resp = await client.post(
                "/api/v1/members/import-csv?dry_run=false",
                headers=board_headers,
                json={"csv_text": reimport_csv},
            )
            assert reimport_resp.status_code == 200
            reimport_data = reimport_resp.json()
            assert reimport_data["created_count"] == 0
            assert reimport_data["updated_count"] == 0
            assert reimport_data["skipped_count"] == 2
            assert reimport_data["errors"] == []

        # 4. Verify AuditLog hash chain remains valid
        async with session_factory() as audit_session:
            chain = await verify_audit_chain(audit_session)
            assert chain.valid is True
            assert chain.broken_entry_id is None

            logs = (
                await audit_session.execute(
                    select(AuditLog)
                    .where(AuditLog.id > audit_id_before)
                    .order_by(AuditLog.id.asc())
                )
            ).scalars().all()
            assert len(logs) == 2
            assert all(entry.action == "members.csv_imported" for entry in logs)
    finally:
        if created_member_ids or created_division_ids:
            async with session_factory() as cleanup_session:
                for member_id in created_member_ids:
                    await cleanup_session.execute(
                        text("DELETE FROM members WHERE id = :id"),
                        {"id": member_id},
                    )
                for division_id in created_division_ids:
                    await cleanup_session.execute(
                        text("DELETE FROM divisions WHERE id = :id"),
                        {"id": division_id},
                    )
                await cleanup_session.execute(
                    text("DELETE FROM audit_logs WHERE id > :id"),
                    {"id": audit_id_before},
                )
                await cleanup_session.commit()
        await engine.dispose()
