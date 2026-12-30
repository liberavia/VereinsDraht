"""Matrix Application Service client and Space/Room provisioning helpers."""

from app.matrix.client import MatrixAppserviceClient, MatrixClientError
from app.matrix.provisioning import (
    POWER_LEVEL_BOARD,
    POWER_LEVEL_BOT,
    POWER_LEVEL_COACH,
    POWER_LEVEL_MEMBER,
    ClubMatrixStructure,
    DivisionMatrixRooms,
    build_announcement_power_levels,
    build_e2ee_initial_state,
    club_root_space_alias,
    division_announcements_alias,
    division_space_alias,
    division_team_chat_alias,
    ensure_club_structure,
    ensure_division_rooms,
    ensure_space_child,
    facility_room_alias,
)

__all__ = [
    "ClubMatrixStructure",
    "DivisionMatrixRooms",
    "MatrixAppserviceClient",
    "MatrixClientError",
    "POWER_LEVEL_BOARD",
    "POWER_LEVEL_BOT",
    "POWER_LEVEL_COACH",
    "POWER_LEVEL_MEMBER",
    "build_announcement_power_levels",
    "build_e2ee_initial_state",
    "club_root_space_alias",
    "division_announcements_alias",
    "division_space_alias",
    "division_team_chat_alias",
    "ensure_club_structure",
    "ensure_division_rooms",
    "ensure_space_child",
    "facility_room_alias",
]
