"""Phase-1 End-to-End verification suite for seeding, onboarding, Matrix sync, RSVP, and audit."""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import re
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import unquote

import httpx
import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import BigInteger, Connection, create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, selectinload

if TYPE_CHECKING:
    from app.core.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"

SERVER_NAME = "verein.localhost"
HOMESERVER_URL = "http://continuwuity.test:8008"
AS_TOKEN = "test-as-token-secret"
CLUB_NAME = "TSV Musterstadt"
OTP_CODE_REGEX = re.compile(r"\b(\d{6})\b")


def _ensure_backend_on_path() -> None:
    """Ensure ``backend/`` and repo root are on ``sys.path`` before importing ``app.*``."""
    for path in (str(BACKEND_DIR), str(REPO_ROOT)):
        if path not in sys.path:
            sys.path.insert(0, path)


@compiles(BigInteger, "sqlite")
def _compile_bigint_for_sqlite(_type: BigInteger, _compiler: object, **_kw: object) -> str:
    """Compile BigInteger primary keys as SQLite INTEGER so autoincrement works in tests."""
    return "INTEGER"


class _AsyncSQLiteSession:
    """Minimal AsyncSession adapter over a real in-memory SQLAlchemy SQLite Session."""

    def __init__(self, sync_session: Session) -> None:
        self._sync = sync_session

    def get_bind(self) -> Any:
        return self._sync.get_bind()

    @property
    def bind(self) -> Any:
        return self._sync.get_bind()

    def add(self, instance: object) -> None:
        self._sync.add(instance)

    def add_all(self, instances: list[object]) -> None:
        self._sync.add_all(instances)

    async def get(self, entity: type[Any], ident: Any) -> Any:
        return self._sync.get(entity, ident)

    async def delete(self, instance: object) -> None:
        self._sync.delete(instance)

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


class _RecordingMailer:
    """In-memory mailer test double recording all outgoing messages."""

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


@dataclass
class _FakeRoom:
    """In-memory Matrix room/space state for the fake Continuwuity homeserver."""

    room_id: str
    name: str
    alias: str | None
    creation_content: dict[str, Any]
    state: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    members: list[str] = field(default_factory=list)
    invited: list[str] = field(default_factory=list)
    kicked: list[tuple[str, str]] = field(default_factory=list)


