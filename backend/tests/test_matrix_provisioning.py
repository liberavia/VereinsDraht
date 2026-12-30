"""Tests for Matrix Application Service client and Space/Room provisioning."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote

import httpx
import pytest

from app.matrix import (
    POWER_LEVEL_BOARD,
    POWER_LEVEL_BOT,
    POWER_LEVEL_COACH,
    POWER_LEVEL_MEMBER,
    MatrixAppserviceClient,
    MatrixClientError,
    club_root_space_alias,
    division_announcements_alias,
    division_space_alias,
    division_team_chat_alias,
    ensure_club_structure,
    ensure_division_rooms,
    facility_room_alias,
)
from app.models.division import Division

SERVER_NAME = "verein.localhost"
HOMESERVER_URL = "http://continuwuity.test:8008"
AS_TOKEN = "super-secret-as-token-do-not-leak"


@dataclass
class RecordedRequest:
    """Single HTTP request captured by the fake Continuwuity server."""

    method: str
    path: str
    headers: dict[str, str]
    params: dict[str, str]
    body: dict[str, Any] | None


@dataclass
class FakeRoom:
    """In-memory representation of a Matrix room or space."""

    room_id: str
    name: str
    alias: str | None
    topic: str | None
    preset: str
    visibility: str
    creation_content: dict[str, Any]
    initial_state: list[dict[str, Any]]
    state: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    invited: list[str] = field(default_factory=list)
    members: list[str] = field(default_factory=list)
    kicked: list[tuple[str, str]] = field(default_factory=list)


class FakeContinuwuityServer:
    """Stateful fake Continuwuity homeserver backed by httpx.MockTransport."""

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
        self.create_room_calls = 0
        self.state_put_calls = 0
        self.force_error_with_token_leak: tuple[int, str] | None = None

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

        auth_header = request.headers.get("authorization")
        if auth_header != f"Bearer {self.expected_as_token}":
            return self._json_response(
                401,
                {
                    "errcode": "M_UNKNOWN_TOKEN",
                    "error": f"Invalid token provided: {auth_header}",
                },
            )

        if self.force_error_with_token_leak is not None:
            status_code, errcode = self.force_error_with_token_leak
            return self._json_response(
                status_code,
                {
                    "errcode": errcode,
                    "error": f"Upstream failed while using {self.expected_as_token}",
                },
            )

        if "user_id" not in request.url.params:
            return self._json_response(
                400,
                {
                    "errcode": "M_MISSING_PARAM",
                    "error": "Missing user_id query parameter",
                },
            )

        path = request.url.path
        method = request.method

        if method == "POST" and path == "/_matrix/client/v3/register":
            return self._handle_register(parsed_body or {})

        profile_match = re.fullmatch(
            r"/_matrix/client/v3/profile/([^/]+)/displayname",
            path,
        )
        if method == "PUT" and profile_match:
            user_id = unquote(profile_match.group(1))
            return self._handle_set_displayname(user_id, parsed_body or {})

        alias_match = re.fullmatch(r"/_matrix/client/v3/directory/room/([^/]+)", path)
        if method == "GET" and alias_match:
            room_alias = unquote(alias_match.group(1))
            room_id = self.aliases.get(room_alias)
            if room_id is None:
                return self._json_response(
                    404,
                    {"errcode": "M_NOT_FOUND", "error": "Room alias not found"},
                )
            return self._json_response(
                200,
                {"room_id": room_id, "servers": [self.server_name]},
            )

        if method == "POST" and path == "/_matrix/client/v3/createRoom":
            return self._handle_create_room(
                parsed_body or {},
                acting_user_id=request.url.params["user_id"],
            )

        state_match = re.fullmatch(
            r"/_matrix/client/v3/rooms/([^/]+)/state/([^/]+)/(.*)",
            path,
        )
        if state_match:
            room_id = unquote(state_match.group(1))
            event_type = unquote(state_match.group(2))
            state_key = unquote(state_match.group(3))
            if method == "PUT":
                return self._handle_put_state(room_id, event_type, state_key, parsed_body or {})
            if method == "GET":
                return self._handle_get_state(room_id, event_type, state_key)

        action_match = re.fullmatch(
            r"/_matrix/client/v3/rooms/([^/]+)/(invite|join|kick)",
            path,
        )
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

    def _handle_set_displayname(
        self,
        user_id: str,
        body: dict[str, Any],
    ) -> httpx.Response:
        if user_id not in self.users:
            return self._json_response(
                404,
                {"errcode": "M_NOT_FOUND", "error": "User not found"},
            )
        self.users[user_id]["displayname"] = body.get("displayname")
        return self._json_response(200, {})

    def _handle_create_room(
        self,
        body: dict[str, Any],
        *,
        acting_user_id: str,
    ) -> httpx.Response:
        self.create_room_calls += 1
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
        initial_state = list(body.get("initial_state") or [])
        state: dict[tuple[str, str], dict[str, Any]] = {}

        for event in initial_state:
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
            topic=body.get("topic"),
            preset=str(body.get("preset", "private_chat")),
            visibility=str(body.get("visibility", "private")),
            creation_content=dict(body.get("creation_content") or {}),
            initial_state=initial_state,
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
        self.state_put_calls += 1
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
            room.invited.append(str(body["user_id"]))
            return self._json_response(200, {})
        if action == "join":
            if acting_user_id not in room.members:
                room.members.append(acting_user_id)
            return self._json_response(200, {"room_id": room_id})
        if action == "kick":
            target = str(body["user_id"])
            room.kicked.append((target, str(body.get("reason", ""))))
            if target in room.members:
                room.members.remove(target)
            return self._json_response(200, {})
        return self._json_response(400, {"errcode": "M_UNKNOWN", "error": "Unsupported action"})


def _make_client(server: FakeContinuwuityServer) -> MatrixAppserviceClient:
    return MatrixAppserviceClient(
        homeserver_url=HOMESERVER_URL,
        as_token=AS_TOKEN,
        server_name=SERVER_NAME,
        transport=server.transport(),
    )


async def test_ensure_club_structure_creates_root_space_and_tls_only_facility_room() -> None:
    server = FakeContinuwuityServer()

    async with _make_client(server) as client:
        structure = await ensure_club_structure(client, club_name="TSV Musterstadt")

    assert structure.root_space_id == server.aliases[club_root_space_alias(SERVER_NAME)]
    assert structure.facility_room_id == server.aliases[facility_room_alias(SERVER_NAME)]

    root_space = server.rooms[structure.root_space_id]
    assert root_space.creation_content == {"type": "m.space"}
    assert root_space.name == "TSV Musterstadt"
    assert root_space.state[("m.space.child", structure.facility_room_id)] == {
        "via": [SERVER_NAME]
    }

    facility_room = server.rooms[structure.facility_room_id]
    assert ("m.room.encryption", "") not in facility_room.state
    assert all(ev.get("type") != "m.room.encryption" for ev in facility_room.initial_state)

    assert len(server.requests) > 0
    for req in server.requests:
        assert req.headers["authorization"] == f"Bearer {AS_TOKEN}"
        assert req.params["user_id"] == f"@vereinsdraht_bot:{SERVER_NAME}"


async def test_provisioning_is_idempotent_with_zero_duplicate_rooms() -> None:
    server = FakeContinuwuityServer()

    async with _make_client(server) as client:
        club_first = await ensure_club_structure(client, club_name="TSV Musterstadt")
        div_first = await ensure_division_rooms(
            client,
            root_space_id=club_first.root_space_id,
            division_slug="fussball",
            division_name="Fußball",
        )

        rooms_after_first = len(server.rooms)
        create_calls_after_first = server.create_room_calls
        state_puts_after_first = server.state_put_calls

        club_second = await ensure_club_structure(client, club_name="TSV Musterstadt")
        div_second = await ensure_division_rooms(
            client,
            root_space_id=club_second.root_space_id,
            division_slug="fussball",
            division_name="Fußball",
        )

    assert club_second == club_first
    assert div_second == div_first
    assert len(server.rooms) == rooms_after_first == 5
    assert server.create_room_calls == create_calls_after_first == 5
    assert server.state_put_calls == state_puts_after_first == 4


async def test_division_announcements_power_levels_and_team_chat_e2ee() -> None:
    server = FakeContinuwuityServer()

    async with _make_client(server) as client:
        club = await ensure_club_structure(client, club_name="TSV Musterstadt")
        rooms = await ensure_division_rooms(
            client,
            root_space_id=club.root_space_id,
            division_slug="handball",
            division_name="Handball",
        )
        bot_user_id = client.bot_user_id

    # Verify sub-space hierarchy
    root_space = server.rooms[club.root_space_id]
    div_space = server.rooms[rooms.space_id]
    assert div_space.creation_content == {"type": "m.space"}
    assert root_space.state[("m.space.child", rooms.space_id)] == {"via": [SERVER_NAME]}
    assert div_space.state[("m.space.child", rooms.announcements_room_id)] == {
        "via": [SERVER_NAME]
    }
    assert div_space.state[("m.space.child", rooms.team_chat_room_id)] == {
        "via": [SERVER_NAME]
    }

    # Verify #ankündigungen power levels & TLS-only (no E2EE)
    announcements = server.rooms[rooms.announcements_room_id]
    assert ("m.room.encryption", "") not in announcements.state
    power_levels = announcements.state[("m.room.power_levels", "")]
    assert power_levels["events_default"] == POWER_LEVEL_COACH == 50
    assert power_levels["users_default"] == POWER_LEVEL_MEMBER == 0
    assert power_levels["state_default"] == POWER_LEVEL_COACH == 50
    assert power_levels["invite"] == POWER_LEVEL_COACH == 50
    assert power_levels["kick"] == POWER_LEVEL_COACH == 50
    assert power_levels["ban"] == POWER_LEVEL_BOARD == 75
    assert power_levels["redact"] == POWER_LEVEL_COACH == 50
    assert power_levels["users"][bot_user_id] == POWER_LEVEL_BOT == 100

    # Verify #team-chat has Megolm E2EE enabled
    team_chat = server.rooms[rooms.team_chat_room_id]
    assert team_chat.state[("m.room.encryption", "")] == {
        "algorithm": "m.megolm.v1.aes-sha2",
    }


async def test_ensure_division_rooms_updates_division_orm_fields() -> None:
    server = FakeContinuwuityServer()
    division = Division(slug="turnen", name="Turnen")

    async with _make_client(server) as client:
        club = await ensure_club_structure(client, club_name="TSV Musterstadt")
        rooms = await ensure_division_rooms(
            client,
            root_space_id=club.root_space_id,
            division_slug=division.slug,
            division_name=division.name,
            division=division,
        )

    assert division.matrix_space_id == rooms.space_id
    assert division.announcements_room_id == rooms.announcements_room_id
    assert division.team_chat_room_id == rooms.team_chat_room_id


async def test_register_user_handles_m_user_in_use_idempotently() -> None:
    server = FakeContinuwuityServer()

    async with _make_client(server) as client:
        first_uid = await client.register_user("vd_alice", display_name="Alice Muster")
        second_uid = await client.register_user("vd_alice", display_name="Alice Aktualisiert")

    assert first_uid == f"@vd_alice:{SERVER_NAME}"
    assert second_uid == f"@vd_alice:{SERVER_NAME}"
    assert server.users[first_uid]["displayname"] == "Alice Aktualisiert"

    profile_requests = [
        req for req in server.requests if req.path.endswith("/displayname")
    ]
    assert len(profile_requests) == 2
    assert all(req.params["user_id"] == first_uid for req in profile_requests)


async def test_non_2xx_raises_matrix_client_error_without_leaking_as_token() -> None:
    server = FakeContinuwuityServer()
    server.force_error_with_token_leak = (500, "M_UNKNOWN")

    async with _make_client(server) as client:
        with pytest.raises(MatrixClientError) as exc_info:
            await client.resolve_room_alias(club_root_space_alias(SERVER_NAME))

    err = exc_info.value
    assert err.status_code == 500
    assert err.errcode == "M_UNKNOWN"
    assert AS_TOKEN not in err.message
    assert AS_TOKEN not in str(err)
    assert "[REDACTED]" in err.message

    # Also verify auth errors with wrong token do not leak the configured client token
    bad_token = "wrong-secret-token-xyz"
    bad_client = MatrixAppserviceClient(
        homeserver_url=HOMESERVER_URL,
        as_token=bad_token,
        server_name=SERVER_NAME,
        transport=server.transport(),
    )
    async with bad_client:
        with pytest.raises(MatrixClientError) as auth_exc_info:
            await bad_client.register_user("vd_bob")

    auth_err = auth_exc_info.value
    assert auth_err.status_code == 401
    assert auth_err.errcode == "M_UNKNOWN_TOKEN"
    assert bad_token not in auth_err.message
    assert bad_token not in str(auth_err)


async def test_membership_and_power_level_operations() -> None:
    server = FakeContinuwuityServer()

    async with _make_client(server) as client:
        club = await ensure_club_structure(client, club_name="TSV Musterstadt")
        rooms = await ensure_division_rooms(
            client,
            root_space_id=club.root_space_id,
            division_slug="tennis",
            division_name="Tennis",
        )
        coach_uid = await client.register_user("vd_coach", display_name="Trainerin")

        await client.invite_user(rooms.announcements_room_id, coach_uid)
        await client.join_room(rooms.announcements_room_id, as_user_id=coach_uid)
        await client.set_user_power_level(
            rooms.announcements_room_id,
            coach_uid,
            POWER_LEVEL_COACH,
        )
        await client.kick_user(
            rooms.announcements_room_id,
            coach_uid,
            reason="Abteilung verlassen",
        )

    room = server.rooms[rooms.announcements_room_id]
    assert coach_uid in room.invited
    assert coach_uid not in room.members
    assert (coach_uid, "Abteilung verlassen") in room.kicked
    power_levels = room.state[("m.room.power_levels", "")]
    assert power_levels["users"][coach_uid] == POWER_LEVEL_COACH
    assert power_levels["users"][f"@vereinsdraht_bot:{SERVER_NAME}"] == POWER_LEVEL_BOT
    assert power_levels["events_default"] == POWER_LEVEL_COACH


def test_aliases_match_appservice_registration_namespace() -> None:
    namespace_regex = re.compile(r"^#vd_.*:verein\.localhost$")
    aliases = [
        club_root_space_alias(SERVER_NAME),
        facility_room_alias(SERVER_NAME),
        division_space_alias("fussball", SERVER_NAME),
        division_announcements_alias("fussball", SERVER_NAME),
        division_team_chat_alias("fussball", SERVER_NAME),
    ]
    for alias in aliases:
        assert namespace_regex.fullmatch(alias), f"Alias {alias!r} outside AS namespace"
