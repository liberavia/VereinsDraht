"""Tests for Matrix user provisioning, room sync, onboarding activation, and offboarding."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from urllib.parse import unquote

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import BigInteger, create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, selectinload

import app.models  # noqa: F401 - register all ORM models on Base.metadata
from app.api.v1.onboarding_activate import router as onboarding_activate_router
from app.core.config import Settings, get_settings
from app.db.base import Base
from app.db.session import get_db_session
from app.matrix.client import MatrixAppserviceClient, MatrixClientError
from app.matrix.membership_sync import (
    build_matrix_localpart,
    get_matrix_client,
    offboard_member_matrix,
    role_to_power_level,
    sync_member_rooms,
)
from app.matrix.provisioning import (
    POWER_LEVEL_BOARD,
    POWER_LEVEL_COACH,
    POWER_LEVEL_DIVISION_HEAD,
    POWER_LEVEL_MEMBER,
    club_root_space_alias,
    facility_room_alias,
)
from app.models.audit_log import ActorType, AuditLog
from app.models.auth_token import AuthToken, TokenType
from app.models.division import Division, DivisionRole
from app.models.member import Member, MemberDivision, MemberStatus
from app.security.audit import verify_audit_chain
from app.security.tokens import create_auth_token, lookup_valid_token

SERVER_NAME = "verein.localhost"
HOMESERVER_URL = "http://continuwuity.test:8008"
AS_TOKEN = "test-as-token-secret"
CLUB_NAME = "TSV Musterstadt"


@dataclass
class RecordedRequest:
    """Captured Continuwuity CS API v3 request."""

    method: str
    path: str
    headers: dict[str, str]
    params: dict[str, str]
    body: dict[str, Any] | None


@dataclass
class FakeRoom:
    """In-memory Matrix room/space for mock Continuwuity server."""

    room_id: str
    name: str
    alias: str | None
    creation_content: dict[str, Any]
    state: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    members: list[str] = field(default_factory=list)
    invited: list[str] = field(default_factory=list)
    kicked: list[tuple[str, str]] = field(default_factory=list)


class FakeContinuwuityServer:
    """Realistic stateful fake Continuwuity homeserver backed by httpx.MockTransport."""

    def __init__(
        self,
        *,
        server_name: str = SERVER_NAME,
        expected_as_token: str = AS_TOKEN,
    ) -> None:
        self.server_name = server_name
        self.expected_as_token = expected_as_token
        self.requests: list[RecordedRequest] = []
        self.users: dict[str, dict[str, Any]] = {}
        self.rooms: dict[str, FakeRoom] = {}
        self.aliases: dict[str, str] = {}
        self._room_counter = 0
        self._event_counter = 0
        self.kick_error_overrides: dict[str, tuple[int, str, str]] = {}
        self.kick_order: list[str] = []
        self._login_counter = 0
        self.logged_out_users: list[str] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _json_response(self, status_code: int, payload: dict[str, Any]) -> httpx.Response:
        return httpx.Response(status_code=status_code, json=payload)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        raw_body = request.content.decode("utf-8") if request.content else ""
        parsed_body = json.loads(raw_body) if raw_body else None

        self.requests.append(
            RecordedRequest(
                method=request.method,
                path=request.url.path,
                headers={k.lower(): v for k, v in request.headers.items()},
                params=dict(request.url.params),
                body=parsed_body if isinstance(parsed_body, dict) else None,
            )
        )

        if request.headers.get("authorization") != f"Bearer {self.expected_as_token}":
            return self._json_response(
                401,
                {"errcode": "M_UNKNOWN_TOKEN", "error": "Invalid AS token"},
            )

        if "user_id" not in request.url.params:
            return self._json_response(
                400,
                {"errcode": "M_MISSING_PARAM", "error": "Missing user_id"},
            )

        path = request.url.path
        method = request.method

        if method == "POST" and path == "/_matrix/client/v3/register":
            return self._handle_register(parsed_body or {})

        if method == "POST" and path == "/_matrix/client/v3/login":
            return self._handle_login(parsed_body or {})

        if method == "POST" and path == "/_matrix/client/v3/logout/all":
            self.logged_out_users.append(request.url.params["user_id"])
            return self._json_response(200, {})

        profile_match = re.fullmatch(r"/_matrix/client/v3/profile/([^/]+)/displayname", path)
        if method == "PUT" and profile_match:
            user_id = unquote(profile_match.group(1))
            if user_id not in self.users:
                return self._json_response(
                    404,
                    {"errcode": "M_NOT_FOUND", "error": "User not found"},
                )
            self.users[user_id]["displayname"] = (parsed_body or {}).get("displayname")
            return self._json_response(200, {})

        alias_match = re.fullmatch(r"/_matrix/client/v3/directory/room/([^/]+)", path)
        if method == "GET" and alias_match:
            room_alias = unquote(alias_match.group(1))
            room_id = self.aliases.get(room_alias)
            if room_id is None:
                return self._json_response(
                    404,
                    {"errcode": "M_NOT_FOUND", "error": "Room alias not found"},
                )
            return self._json_response(200, {"room_id": room_id, "servers": [self.server_name]})

        if method == "POST" and path == "/_matrix/client/v3/createRoom":
            return self._handle_create_room(
                parsed_body or {},
                acting_user_id=request.url.params["user_id"],
            )

        state_match = re.fullmatch(r"/_matrix/client/v3/rooms/([^/]+)/state/([^/]+)/(.*)", path)
        if state_match:
            room_id = unquote(state_match.group(1))
            event_type = unquote(state_match.group(2))
            state_key = unquote(state_match.group(3))
            if method == "PUT":
                return self._handle_put_state(room_id, event_type, state_key, parsed_body or {})
            if method == "GET":
                return self._handle_get_state(room_id, event_type, state_key)

        action_match = re.fullmatch(r"/_matrix/client/v3/rooms/([^/]+)/(invite|join|kick)", path)
        if method == "POST" and action_match:
            room_id = unquote(action_match.group(1))
            action = action_match.group(2)
            return self._handle_room_action(
                room_id,
                action,
                parsed_body or {},
                acting_user_id=request.url.params["user_id"],
            )

        return self._json_response(
            404,
            {"errcode": "M_UNRECOGNIZED", "error": f"Unhandled endpoint: {method} {path}"},
        )

    def _handle_register(self, body: dict[str, Any]) -> httpx.Response:
        if body.get("type") != "m.login.application_service":
            return self._json_response(
                400,
                {"errcode": "M_UNKNOWN", "error": "Expected m.login.application_service"},
            )
        username = body.get("username")
        if not isinstance(username, str) or not username:
            return self._json_response(
                400,
                {"errcode": "M_INVALID_USERNAME", "error": "Invalid username"},
            )
        user_id = f"@{username}:{self.server_name}"
        if user_id in self.users:
            return self._json_response(
                400,
                {"errcode": "M_USER_IN_USE", "error": "User ID already taken"},
            )
        self.users[user_id] = {"displayname": None}
        return self._json_response(200, {"user_id": user_id})

    def _handle_login(self, body: dict[str, Any]) -> httpx.Response:
        if body.get("type") != "m.login.application_service":
            return self._json_response(
                400,
                {"errcode": "M_UNKNOWN", "error": "Expected m.login.application_service"},
            )
        identifier = body.get("identifier") or {}
        localpart = identifier.get("user")
        if not isinstance(localpart, str) or not localpart:
            return self._json_response(
                400,
                {"errcode": "M_INVALID_USERNAME", "error": "Missing identifier.user"},
            )
        user_id = f"@{localpart}:{self.server_name}"
        if user_id not in self.users:
            return self._json_response(
                403,
                {"errcode": "M_FORBIDDEN", "error": "Unknown user"},
            )
        self._login_counter += 1
        return self._json_response(
            200,
            {
                "user_id": user_id,
                "access_token": f"mat_secret_tok_{self._login_counter}",
                "device_id": f"VDDEV{self._login_counter:04d}",
                "home_server": self.server_name,
            },
        )

    def _handle_create_room(
        self,
        body: dict[str, Any],
        *,
        acting_user_id: str,
    ) -> httpx.Response:
        alias_name = body.get("room_alias_name")
        full_alias: str | None = None
        if isinstance(alias_name, str) and alias_name:
            full_alias = f"#{alias_name}:{self.server_name}"
            if full_alias in self.aliases:
                return self._json_response(
                    400,
                    {"errcode": "M_ROOM_IN_USE", "error": "Room alias already taken"},
                )

        self._room_counter += 1
        room_id = f"!room_{self._room_counter}:{self.server_name}"
        state: dict[tuple[str, str], dict[str, Any]] = {}
        for event in body.get("initial_state") or []:
            state[(event["type"], event.get("state_key", ""))] = dict(event["content"])

        power_levels = body.get("power_level_content_override")
        if isinstance(power_levels, dict):
            state[("m.room.power_levels", "")] = dict(power_levels)
        else:
            state[("m.room.power_levels", "")] = {
                "events_default": 0,
                "users_default": 0,
                "state_default": 50,
                "users": {acting_user_id: 100},
            }

        room = FakeRoom(
            room_id=room_id,
            name=str(body.get("name", "")),
            alias=full_alias,
            creation_content=dict(body.get("creation_content") or {}),
            state=state,
            members=[acting_user_id],
        )
        self.rooms[room_id] = room
        if full_alias is not None:
            self.aliases[full_alias] = room_id
        return self._json_response(200, {"room_id": room_id})

    def _handle_put_state(
        self,
        room_id: str,
        event_type: str,
        state_key: str,
        body: dict[str, Any],
    ) -> httpx.Response:
        room = self.rooms.get(room_id)
        if room is None:
            return self._json_response(404, {"errcode": "M_NOT_FOUND", "error": "Room not found"})
        self._event_counter += 1
        room.state[(event_type, state_key)] = dict(body)
        return self._json_response(200, {"event_id": f"$ev_{self._event_counter}"})

    def _handle_get_state(
        self,
        room_id: str,
        event_type: str,
        state_key: str,
    ) -> httpx.Response:
        room = self.rooms.get(room_id)
        if room is None:
            return self._json_response(404, {"errcode": "M_NOT_FOUND", "error": "Room not found"})
        content = room.state.get((event_type, state_key))
        if content is None:
            return self._json_response(
                404,
                {"errcode": "M_NOT_FOUND", "error": "State event not found"},
            )
        return self._json_response(200, dict(content))

    def _handle_room_action(
        self,
        room_id: str,
        action: str,
        body: dict[str, Any],
        *,
        acting_user_id: str,
    ) -> httpx.Response:
        if action == "kick":
            self.kick_order.append(room_id)
            if room_id in self.kick_error_overrides:
                status_code, errcode, message = self.kick_error_overrides[room_id]
                return self._json_response(status_code, {"errcode": errcode, "error": message})

        room = self.rooms.get(room_id)
        if room is None:
            return self._json_response(404, {"errcode": "M_NOT_FOUND", "error": "Room not found"})

        if action == "invite":
            target = str(body["user_id"])
            if target in room.members:
                return self._json_response(
                    403,
                    {"errcode": "M_FORBIDDEN", "error": f"{target} is already in the room"},
                )
            room.invited.append(target)
            return self._json_response(200, {})

        if action == "join":
            if acting_user_id not in room.members:
                room.members.append(acting_user_id)
            return self._json_response(200, {"room_id": room_id})

        if action == "kick":
            target = str(body["user_id"])
            if target not in room.members:
                return self._json_response(
                    403,
                    {"errcode": "M_FORBIDDEN", "error": "Target user is not in the room"},
                )
            room.members.remove(target)
            room.kicked.append((target, str(body.get("reason", ""))))
            return self._json_response(200, {})

        return self._json_response(400, {"errcode": "M_UNKNOWN", "error": "Unsupported action"})


def _make_matrix_client(server: FakeContinuwuityServer) -> MatrixAppserviceClient:
    return MatrixAppserviceClient(
        homeserver_url=HOMESERVER_URL,
        as_token=AS_TOKEN,
        server_name=SERVER_NAME,
        transport=server.transport(),
    )


def _test_settings() -> Settings:
    return Settings(
        club_name=CLUB_NAME,
        club_domain=SERVER_NAME,
        continuwuity_server_name=SERVER_NAME,
        continuwuity_url=HOMESERVER_URL,
        appservice_as_token=AS_TOKEN,
    )


@compiles(BigInteger, "sqlite")
def _compile_bigint_for_sqlite(_type: BigInteger, _compiler: object, **_kw: object) -> str:
    """Compile BigInteger primary keys as SQLite INTEGER so autoincrement works in tests."""
    return "INTEGER"


class _AsyncSQLiteSession:
    """Async adapter over a real in-memory SQLAlchemy SQLite Session (stdlib sqlite3)."""

    def __init__(self, sync_session: Session) -> None:
        self._sync = sync_session

    def get_bind(self) -> Any:
        return self._sync.get_bind()

    @property
    def bind(self) -> Any:
        return self._sync.get_bind()

    def add(self, instance: object) -> None:
        self._sync.add(instance)

    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
        return self._sync.execute(statement, *args, **kwargs)

    async def flush(self) -> None:
        self._sync.flush()

    async def commit(self) -> None:
        self._sync.commit()

    async def rollback(self) -> None:
        self._sync.rollback()

    async def refresh(self, instance: object) -> None:
        self._sync.refresh(instance)

    async def close(self) -> None:
        self._sync.close()


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    """Create an isolated real in-memory SQLite database wrapped for AsyncSession callers."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    sync_session = Session(bind=engine, expire_on_commit=False)
    async_session = _AsyncSQLiteSession(sync_session)
    try:
        yield cast(AsyncSession, async_session)
    finally:
        await async_session.close()
        engine.dispose()


