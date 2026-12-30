"""Unit, API, and live PostgreSQL integration tests for passwordless auth and RBAC."""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from alembic.config import Config
from fastapi import Depends, FastAPI
from sqlalchemy import Connection, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from alembic import command
from app.api.v1.auth import router as auth_router
from app.core.config import Settings, get_settings
from app.db.session import check_db_connection, create_engine_from_url, get_db_session
from app.models.audit_log import ActorType, AuditLog
from app.models.auth_token import AuthToken, TokenType
from app.models.division import Division, DivisionRole
from app.models.member import Member, MemberDivision, MemberStatus
from app.security.audit import verify_audit_chain, verify_audit_entries
from app.security.auth import (
    MOBILE_ACCESS_TTL,
    MOBILE_REFRESH_TTL,
    build_magic_link_url,
    build_qr_login_payload,
    issue_mobile_session_pair,
)
from app.security.rbac import (
    AuthenticatedMember,
    require_board_or_admin,
    require_division_role,
    require_system_admin,
)
from app.security.tokens import (
    generate_raw_token,
    hash_token,
    revoke_all_member_tokens,
    verify_token_hash,
)
from app.services.mailer import SmtpMailer, get_mailer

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


def _create_test_app() -> FastAPI:
    """Build a standalone FastAPI test app with auth routes and RBAC test probes."""
    test_app = FastAPI(title="VereinsDraht Auth & RBAC Test App")
    test_app.include_router(auth_router, prefix="/api/v1")

    @test_app.get("/api/v1/admin-only")
    async def _admin_only(
        current: Annotated[AuthenticatedMember, Depends(require_system_admin)],
    ) -> dict[str, str]:
        return {"member_id": str(current.member.id)}

    @test_app.get("/api/v1/board-or-admin")
    async def _board_or_admin(
        current: Annotated[AuthenticatedMember, Depends(require_board_or_admin)],
    ) -> dict[str, str]:
        return {"member_id": str(current.member.id)}

    @test_app.get("/api/v1/divisions/{division_id}/coach-or-board")
    async def _division_coach_or_board(
        division_id: uuid.UUID,
        current: Annotated[
            AuthenticatedMember,
            Depends(
                require_division_role(
                    {DivisionRole.COACH, DivisionRole.BOARD},
                    allow_global_board=False,
                )
            ),
        ],
    ) -> dict[str, str]:
        return {"division_id": str(division_id), "member_id": str(current.member.id)}

    @test_app.get("/api/v1/divisions/{division_id}/coach-or-global-board")
    async def _division_coach_or_global_board(
        division_id: uuid.UUID,
        current: Annotated[
            AuthenticatedMember,
            Depends(
                require_division_role(
                    {DivisionRole.COACH, DivisionRole.BOARD},
                    allow_global_board=True,
                )
            ),
        ],
    ) -> dict[str, str]:
        return {"division_id": str(division_id), "member_id": str(current.member.id)}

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


class _InMemoryAuthSession:
    """Minimal AsyncSession double supporting Member, AuthToken, and AuditLog queries."""

    def __init__(
        self,
        *,
        members: list[Member] | None = None,
        tokens: list[AuthToken] | None = None,
    ) -> None:
        self.bind = SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))
        self.members: dict[uuid.UUID, Member] = {m.id: m for m in (members or [])}
        self.tokens: list[AuthToken] = list(tokens or [])
        self.audit_logs: list[AuditLog] = []
        self.committed = 0

    def add(self, instance: Any) -> None:
        if isinstance(instance, AuthToken):
            if instance.id is None:
                instance.id = uuid.uuid4()
            self.tokens.append(instance)
        elif isinstance(instance, AuditLog):
            if instance.id is None:
                instance.id = len(self.audit_logs) + 1
            self.audit_logs.append(instance)
        elif isinstance(instance, Member):
            if instance.id is None:
                instance.id = uuid.uuid4()
            self.members[instance.id] = instance

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.committed += 1

    async def execute(self, statement: Any) -> _FakeResult:
        params = statement.compile().params
        sql = str(statement).lower()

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
                    t
                    for t in self.tokens
                    if t.member_id == member_id
                    and t.revoked_at is None
                    and (token_type is None or t.token_type == token_type)
                ]
                return _FakeResult(scalars=matches)

        if "from members" in sql:
            email = next((v for k, v in params.items() if "email" in k), None)
            if email is not None:
                for member in self.members.values():
                    if member.email == email:
                        return _FakeResult(scalar=member)
                return _FakeResult(scalar=None)

            member_id = next((v for k, v in params.items() if "id" in k), None)
            if member_id is not None:
                return _FakeResult(scalar=self.members.get(member_id))

        return _FakeResult(scalar=None)


