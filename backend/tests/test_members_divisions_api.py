"""Unit, ASGI, and live PostgreSQL tests for members & divisions CRUD, invites & deactivation."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import Connection, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from alembic import command
from app.api.v1.auth import router as auth_router
from app.api.v1.divisions import router as divisions_router
from app.api.v1.members import router as members_router
from app.core.config import Settings, get_settings
from app.db.session import check_db_connection, create_engine_from_url, get_db_session
from app.matrix.client import MatrixClientError
from app.models.audit_log import AuditLog
from app.models.auth_token import AuthToken, TokenType
from app.models.division import Division, DivisionRole
from app.models.member import Member, MemberDivision, MemberStatus
from app.security.audit import verify_audit_chain, verify_audit_entries
from app.security.rbac import AuthenticatedMember
from app.security.tokens import generate_raw_token, hash_token
from app.services.mailer import get_mailer
from app.services.onboarding import INVITE_QR_TTL, get_offboard_hook, get_reactivate_hook

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"


class _RecordingMailer:
    """In-memory mailer double capturing sent emails for assertions."""

    def __init__(self) -> None:
        self.sent: list[dict[str, str]] = []

    async def send_email(self, *, to_email: str, subject: str, body_text: str) -> None:
        self.sent.append(
            {
                "to_email": to_email,
                "subject": subject,
                "body_text": body_text,
            }
        )


class _RecordingOffboardHook:
    """In-memory offboard hook double recording deactivated member IDs."""

    def __init__(self) -> None:
        self.called_member_ids: list[uuid.UUID] = []

    async def __call__(self, member: Member) -> None:
        self.called_member_ids.append(member.id)


class _RecordingReactivateHook:
    """In-memory reactivate hook double recording reactivated member IDs or raising errors."""

    def __init__(
        self,
        *,
        sync_result: bool = True,
        raise_exc: Exception | None = None,
    ) -> None:
        self.called_member_ids: list[uuid.UUID] = []
        self.sync_result = sync_result
        self.raise_exc = raise_exc

    async def __call__(self, member: Member) -> bool:
        self.called_member_ids.append(member.id)
        if self.raise_exc is not None:
            raise self.raise_exc
        return self.sync_result and bool(member.matrix_user_id)


def _create_test_app() -> FastAPI:
    """Build a standalone FastAPI test app mounting auth, divisions, and members routers."""
    test_app = FastAPI(title="VereinsDraht Members & Divisions Test App")
    test_app.include_router(auth_router, prefix="/api/v1")
    test_app.include_router(divisions_router, prefix="/api/v1")
    test_app.include_router(members_router, prefix="/api/v1")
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


def _flatten_uuid_params(params: dict[str, Any], prefix: str) -> set[uuid.UUID]:
    """Extract single or collection UUID bind parameters matching a key prefix."""
    values: set[uuid.UUID] = set()
    for key, raw in params.items():
        if not key.startswith(prefix):
            continue
        if isinstance(raw, (list, tuple, set)):
            values.update(raw)
        elif raw is not None:
            values.add(raw)
    return values


class _InMemoryCrudSession:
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
        self.committed = 0

    def add(self, instance: Any) -> None:
        now = datetime.now(UTC)
        if isinstance(instance, Division):
            if instance.id is None:
                instance.id = uuid.uuid4()
            if instance.created_at is None:
                instance.created_at = now
            if instance.updated_at is None:
                instance.updated_at = now
            self.divisions[instance.id] = instance
        elif isinstance(instance, Member):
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
        elif isinstance(instance, AuthToken):
            if instance.id is None:
                instance.id = uuid.uuid4()
            self.tokens.append(instance)
        elif isinstance(instance, AuditLog):
            if instance.id is None:
                instance.id = len(self.audit_logs) + 1
            self.audit_logs.append(instance)

    async def get(self, model: type[Any], pk: uuid.UUID) -> Any:
        if model is Division:
            return self.divisions.get(pk)
        if model is Member:
            return self.members.get(pk)
        return None

    async def flush(self) -> None:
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
            member_id = next((v for k, v in params.items() if "member_id" in k), None)

            if token_hash is not None:
                for token in self.tokens:
                    if token.token_hash == token_hash and (
                        token_type is None or token.token_type == token_type
                    ):
                        return _FakeResult(scalar=token)
                return _FakeResult(scalar=None)

            if member_id is not None:
                matches = [
                    token
                    for token in self.tokens
                    if token.member_id == member_id and token.revoked_at is None
                ]
                return _FakeResult(scalars=matches)

        if "from divisions" in sql:
            slug = next((v for k, v in params.items() if k.startswith("slug")), None)
            if slug is not None:
                for division in self.divisions.values():
                    if division.slug == slug:
                        return _FakeResult(scalar=division)
                return _FakeResult(scalar=None)

            div_ids = _flatten_uuid_params(params, "id_")
            if div_ids:
                matches = sorted(
                    (d for d in self.divisions.values() if d.id in div_ids),
                    key=lambda d: d.slug,
                )
                return _FakeResult(scalars=matches)

            all_divs = sorted(self.divisions.values(), key=lambda d: d.slug)
            return _FakeResult(scalars=all_divs)

        if "from members" in sql:
            if "members.id !=" in sql:
                excluded_id = next(v for k, v in params.items() if k.startswith("id_"))
                email = next((v for k, v in params.items() if k.startswith("email")), None)
                if email is not None:
                    for member in self.members.values():
                        if member.id != excluded_id and member.email == email:
                            return _FakeResult(scalar=member)
                    return _FakeResult(scalar=None)
                ext_id = next((v for k, v in params.items() if k.startswith("external_id")), None)
                if ext_id is not None:
                    for member in self.members.values():
                        if member.id != excluded_id and member.external_id == ext_id:
                            return _FakeResult(scalar=member)
                    return _FakeResult(scalar=None)

            if "members.id = :" in sql:
                member_id = next(v for k, v in params.items() if k.startswith("id_"))
                return _FakeResult(scalar=self.members.get(member_id))

            if "members.email = :" in sql:
                email = next(v for k, v in params.items() if k.startswith("email"))
                for member in self.members.values():
                    if member.email == email:
                        return _FakeResult(scalar=member)
                return _FakeResult(scalar=None)

            if "members.external_id = :" in sql:
                ext_id = next(v for k, v in params.items() if k.startswith("external_id"))
                for member in self.members.values():
                    if member.external_id == ext_id:
                        return _FakeResult(scalar=member)
                return _FakeResult(scalar=None)

            results = list(self.members.values())
            filter_div_ids = _flatten_uuid_params(params, "division_id")
            if filter_div_ids:
                results = [
                    member
                    for member in results
                    if any(m.division_id in filter_div_ids for m in member.division_memberships)
                ]

            if "members.status =" in sql:
                status_val = next(v for k, v in params.items() if k.startswith("status"))
                results = [member for member in results if member.status == status_val]

            if "like" in sql:
                pattern = next(
                    v
                    for k, v in params.items()
                    if k.startswith("display_name") or k.startswith("email")
                )
                needle = pattern.strip("%").lower()
                results = [
                    member
                    for member in results
                    if needle in member.display_name.lower() or needle in member.email.lower()
                ]

            results.sort(key=lambda m: (m.display_name, str(m.id)))
            return _FakeResult(scalars=results)

        return _FakeResult(scalar=None)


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
    status: MemberStatus = MemberStatus.ACTIVE,
    is_system_admin: bool = False,
    divisions: list[tuple[Division, DivisionRole]] | None = None,
) -> Member:
    now = datetime.now(UTC)
    member = Member(
        id=uuid.uuid4(),
        display_name=display_name,
        email=email,
        status=status,
        is_system_admin=is_system_admin,
        created_at=now,
        updated_at=now,
    )
    memberships: list[MemberDivision] = []
    for division, role in divisions or []:
        membership = MemberDivision(
            id=uuid.uuid4(),
            member_id=member.id,
            division_id=division.id,
            role=role,
            created_at=now,
        )
        membership.division = division
        memberships.append(membership)
    member.division_memberships = memberships
    return member


def _make_session_token(member: Member) -> tuple[str, AuthToken]:
    raw_token = generate_raw_token()
    now = datetime.now(UTC)
    record = AuthToken(
        id=uuid.uuid4(),
        member_id=member.id,
        token_hash=hash_token(raw_token),
        token_type=TokenType.SESSION,
        expires_at=now + timedelta(hours=2),
        metadata_json={"auth_method": "test"},
        created_at=now,
    )
    return raw_token, record


def _build_client(
    session: _InMemoryCrudSession,
    *,
    mailer: _RecordingMailer | None = None,
    offboard_hook: _RecordingOffboardHook | None = None,
    reactivate_hook: _RecordingReactivateHook | None = None,
    settings: Settings | None = None,
) -> httpx.AsyncClient:
    test_app = _create_test_app()
    test_app.dependency_overrides[get_db_session] = lambda: session
    if mailer is not None:
        test_app.dependency_overrides[get_mailer] = lambda: mailer
    if offboard_hook is not None:
        test_app.dependency_overrides[get_offboard_hook] = lambda: offboard_hook
    if reactivate_hook is not None:
        test_app.dependency_overrides[get_reactivate_hook] = lambda: reactivate_hook
    if settings is not None:
        test_app.dependency_overrides[get_settings] = lambda: settings
    transport = httpx.ASGITransport(app=test_app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


async def test_divisions_crud_rbac_and_duplicate_slug_unit() -> None:
    """Verify division listing scope, creation, duplicate slug 409, PATCH diff, and RBAC."""
    div_b = _make_division("tennis", "Tennis")
    div_a = _make_division("fussball", "Fußball")

    board = _make_member(
        display_name="Vorstand",
        email="board@verein.localhost",
        divisions=[(div_a, DivisionRole.BOARD)],
    )
    coach = _make_member(
        display_name="Coach Tennis",
        email="coach@verein.localhost",
        divisions=[(div_b, DivisionRole.COACH)],
    )
    plain_member = _make_member(
        display_name="Mitglied",
        email="member@verein.localhost",
        divisions=[(div_a, DivisionRole.MEMBER)],
    )

    board_tok, board_rec = _make_session_token(board)
    coach_tok, coach_rec = _make_session_token(coach)
    member_tok, member_rec = _make_session_token(plain_member)

    session = _InMemoryCrudSession(
        divisions=[div_b, div_a],
        members=[board, coach, plain_member],
        tokens=[board_rec, coach_rec, member_rec],
    )

    async with _build_client(session) as client:
        # Unauthenticated rejected
        assert (await client.get("/api/v1/divisions")).status_code == 401

        # Board gets all divisions ordered by slug
        board_list = await client.get(
            "/api/v1/divisions",
            headers={"Authorization": f"Bearer {board_tok}"},
        )
        assert board_list.status_code == 200
        assert [item["slug"] for item in board_list.json()] == ["fussball", "tennis"]

        # Coach and regular member only see their assigned divisions
        coach_list = await client.get(
            "/api/v1/divisions",
            headers={"Authorization": f"Bearer {coach_tok}"},
        )
        assert coach_list.status_code == 200
        assert [item["slug"] for item in coach_list.json()] == ["tennis"]

        member_list = await client.get(
            "/api/v1/divisions",
            headers={"Authorization": f"Bearer {member_tok}"},
        )
        assert member_list.status_code == 200
        assert [item["slug"] for item in member_list.json()] == ["fussball"]

        # Coach & regular member cannot create or update divisions
        assert (
            await client.post(
                "/api/v1/divisions",
                headers={"Authorization": f"Bearer {coach_tok}"},
                json={"slug": "schwimmen", "name": "Schwimmen"},
            )
        ).status_code == 403
        assert (
            await client.patch(
                f"/api/v1/divisions/{div_b.id}",
                headers={"Authorization": f"Bearer {member_tok}"},
                json={"name": "Tennis Neu"},
            )
        ).status_code == 403

        # Board creates a new division
        created = await client.post(
            "/api/v1/divisions",
            headers={"Authorization": f"Bearer {board_tok}"},
            json={
                "slug": "schwimmen",
                "name": "Schwimmen",
                "matrix_space_id": "!space:verein.localhost",
            },
        )
        assert created.status_code == 201
        created_data = created.json()
        assert created_data["slug"] == "schwimmen"
        assert created_data["matrix_space_id"] == "!space:verein.localhost"

        # Duplicate slug rejected with 409
        dup = await client.post(
            "/api/v1/divisions",
            headers={"Authorization": f"Bearer {board_tok}"},
            json={"slug": "schwimmen", "name": "Schwimmen 2"},
        )
        assert dup.status_code == 409

        # PATCH missing division returns 404
        assert (
            await client.patch(
                f"/api/v1/divisions/{uuid.uuid4()}",
                headers={"Authorization": f"Bearer {board_tok}"},
                json={"name": "Nope"},
            )
        ).status_code == 404

        # PATCH updates division and writes diff audit log
        patched = await client.patch(
            f"/api/v1/divisions/{created_data['id']}",
            headers={"Authorization": f"Bearer {board_tok}"},
            json={
                "name": "Schwimmen & Wasserball",
                "announcements_room_id": "!news:verein.localhost",
            },
        )
        assert patched.status_code == 200
        assert patched.json()["name"] == "Schwimmen & Wasserball"
        assert patched.json()["announcements_room_id"] == "!news:verein.localhost"

    assert [entry.action for entry in session.audit_logs] == [
        "division.created",
        "division.updated",
    ]
    assert session.audit_logs[1].metadata_diff["name"] == {
        "before": "Schwimmen",
        "after": "Schwimmen & Wasserball",
    }
    assert verify_audit_entries(session.audit_logs).valid is True


async def test_members_crud_coach_scoping_and_escalation_guard_unit() -> None:
    """Verify member CRUD, coach scoping, role escalation 403, regular member 403, and 409/404."""
    div_own = _make_division("fussball", "Fußball")
    div_foreign = _make_division("tennis", "Tennis")

    admin = _make_member(
        display_name="Sys Admin",
        email="admin@verein.localhost",
        is_system_admin=True,
    )
    coach = _make_member(
        display_name="Trainer Fußball",
        email="coach@verein.localhost",
        divisions=[(div_own, DivisionRole.COACH)],
    )
    regular_member = _make_member(
        display_name="Normales Mitglied",
        email="plain@verein.localhost",
        divisions=[(div_own, DivisionRole.MEMBER)],
    )
    foreign_member = _make_member(
        display_name="Tennis Spielerin",
        email="tennis@verein.localhost",
        divisions=[(div_foreign, DivisionRole.MEMBER)],
    )

    admin_tok, admin_rec = _make_session_token(admin)
    coach_tok, coach_rec = _make_session_token(coach)
    plain_tok, plain_rec = _make_session_token(regular_member)

    session = _InMemoryCrudSession(
        divisions=[div_own, div_foreign],
        members=[admin, coach, regular_member, foreign_member],
        tokens=[admin_rec, coach_rec, plain_rec],
    )

    async with _build_client(session) as client:
        # Regular member gets 403 on all member management endpoints
        assert (
            await client.get(
                "/api/v1/members",
                headers={"Authorization": f"Bearer {plain_tok}"},
            )
        ).status_code == 403
        assert (
            await client.post(
                "/api/v1/members",
                headers={"Authorization": f"Bearer {plain_tok}"},
                json={"display_name": "X", "email": "x@verein.localhost"},
            )
        ).status_code == 403
        assert (
            await client.patch(
                f"/api/v1/members/{regular_member.id}",
                headers={"Authorization": f"Bearer {plain_tok}"},
                json={"display_name": "Y"},
            )
        ).status_code == 403

        # Coach GET /members is strictly filtered to coached division
        coach_list = await client.get(
            "/api/v1/members",
            headers={"Authorization": f"Bearer {coach_tok}"},
        )
        assert coach_list.status_code == 200
        returned_emails = {item["email"] for item in coach_list.json()}
        assert "tennis@verein.localhost" not in returned_emails
        assert "plain@verein.localhost" in returned_emails

        # Coach requesting explicit foreign division_id -> 403
        assert (
            await client.get(
                f"/api/v1/members?division_id={div_foreign.id}",
                headers={"Authorization": f"Bearer {coach_tok}"},
            )
        ).status_code == 403

        # Coach creating member in own division with role=member -> 201
        coach_create = await client.post(
            "/api/v1/members",
            headers={"Authorization": f"Bearer {coach_tok}"},
            json={
                "display_name": "  Max Mustermann ",
                "email": " MAX@VEREIN.LOCALHOST ",
                "divisions": [{"division_id": str(div_own.id), "role": "member"}],
            },
        )
        assert coach_create.status_code == 201
        created_member = coach_create.json()
        assert created_member["display_name"] == "Max Mustermann"
        assert created_member["email"] == "max@verein.localhost"
        assert created_member["status"] == "ACTIVE"
        assert len(created_member["divisions"]) == 1
        assert created_member["divisions"][0]["slug"] == "fussball"

        # Coach creating member without division -> 403
        assert (
            await client.post(
                "/api/v1/members",
                headers={"Authorization": f"Bearer {coach_tok}"},
                json={
                    "display_name": "Ohne Abt",
                    "email": "none@verein.localhost",
                    "divisions": [],
                },
            )
        ).status_code == 403

        # Coach creating member in foreign division -> 403
        assert (
            await client.post(
                "/api/v1/members",
                headers={"Authorization": f"Bearer {coach_tok}"},
                json={
                    "display_name": "Fremd",
                    "email": "fremd@verein.localhost",
                    "divisions": [{"division_id": str(div_foreign.id), "role": "member"}],
                },
            )
        ).status_code == 403

        # Coach role escalation (coach or board) -> 403
        for escalated_role in ("coach", "board"):
            assert (
                await client.post(
                    "/api/v1/members",
                    headers={"Authorization": f"Bearer {coach_tok}"},
                    json={
                        "display_name": "Eskaliert",
                        "email": f"{escalated_role}@verein.localhost",
                        "divisions": [{"division_id": str(div_own.id), "role": escalated_role}],
                    },
                )
            ).status_code == 403

        # Coach updating foreign member -> 403
        assert (
            await client.patch(
                f"/api/v1/members/{foreign_member.id}",
                headers={"Authorization": f"Bearer {coach_tok}"},
                json={"display_name": "Hijack"},
            )
        ).status_code == 403

        # Coach escalating role in PATCH -> 403
        assert (
            await client.patch(
                f"/api/v1/members/{created_member['id']}",
                headers={"Authorization": f"Bearer {coach_tok}"},
                json={"divisions": [{"division_id": str(div_own.id), "role": "coach"}]},
            )
        ).status_code == 403

        # Duplicate email rejected with 409
        assert (
            await client.post(
                "/api/v1/members",
                headers={"Authorization": f"Bearer {admin_tok}"},
                json={"display_name": "Duplikat", "email": "max@verein.localhost"},
            )
        ).status_code == 409

        # Unknown division_id rejected with 404 for admin
        assert (
            await client.post(
                "/api/v1/members",
                headers={"Authorization": f"Bearer {admin_tok}"},
                json={
                    "display_name": "Bad Div",
                    "email": "baddiv@verein.localhost",
                    "divisions": [{"division_id": str(uuid.uuid4()), "role": "member"}],
                },
            )
        ).status_code == 404

        # Blank display_name or bad email rejected with 422
        assert (
            await client.post(
                "/api/v1/members",
                headers={"Authorization": f"Bearer {admin_tok}"},
                json={"display_name": "   ", "email": "valid@verein.localhost"},
            )
        ).status_code == 422
        assert (
            await client.post(
                "/api/v1/members",
                headers={"Authorization": f"Bearer {admin_tok}"},
                json={"display_name": "Valid", "email": "not-an-email"},
            )
        ).status_code == 422

        # Admin PATCH updates fields and divisions and logs diff
        admin_patch = await client.patch(
            f"/api/v1/members/{created_member['id']}",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={
                "display_name": "Max Mustermann II",
                "divisions": [
                    {"division_id": str(div_own.id), "role": "member"},
                    {"division_id": str(div_foreign.id), "role": "board"},
                ],
            },
        )
        assert admin_patch.status_code == 200
        assert admin_patch.json()["display_name"] == "Max Mustermann II"
        assert {d["slug"] for d in admin_patch.json()["divisions"]} == {"fussball", "tennis"}

        # Search & status filter on GET /members
        filtered = await client.get(
            "/api/v1/members?status=ACTIVE&search=mustermann",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert filtered.status_code == 200
        assert [m["email"] for m in filtered.json()] == ["max@verein.localhost"]

    assert [entry.action for entry in session.audit_logs] == [
        "member.created",
        "member.updated",
    ]
    assert verify_audit_entries(session.audit_logs).valid is True


async def test_invite_qr_and_deactivation_with_offboard_hook_unit() -> None:
    """Verify personal invite QR URL/email delivery and deactivation token revocation + hook."""
    div_own = _make_division("handball", "Handball")
    div_other = _make_division("turnen", "Turnen")

    board = _make_member(
        display_name="Vorstand",
        email="board@verein.localhost",
        divisions=[(div_own, DivisionRole.BOARD)],
    )
    coach = _make_member(
        display_name="Coach",
        email="coach@verein.localhost",
        divisions=[(div_own, DivisionRole.COACH)],
    )
    target = _make_member(
        display_name="Erika Muster",
        email="erika@verein.localhost",
        divisions=[(div_own, DivisionRole.MEMBER)],
    )
    foreign = _make_member(
        display_name="Fremd",
        email="other@verein.localhost",
        divisions=[(div_other, DivisionRole.MEMBER)],
    )

    board_tok, board_rec = _make_session_token(board)
    coach_tok, coach_rec = _make_session_token(coach)
    target_tok, target_rec = _make_session_token(target)

    session = _InMemoryCrudSession(
        divisions=[div_own, div_other],
        members=[board, coach, target, foreign],
        tokens=[board_rec, coach_rec, target_rec],
    )
    mailer = _RecordingMailer()
    offboard_hook = _RecordingOffboardHook()
    settings = Settings(club_domain="tsv.example.org", club_name="TSV Beispiel")

    async with _build_client(
        session,
        mailer=mailer,
        offboard_hook=offboard_hook,
        settings=settings,
    ) as client:
        # Coach cannot invite member in foreign division
        assert (
            await client.post(
                f"/api/v1/members/{foreign.id}/invite",
                headers={"Authorization": f"Bearer {coach_tok}"},
            )
        ).status_code == 403

        # Coach invites member in own division without email
        inv1 = await client.post(
            f"/api/v1/members/{target.id}/invite",
            headers={"Authorization": f"Bearer {coach_tok}"},
            json={"send_email": False},
        )
        assert inv1.status_code == 201
        inv1_data = inv1.json()
        assert inv1_data["email_sent"] is False
        assert len(mailer.sent) == 0

        parsed = urlparse(inv1_data["join_url"])
        assert parsed.scheme == "https"
        assert parsed.netloc == "tsv.example.org"
        assert parsed.path == "/join"
        qs = parse_qs(parsed.query)
        assert qs["server"] == ["tsv.example.org"]
        assert qs["token"] == [inv1_data["invite_token"]]

        expires_at = datetime.fromisoformat(inv1_data["expires_at"])
        remaining = expires_at - datetime.now(UTC)
        assert timedelta(days=6, hours=23) < remaining <= INVITE_QR_TTL

        # Board invites with send_email=True
        inv2 = await client.post(
            f"/api/v1/members/{target.id}/invite",
            headers={"Authorization": f"Bearer {board_tok}"},
            json={"send_email": True},
        )
        assert inv2.status_code == 201
        assert inv2.json()["email_sent"] is True
        assert len(mailer.sent) == 1
        assert mailer.sent[0]["to_email"] == "erika@verein.localhost"
        assert inv2.json()["join_url"] in mailer.sent[0]["body_text"]

        # Verify target's session works prior to deactivation
        assert (
            await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {target_tok}"},
            )
        ).status_code == 200

        # Coach cannot deactivate
        assert (
            await client.post(
                f"/api/v1/members/{target.id}/deactivate",
                headers={"Authorization": f"Bearer {coach_tok}"},
                json={"status": "SUSPENDED", "reason": "Beitrag offen"},
            )
        ).status_code == 403

        # Board deactivates target -> revokes session + invite tokens & runs hook
        deact = await client.post(
            f"/api/v1/members/{target.id}/deactivate",
            headers={"Authorization": f"Bearer {board_tok}"},
            json={"status": "SUSPENDED", "reason": "Austritt zum Quartalsende"},
        )
        assert deact.status_code == 200
        deact_data = deact.json()
        assert deact_data["member"]["status"] == "SUSPENDED"
        assert deact_data["revoked_tokens_count"] == 3
        assert offboard_hook.called_member_ids == [target.id]

        # Target's previously valid session token is immediately rejected with 401
        assert (
            await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {target_tok}"},
            )
        ).status_code == 401

    assert [entry.action for entry in session.audit_logs] == [
        "member.invited",
        "member.invited",
        "auth.tokens.revoked",
        "member.deactivated",
    ]
    assert session.audit_logs[-1].metadata_diff == {
        "before_status": "ACTIVE",
        "after_status": "SUSPENDED",
        "reason": "Austritt zum Quartalsende",
        "revoked_tokens_count": 3,
        "deleted_push_subscriptions_count": 0,
    }
    assert verify_audit_entries(session.audit_logs).valid is True


async def test_reactivate_member_rbac_status_guards_audit_and_matrix_degradation_unit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify SUSPENDED/LEFT reactivation, 403/404/409 guards, Matrix sync degradation & audit."""
    div = _make_division("handball", "Handball")

    board = _make_member(
        display_name="Vorstand",
        email="board@verein.localhost",
        divisions=[(div, DivisionRole.BOARD)],
    )
    admin = _make_member(
        display_name="Sys Admin",
        email="admin@verein.localhost",
        is_system_admin=True,
    )
    coach = _make_member(
        display_name="Coach",
        email="coach@verein.localhost",
        divisions=[(div, DivisionRole.COACH)],
    )
    plain = _make_member(
        display_name="Mitglied",
        email="plain@verein.localhost",
        divisions=[(div, DivisionRole.MEMBER)],
    )
    suspended_member = _make_member(
        display_name="Stefan Gesperrt",
        email="stefan@verein.localhost",
        status=MemberStatus.SUSPENDED,
        divisions=[(div, DivisionRole.MEMBER)],
    )
    suspended_member.matrix_user_id = "@vd_stefan:verein.localhost"

    left_member = _make_member(
        display_name="Lena Ausgetreten",
        email="lena@verein.localhost",
        status=MemberStatus.LEFT,
        divisions=[(div, DivisionRole.MEMBER)],
    )
    pending_member = _make_member(
        display_name="Paula Wartend",
        email="paula@verein.localhost",
        status=MemberStatus.PENDING_APPROVAL,
        divisions=[(div, DivisionRole.MEMBER)],
    )
    active_member = _make_member(
        display_name="Anna Aktiv",
        email="anna@verein.localhost",
        status=MemberStatus.ACTIVE,
        divisions=[(div, DivisionRole.MEMBER)],
    )

    board_tok, board_rec = _make_session_token(board)
    admin_tok, admin_rec = _make_session_token(admin)
    coach_tok, coach_rec = _make_session_token(coach)
    plain_tok, plain_rec = _make_session_token(plain)

    session = _InMemoryCrudSession(
        divisions=[div],
        members=[
            board,
            admin,
            coach,
            plain,
            suspended_member,
            left_member,
            pending_member,
            active_member,
        ],
        tokens=[board_rec, admin_rec, coach_rec, plain_rec],
    )
    reactivate_hook = _RecordingReactivateHook()

    async with _build_client(session, reactivate_hook=reactivate_hook) as client:
        # Coach and regular member get 403
        assert (
            await client.post(
                f"/api/v1/members/{suspended_member.id}/reactivate",
                headers={"Authorization": f"Bearer {coach_tok}"},
                json={"reason": "Coach darf nicht"},
            )
        ).status_code == 403
        assert (
            await client.post(
                f"/api/v1/members/{suspended_member.id}/reactivate",
                headers={"Authorization": f"Bearer {plain_tok}"},
                json={"reason": "Mitglied darf nicht"},
            )
        ).status_code == 403

        # Missing member returns 404
        assert (
            await client.post(
                f"/api/v1/members/{uuid.uuid4()}/reactivate",
                headers={"Authorization": f"Bearer {board_tok}"},
            )
        ).status_code == 404

        # PENDING_APPROVAL and ACTIVE are rejected with 409 (never bypass approval gate)
        assert (
            await client.post(
                f"/api/v1/members/{pending_member.id}/reactivate",
                headers={"Authorization": f"Bearer {board_tok}"},
            )
        ).status_code == 409
        assert (
            await client.post(
                f"/api/v1/members/{active_member.id}/reactivate",
                headers={"Authorization": f"Bearer {board_tok}"},
            )
        ).status_code == 409

        # Board reactivates SUSPENDED member with Matrix user linked
        react_suspended = await client.post(
            f"/api/v1/members/{suspended_member.id}/reactivate",
            headers={"Authorization": f"Bearer {board_tok}"},
            json={"reason": "  Beitrag beglichen  "},
        )
        assert react_suspended.status_code == 200
        suspended_data = react_suspended.json()
        assert suspended_data["member"]["status"] == "ACTIVE"
        assert suspended_data["matrix_synced"] is True
        assert suspended_data["matrix_sync_warning"] is None

        # System admin reactivates LEFT member without Matrix user linked
        react_left = await client.post(
            f"/api/v1/members/{left_member.id}/reactivate",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"reason": "   "},
        )
        assert react_left.status_code == 200
        left_data = react_left.json()
        assert left_data["member"]["status"] == "ACTIVE"
        assert left_data["matrix_synced"] is False
        assert left_data["matrix_sync_warning"] is None

        assert reactivate_hook.called_member_ids == [suspended_member.id, left_member.id]

    # Matrix failure inside reactivate_hook degrades gracefully without losing DB transition
    suspended_again = _make_member(
        display_name="Gesperrt Matrix Down",
        email="down@verein.localhost",
        status=MemberStatus.SUSPENDED,
        divisions=[(div, DivisionRole.MEMBER)],
    )
    suspended_again.matrix_user_id = "@vd_down:verein.localhost"
    session.members[suspended_again.id] = suspended_again

    failing_hook = _RecordingReactivateHook(
        raise_exc=MatrixClientError(status_code=503, message="Homeserver unavailable")
    )
    async with _build_client(session, reactivate_hook=failing_hook) as client:
        degraded = await client.post(
            f"/api/v1/members/{suspended_again.id}/reactivate",
            headers={"Authorization": f"Bearer {board_tok}"},
            json={"reason": "Sperre aufgehoben trotz Matrix-Ausfall"},
        )
        assert degraded.status_code == 200
        degraded_data = degraded.json()
        assert degraded_data["member"]["status"] == "ACTIVE"
        assert degraded_data["matrix_synced"] is False
        assert degraded_data["matrix_sync_warning"] is not None
        assert "Homeserver unavailable" in degraded_data["matrix_sync_warning"]
        assert session.members[suspended_again.id].status == MemberStatus.ACTIVE

    # Verify get_reactivate_hook skips Matrix calls when matrix_user_id is None and syncs otherwise
    sync_calls: list[uuid.UUID] = []

    async def _fake_sync_member_rooms(
        _client: Any,
        _session: AsyncSession,
        member: Member,
        **_kwargs: Any,
    ) -> None:
        sync_calls.append(member.id)

    monkeypatch.setattr("app.services.onboarding.sync_member_rooms", _fake_sync_member_rooms)
    hook = get_reactivate_hook(
        current=AuthenticatedMember(
            member=board,
            session_token=board_rec,
            division_roles={div.id: DivisionRole.BOARD},
            division_slug_roles={div.slug: DivisionRole.BOARD},
        ),
        session=session,  # type: ignore[arg-type]
        matrix_client=SimpleNamespace(),  # type: ignore[arg-type]
        settings=Settings(club_name="TSV Test"),
    )
    assert await hook(left_member) is False
    assert await hook(suspended_member) is True
    assert sync_calls == [suspended_member.id]

    assert [entry.action for entry in session.audit_logs] == [
        "member.reactivated",
        "member.reactivated",
        "member.reactivated",
    ]
    assert session.audit_logs[0].metadata_diff == {
        "before_status": "SUSPENDED",
        "after_status": "ACTIVE",
        "reason": "Beitrag beglichen",
        "matrix_synced": True,
        "matrix_sync_warning": None,
    }
    assert session.audit_logs[1].metadata_diff == {
        "before_status": "LEFT",
        "after_status": "ACTIVE",
        "reason": None,
        "matrix_synced": False,
        "matrix_sync_warning": None,
    }
    assert session.audit_logs[2].metadata_diff["before_status"] == "SUSPENDED"
    assert session.audit_logs[2].metadata_diff["after_status"] == "ACTIVE"
    assert session.audit_logs[2].metadata_diff["matrix_synced"] is False
    assert "Homeserver unavailable" in session.audit_logs[2].metadata_diff["matrix_sync_warning"]
    assert verify_audit_entries(session.audit_logs).valid is True