@pytest.fixture
def fake_matrix() -> FakeContinuwuityServer:
    """Create a fresh stateful fake Continuwuity server per test."""
    return FakeContinuwuityServer()


@pytest.fixture
async def api_client(
    db_session: AsyncSession,
    fake_matrix: FakeContinuwuityServer,
) -> AsyncIterator[AsyncClient]:
    """Mount onboarding_activate_router on a FastAPI test app with DB and Matrix overrides."""
    test_app = FastAPI()
    test_app.include_router(onboarding_activate_router, prefix="/api/v1")

    async def _override_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    async def _override_matrix() -> AsyncIterator[MatrixAppserviceClient]:
        async with _make_matrix_client(fake_matrix) as client:
            yield client

    test_app.dependency_overrides[get_db_session] = _override_db
    test_app.dependency_overrides[get_matrix_client] = _override_matrix
    test_app.dependency_overrides[get_settings] = _test_settings

    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


async def _create_division(
    session: AsyncSession,
    *,
    slug: str,
    name: str,
) -> Division:
    division = Division(slug=slug, name=name)
    session.add(division)
    await session.flush()
    return division


async def _create_member(
    session: AsyncSession,
    *,
    display_name: str,
    email: str,
    status: MemberStatus = MemberStatus.ACTIVE,
    is_system_admin: bool = False,
    divisions: list[tuple[Division, DivisionRole]] | None = None,
    matrix_user_id: str | None = None,
) -> Member:
    member = Member(
        display_name=display_name,
        email=email,
        status=status,
        is_system_admin=is_system_admin,
        matrix_user_id=matrix_user_id,
    )
    if divisions:
        member.division_memberships = [
            MemberDivision(division_id=div.id, role=role, division=div) for div, role in divisions
        ]
    session.add(member)
    await session.flush()
    return member