class FakeContinuwuityServer:
    """Self-contained stateful fake Continuwuity homeserver backed by httpx.MockTransport."""

    def __init__(
        self,
        *,
        server_name: str = SERVER_NAME,
        expected_as_token: str = AS_TOKEN,
    ) -> None:
        self.server_name = server_name
        self.expected_as_token = expected_as_token
        self.users: dict[str, dict[str, Any]] = {}
        self.rooms: dict[str, _FakeRoom] = {}
        self.aliases: dict[str, str] = {}
        self._room_counter = 0
        self._event_counter = 0

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _json_response(self, status_code: int, payload: dict[str, Any]) -> httpx.Response:
        return httpx.Response(status_code=status_code, json=payload)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        raw_body = request.content.decode("utf-8") if request.content else ""
        parsed_body = json.loads(raw_body) if raw_body else None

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
            identifier = (parsed_body or {}).get("identifier") or {}
            localpart = identifier.get("user")
            user_id = f"@{localpart}:{self.server_name}"
            return self._json_response(
                200,
                {
                    "user_id": user_id,
                    "access_token": f"mat_e2e_tok_{localpart}",
                    "device_id": "VDE2EDEV01",
                    "home_server": self.server_name,
                },
            )

        if method == "POST" and path == "/_matrix/client/v3/logout/all":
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

        room = _FakeRoom(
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


def _test_settings(*, database_url: str = "sqlite:///:memory:") -> Settings:
    _ensure_backend_on_path()
    from app.core.config import Settings as AppSettings

    return AppSettings(
        club_name=CLUB_NAME,
        club_domain=SERVER_NAME,
        continuwuity_server_name=SERVER_NAME,
        continuwuity_url=HOMESERVER_URL,
        appservice_as_token=AS_TOKEN,
        database_url=database_url,
    )


def _extract_otp(body_text: str) -> str:
    match = OTP_CODE_REGEX.search(body_text)
    assert match is not None, f"Expected 6-digit OTP in email body: {body_text!r}"
    return match.group(1)


async def _run_seed_reset_is_deterministic() -> None:
    _ensure_backend_on_path()
    importlib.import_module("app.models")

    from app.db.base import Base
    from app.models.division import Division, DivisionRole
    from app.models.member import Member, MemberDivision
    from app.models.training import Facility, TrainingSeries, TrainingSession
    from app.security.audit import verify_audit_chain

    from scripts.seed import seed_demo_data

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    sync_session = Session(bind=engine, expire_on_commit=False)
    session = cast(AsyncSession, _AsyncSQLiteSession(sync_session))
    settings = _test_settings()
    fixed_ts = datetime(2026, 5, 4, 10, 0, tzinfo=UTC)

    try:
        res1 = await seed_demo_data(
            session,
            reset=True,
            settings=settings,
            reference_now=fixed_ts,
        )
        res2 = await seed_demo_data(
            session,
            reset=True,
            settings=settings,
            reference_now=fixed_ts,
        )

        assert res1.club_name == res2.club_name == "TSV Musterstadt"
        assert res1.division_ids == res2.division_ids
        assert set(res1.division_ids.keys()) == {"basketball", "turnen"}
        assert res1.member_ids == res2.member_ids
        assert set(res1.member_ids.keys()) == {
            "admin@tsv-musterstadt.de",
            "vorstand@tsv-musterstadt.de",
            "leitung.basketball@tsv-musterstadt.de",
            "trainer.basketball@tsv-musterstadt.de",
            "trainer.turnen@tsv-musterstadt.de",
            "max.basketball@tsv-musterstadt.de",
            "anna.turnen@tsv-musterstadt.de",
        }
        assert res1.facility_ids == res2.facility_ids
        assert res1.training_series_ids == res2.training_series_ids
        assert res1.training_series_count == res2.training_series_count == 2
        assert res1.training_sessions_count == res2.training_sessions_count >= 4
        assert res1.rsvps_count == res2.rsvps_count == 5

        assert res1.admin_magic_link_token and res1.admin_magic_link_url
        assert res1.division_join_qr_code and res1.division_join_qr_url
        assert res1.personal_invite_token and res1.personal_invite_url
        assert res2.admin_magic_link_token and res2.admin_magic_link_url
        assert res2.division_join_qr_code and res2.division_join_qr_url

        divisions = (
            await session.execute(select(Division).order_by(Division.slug.asc()))
        ).scalars().all()
        assert [(d.slug, d.name) for d in divisions] == [
            ("basketball", "Basketball"),
            ("turnen", "Turnen"),
        ]

        facilities = (
            await session.execute(select(Facility).order_by(Facility.name.asc()))
        ).scalars().all()
        assert [f.name for f in facilities] == ["Sporthalle Nord", "Turnhalle Süd"]

        members = (
            await session.execute(
                select(Member)
                .options(
                    selectinload(Member.division_memberships).selectinload(MemberDivision.division)
                )
                .order_by(Member.email.asc())
            )
        ).scalars().all()
        roles_by_email = {
            m.email: (
                m.is_system_admin,
                sorted((md.division.slug, md.role) for md in m.division_memberships),
            )
            for m in members
        }
        assert roles_by_email == {
            "admin@tsv-musterstadt.de": (True, []),
            "anna.turnen@tsv-musterstadt.de": (False, [("turnen", DivisionRole.MEMBER)]),
            "leitung.basketball@tsv-musterstadt.de": (
                False,
                [("basketball", DivisionRole.DIVISION_HEAD)],
            ),
            "max.basketball@tsv-musterstadt.de": (False, [("basketball", DivisionRole.MEMBER)]),
            "trainer.basketball@tsv-musterstadt.de": (False, [("basketball", DivisionRole.COACH)]),
            "trainer.turnen@tsv-musterstadt.de": (False, [("turnen", DivisionRole.COACH)]),
            "vorstand@tsv-musterstadt.de": (
                False,
                [("basketball", DivisionRole.BOARD), ("turnen", DivisionRole.BOARD)],
            ),
        }

        series_rows = (await session.execute(select(TrainingSeries))).scalars().all()
        session_rows = (await session.execute(select(TrainingSession))).scalars().all()
        assert len(series_rows) == 2
        assert len(session_rows) == res2.training_sessions_count

        verification = await verify_audit_chain(session)
        assert verification.valid is True
        assert verification.broken_entry_id is None
        assert verification.checked_entries == 1

        # Verify idempotency when reset=False on an already-seeded database.
        res3 = await seed_demo_data(
            session,
            reset=False,
            settings=settings,
            reference_now=fixed_ts,
        )
        assert res3.division_ids == res2.division_ids
        assert res3.member_ids == res2.member_ids
        assert res3.training_sessions_count == res2.training_sessions_count
        verification_after = await verify_audit_chain(session)
        assert verification_after.valid is True
        assert verification_after.checked_entries == 2
    finally:
        await session.close()
        engine.dispose()


def test_seed_reset_is_deterministic() -> None:
    """Running seed_demo_data(reset=True) twice yields identical deterministic domain state."""
    asyncio.run(_run_seed_reset_is_deterministic())


async def _run_phase1_full_e2e_flow_against_wired_app() -> None:
    _ensure_backend_on_path()
    importlib.import_module("app.models")

    from app.core.config import get_settings
    from app.db.base import Base
    from app.db.session import get_db_session
    from app.main import app
    from app.matrix.client import MatrixAppserviceClient
    from app.matrix.membership_sync import get_matrix_client
    from app.matrix.provisioning import (
        POWER_LEVEL_MEMBER,
        club_root_space_alias,
        division_announcements_alias,
        division_space_alias,
        division_team_chat_alias,
    )
    from app.services.mailer import get_mailer

    from scripts.seed import seed_demo_data

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    sync_session = Session(bind=engine, expire_on_commit=False)
    db_session = cast(AsyncSession, _AsyncSQLiteSession(sync_session))

    settings = _test_settings()
    fake_matrix = FakeContinuwuityServer()
    mailer = _RecordingMailer()
    saved_overrides = dict(app.dependency_overrides)

    async def _override_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    async def _override_matrix() -> AsyncIterator[MatrixAppserviceClient]:
        async with MatrixAppserviceClient(
            homeserver_url=HOMESERVER_URL,
            as_token=AS_TOKEN,
            server_name=SERVER_NAME,
            transport=fake_matrix.transport(),
        ) as client:
            yield client

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_matrix_client] = _override_matrix
    app.dependency_overrides[get_mailer] = lambda: mailer
    app.dependency_overrides[get_settings] = lambda: settings

    try:
        seed_res = await seed_demo_data(db_session, reset=True, settings=settings)
        basketball_id = seed_res.division_ids["basketball"]

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Discovery endpoint returns seeded TSV Musterstadt branding
            wk_resp = await client.get("/.well-known/vereinsdraht.json")
            assert wk_resp.status_code == 200
            assert wk_resp.json()["club_name"] == "TSV Musterstadt"

            # 2. Verify seeded Admin Magic-Link -> Bearer token -> /auth/me
            verify_resp = await client.post(
                "/api/v1/auth/magic-link/verify",
                json={"token": seed_res.admin_magic_link_token},
            )
            assert verify_resp.status_code == 200
            admin_token = verify_resp.json()["access_token"]
            admin_headers = {"Authorization": f"Bearer {admin_token}"}

            me_admin_resp = await client.get("/api/v1/auth/me", headers=admin_headers)
            assert me_admin_resp.status_code == 200
            assert me_admin_resp.json()["email"] == "admin@tsv-musterstadt.de"
            assert me_admin_resp.json()["is_system_admin"] is True

            # 3. Direct member create (Path A) + personal invite
            direct_create_resp = await client.post(
                "/api/v1/members",
                headers=admin_headers,
                json={
                    "display_name": "Erika Direkt",
                    "email": "erika.direkt@tsv-musterstadt.de",
                    "status": "ACTIVE",
                    "divisions": [{"division_id": basketball_id, "role": "member"}],
                },
            )
            assert direct_create_resp.status_code == 201
            direct_member_id = direct_create_resp.json()["id"]

            direct_invite_resp = await client.post(
                f"/api/v1/members/{direct_member_id}/invite",
                headers=admin_headers,
                json={"send_email": False},
            )
            assert direct_invite_resp.status_code == 201
            assert direct_invite_resp.json()["invite_token"]

            # 4. Self-Join path (Path B): request-otp -> OTP -> verify-otp -> pending -> approve
            applicant_email = "lea.selfjoin@tsv-musterstadt.de"
            otp_req_resp = await client.post(
                "/api/v1/join/request-otp",
                json={
                    "join_code": seed_res.division_join_qr_code,
                    "email": applicant_email,
                    "display_name": "Lea SelfJoin",
                },
            )
            assert otp_req_resp.status_code == 202
            assert len(mailer.sent) == 1
            assert mailer.sent[0]["to_email"] == applicant_email
            otp_code = _extract_otp(mailer.sent[0]["body_text"])

            otp_verify_resp = await client.post(
                "/api/v1/join/verify-otp",
                json={
                    "join_code": seed_res.division_join_qr_code,
                    "email": applicant_email,
                    "otp": otp_code,
                    "display_name": "Lea SelfJoin",
                },
            )
            assert otp_verify_resp.status_code == 201
            pending_member = otp_verify_resp.json()
            assert pending_member["status"] == "PENDING_APPROVAL"
            joined_member_id = pending_member["id"]

            pending_list_resp = await client.get(
                f"/api/v1/members/pending?division_id={basketball_id}",
                headers=admin_headers,
            )
            assert pending_list_resp.status_code == 200
            assert any(item["id"] == joined_member_id for item in pending_list_resp.json())

            approve_resp = await client.post(
                f"/api/v1/members/{joined_member_id}/approve",
                headers=admin_headers,
                json={"send_email": False},
            )
            assert approve_resp.status_code == 200
            approve_body = approve_resp.json()
            assert approve_body["member"]["status"] == "ACTIVE"
            personal_invite_token = approve_body["invite_token"]
            assert personal_invite_token

            # 5. Activate member -> Matrix user + rooms + E2EE team-chat + PL 0 + Bearer token
            activate_resp = await client.post(
                "/api/v1/onboarding/activate",
                json={"token": personal_invite_token},
            )
            assert activate_resp.status_code == 200
            activate_body = activate_resp.json()
            matrix_user_id = activate_body["matrix_user_id"]
            member_token = activate_body["access_token"]
            member_headers = {"Authorization": f"Bearer {member_token}"}

            assert matrix_user_id.startswith("@vd_")
            assert matrix_user_id in fake_matrix.users

            root_space_id = fake_matrix.aliases[club_root_space_alias(SERVER_NAME)]
            bball_space_id = fake_matrix.aliases[division_space_alias("basketball", SERVER_NAME)]
            bball_ann_id = fake_matrix.aliases[
                division_announcements_alias("basketball", SERVER_NAME)
            ]
            bball_chat_id = fake_matrix.aliases[division_team_chat_alias("basketball", SERVER_NAME)]

            expected_rooms = {root_space_id, bball_space_id, bball_ann_id, bball_chat_id}
            assert set(activate_body["joined_rooms"]) == expected_rooms
            for room_id in expected_rooms:
                assert matrix_user_id in fake_matrix.rooms[room_id].members

            # Team chat must have Megolm E2EE enabled
            assert fake_matrix.rooms[bball_chat_id].state[("m.room.encryption", "")] == {
                "algorithm": "m.megolm.v1.aes-sha2"
            }
            for room_id in (bball_space_id, bball_ann_id, bball_chat_id):
                assert activate_body["power_level_updates"][room_id] == POWER_LEVEL_MEMBER == 0
                room_pls = fake_matrix.rooms[room_id].state[("m.room.power_levels", "")]
                assert room_pls["users"][matrix_user_id] == 0

            me_member_resp = await client.get("/api/v1/auth/me", headers=member_headers)
            assert me_member_resp.status_code == 200
            assert me_member_resp.json()["id"] == joined_member_id

            # 6. Generate/fetch upcoming Basketball sessions & submit member RSVP YES
            gen_resp = await client.post(
                "/api/v1/trainings/series/generate",
                headers=admin_headers,
                json={"horizon_days": 14, "division_id": basketball_id},
            )
            assert gen_resp.status_code == 200

            sessions_resp = await client.get(
                f"/api/v1/trainings/sessions?division_id={basketball_id}",
                headers=member_headers,
            )
            assert sessions_resp.status_code == 200
            sessions_list = sessions_resp.json()
            assert len(sessions_list) >= 1
            target_session = sessions_list[0]
            target_session_id = target_session["id"]
            initial_yes_count = target_session["yes_count"]

            rsvp_submit_resp = await client.post(
                f"/api/v1/trainings/sessions/{target_session_id}/rsvp",
                headers=member_headers,
                json={"status": "YES", "note": "Bin dabei!"},
            )
            assert rsvp_submit_resp.status_code == 200
            assert rsvp_submit_resp.json()["status"] == "YES"

            rsvps_resp = await client.get(
                f"/api/v1/trainings/sessions/{target_session_id}/rsvps",
                headers=member_headers,
            )
            assert rsvps_resp.status_code == 200
            rsvps_body = rsvps_resp.json()
            assert rsvps_body["yes_count"] == initial_yes_count + 1
            matching_entries = [
                entry for entry in rsvps_body["entries"] if entry["member_id"] == joined_member_id
            ]
            assert len(matching_entries) == 1
            assert matching_entries[0]["status"] == "YES"

            # 7. Deactivate member via real get_offboard_hook (NO override) -> kicked + 401
            deactivate_resp = await client.post(
                f"/api/v1/members/{joined_member_id}/deactivate",
                headers=admin_headers,
                json={"status": "SUSPENDED", "reason": "Phase-1 E2E offboard"},
            )
            assert deactivate_resp.status_code == 200
            deactivate_body = deactivate_resp.json()
            assert deactivate_body["member"]["status"] == "SUSPENDED"
            assert deactivate_body["revoked_tokens_count"] >= 1

            for room_id in expected_rooms:
                assert matrix_user_id not in fake_matrix.rooms[room_id].members
                assert any(
                    kicked_uid == matrix_user_id
                    for kicked_uid, _reason in fake_matrix.rooms[room_id].kicked
                )

            post_offboard_me = await client.get("/api/v1/auth/me", headers=member_headers)
            assert post_offboard_me.status_code == 401

            # 8. Verify tamper-evident Audit-Log chain & recorded actions via HTTP
            audit_verify_resp = await client.get("/api/v1/audit-logs/verify", headers=admin_headers)
            assert audit_verify_resp.status_code == 200
            audit_verify_body = audit_verify_resp.json()
            assert audit_verify_body["valid"] is True
            assert audit_verify_body["broken_entry_id"] is None
            assert audit_verify_body["checked_entries"] >= 10

            audit_list_resp = await client.get(
                "/api/v1/audit-logs?limit=200",
                headers=admin_headers,
            )
            assert audit_list_resp.status_code == 200
            actions = {item["action"] for item in audit_list_resp.json()["items"]}
            assert {
                "seed.completed",
                "member.created",
                "onboarding.activated",
                "matrix.room_kicked",
                "member.deactivated",
            }.issubset(actions)
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(saved_overrides)
        await db_session.close()
        engine.dispose()