def _make_division(slug: str, name: str) -> Division:
    return Division(id=uuid.uuid4(), slug=slug, name=name)


def _make_member(
    *,
    display_name: str,
    email: str,
    status: MemberStatus = MemberStatus.ACTIVE,
    is_system_admin: bool = False,
    divisions: list[tuple[Division, DivisionRole]] | None = None,
) -> Member:
    member = Member(
        id=uuid.uuid4(),
        display_name=display_name,
        email=email,
        status=status,
        is_system_admin=is_system_admin,
    )
    memberships: list[MemberDivision] = []
    for division, role in divisions or []:
        membership = MemberDivision(
            id=uuid.uuid4(),
            member_id=member.id,
            division_id=division.id,
            role=role,
        )
        membership.division = division
        memberships.append(membership)
    member.division_memberships = memberships
    return member


def _make_session_token(
    member: Member,
    *,
    expires_delta: timedelta = timedelta(hours=1),
    revoked_at: datetime | None = None,
) -> tuple[str, AuthToken]:
    raw_token = generate_raw_token()
    now = datetime.now(UTC)
    record = AuthToken(
        id=uuid.uuid4(),
        member_id=member.id,
        token_hash=hash_token(raw_token),
        token_type=TokenType.SESSION,
        expires_at=now + expires_delta,
        revoked_at=revoked_at,
        metadata_json={"auth_method": "test"},
        created_at=now,
    )
    return raw_token, record


def test_token_generation_hashing_and_constant_time_verification() -> None:
    """Verify raw tokens have high entropy and SHA-256 verification works cleanly."""
    token_a = generate_raw_token()
    token_b = generate_raw_token()

    assert token_a != token_b
    assert len(token_a) >= 32

    digest_a = hash_token(token_a)
    assert len(digest_a) == 64
    assert digest_a == digest_a.lower()
    assert re.fullmatch(r"[0-9a-f]{64}", digest_a) is not None
    assert digest_a == hash_token(token_a)

    assert verify_token_hash(token_a, digest_a) is True
    assert verify_token_hash(token_b, digest_a) is False
    assert verify_token_hash(token_a, "0" * 64) is False


def test_qr_login_payload_format() -> None:
    """Verify QR login deep-link payload embeds the raw token in the expected URI format."""
    raw_qr_token = generate_raw_token()
    payload = build_qr_login_payload(raw_qr_token)

    assert payload == f"vereinsdraht://qr-login?token={raw_qr_token}"
    parsed = urlparse(payload)
    assert parsed.scheme == "vereinsdraht"
    assert parsed.netloc == "qr-login"
    assert parse_qs(parsed.query)["token"] == [raw_qr_token]