def test_build_matrix_localpart_normalizes_umlauts_and_matches_namespace() -> None:
    member_id = uuid.UUID("12345678-aaaa-bbbb-cccc-111122223333")
    member = Member(
        id=member_id,
        display_name="Jürgen Groß-Österreicher!",
        email="juergen@verein.localhost",
    )

    localpart = build_matrix_localpart(member)
    assert localpart == "vd_juergen_gross_oesterreicher_12345678"
    assert build_matrix_localpart(member) == localpart
    assert len(localpart) <= 48
    assert re.fullmatch(r"^vd_[a-z0-9._=-]+$", localpart)
    assert re.fullmatch(r"^@vd_.*:verein\.localhost$", f"@{localpart}:{SERVER_NAME}")

    emoji_member = Member(
        id=member_id,
        display_name="🎉🏆!!!",
        email="emoji@verein.localhost",
    )
    assert build_matrix_localpart(emoji_member) == "vd_member_12345678"

    long_member = Member(
        id=member_id,
        display_name="Maximilian Alexander Constantin Freiherr von und zu Musterhausen",
        email="long@verein.localhost",
    )
    long_localpart = build_matrix_localpart(long_member)
    assert long_localpart.startswith("vd_")
    assert long_localpart.endswith("_12345678")
    assert len(long_localpart) <= 48