def test_phase1_full_e2e_flow_against_wired_app() -> None:
    """Execute the full Phase-1 vertical slice against the real FastAPI app and in-memory SQLite."""
    asyncio.run(_run_phase1_full_e2e_flow_against_wired_app())


async def _run_phase1_live_postgres_seed_and_e2e() -> None:
    _ensure_backend_on_path()
    importlib.import_module("app.models")

    from app.core.config import Settings as AppSettings
    from app.core.config import get_settings
    from app.db.session import (
        check_db_connection,
        create_engine_from_url,
        get_db_session,
    )
    from app.main import app
    from app.matrix.client import MatrixAppserviceClient
    from app.matrix.membership_sync import get_matrix_client
    from app.security.audit import verify_audit_chain
    from app.services.mailer import get_mailer

    from scripts.seed import seed_demo_data

    explicit_test_url = os.environ.get("TEST_DATABASE_URL")
    db_url = explicit_test_url or AppSettings().database_url
    engine = create_engine_from_url(db_url)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    saved_overrides = dict(app.dependency_overrides)

    try:
        try:
            async with session_factory() as probe_session:
                is_alive = await check_db_connection(probe_session)
        except Exception as exc:
            if explicit_test_url and not isinstance(exc, (OSError, TimeoutError)):
                raise
            pytest.skip(f"PostgreSQL is not reachable at configured DATABASE_URL: {exc}")

        assert is_alive is True

        def _run_upgrade(sync_conn: Connection) -> None:
            alembic_cfg = Config(str(ALEMBIC_INI_PATH))
            alembic_cfg.attributes["connection"] = sync_conn
            command.upgrade(alembic_cfg, "head")

        async with engine.begin() as conn:
            await conn.run_sync(_run_upgrade)

        pg_settings = _test_settings(database_url=db_url)
        async with session_factory() as seed_session:
            seed_res = await seed_demo_data(seed_session, reset=True, settings=pg_settings)
            assert seed_res.club_name == "TSV Musterstadt"
            assert seed_res.divisions_count == 2
            assert seed_res.members_count == 7
            assert seed_res.training_sessions_count >= 4

            # Verify idempotent re-run without --reset on PostgreSQL
            idempotent_res = await seed_demo_data(seed_session, reset=False, settings=pg_settings)
            assert idempotent_res.division_ids == seed_res.division_ids
            assert idempotent_res.member_ids == seed_res.member_ids

            chain = await verify_audit_chain(seed_session)
            assert chain.valid is True
            assert chain.broken_entry_id is None

        fake_matrix = FakeContinuwuityServer()
        mailer = _RecordingMailer()

        async def _override_pg_db() -> AsyncIterator[AsyncSession]:
            async with session_factory() as session:
                yield session

        async def _override_matrix() -> AsyncIterator[MatrixAppserviceClient]:
            async with MatrixAppserviceClient(
                homeserver_url=HOMESERVER_URL,
                as_token=AS_TOKEN,
                server_name=SERVER_NAME,
                transport=fake_matrix.transport(),
            ) as client:
                yield client

        app.dependency_overrides[get_db_session] = _override_pg_db
        app.dependency_overrides[get_matrix_client] = _override_matrix
        app.dependency_overrides[get_mailer] = lambda: mailer
        app.dependency_overrides[get_settings] = lambda: pg_settings

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            wk_resp = await client.get("/.well-known/vereinsdraht.json")
            assert wk_resp.status_code == 200
            assert wk_resp.json()["club_name"] == "TSV Musterstadt"

            verify_resp = await client.post(
                "/api/v1/auth/magic-link/verify",
                json={"token": idempotent_res.admin_magic_link_token},
            )
            assert verify_resp.status_code == 200
            admin_token = verify_resp.json()["access_token"]

            audit_resp = await client.get(
                "/api/v1/audit-logs/verify",
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            assert audit_resp.status_code == 200
            assert audit_resp.json()["valid"] is True
            assert audit_resp.json()["broken_entry_id"] is None
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(saved_overrides)
        await engine.dispose()


def test_phase1_live_postgres_seed_and_e2e() -> None:
    """Verify deterministic seeding and wired app against live PostgreSQL when available."""
    asyncio.run(_run_phase1_live_postgres_seed_and_e2e())