async def test_division_head_rbac_scope_and_anti_escalation_unit() -> None:
    """Verify DIVISION_HEAD manages member+coach in own division without escalation."""
    div_bball = _make_division("basketball", "Basketball")
    div_turnen = _make_division("turnen", "Turnen")

    board = _make_member(
        display_name="Vorstand",
        email="board@verein.localhost",
        divisions=[(div_bball, DivisionRole.BOARD)],
    )
    head_bball = _make_member(
        display_name="Karin Abteilungsleitung",
        email="leitung.bball@verein.localhost",
        divisions=[(div_bball, DivisionRole.DIVISION_HEAD)],
    )
    peer_head = _make_member(
        display_name="Peer Leitung",
        email="peer.bball@verein.localhost",
        divisions=[(div_bball, DivisionRole.DIVISION_HEAD)],
    )
    coach_bball = _make_member(
        display_name="Lukas Trainer",
        email="coach.bball@verein.localhost",
        divisions=[(div_bball, DivisionRole.COACH)],
    )
    member_turnen = _make_member(
        display_name="Anna Turnen",
        email="anna.turnen@verein.localhost",
        divisions=[(div_turnen, DivisionRole.MEMBER)],
    )

    board_tok, board_rec = _make_session_token(board)
    head_tok, head_rec = _make_session_token(head_bball)
    coach_tok, coach_rec = _make_session_token(coach_bball)

    session = _InMemoryCrudSession(
        divisions=[div_bball, div_turnen],
        members=[board, head_bball, peer_head, coach_bball, member_turnen],
        tokens=[board_rec, head_rec, coach_rec],
    )

    async with _build_client(session) as client:
        # 1. Division head lists only own division members; foreign division filter returns 403
        own_list = await client.get(
            "/api/v1/members",
            headers={"Authorization": f"Bearer {head_tok}"},
        )
        assert own_list.status_code == 200
        own_emails = {m["email"] for m in own_list.json()}
        assert "coach.bball@verein.localhost" in own_emails
        assert "anna.turnen@verein.localhost" not in own_emails

        foreign_list = await client.get(
            f"/api/v1/members?division_id={div_turnen.id}",
            headers={"Authorization": f"Bearer {head_tok}"},
        )
        assert foreign_list.status_code == 403

        # 2. Division head can create both MEMBER and COACH in own division
        create_coach = await client.post(
            "/api/v1/members",
            headers={"Authorization": f"Bearer {head_tok}"},
            json={
                "display_name": "Neuer Trainer",
                "email": "new.coach@verein.localhost",
                "divisions": [{"division_id": str(div_bball.id), "role": "coach"}],
            },
        )
        assert create_coach.status_code == 201
        created_coach_id = create_coach.json()["id"]
        assert create_coach.json()["divisions"][0]["role"] == "coach"

        # 3. Division head CANNOT assign division_head or board, nor assign foreign division
        for forbidden_role in ("division_head", "board"):
            esc_resp = await client.post(
                "/api/v1/members",
                headers={"Authorization": f"Bearer {head_tok}"},
                json={
                    "display_name": f"Esc {forbidden_role}",
                    "email": f"esc.{forbidden_role}@verein.localhost",
                    "divisions": [{"division_id": str(div_bball.id), "role": forbidden_role}],
                },
            )
            assert esc_resp.status_code == 403

        foreign_create = await client.post(
            "/api/v1/members",
            headers={"Authorization": f"Bearer {head_tok}"},
            json={
                "display_name": "Foreign Member",
                "email": "foreign@verein.localhost",
                "divisions": [{"division_id": str(div_turnen.id), "role": "member"}],
            },
        )
        assert foreign_create.status_code == 403

        # 4. Division head can update a coach in own division, never board or peer head
        demote_resp = await client.patch(
            f"/api/v1/members/{created_coach_id}",
            headers={"Authorization": f"Bearer {head_tok}"},
            json={"divisions": [{"division_id": str(div_bball.id), "role": "member"}]},
        )
        assert demote_resp.status_code == 200
        assert demote_resp.json()["divisions"][0]["role"] == "member"

        assert (
            await client.patch(
                f"/api/v1/members/{peer_head.id}",
                headers={"Authorization": f"Bearer {head_tok}"},
                json={"display_name": "Hijacked"},
            )
        ).status_code == 403

        assert (
            await client.patch(
                f"/api/v1/members/{board.id}",
                headers={"Authorization": f"Bearer {head_tok}"},
                json={"display_name": "Hijacked Board"},
            )
        ).status_code == 403

        # 5. Coach still cannot modify division_head or assign coach role
        assert (
            await client.patch(
                f"/api/v1/members/{head_bball.id}",
                headers={"Authorization": f"Bearer {coach_tok}"},
                json={"display_name": "Coach Hijack"},
            )
        ).status_code == 403

        # 6. Global deactivate / reactivate / division creation remain board/admin only
        assert (
            await client.post(
                f"/api/v1/members/{created_coach_id}/deactivate",
                headers={"Authorization": f"Bearer {head_tok}"},
                json={"status": "SUSPENDED"},
            )
        ).status_code == 403

        assert (
            await client.post(
                "/api/v1/divisions",
                headers={"Authorization": f"Bearer {head_tok}"},
                json={"slug": "schwimmen", "name": "Schwimmen"},
            )
        ).status_code == 403

        # 7. Board CAN create a division_head
        board_create_head = await client.post(
            "/api/v1/members",
            headers={"Authorization": f"Bearer {board_tok}"},
            json={
                "display_name": "Neue Leitung Turnen",
                "email": "leitung.turnen@verein.localhost",
                "divisions": [{"division_id": str(div_turnen.id), "role": "division_head"}],
            },
        )
        assert board_create_head.status_code == 201
        assert board_create_head.json()["divisions"][0]["role"] == "division_head"

        # 8. Coach CANNOT modify another coach in the same division
        other_coach = _make_member(
            display_name="Zweiter Trainer",
            email="coach2.bball@verein.localhost",
            divisions=[(div_bball, DivisionRole.COACH)],
        )
        session.members[other_coach.id] = other_coach
        assert (
            await client.patch(
                f"/api/v1/members/{other_coach.id}",
                headers={"Authorization": f"Bearer {coach_tok}"},
                json={"display_name": "Coach Hijack Coach"},
            )
        ).status_code == 403

        # 9. Multi-division member: DIVISION_HEAD may promote own division if foreign preserved
        multi_member = _make_member(
            display_name="Max Mehrsparte",
            email="multi@verein.localhost",
            divisions=[
                (div_bball, DivisionRole.MEMBER),
                (div_turnen, DivisionRole.MEMBER),
            ],
        )
        multi_member.matrix_user_id = "@vd_multi:verein.localhost"
        session.members[multi_member.id] = multi_member

        # Dropping or modifying foreign division is rejected with 403
        assert (
            await client.patch(
                f"/api/v1/members/{multi_member.id}",
                headers={"Authorization": f"Bearer {head_tok}"},
                json={"divisions": [{"division_id": str(div_bball.id), "role": "coach"}]},
            )
        ).status_code == 403
        assert (
            await client.patch(
                f"/api/v1/members/{multi_member.id}",
                headers={"Authorization": f"Bearer {head_tok}"},
                json={
                    "divisions": [
                        {"division_id": str(div_bball.id), "role": "coach"},
                        {"division_id": str(div_turnen.id), "role": "coach"},
                    ]
                },
            )
        ).status_code == 403

    # Preserving foreign division succeeds and triggers graceful Matrix sync hook
    sync_hook = _RecordingReactivateHook()
    async with _build_client(session, reactivate_hook=sync_hook) as client:
        promote_multi = await client.patch(
            f"/api/v1/members/{multi_member.id}",
            headers={"Authorization": f"Bearer {head_tok}"},
            json={
                "divisions": [
                    {"division_id": str(div_bball.id), "role": "coach"},
                    {"division_id": str(div_turnen.id), "role": "member"},
                ]
            },
        )
        assert promote_multi.status_code == 200
        roles_after = {d["slug"]: d["role"] for d in promote_multi.json()["divisions"]}
        assert roles_after == {"basketball": "coach", "turnen": "member"}
        assert sync_hook.called_member_ids == [multi_member.id]

    # Matrix error during PATCH sync degrades gracefully without failing DB update
    failing_sync = _RecordingReactivateHook(
        raise_exc=MatrixClientError(status_code=503, message="Matrix temporarily down")
    )
    async with _build_client(session, reactivate_hook=failing_sync) as client:
        demote_multi = await client.patch(
            f"/api/v1/members/{multi_member.id}",
            headers={"Authorization": f"Bearer {head_tok}"},
            json={
                "divisions": [
                    {"division_id": str(div_bball.id), "role": "member"},
                    {"division_id": str(div_turnen.id), "role": "member"},
                ]
            },
        )
        assert demote_multi.status_code == 200
        roles_demoted = {d["slug"]: d["role"] for d in demote_multi.json()["divisions"]}
        assert roles_demoted == {"basketball": "member", "turnen": "member"}