async def test_smtp_mailer_uses_smtplib_in_worker_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify SmtpMailer constructs an EmailMessage and delegates to smtplib.SMTP."""
    sent_messages: list[tuple[str, int, Any]] = []

    class _FakeSMTP:
        def __init__(self, host: str, port: int, timeout: float = 10.0) -> None:
            self.host = host
            self.port = port
            self.timeout = timeout

        def __enter__(self) -> _FakeSMTP:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def send_message(self, message: Any) -> None:
            sent_messages.append((self.host, self.port, message))

    monkeypatch.setattr("app.services.mailer.smtplib.SMTP", _FakeSMTP)

    mailer = SmtpMailer(host="mail.verein.localhost", port=1025, from_email="bot@verein.localhost")
    await mailer.send_email(
        to_email="anna@verein.localhost",
        subject="Login-Link",
        body_text="Hallo Anna",
    )

    assert len(sent_messages) == 1
    host, port, msg = sent_messages[0]
    assert host == "mail.verein.localhost"
    assert port == 1025
    assert msg["From"] == "bot@verein.localhost"
    assert msg["To"] == "anna@verein.localhost"
    assert msg["Subject"] == "Login-Link"
    assert "Hallo Anna" in msg.get_content()


async def test_rbac_guards_and_member_status_lockout_unit() -> None:
    """Verify RBAC role matrix, division isolation, and inactive/expired/revoked 401 lockout."""
    div_football = _make_division("fussball", "Fußball")
    div_tennis = _make_division("tennis", "Tennis")

    admin = _make_member(
        display_name="Admin Ada",
        email="admin@verein.localhost",
        is_system_admin=True,
    )
    board_football = _make_member(
        display_name="Vorstand Bernd",
        email="board@verein.localhost",
        divisions=[(div_football, DivisionRole.BOARD)],
    )
    coach_football = _make_member(
        display_name="Trainer Carla",
        email="coach@verein.localhost",
        divisions=[(div_football, DivisionRole.COACH)],
    )
    regular_member = _make_member(
        display_name="Mitglied Max",
        email="member@verein.localhost",
        divisions=[(div_football, DivisionRole.MEMBER)],
    )
    suspended_member = _make_member(
        display_name="Gesperrt Sven",
        email="suspended@verein.localhost",
        status=MemberStatus.SUSPENDED,
        is_system_admin=True,
    )
    left_member = _make_member(
        display_name="Ausgetreten Lisa",
        email="left@verein.localhost",
        status=MemberStatus.LEFT,
        divisions=[(div_football, DivisionRole.BOARD)],
    )

    admin_raw, admin_tok = _make_session_token(admin)
    board_raw, board_tok = _make_session_token(board_football)
    coach_raw, coach_tok = _make_session_token(coach_football)
    member_raw, member_tok = _make_session_token(regular_member)
    suspended_raw, suspended_tok = _make_session_token(suspended_member)
    left_raw, left_tok = _make_session_token(left_member)
    expired_raw, expired_tok = _make_session_token(admin, expires_delta=timedelta(seconds=-10))
    revoked_raw, revoked_tok = _make_session_token(admin, revoked_at=datetime.now(UTC))

    fake_session = _InMemoryAuthSession(
        members=[
            admin,
            board_football,
            coach_football,
            regular_member,
            suspended_member,
            left_member,
        ],
        tokens=[
            admin_tok,
            board_tok,
            coach_tok,
            member_tok,
            suspended_tok,
            left_tok,
            expired_tok,
            revoked_tok,
        ],
    )

    async def _override_db() -> AsyncIterator[_InMemoryAuthSession]:
        yield fake_session

    test_app = _create_test_app()
    test_app.dependency_overrides[get_db_session] = _override_db

    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Unauthenticated / invalid / expired / revoked / SUSPENDED / LEFT -> 401
        assert (await client.get("/api/v1/auth/me")).status_code == 401
        for bad_token in ("unknown-token", expired_raw, revoked_raw, suspended_raw, left_raw):
            resp = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {bad_token}"},
            )
            assert resp.status_code == 401

        # System admin passes all guards
        admin_headers = {"Authorization": f"Bearer {admin_raw}"}
        assert (await client.get("/api/v1/admin-only", headers=admin_headers)).status_code == 200
        assert (
            await client.get("/api/v1/board-or-admin", headers=admin_headers)
        ).status_code == 200
        assert (
            await client.get(
                f"/api/v1/divisions/{div_tennis.id}/coach-or-board",
                headers=admin_headers,
            )
        ).status_code == 200

        # Board member: 403 on admin-only, 200 on board-or-admin, scoped vs global board checks
        board_headers = {"Authorization": f"Bearer {board_raw}"}
        assert (await client.get("/api/v1/admin-only", headers=board_headers)).status_code == 403
        assert (
            await client.get("/api/v1/board-or-admin", headers=board_headers)
        ).status_code == 200
        assert (
            await client.get(
                f"/api/v1/divisions/{div_football.id}/coach-or-board",
                headers=board_headers,
            )
        ).status_code == 200
        assert (
            await client.get(
                f"/api/v1/divisions/{div_tennis.id}/coach-or-board",
                headers=board_headers,
            )
        ).status_code == 403
        assert (
            await client.get(
                f"/api/v1/divisions/{div_tennis.id}/coach-or-global-board",
                headers=board_headers,
            )
        ).status_code == 200

        # Coach: 200 in own division, 403 in foreign division and global routes
        coach_headers = {"Authorization": f"Bearer {coach_raw}"}
        assert (await client.get("/api/v1/admin-only", headers=coach_headers)).status_code == 403
        assert (
            await client.get("/api/v1/board-or-admin", headers=coach_headers)
        ).status_code == 403
        assert (
            await client.get(
                f"/api/v1/divisions/{div_football.id}/coach-or-board",
                headers=coach_headers,
            )
        ).status_code == 200
        assert (
            await client.get(
                f"/api/v1/divisions/{div_tennis.id}/coach-or-board",
                headers=coach_headers,
            )
        ).status_code == 403
        assert (
            await client.get(
                f"/api/v1/divisions/{div_tennis.id}/coach-or-global-board",
                headers=coach_headers,
            )
        ).status_code == 403

        # Regular member: 200 on /auth/me, 403 on all privileged routes
        member_headers = {"Authorization": f"Bearer {member_raw}"}
        me_resp = await client.get("/api/v1/auth/me", headers=member_headers)
        assert me_resp.status_code == 200
        me_body = me_resp.json()
        assert me_body["email"] == "member@verein.localhost"
        assert me_body["divisions"][0]["slug"] == "fussball"
        assert me_body["divisions"][0]["role"] == "member"
        assert (
            await client.get(
                f"/api/v1/divisions/{div_football.id}/coach-or-board",
                headers=member_headers,
            )
        ).status_code == 403


async def test_magic_link_endpoint_prevents_account_enumeration_unit() -> None:
    """Verify POST /auth/magic-link always returns 202 and only emails ACTIVE members."""
    active_member = _make_member(
        display_name="Aktive Anna",
        email="anna@verein.localhost",
        status=MemberStatus.ACTIVE,
    )
    pending_member = _make_member(
        display_name="Wartend Paul",
        email="paul@verein.localhost",
        status=MemberStatus.PENDING_APPROVAL,
    )
    fake_session = _InMemoryAuthSession(members=[active_member, pending_member])
    mailer = _RecordingMailer()

    async def _override_db() -> AsyncIterator[_InMemoryAuthSession]:
        yield fake_session

    test_app = _create_test_app()
    test_app.dependency_overrides[get_db_session] = _override_db
    test_app.dependency_overrides[get_mailer] = lambda: mailer
    test_app.dependency_overrides[get_settings] = lambda: Settings(
        club_domain="verein.localhost",
        club_name="TSV Musterstadt",
        admin_ui_url=None,
    )

    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        unknown_resp = await client.post(
            "/api/v1/auth/magic-link",
            json={"email": "nobody@verein.localhost"},
        )
        pending_resp = await client.post(
            "/api/v1/auth/magic-link",
            json={"email": "paul@verein.localhost"},
        )
        active_resp = await client.post(
            "/api/v1/auth/magic-link",
            json={"email": "  ANNA@VEREIN.LOCALHOST  "},
        )

    assert unknown_resp.status_code == 202
    assert pending_resp.status_code == 202
    assert active_resp.status_code == 202
    assert unknown_resp.json() == pending_resp.json() == active_resp.json()

    assert len(mailer.sent) == 1
    assert mailer.sent[0]["to_email"] == "anna@verein.localhost"
    match = re.search(
        r"https://verein\.localhost/admin/auth/callback\?token=([^\s]+)",
        mailer.sent[0]["body_text"],
    )
    assert match is not None
    raw_token = match.group(1)

    custom_url = build_magic_link_url(
        Settings(
            club_domain="verein.localhost",
            admin_ui_url="http://localhost:5173/admin/",
        ),
        raw_token,
    )
    assert custom_url == f"http://localhost:5173/admin/auth/callback?token={raw_token}"

    assert len(fake_session.tokens) == 1
    stored_token = fake_session.tokens[0]
    assert stored_token.token_type == TokenType.MAGIC_LINK
    assert stored_token.token_hash == hash_token(raw_token)
    assert stored_token.token_hash != raw_token
    assert len(fake_session.audit_logs) == 1
    assert fake_session.audit_logs[0].action == "auth.magic_link.requested"


async def test_magic_link_verify_qr_login_logout_and_revoke_all_unit() -> None:
    """Verify single-use Magic-Link, QR one-time claim, logout, and bulk revoke in-memory."""
    div_football = _make_division("fussball", "Fußball")
    coach = _make_member(
        display_name="Trainer Carla",
        email="carla@verein.localhost",
        status=MemberStatus.ACTIVE,
        divisions=[(div_football, DivisionRole.COACH)],
    )
    fake_session = _InMemoryAuthSession(members=[coach])
    mailer = _RecordingMailer()

    async def _override_db() -> AsyncIterator[_InMemoryAuthSession]:
        yield fake_session

    test_app = _create_test_app()
    test_app.dependency_overrides[get_db_session] = _override_db
    test_app.dependency_overrides[get_mailer] = lambda: mailer
    test_app.dependency_overrides[get_settings] = lambda: Settings(
        club_domain="verein.localhost",
        club_name="TSV Musterstadt",
        admin_ui_url=None,
    )

    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Request & verify Magic-Link (single-use)
        req_resp = await client.post(
            "/api/v1/auth/magic-link",
            json={"email": "carla@verein.localhost"},
        )
        assert req_resp.status_code == 202
        match = re.search(r"[?&]token=([^\s]+)", mailer.sent[0]["body_text"])
        assert match is not None
        raw_magic_token = match.group(1)

        verify_resp = await client.post(
            "/api/v1/auth/magic-link/verify",
            json={"token": raw_magic_token},
        )
        assert verify_resp.status_code == 200
        magic_session_token = verify_resp.json()["access_token"]

        # Replay of magic link must fail
        replay_resp = await client.post(
            "/api/v1/auth/magic-link/verify",
            json={"token": raw_magic_token},
        )
        assert replay_resp.status_code == 401

        # 2. QR-Login: start -> pending -> approve -> claim once -> expired on replay
        qr_start = await client.post("/api/v1/auth/qr/start")
        assert qr_start.status_code == 201
        qr_token = qr_start.json()["qr_token"]
        assert qr_start.json()["qr_payload"] == f"vereinsdraht://qr-login?token={qr_token}"

        pending = await client.get(f"/api/v1/auth/qr/status/{qr_token}")
        assert pending.status_code == 200
        assert pending.json()["status"] == "pending"

        approve = await client.post(
            "/api/v1/auth/qr/approve",
            headers={"Authorization": f"Bearer {magic_session_token}"},
            json={"qr_token": qr_token},
        )
        assert approve.status_code == 200
        assert approve.json() == {"status": "approved"}

        claimed = await client.get(f"/api/v1/auth/qr/status/{qr_token}")
        assert claimed.status_code == 200
        assert claimed.json()["status"] == "approved"
        qr_session_token = claimed.json()["access_token"]
        assert isinstance(qr_session_token, str) and len(qr_session_token) >= 32

        # Second poll must return expired and no session token
        claimed_again = await client.get(f"/api/v1/auth/qr/status/{qr_token}")
        assert claimed_again.status_code == 200
        assert claimed_again.json()["status"] == "expired"
        assert claimed_again.json()["access_token"] is None

        # 3. Logout invalidates QR session token
        logout_resp = await client.post(
            "/api/v1/auth/logout",
            headers={"Authorization": f"Bearer {qr_session_token}"},
        )
        assert logout_resp.status_code == 204
        assert (
            await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {qr_session_token}"},
            )
        ).status_code == 401

        # 4. Bulk revoke revokes remaining active session token and writes audit log
        revoked = await revoke_all_member_tokens(
            fake_session,  # type: ignore[arg-type]
            coach.id,
            actor_id="admin-1",
            actor_type=ActorType.ADMIN,
            reason="offboarding",
        )
        assert revoked == 1
        assert (
            await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {magic_session_token}"},
            )
        ).status_code == 401

    actions = [entry.action for entry in fake_session.audit_logs]
    assert actions == [
        "auth.magic_link.requested",
        "auth.login.magic_link",
        "auth.login.qr_approved",
        "auth.logout",
        "auth.tokens.revoked",
    ]


async def test_live_postgres_auth_flows_and_rbac() -> None:
    """End-to-end integration test against live PostgreSQL covering auth, RBAC, and audit chain."""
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
        async with session_factory() as session:
            max_id_res = await session.execute(text("SELECT COALESCE(MAX(id), 0) FROM audit_logs"))
            audit_id_before = int(max_id_res.scalar_one())

            div_own = Division(slug=f"auth-own-{suffix}", name="Auth Test Fußball")
            div_foreign = Division(slug=f"auth-foreign-{suffix}", name="Auth Test Tennis")
            session.add_all([div_own, div_foreign])
            await session.flush()

            coach = Member(
                display_name="Live Coach",
                email=f"coach-{suffix}@verein.localhost",
                status=MemberStatus.ACTIVE,
                is_system_admin=False,
            )
            suspended = Member(
                display_name="Live Suspended",
                email=f"suspended-{suffix}@verein.localhost",
                status=MemberStatus.SUSPENDED,
                is_system_admin=False,
            )
            session.add_all([coach, suspended])
            await session.flush()

            session.add(
                MemberDivision(
                    member_id=coach.id,
                    division_id=div_own.id,
                    role=DivisionRole.COACH,
                )
            )
            await session.commit()

            created_division_ids.extend([div_own.id, div_foreign.id])
            created_member_ids.extend([coach.id, suspended.id])
            div_own_id = div_own.id
            div_foreign_id = div_foreign.id
            coach_id = coach.id
            coach_email = coach.email
            suspended_email = suspended.email

        mailer = _RecordingMailer()

        async def _override_db() -> AsyncIterator[AsyncSession]:
            async with session_factory() as db_session:
                yield db_session

        test_app = _create_test_app()
        test_app.dependency_overrides[get_db_session] = _override_db
        test_app.dependency_overrides[get_mailer] = lambda: mailer

        transport = httpx.ASGITransport(app=test_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Enumeration protection + Magic-Link delivery
            assert (
                await client.post(
                    "/api/v1/auth/magic-link",
                    json={"email": f"missing-{suffix}@verein.localhost"},
                )
            ).status_code == 202
            assert (
                await client.post(
                    "/api/v1/auth/magic-link",
                    json={"email": suspended_email},
                )
            ).status_code == 202
            assert len(mailer.sent) == 0

            req_resp = await client.post(
                "/api/v1/auth/magic-link",
                json={"email": coach_email.upper()},
            )
            assert req_resp.status_code == 202
            assert len(mailer.sent) == 1

            link_match = re.search(r"[?&]token=([^\s]+)", mailer.sent[0]["body_text"])
            assert link_match is not None
            magic_raw_token = link_match.group(1)

            # Verify DB stores only the SHA-256 hash
            async with session_factory() as verify_session:
                db_magic = (
                    await verify_session.execute(
                        select(AuthToken).where(
                            AuthToken.token_hash == hash_token(magic_raw_token)
                        )
                    )
                ).scalar_one()
                assert db_magic.token_type == TokenType.MAGIC_LINK
                assert db_magic.token_hash != magic_raw_token

            # 2. Verify Magic-Link (single-use!)
            verify_resp = await client.post(
                "/api/v1/auth/magic-link/verify",
                json={"token": magic_raw_token},
            )
            assert verify_resp.status_code == 200
            magic_session_token = verify_resp.json()["access_token"]
            assert verify_resp.json()["token_type"] == "bearer"

            # Replay must fail with 401
            replay_resp = await client.post(
                "/api/v1/auth/magic-link/verify",
                json={"token": magic_raw_token},
            )
            assert replay_resp.status_code == 401

            coach_headers = {"Authorization": f"Bearer {magic_session_token}"}

            # 3. /auth/me and division-scoped RBAC (own division 200 vs foreign 403)
            me_resp = await client.get("/api/v1/auth/me", headers=coach_headers)
            assert me_resp.status_code == 200
            assert me_resp.json()["id"] == str(coach_id)
            assert me_resp.json()["divisions"][0]["role"] == "coach"

            assert (
                await client.get(
                    f"/api/v1/divisions/{div_own_id}/coach-or-board",
                    headers=coach_headers,
                )
            ).status_code == 200
            assert (
                await client.get(
                    f"/api/v1/divisions/{div_foreign_id}/coach-or-board",
                    headers=coach_headers,
                )
            ).status_code == 403

            # 4. QR-Login: start -> pending -> approve -> one-time claim -> second poll expired
            qr_start = await client.post("/api/v1/auth/qr/start")
            assert qr_start.status_code == 201
            qr_data = qr_start.json()
            qr_token = qr_data["qr_token"]
            assert qr_data["qr_payload"] == f"vereinsdraht://qr-login?token={qr_token}"

            poll_pending = await client.get(f"/api/v1/auth/qr/status/{qr_token}")
            assert poll_pending.status_code == 200
            assert poll_pending.json()["status"] == "pending"
            assert poll_pending.json()["access_token"] is None

            approve_resp = await client.post(
                "/api/v1/auth/qr/approve",
                headers=coach_headers,
                json={"qr_token": qr_token},
            )
            assert approve_resp.status_code == 200
            assert approve_resp.json() == {"status": "approved"}

            poll_claim = await client.get(f"/api/v1/auth/qr/status/{qr_token}")
            assert poll_claim.status_code == 200
            claim_body = poll_claim.json()
            assert claim_body["status"] == "approved"
            qr_session_token = claim_body["access_token"]
            assert isinstance(qr_session_token, str) and len(qr_session_token) >= 32

            # Second poll after claim must return expired and no token
            poll_replay = await client.get(f"/api/v1/auth/qr/status/{qr_token}")
            assert poll_replay.status_code == 200
            assert poll_replay.json()["status"] == "expired"
            assert poll_replay.json()["access_token"] is None

            # QR-claimed session works on /auth/me
            qr_headers = {"Authorization": f"Bearer {qr_session_token}"}
            assert (await client.get("/api/v1/auth/me", headers=qr_headers)).status_code == 200

            # 5. Logout revokes QR session
            logout_resp = await client.post("/api/v1/auth/logout", headers=qr_headers)
            assert logout_resp.status_code == 204
            assert (await client.get("/api/v1/auth/me", headers=qr_headers)).status_code == 401

            # 6. SUSPENDED member lockout even with previously valid unrevoked session token
            async with session_factory() as suspend_session:
                member_row = await suspend_session.get(Member, coach_id)
                assert member_row is not None
                member_row.status = MemberStatus.SUSPENDED
                await suspend_session.commit()

            assert (await client.get("/api/v1/auth/me", headers=coach_headers)).status_code == 401

            # Restore ACTIVE and test revoke_all_member_tokens
            async with session_factory() as revoke_session:
                member_row = await revoke_session.get(Member, coach_id)
                assert member_row is not None
                member_row.status = MemberStatus.ACTIVE
                revoked_count = await revoke_all_member_tokens(
                    revoke_session,
                    coach_id,
                    actor_id="integration-admin",
                    actor_type=ActorType.ADMIN,
                    reason="security-lockdown",
                )
                await revoke_session.commit()
                assert revoked_count >= 1

            assert (await client.get("/api/v1/auth/me", headers=coach_headers)).status_code == 401

        # 7. Verify AuditLog hash chain remains cryptographically valid
        async with session_factory() as audit_session:
            chain_check = await verify_audit_chain(audit_session)
            assert chain_check.valid is True
            assert chain_check.broken_entry_id is None

            new_logs_res = await audit_session.execute(
                select(AuditLog).where(AuditLog.id > audit_id_before).order_by(AuditLog.id.asc())
            )
            actions = [entry.action for entry in new_logs_res.scalars().all()]
            assert "auth.magic_link.requested" in actions
            assert "auth.login.magic_link" in actions
            assert "auth.login.qr_approved" in actions
            assert "auth.logout" in actions
            assert "auth.tokens.revoked" in actions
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


async def test_mobile_refresh_token_rotation_replay_detection_and_devices_unit() -> None:
    """Verify atomic refresh rotation, replay-theft family revocation, devices list & logout."""
    div = _make_division("basketball", "Basketball")
    member = _make_member(
        display_name="Max Mobil",
        email="max.mobil@verein.localhost",
        divisions=[(div, DivisionRole.MEMBER)],
    )
    session = _InMemoryAuthSession(members=[member])

    pair1 = await issue_mobile_session_pair(
        session,  # type: ignore[arg-type]
        member=member,
        device_name="Pixel 9",
        auth_method="invite_qr_activate",
    )

    test_app = _create_test_app()
    test_app.dependency_overrides[get_db_session] = lambda: session
    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Access token authenticates /me and /devices shows current mobile device
        me_resp = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {pair1.access_token}"},
        )
        assert me_resp.status_code == 200

        devices_resp = await client.get(
            "/api/v1/auth/devices",
            headers={"Authorization": f"Bearer {pair1.access_token}"},
        )
        assert devices_resp.status_code == 200
        devices = devices_resp.json()
        assert len(devices) == 1
        assert devices[0]["device_id"] == pair1.device_id
        assert devices[0]["device_name"] == "Pixel 9"
        assert devices[0]["current"] is True

        # 2. Rotate refresh token atomically -> fresh access & refresh pair
        ref_resp = await client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": pair1.refresh_token},
        )
        assert ref_resp.status_code == 200
        assert ref_resp.headers.get("cache-control") == "no-store"
        ref_data = ref_resp.json()
        assert ref_data["access_token"] != pair1.access_token
        assert ref_data["refresh_token"] != pair1.refresh_token
        assert ref_data["device_id"] == pair1.device_id
        assert ref_data["expires_in"] == int(MOBILE_ACCESS_TTL.total_seconds())
        assert ref_data["refresh_expires_in"] == int(MOBILE_REFRESH_TTL.total_seconds())

        # New access token works
        assert (
            await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {ref_data['access_token']}"},
            )
        ).status_code == 200

        # 3. REPLAY DETECTION: re-submitting rotated pair1.refresh_token revokes entire family!
        replay_resp = await client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": pair1.refresh_token},
        )
        assert replay_resp.status_code == 401

        # Both the newly rotated access token AND refresh token are now revoked!
        assert (
            await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {ref_data['access_token']}"},
            )
        ).status_code == 401
        assert (
            await client.post(
                "/api/v1/auth/refresh",
                json={"refresh_token": ref_data["refresh_token"]},
            )
        ).status_code == 401

        # 4. Device revocation endpoint & logout family revocation
        pair2 = await issue_mobile_session_pair(
            session,  # type: ignore[arg-type]
            member=member,
            device_name="iPhone 16",
        )
        pair3 = await issue_mobile_session_pair(
            session,  # type: ignore[arg-type]
            member=member,
            device_name="iPad Verein",
        )

        # Revoke pair3 via DELETE /devices/{device_id}
        del_resp = await client.delete(
            f"/api/v1/auth/devices/{pair3.device_id}",
            headers={"Authorization": f"Bearer {pair2.access_token}"},
        )
        assert del_resp.status_code == 204
        assert (
            await client.delete(
                f"/api/v1/auth/devices/{pair3.device_id}",
                headers={"Authorization": f"Bearer {pair2.access_token}"},
            )
        ).status_code == 404
        assert (
            await client.post(
                "/api/v1/auth/refresh",
                json={"refresh_token": pair3.refresh_token},
            )
        ).status_code == 401

        # Logout on pair2 revokes pair2's refresh token too
        logout_resp = await client.post(
            "/api/v1/auth/logout",
            headers={"Authorization": f"Bearer {pair2.access_token}"},
        )
        assert logout_resp.status_code == 204
        assert (
            await client.post(
                "/api/v1/auth/refresh",
                json={"refresh_token": pair2.refresh_token},
            )
        ).status_code == 401

        # 5. Suspended member cannot refresh
        pair4 = await issue_mobile_session_pair(
            session,  # type: ignore[arg-type]
            member=member,
            device_name="Locked Phone",
        )
        member.status = MemberStatus.SUSPENDED
        assert (
            await client.post(
                "/api/v1/auth/refresh",
                json={"refresh_token": pair4.refresh_token},
            )
        ).status_code == 401

    actions = [entry.action for entry in session.audit_logs]
    assert "auth.token.refreshed" in actions
    assert "auth.refresh.replay_detected" in actions
    assert "auth.device.revoked" in actions
    assert "auth.logout" in actions
    assert verify_audit_entries(session.audit_logs).valid is True