def test_role_to_power_level_mapping() -> None:
    assert role_to_power_level(DivisionRole.MEMBER) == POWER_LEVEL_MEMBER == 0
    assert role_to_power_level(DivisionRole.COACH) == POWER_LEVEL_COACH == 50
    assert role_to_power_level(DivisionRole.DIVISION_HEAD) == POWER_LEVEL_DIVISION_HEAD == 65
    assert role_to_power_level(DivisionRole.BOARD) == POWER_LEVEL_BOARD == 75
    assert role_to_power_level(DivisionRole.MEMBER, is_system_admin=True) == POWER_LEVEL_BOARD == 75


@pytest.mark.parametrize(
    ("role", "expected_level", "expects_facility"),
    [
        (DivisionRole.MEMBER, POWER_LEVEL_MEMBER, False),
        (DivisionRole.COACH, POWER_LEVEL_COACH, True),
        (DivisionRole.DIVISION_HEAD, POWER_LEVEL_DIVISION_HEAD, True),
        (DivisionRole.BOARD, POWER_LEVEL_BOARD, True),
    ],
)
async def test_activate_onboarding_invite_happy_path_and_replay_rejection(
    api_client: AsyncClient,
    db_session: AsyncSession,
    fake_matrix: FakeContinuwuityServer,
    role: DivisionRole,
    expected_level: int,
    expects_facility: bool,
) -> None:
    division = await _create_division(db_session, slug="fussball", name="Fußball")
    member = await _create_member(
        db_session,
        display_name="Lisa Müller",
        email=f"lisa.{role.value}@verein.localhost",
        status=MemberStatus.ACTIVE,
        divisions=[(division, role)],
    )
    raw_invite, _invite_record = await create_auth_token(
        db_session,
        token_type=TokenType.INVITE_QR,
        expires_in=timedelta(days=7),
        member_id=member.id,
        metadata={"invited_by": "admin"},
    )
    await db_session.commit()

    response = await api_client.post("/api/v1/onboarding/activate", json={"token": raw_invite})
    assert response.status_code == 200
    assert response.headers.get("cache-control") == "no-store"

    body = response.json()
    matrix_user_id = body["matrix_user_id"]
    assert re.fullmatch(r"^@vd_lisa_mueller_[0-9a-f]{8}:verein\.localhost$", matrix_user_id)
    assert body["token_type"] == "bearer"
    assert body["access_token"]
    assert body["refresh_token"]
    assert body["device_id"]
    assert body["matrix_homeserver_url"] == HOMESERVER_URL
    assert body["matrix_access_token"].startswith("mat_secret_tok_")
    assert body["matrix_device_id"].startswith("VDDEV")
    assert body["member"]["id"] == str(member.id)
    assert body["member"]["matrix_user_id"] == matrix_user_id

    # Verify raw Matrix & refresh tokens are NEVER persisted in AuditLog entries
    audit_rows = (await db_session.execute(select(AuditLog))).scalars().all()
    serialized_audits = json.dumps([row.metadata_diff for row in audit_rows])
    assert body["matrix_access_token"] not in serialized_audits
    assert body["refresh_token"] not in serialized_audits
    assert body["access_token"] not in serialized_audits

    # Verify Matrix user registration and display name
    assert matrix_user_id in fake_matrix.users
    assert fake_matrix.users[matrix_user_id]["displayname"] == "Lisa Müller"

    # Verify room memberships and power levels
    root_space_id = fake_matrix.aliases[club_root_space_alias(SERVER_NAME)]
    facility_room_id = fake_matrix.aliases[facility_room_alias(SERVER_NAME)]
    await db_session.refresh(division)
    assert division.matrix_space_id is not None
    assert division.announcements_room_id is not None
    assert division.team_chat_room_id is not None

    expected_joined = {
        root_space_id,
        division.matrix_space_id,
        division.announcements_room_id,
        division.team_chat_room_id,
    }
    if expects_facility:
        expected_joined.add(facility_room_id)
    assert set(body["joined_rooms"]) == expected_joined

    for room_id in expected_joined:
        assert matrix_user_id in fake_matrix.rooms[room_id].members

    if expects_facility:
        assert body["power_level_updates"][facility_room_id] == expected_level
        assert (
            fake_matrix.rooms[facility_room_id].state[("m.room.power_levels", "")]["users"][
                matrix_user_id
            ]
            == expected_level
        )
    else:
        assert matrix_user_id not in fake_matrix.rooms[facility_room_id].members
        assert facility_room_id not in body["power_level_updates"]

    for room_id in (
        division.matrix_space_id,
        division.announcements_room_id,
        division.team_chat_room_id,
    ):
        assert body["power_level_updates"][room_id] == expected_level
        room_pls = fake_matrix.rooms[room_id].state[("m.room.power_levels", "")]
        assert room_pls["users"][matrix_user_id] == expected_level

    # Verify issued access_token is a valid SESSION token
    session_token = await lookup_valid_token(
        db_session,
        raw_token=body["access_token"],
        expected_type=TokenType.SESSION,
    )
    assert session_token is not None
    assert session_token.member_id == member.id

    # Verify AuditLog entries and hash-chain integrity
    audit_entries = list(
        (await db_session.execute(select(AuditLog).order_by(AuditLog.id.asc()))).scalars().all()
    )
    actions = [entry.action for entry in audit_entries]
    assert "matrix.user_provisioned" in actions
    assert "matrix.rooms_synced" in actions
    assert "onboarding.activated" in actions
    verification = await verify_audit_chain(db_session)
    assert verification.valid is True
    assert verification.checked_entries == len(audit_entries)

    # Replay of consumed invite token MUST be rejected with 401
    replay_response = await api_client.post(
        "/api/v1/onboarding/activate",
        json={"token": raw_invite},
    )
    assert replay_response.status_code == 401


