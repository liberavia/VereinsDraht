"""Idempotent Matrix Space and Room provisioning for VereinsDraht clubs and divisions."""

from dataclasses import dataclass
from typing import Any

from app.matrix.client import MatrixAppserviceClient
from app.models.division import Division

POWER_LEVEL_MEMBER = 0
POWER_LEVEL_COACH = 50
POWER_LEVEL_DIVISION_HEAD = 65
POWER_LEVEL_BOARD = 75
POWER_LEVEL_BOT = 100


@dataclass(frozen=True, slots=True)
class ClubMatrixStructure:
    """Matrix room IDs for club-wide infrastructure."""

    root_space_id: str
    facility_room_id: str


@dataclass(frozen=True, slots=True)
class DivisionMatrixRooms:
    """Matrix room IDs provisioned for a single club division."""

    space_id: str
    announcements_room_id: str
    team_chat_room_id: str


def club_root_space_alias(server_name: str) -> str:
    """Return the canonical alias for the club root Matrix Space."""
    return f"#vd_verein:{server_name}"


def facility_room_alias(server_name: str) -> str:
    """Return the canonical alias for the facility management reporting room."""
    return f"#vd_hallenwart-meldungen:{server_name}"


def division_space_alias(slug: str, server_name: str) -> str:
    """Return the canonical alias for a division Matrix Sub-Space."""
    return f"#vd_{slug}:{server_name}"


def division_announcements_alias(slug: str, server_name: str) -> str:
    """Return the canonical alias for a division announcements room."""
    return f"#vd_{slug}_ankuendigungen:{server_name}"


def division_team_chat_alias(slug: str, server_name: str) -> str:
    """Return the canonical alias for a division team chat room."""
    return f"#vd_{slug}_team-chat:{server_name}"


def _alias_localpart(room_alias: str) -> str:
    """Extract the alias localpart (without leading '#' and ':server_name')."""
    return room_alias.removeprefix("#").split(":", 1)[0]


def build_announcement_power_levels(bot_user_id: str) -> dict[str, Any]:
    """Build power levels making announcements read-only for regular members."""
    return {
        "events_default": POWER_LEVEL_COACH,
        "users_default": POWER_LEVEL_MEMBER,
        "state_default": POWER_LEVEL_COACH,
        "invite": POWER_LEVEL_COACH,
        "kick": POWER_LEVEL_COACH,
        "ban": POWER_LEVEL_BOARD,
        "redact": POWER_LEVEL_COACH,
        "users": {
            bot_user_id: POWER_LEVEL_BOT,
        },
    }


def build_e2ee_initial_state() -> list[dict[str, Any]]:
    """Build initial state enabling Megolm E2EE on a room."""
    return [
        {
            "type": "m.room.encryption",
            "state_key": "",
            "content": {
                "algorithm": "m.megolm.v1.aes-sha2",
            },
        }
    ]


async def ensure_space_child(
    client: MatrixAppserviceClient,
    parent_space_id: str,
    child_room_id: str,
    server_name: str,
) -> None:
    """Idempotently link a child room or sub-space under a parent Matrix Space."""
    existing = await client.get_state_event(
        parent_space_id,
        "m.space.child",
        child_room_id,
    )
    if existing is not None:
        via = existing.get("via")
        if isinstance(via, list) and server_name in via:
            return

    await client.send_state_event(
        parent_space_id,
        "m.space.child",
        child_room_id,
        {"via": [server_name]},
    )


async def _ensure_room_by_alias(
    client: MatrixAppserviceClient,
    *,
    room_alias: str,
    name: str,
    topic: str | None = None,
    creation_content: dict[str, Any] | None = None,
    initial_state: list[dict[str, Any]] | None = None,
    power_level_content_override: dict[str, Any] | None = None,
) -> str:
    """Resolve an existing room by alias or create it if absent."""
    existing_room_id = await client.resolve_room_alias(room_alias)
    if existing_room_id is not None:
        return existing_room_id

    return await client.create_room(
        name=name,
        room_alias_name=_alias_localpart(room_alias),
        topic=topic,
        creation_content=creation_content,
        initial_state=initial_state,
        power_level_content_override=power_level_content_override,
    )


async def ensure_club_structure(
    client: MatrixAppserviceClient,
    *,
    club_name: str,
) -> ClubMatrixStructure:
    """Idempotently ensure the club root Space and the TLS-only facility room."""
    server_name = client.server_name

    root_space_id = await _ensure_room_by_alias(
        client,
        room_alias=club_root_space_alias(server_name),
        name=club_name,
        creation_content={"type": "m.space"},
    )
    facility_room_id = await _ensure_room_by_alias(
        client,
        room_alias=facility_room_alias(server_name),
        name="Hallenwart-Meldungen",
        topic=f"Schadensmeldungen und Hallenwart-Koordination für {club_name}",
    )

    await ensure_space_child(client, root_space_id, facility_room_id, server_name)

    return ClubMatrixStructure(
        root_space_id=root_space_id,
        facility_room_id=facility_room_id,
    )


async def ensure_division_rooms(
    client: MatrixAppserviceClient,
    *,
    root_space_id: str,
    division_slug: str,
    division_name: str,
    division: Division | None = None,
) -> DivisionMatrixRooms:
    """Idempotently provision Sub-Space, announcements, and E2EE team chat for a division."""
    server_name = client.server_name

    space_id = await _ensure_room_by_alias(
        client,
        room_alias=division_space_alias(division_slug, server_name),
        name=division_name,
        creation_content={"type": "m.space"},
    )
    await ensure_space_child(client, root_space_id, space_id, server_name)

    announcements_room_id = await _ensure_room_by_alias(
        client,
        room_alias=division_announcements_alias(division_slug, server_name),
        name=f"{division_name} – Ankündigungen",
        topic=f"Offizielle Ankündigungen der Abteilung {division_name}",
        power_level_content_override=build_announcement_power_levels(client.bot_user_id),
    )
    await ensure_space_child(client, space_id, announcements_room_id, server_name)

    team_chat_room_id = await _ensure_room_by_alias(
        client,
        room_alias=division_team_chat_alias(division_slug, server_name),
        name=f"{division_name} – Team-Chat",
        topic=f"Team-Chat der Abteilung {division_name}",
        initial_state=build_e2ee_initial_state(),
    )
    await ensure_space_child(client, space_id, team_chat_room_id, server_name)

    if division is not None:
        division.matrix_space_id = space_id
        division.announcements_room_id = announcements_room_id
        division.team_chat_room_id = team_chat_room_id

    return DivisionMatrixRooms(
        space_id=space_id,
        announcements_room_id=announcements_room_id,
        team_chat_room_id=team_chat_room_id,
    )