async def test_live_postgres_members_divisions_crud_invite_deactivate() -> None:
    """Live PostgreSQL integration test for CRUD, coach RBAC, invite QR, deactivate & audit."""
    settings = get_settings()
    engine = create_engine_from_url(settings.database_url)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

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
        async with session_factory() as setup_session:
            max_id_res = await setup_session.execute(
                text("SELECT COALESCE(MAX(id), 0) FROM audit_logs")
            )
            audit_id_before = int(max_id_res.scalar_one())

            div_own = Division(slug=f"crud-own-{suffix}", name="CRUD Test Fußball")
            div_foreign = Division(slug=f"crud-foreign-{suffix}", name="CRUD Test Tennis")
            setup_session.add_all([div_own, div_foreign])
            await setup_session.flush()

            board = Member(
                display_name="Live Board",
                email=f"board-{suffix}@verein.localhost",
                status=MemberStatus.ACTIVE,
            )
            coach = Member(
                display_name="Live Coach",
                email=f"coach-{suffix}@verein.localhost",
                status=MemberStatus.ACTIVE,
            )
            setup_session.add_all([board, coach])
            await setup_session.flush()

            setup_session.add_all(
                [
                    MemberDivision(
                        member_id=board.id,
                        division_id=div_own.id,
                        role=DivisionRole.BOARD,
                    ),
                    MemberDivision(
                        member_id=coach.id,
                        division_id=div_own.id,
                        role=DivisionRole.COACH,
                    ),
                ]
            )

            board_raw = generate_raw_token()
            coach_raw = generate_raw_token()
            now = datetime.now(UTC)
            setup_session.add_all(
                [
                    AuthToken(
                        member_id=board.id,
                        token_hash=hash_token(board_raw),
                        token_type=TokenType.SESSION,
                        expires_at=now + timedelta(hours=2),
                        metadata_json={"test": "live"},
                        created_at=now,
                    ),
                    AuthToken(
                        member_id=coach.id,
                        token_hash=hash_token(coach_raw),
                        token_type=TokenType.SESSION,
                        expires_at=now + timedelta(hours=2),
                        metadata_json={"test": "live"},
                        created_at=now,
                    ),
                ]
            )
            await setup_session.commit()

            created_division_ids.extend([div_own.id, div_foreign.id])
            created_member_ids.extend([board.id, coach.id])
            div_own_id = div_own.id
            div_foreign_id = div_foreign.id

        mailer = _RecordingMailer()
        offboard_hook = _RecordingOffboardHook()

        async def _override_db() -> AsyncIterator[AsyncSession]:
            async with session_factory() as db_session:
                yield db_session

        test_app = _create_test_app()
        test_app.dependency_overrides[get_db_session] = _override_db
        test_app.dependency_overrides[get_mailer] = lambda: mailer
        test_app.dependency_overrides[get_offboard_hook] = lambda: offboard_hook

        board_headers = {"Authorization": f"Bearer {board_raw}"}
        coach_headers = {"Authorization": f"Bearer {coach_raw}"}

        transport = httpx.ASGITransport(app=test_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Coach scoping on divisions and members
            assert (await client.get("/api/v1/divisions", headers=coach_headers)).status_code == 200
            assert (
                await client.get(
                    f"/api/v1/members?division_id={div_foreign_id}",
                    headers=coach_headers,
                )
            ).status_code == 403

            # Coach creates a member in coached division
            create_resp = await client.post(
                "/api/v1/members",
                headers=coach_headers,
                json={
                    "display_name": "Live Member",
                    "email": f"member-{suffix}@verein.localhost",
                    "divisions": [{"division_id": str(div_own_id), "role": "member"}],
                },
            )
            assert create_resp.status_code == 201
            member_id = uuid.UUID(create_resp.json()["id"])
            created_member_ids.append(member_id)

            # Coach cannot create in foreign division or escalate role
            assert (
                await client.post(
                    "/api/v1/members",
                    headers=coach_headers,
                    json={
                        "display_name": "Foreign Member",
                        "email": f"foreign-{suffix}@verein.localhost",
                        "divisions": [{"division_id": str(div_foreign_id), "role": "member"}],
                    },
                )
            ).status_code == 403
            assert (
                await client.post(
                    "/api/v1/members",
                    headers=coach_headers,
                    json={
                        "display_name": "Esc Member",
                        "email": f"esc-{suffix}@verein.localhost",
                        "divisions": [{"division_id": str(div_own_id), "role": "board"}],
                    },
                )
            ).status_code == 403

            # 2. Issue invite QR
            invite_resp = await client.post(
                f"/api/v1/members/{member_id}/invite",
                headers=coach_headers,
                json={"send_email": True},
            )
            assert invite_resp.status_code == 201
            assert invite_resp.json()["email_sent"] is True
            assert len(mailer.sent) == 1

            # Give the newly created member a valid session token and verify /auth/me works
            member_session_raw = generate_raw_token()
            async with session_factory() as tok_session:
                now = datetime.now(UTC)
                tok_session.add(
                    AuthToken(
                        member_id=member_id,
                        token_hash=hash_token(member_session_raw),
                        token_type=TokenType.SESSION,
                        expires_at=now + timedelta(hours=2),
                        metadata_json={"test": "live"},
                        created_at=now,
                    )
                )
                await tok_session.commit()

            member_headers = {"Authorization": f"Bearer {member_session_raw}"}
            assert (await client.get("/api/v1/auth/me", headers=member_headers)).status_code == 200

            # 3. Deactivate member as board -> immediately rejects session with 401
            deact_resp = await client.post(
                f"/api/v1/members/{member_id}/deactivate",
                headers=board_headers,
                json={"status": "SUSPENDED", "reason": "Live integration suspension"},
            )
            assert deact_resp.status_code == 200
            assert deact_resp.json()["member"]["status"] == "SUSPENDED"
            assert deact_resp.json()["revoked_tokens_count"] >= 2
            assert offboard_hook.called_member_ids == [member_id]

            assert (await client.get("/api/v1/auth/me", headers=member_headers)).status_code == 401

        # 4. Verify AuditLog chain remains valid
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
            actions = [entry.action for entry in logs]
            assert "member.created" in actions
            assert "member.invited" in actions
            assert "auth.tokens.revoked" in actions
            assert "member.deactivated" in actions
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