@pytest.mark.parametrize(
    "blocked_status",
    [MemberStatus.PENDING_APPROVAL, MemberStatus.SUSPENDED, MemberStatus.LEFT],
)
async def test_activate_rejects_non_active_members_with_403(
    api_client: AsyncClient,
    db_session: AsyncSession,
    fake_matrix: FakeContinuwuityServer,
    blocked_status: MemberStatus,
) -> None:
    member = await _create_member(
        db_session,
        display_name="Blocked User",
        email=f"blocked.{blocked_status.value.lower()}@verein.localhost",
        status=blocked_status,
    )
    raw_invite, _ = await create_auth_token(
        db_session,
        token_type=TokenType.INVITE_QR,
        expires_in=timedelta(days=7),
        member_id=member.id,
    )
    await db_session.commit()

    response = await api_client.post("/api/v1/onboarding/activate", json={"token": raw_invite})
    assert response.status_code == 403
    assert fake_matrix.users == {}
    assert fake_matrix.requests == []


async def test_activate_rejects_division_join_qr_and_invalid_or_expired_tokens(
    api_client: AsyncClient,
    db_session: AsyncSession,
    fake_matrix: FakeContinuwuityServer,
) -> None:
    division = await _create_division(db_session, slug="handball", name="Handball")
    member = await _create_member(
        db_session,
        display_name="Active Member",
        email="active@verein.localhost",
        status=MemberStatus.ACTIVE,
        divisions=[(division, DivisionRole.MEMBER)],
    )

    # Division self-join QR code (member_id=None)
    raw_div_qr, _ = await create_auth_token(
        db_session,
        token_type=TokenType.INVITE_QR,
        expires_in=timedelta(days=30),
        member_id=None,
        metadata={"kind": "division_join_qr", "division_id": str(division.id)},
    )
    # Division self-join QR metadata even if member_id were set
    raw_div_qr_with_member, _ = await create_auth_token(
        db_session,
        token_type=TokenType.INVITE_QR,
        expires_in=timedelta(days=30),
        member_id=member.id,
        metadata={"kind": "division_join_qr", "division_id": str(division.id)},
    )
    # Expired personal invite token
    raw_expired, expired_record = await create_auth_token(
        db_session,
        token_type=TokenType.INVITE_QR,
        expires_in=timedelta(minutes=5),
        member_id=member.id,
    )
    expired_record.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    # Wrong token type (MAGIC_LINK)
    raw_magic, _ = await create_auth_token(
        db_session,
        token_type=TokenType.MAGIC_LINK,
        expires_in=timedelta(minutes=15),
        member_id=member.id,
    )
    await db_session.commit()

    for bad_token in (
        raw_div_qr,
        raw_div_qr_with_member,
        raw_expired,
        raw_magic,
        "completely-unknown-token",
    ):
        resp = await api_client.post("/api/v1/onboarding/activate", json={"token": bad_token})
        assert resp.status_code == 401

    assert fake_matrix.users == {}


async def test_sync_member_rooms_handles_division_add_remove_and_role_upgrade(
    db_session: AsyncSession,
    fake_matrix: FakeContinuwuityServer,
) -> None:
    div_football = await _create_division(db_session, slug="fussball", name="Fußball")
    div_tennis = await _create_division(db_session, slug="tennis", name="Tennis")
    member = await _create_member(
        db_session,
        display_name="Tom Schneider",
        email="tom@verein.localhost",
        status=MemberStatus.ACTIVE,
        divisions=[(div_football, DivisionRole.MEMBER)],
    )
    await db_session.commit()

    async with _make_matrix_client(fake_matrix) as client:
        # Initial sync: joins football as MEMBER (0), not in facility room
        report1 = await sync_member_rooms(
            client,
            db_session,
            member,
            club_name=CLUB_NAME,
            actor_id="system",
            actor_type=ActorType.SYSTEM,
        )
        await db_session.commit()

        user_id = report1.matrix_user_id
        facility_room_id = fake_matrix.aliases[facility_room_alias(SERVER_NAME)]
        await db_session.refresh(div_football)
        assert div_football.matrix_space_id is not None
        assert div_football.announcements_room_id is not None
        assert div_football.team_chat_room_id is not None
        assert user_id not in fake_matrix.rooms[facility_room_id].members
        assert (
            fake_matrix.rooms[div_football.announcements_room_id].state[
                ("m.room.power_levels", "")
            ]["users"][user_id]
            == POWER_LEVEL_MEMBER
        )

        # Add tennis division and upgrade football role MEMBER -> COACH
        reloaded = (
            await db_session.execute(
                select(Member)
                .options(
                    selectinload(Member.division_memberships).selectinload(MemberDivision.division)
                )
                .where(Member.id == member.id)
            )
        ).scalar_one()
        reloaded.division_memberships[0].role = DivisionRole.COACH
        reloaded.division_memberships.append(
            MemberDivision(
                member_id=reloaded.id,
                division_id=div_tennis.id,
                role=DivisionRole.MEMBER,
                division=div_tennis,
            )
        )
        await db_session.flush()

        report2 = await sync_member_rooms(
            client,
            db_session,
            reloaded,
            club_name=CLUB_NAME,
            actor_id="admin-1",
            actor_type=ActorType.ADMIN,
        )
        await db_session.commit()

        await db_session.refresh(div_tennis)
        assert div_tennis.matrix_space_id is not None
        assert div_tennis.announcements_room_id is not None
        assert div_tennis.team_chat_room_id is not None

        # Upgraded to coach -> joined facility room (50) and football power levels updated 0 -> 50
        assert user_id in fake_matrix.rooms[facility_room_id].members
        assert report2.power_level_updates[facility_room_id] == POWER_LEVEL_COACH
        assert report2.power_level_updates[div_football.announcements_room_id] == POWER_LEVEL_COACH
        assert report2.power_level_updates[div_football.team_chat_room_id] == POWER_LEVEL_COACH
        assert (
            fake_matrix.rooms[div_football.announcements_room_id].state[
                ("m.room.power_levels", "")
            ]["users"][user_id]
            == POWER_LEVEL_COACH
        )
        # Added tennis -> joined tennis rooms at power level 0
        assert user_id in fake_matrix.rooms[div_tennis.team_chat_room_id].members
        assert report2.power_level_updates[div_tennis.team_chat_room_id] == POWER_LEVEL_MEMBER

        # Remove football (coach role gone) -> kicked from football rooms AND facility room
        reloaded.division_memberships = [
            m for m in reloaded.division_memberships if m.division_id == div_tennis.id
        ]
        await db_session.flush()

        report3 = await sync_member_rooms(
            client,
            db_session,
            reloaded,
            club_name=CLUB_NAME,
            actor_id="admin-1",
            actor_type=ActorType.ADMIN,
        )
        await db_session.commit()

        expected_kicked = {
            div_football.team_chat_room_id,
            div_football.announcements_room_id,
            div_football.matrix_space_id,
            facility_room_id,
        }
        assert set(report3.kicked_rooms) == expected_kicked
        for room_id in expected_kicked:
            assert user_id not in fake_matrix.rooms[room_id].members
        # Still in tennis rooms
        assert user_id in fake_matrix.rooms[div_tennis.team_chat_room_id].members


async def test_sync_endpoint_enforces_rbac_and_syncs_active_member(
    api_client: AsyncClient,
    db_session: AsyncSession,
    fake_matrix: FakeContinuwuityServer,
) -> None:
    division = await _create_division(db_session, slug="turnen", name="Turnen")
    board_member = await _create_member(
        db_session,
        display_name="Vorstand Admin",
        email="vorstand@verein.localhost",
        status=MemberStatus.ACTIVE,
        divisions=[(division, DivisionRole.BOARD)],
    )
    regular_member = await _create_member(
        db_session,
        display_name="Regular Member",
        email="regular@verein.localhost",
        status=MemberStatus.ACTIVE,
        divisions=[(division, DivisionRole.MEMBER)],
    )
    suspended_member = await _create_member(
        db_session,
        display_name="Suspended Member",
        email="suspended@verein.localhost",
        status=MemberStatus.SUSPENDED,
        divisions=[(division, DivisionRole.MEMBER)],
    )

    board_token, _ = await create_auth_token(
        db_session,
        token_type=TokenType.SESSION,
        expires_in=timedelta(days=7),
        member_id=board_member.id,
    )
    regular_token, _ = await create_auth_token(
        db_session,
        token_type=TokenType.SESSION,
        expires_in=timedelta(days=7),
        member_id=regular_member.id,
    )
    await db_session.commit()

    # Unauthenticated -> 401
    resp_unauth = await api_client.post(f"/api/v1/onboarding/sync/{regular_member.id}")
    assert resp_unauth.status_code == 401

    # Regular member -> 403
    resp_forbidden = await api_client.post(
        f"/api/v1/onboarding/sync/{regular_member.id}",
        headers={"Authorization": f"Bearer {regular_token}"},
    )
    assert resp_forbidden.status_code == 403

    # Unknown member -> 404
    resp_not_found = await api_client.post(
        f"/api/v1/onboarding/sync/{uuid.uuid4()}",
        headers={"Authorization": f"Bearer {board_token}"},
    )
    assert resp_not_found.status_code == 404

    # Suspended member -> 409
    resp_inactive = await api_client.post(
        f"/api/v1/onboarding/sync/{suspended_member.id}",
        headers={"Authorization": f"Bearer {board_token}"},
    )
    assert resp_inactive.status_code == 409

    # Board member syncing active member -> 200
    resp_ok = await api_client.post(
        f"/api/v1/onboarding/sync/{regular_member.id}",
        headers={"Authorization": f"Bearer {board_token}"},
    )
    assert resp_ok.status_code == 200
    data = resp_ok.json()
    assert data["matrix_user_id"].startswith("@vd_regular_member_")
    assert len(data["joined_rooms"]) == 4
    assert data["kicked_rooms"] == []


async def test_offboard_member_matrix_kicks_all_rooms_revokes_tokens_and_audits(
    db_session: AsyncSession,
    fake_matrix: FakeContinuwuityServer,
) -> None:
    div_a = await _create_division(db_session, slug="fussball", name="Fußball")
    div_b = await _create_division(db_session, slug="volleyball", name="Volleyball")
    member = await _create_member(
        db_session,
        display_name="Max Austritt",
        email="max.austritt@verein.localhost",
        status=MemberStatus.ACTIVE,
        divisions=[(div_a, DivisionRole.COACH)],
    )
    # Create multiple active tokens (SESSION + INVITE_QR) that must all be revoked
    session_tok, _ = await create_auth_token(
        db_session,
        token_type=TokenType.SESSION,
        expires_in=timedelta(days=7),
        member_id=member.id,
    )
    invite_tok, _ = await create_auth_token(
        db_session,
        token_type=TokenType.INVITE_QR,
        expires_in=timedelta(days=7),
        member_id=member.id,
    )
    await db_session.commit()

    async with _make_matrix_client(fake_matrix) as client:
        # Provision div_b rooms via another member or directly so div_b has persisted room IDs
        # that Max is NOT a member of (to verify 403/404 skipped_rooms handling!)
        other_member = await _create_member(
            db_session,
            display_name="Other Member",
            email="other@verein.localhost",
            status=MemberStatus.ACTIVE,
            divisions=[(div_b, DivisionRole.MEMBER)],
        )
        await sync_member_rooms(
            client,
            db_session,
            other_member,
            club_name=CLUB_NAME,
            actor_id="system",
        )
        sync_report = await sync_member_rooms(
            client,
            db_session,
            member,
            club_name=CLUB_NAME,
            actor_id="system",
        )
        await db_session.commit()

        await db_session.refresh(div_a)
        await db_session.refresh(div_b)
        assert div_a.matrix_space_id is not None
        assert div_a.announcements_room_id is not None
        assert div_a.team_chat_room_id is not None
        assert div_b.team_chat_room_id is not None
        assert div_b.announcements_room_id is not None
        assert div_b.matrix_space_id is not None

        root_space_id = fake_matrix.aliases[club_root_space_alias(SERVER_NAME)]
        facility_room_id = fake_matrix.aliases[facility_room_alias(SERVER_NAME)]

        # Simulate a 404 M_NOT_FOUND on one of div_b's rooms while others return 403 M_FORBIDDEN
        fake_matrix.kick_error_overrides[div_b.team_chat_room_id] = (
            404,
            "M_NOT_FOUND",
            "Room not found",
        )
        fake_matrix.kick_order.clear()

        offboard_report = await offboard_member_matrix(
            client,
            db_session,
            member,
            club_name=CLUB_NAME,
            actor_id="board-1",
            actor_type=ActorType.ADMIN,
            reason="Vereinsaustritt",
            revoke_tokens=True,
        )
        await db_session.commit()

    user_id = sync_report.matrix_user_id
    assert offboard_report.matrix_user_id == user_id
    assert offboard_report.revoked_tokens_count == 2

    # All rooms Max belonged to MUST be kicked (chat rooms before spaces!)
    expected_kicked = {
        div_a.team_chat_room_id,
        div_a.announcements_room_id,
        facility_room_id,
        div_a.matrix_space_id,
        root_space_id,
    }
    assert set(offboard_report.kicked_rooms) == expected_kicked
    assert offboard_report.kicked_rooms.index(
        div_a.team_chat_room_id
    ) < offboard_report.kicked_rooms.index(div_a.matrix_space_id)
    assert offboard_report.kicked_rooms.index(
        div_a.announcements_room_id
    ) < offboard_report.kicked_rooms.index(root_space_id)

    # All div_b rooms (404 / 403 not in room) MUST be skipped without aborting remaining kicks
    expected_skipped = {
        div_b.team_chat_room_id,
        div_b.announcements_room_id,
        div_b.matrix_space_id,
    }
    assert set(offboard_report.skipped_rooms) == expected_skipped

    # Verify Max is removed from every single room on Continuwuity
    for room in fake_matrix.rooms.values():
        assert user_id not in room.members

    # Verify all AuthTokens for Max are revoked
    assert (
        await lookup_valid_token(
            db_session,
            raw_token=session_tok,
            expected_type=TokenType.SESSION,
        )
        is None
    )
    assert (
        await lookup_valid_token(
            db_session,
            raw_token=invite_tok,
            expected_type=TokenType.INVITE_QR,
        )
        is None
    )
    active_tokens = list(
        (
            await db_session.execute(
                select(AuthToken).where(
                    AuthToken.member_id == member.id,
                    AuthToken.revoked_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    assert active_tokens == []

    # Verify tamper-evident AuditLog chain contains all expected offboarding records
    audit_entries = list(
        (await db_session.execute(select(AuditLog).order_by(AuditLog.id.asc()))).scalars().all()
    )
    member_entries = [e for e in audit_entries if e.target_resource == f"member:{member.id}"]
    actions = [e.action for e in member_entries]
    assert "auth.tokens.revoked" in actions
    assert actions.count("matrix.room_kicked") == len(expected_kicked)
    assert "matrix.member_offboarded" in actions

    verification = await verify_audit_chain(db_session)
    assert verification.valid is True
    assert verification.checked_entries == len(audit_entries)


async def test_offboard_member_without_matrix_account_makes_no_matrix_calls(
    db_session: AsyncSession,
    fake_matrix: FakeContinuwuityServer,
) -> None:
    member = await _create_member(
        db_session,
        display_name="Unprovisioned Member",
        email="unprovisioned@verein.localhost",
        status=MemberStatus.ACTIVE,
        matrix_user_id=None,
    )
    await create_auth_token(
        db_session,
        token_type=TokenType.INVITE_QR,
        expires_in=timedelta(days=7),
        member_id=member.id,
    )
    await db_session.commit()

    async with _make_matrix_client(fake_matrix) as client:
        report = await offboard_member_matrix(
            client,
            db_session,
            member,
            club_name=CLUB_NAME,
            actor_id="board-1",
            reason="Sperrung",
        )
        await db_session.commit()

    assert report.matrix_user_id is None
    assert report.kicked_rooms == []
    assert report.skipped_rooms == []
    assert report.revoked_tokens_count == 1
    assert fake_matrix.requests == []

    verification = await verify_audit_chain(db_session)
    assert verification.valid is True


async def test_offboard_member_matrix_reraises_unexpected_5xx_errors(
    db_session: AsyncSession,
    fake_matrix: FakeContinuwuityServer,
) -> None:
    division = await _create_division(db_session, slug="schwimmen", name="Schwimmen")
    member = await _create_member(
        db_session,
        display_name="Error Case",
        email="error@verein.localhost",
        status=MemberStatus.ACTIVE,
        divisions=[(division, DivisionRole.MEMBER)],
    )
    await db_session.commit()

    async with _make_matrix_client(fake_matrix) as client:
        await sync_member_rooms(
            client,
            db_session,
            member,
            club_name=CLUB_NAME,
            actor_id="system",
        )
        await db_session.commit()
        await db_session.refresh(division)
        assert division.team_chat_room_id is not None

        fake_matrix.kick_error_overrides[division.team_chat_room_id] = (
            500,
            "M_UNKNOWN",
            "Internal homeserver failure",
        )
        with pytest.raises(MatrixClientError) as exc_info:
            await offboard_member_matrix(
                client,
                db_session,
                member,
                club_name=CLUB_NAME,
                actor_id="board-1",
            )

    assert exc_info.value.status_code == 500


async def test_deactivate_member_endpoint_triggers_real_matrix_offboard_hook(
    db_session: AsyncSession,
    fake_matrix: FakeContinuwuityServer,
) -> None:
    """Verify POST /api/v1/members/{id}/deactivate runs the wired Matrix offboarding hook."""
    from app.api.v1.members import router as members_router

    division = await _create_division(db_session, slug="volleyball", name="Volleyball")
    board = await _create_member(
        db_session,
        display_name="Vorstand Vera",
        email="vera.board@verein.localhost",
        status=MemberStatus.ACTIVE,
        divisions=[(division, DivisionRole.BOARD)],
    )
    member = await _create_member(
        db_session,
        display_name="Max Austritt",
        email="max.austritt@verein.localhost",
        status=MemberStatus.ACTIVE,
        divisions=[(division, DivisionRole.MEMBER)],
    )
    board_token, _ = await create_auth_token(
        db_session,
        token_type=TokenType.SESSION,
        expires_in=timedelta(hours=2),
        member_id=board.id,
    )
    invite_token, _ = await create_auth_token(
        db_session,
        token_type=TokenType.INVITE_QR,
        expires_in=timedelta(days=7),
        member_id=member.id,
    )
    await db_session.commit()

    wired_app = FastAPI()
    wired_app.include_router(onboarding_activate_router, prefix="/api/v1")
    wired_app.include_router(members_router, prefix="/api/v1")

    async def _override_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    async def _override_matrix() -> AsyncIterator[MatrixAppserviceClient]:
        async with _make_matrix_client(fake_matrix) as client:
            yield client

    wired_app.dependency_overrides[get_db_session] = _override_db
    wired_app.dependency_overrides[get_matrix_client] = _override_matrix
    wired_app.dependency_overrides[get_settings] = _test_settings

    async with AsyncClient(
        transport=ASGITransport(app=wired_app),
        base_url="http://testserver",
    ) as client:
        act_resp = await client.post("/api/v1/onboarding/activate", json={"token": invite_token})
        assert act_resp.status_code == 200
        act_body = act_resp.json()
        assert act_body["refresh_token"]
        assert act_body["device_id"]
        matrix_user_id = act_body["matrix_user_id"]
        joined_rooms = act_body["joined_rooms"]
        assert len(joined_rooms) >= 4
        for room_id in joined_rooms:
            assert matrix_user_id in fake_matrix.rooms[room_id].members

        # Deactivate WITHOUT overriding get_offboard_hook -> real Matrix hook runs!
        deact_resp = await client.post(
            f"/api/v1/members/{member.id}/deactivate",
            headers={"Authorization": f"Bearer {board_token}"},
            json={"status": "LEFT", "reason": "Vereinsaustritt"},
        )
        assert deact_resp.status_code == 200
        assert deact_resp.json()["member"]["status"] == "LEFT"
        assert deact_resp.json()["revoked_tokens_count"] == 2
        assert matrix_user_id in fake_matrix.logged_out_users

    for room_id in joined_rooms:
        assert matrix_user_id not in fake_matrix.rooms[room_id].members

    logs = list(
        (await db_session.execute(select(AuditLog).order_by(AuditLog.id.asc()))).scalars().all()
    )
    actions = [entry.action for entry in logs]
    assert "auth.tokens.revoked" in actions
    assert "matrix.room_kicked" in actions
    assert "matrix.member_offboarded" in actions
    assert "member.deactivated" in actions
    assert (await verify_audit_chain(db_session)).valid is True
