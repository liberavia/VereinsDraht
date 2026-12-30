"""Matrix user provisioning, role-based room synchronization, and immediate offboarding."""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings, get_settings
from app.matrix.client import MatrixAppserviceClient, MatrixClientError
from app.matrix.provisioning import (
    POWER_LEVEL_BOARD,
    POWER_LEVEL_COACH,
    POWER_LEVEL_DIVISION_HEAD,
    POWER_LEVEL_MEMBER,
    club_root_space_alias,
    ensure_club_structure,
    ensure_division_rooms,
    facility_room_alias,
)
from app.models.audit_log import ActorType
from app.models.division import Division, DivisionRole
from app.models.member import Member, MemberDivision
from app.security.audit import append_audit_log
from app.security.tokens import revoke_all_member_tokens

logger = logging.getLogger(__name__)

_UMLAUT_TRANSLATION = str.maketrans(
    {
        "ä": "ae",
        "ö": "oe",
        "ü": "ue",
        "ß": "ss",
    }
)
_MAX_SLUG_LENGTH = 36


@dataclass(frozen=True, slots=True)
class MatrixSyncReport:
    """Summary of Matrix room joins, kicks, and power-level updates for a member."""

    matrix_user_id: str
    joined_rooms: list[str]
    kicked_rooms: list[str]
    power_level_updates: dict[str, int]


@dataclass(frozen=True, slots=True)
class MatrixOffboardReport:
    """Summary of Matrix room kicks and token revocations during member offboarding."""

    matrix_user_id: str | None
    kicked_rooms: list[str]
    skipped_rooms: list[str]
    revoked_tokens_count: int


def build_matrix_localpart(member: Member) -> str:
    """Build a deterministic, namespace-compliant Matrix localpart starting with ``vd_``."""
    if member.id is None:
        raise ValueError("Member must have an assigned UUID before building a Matrix localpart")

    lowered = member.display_name.strip().lower().translate(_UMLAUT_TRANSLATION)
    ascii_only = unicodedata.normalize("NFKD", lowered).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_only).strip("_")[:_MAX_SLUG_LENGTH].strip("_")
    suffix = member.id.hex[:8]
    if slug:
        return f"vd_{slug}_{suffix}"
    return f"vd_member_{suffix}"


def role_to_power_level(role: DivisionRole, *, is_system_admin: bool = False) -> int:
    """Map a division role and system-admin flag to a Matrix room power level."""
    if is_system_admin or role == DivisionRole.BOARD:
        return POWER_LEVEL_BOARD
    if role == DivisionRole.DIVISION_HEAD:
        return POWER_LEVEL_DIVISION_HEAD
    if role == DivisionRole.COACH:
        return POWER_LEVEL_COACH
    return POWER_LEVEL_MEMBER


async def get_matrix_client(
    settings: Annotated[Settings, Depends(get_settings)],
) -> AsyncIterator[MatrixAppserviceClient]:
    """FastAPI dependency yielding a configured Matrix Application Service client."""
    async with MatrixAppserviceClient(
        homeserver_url=settings.continuwuity_url,
        as_token=settings.appservice_as_token,
        server_name=settings.continuwuity_server_name,
    ) as client:
        yield client


def _extract_localpart(matrix_user_id: str) -> str | None:
    """Extract the localpart from a full Matrix user ID (``@localpart:server``)."""
    trimmed = matrix_user_id.strip()
    if not trimmed:
        return None
    if trimmed.startswith("@") and ":" in trimmed:
        localpart = trimmed[1:].split(":", 1)[0].strip()
        return localpart or None
    return None


async def _ensure_member_divisions_loaded(
    session: AsyncSession,
    member: Member,
) -> list[MemberDivision]:
    """Ensure ``member.division_memberships`` and their ``Division`` objects are loaded."""
    state = sa_inspect(member)
    if "division_memberships" in state.unloaded:
        stmt = (
            select(Member)
            .options(selectinload(Member.division_memberships).selectinload(MemberDivision.division))
            .where(Member.id == member.id)
        )
        loaded = (await session.execute(stmt)).scalar_one_or_none()
        if loaded is not None:
            member = loaded

    memberships = list(member.division_memberships)
    missing_division_ids = [
        membership.division_id
        for membership in memberships
        if "division" in sa_inspect(membership).unloaded or membership.division is None
    ]
    if missing_division_ids:
        div_stmt = select(Division).where(Division.id.in_(missing_division_ids))
        divisions_by_id = {
            division.id: division for division in (await session.execute(div_stmt)).scalars().all()
        }
        for membership in memberships:
            if membership.division_id in divisions_by_id:
                membership.division = divisions_by_id[membership.division_id]

    return memberships


async def _invite_and_join(
    client: MatrixAppserviceClient,
    room_id: str,
    user_id: str,
) -> None:
    """Invite a virtual user to a room (tolerating already-joined 403) and join as that user."""
    try:
        await client.invite_user(room_id, user_id)
    except MatrixClientError as exc:
        is_already_joined = (
            exc.status_code == 403
            and exc.errcode in (None, "M_FORBIDDEN")
            and "already" in exc.message.lower()
        )
        if not is_already_joined:
            raise

    await client.join_room(room_id, as_user_id=user_id)


def _is_skippable_kick_error(exc: MatrixClientError) -> bool:
    """Return True if a kick failure indicates the room or membership does not exist."""
    return exc.status_code in (403, 404) and exc.errcode in (None, "M_NOT_FOUND", "M_FORBIDDEN")


async def _kick_if_present(
    client: MatrixAppserviceClient,
    room_id: str,
    user_id: str,
    *,
    reason: str,
) -> bool:
    """Kick a user from a room, returning False if they are not in the room (403/404)."""
    try:
        await client.kick_user(room_id, user_id, reason=reason)
        return True
    except MatrixClientError as exc:
        if _is_skippable_kick_error(exc):
            return False
        raise


async def provision_matrix_user(
    client: MatrixAppserviceClient,
    session: AsyncSession,
    member: Member,
    *,
    actor_id: str,
    actor_type: ActorType = ActorType.SYSTEM,
) -> str:
    """Idempotently register a Matrix virtual user for ``member``, persist it, and audit-log it."""
    localpart = (
        _extract_localpart(member.matrix_user_id) if member.matrix_user_id else None
    ) or build_matrix_localpart(member)

    user_id = await client.register_user(localpart, display_name=member.display_name)
    member.matrix_user_id = user_id
    await session.flush()

    await append_audit_log(
        session,
        actor_id=actor_id,
        actor_type=actor_type,
        action="matrix.user_provisioned",
        target_resource=f"member:{member.id}",
        metadata_diff={"matrix_user_id": user_id},
    )
    return user_id


async def sync_member_rooms(
    client: MatrixAppserviceClient,
    session: AsyncSession,
    member: Member,
    *,
    club_name: str,
    actor_id: str,
    actor_type: ActorType = ActorType.SYSTEM,
) -> MatrixSyncReport:
    """Synchronize a member's Matrix room memberships and power levels with DB roles."""
    memberships = await _ensure_member_divisions_loaded(session, member)

    if member.matrix_user_id:
        user_id = member.matrix_user_id
    else:
        user_id = await provision_matrix_user(
            client,
            session,
            member,
            actor_id=actor_id,
            actor_type=actor_type,
        )

    club_structure = await ensure_club_structure(client, club_name=club_name)

    joined_rooms: list[str] = []
    kicked_rooms: list[str] = []
    power_level_updates: dict[str, int] = {}
    desired_rooms: set[str] = set()

    async def _join_room(room_id: str) -> None:
        desired_rooms.add(room_id)
        await _invite_and_join(client, room_id, user_id)
        if room_id not in joined_rooms:
            joined_rooms.append(room_id)

    await _join_room(club_structure.root_space_id)

    is_admin_or_board = member.is_system_admin or any(
        membership.role == DivisionRole.BOARD for membership in memberships
    )
    is_division_head_anywhere = any(
        membership.role == DivisionRole.DIVISION_HEAD for membership in memberships
    )
    is_coach_anywhere = any(membership.role == DivisionRole.COACH for membership in memberships)

    if is_admin_or_board or is_division_head_anywhere or is_coach_anywhere:
        if is_admin_or_board:
            facility_level = POWER_LEVEL_BOARD
        elif is_division_head_anywhere:
            facility_level = POWER_LEVEL_DIVISION_HEAD
        else:
            facility_level = POWER_LEVEL_COACH
        await _join_room(club_structure.facility_room_id)
        await client.set_user_power_level(
            club_structure.facility_room_id,
            user_id,
            facility_level,
        )
        power_level_updates[club_structure.facility_room_id] = facility_level

    ordered_memberships = sorted(
        memberships,
        key=lambda item: (
            item.division.slug if item.division is not None else str(item.division_id)
        ),
    )

    for membership in ordered_memberships:
        division = membership.division
        if division is None:
            continue

        if (
            division.matrix_space_id
            and division.announcements_room_id
            and division.team_chat_room_id
        ):
            space_id = division.matrix_space_id
            announcements_room_id = division.announcements_room_id
            team_chat_room_id = division.team_chat_room_id
        else:
            rooms = await ensure_division_rooms(
                client,
                root_space_id=club_structure.root_space_id,
                division_slug=division.slug,
                division_name=division.name,
                division=division,
            )
            await session.flush()
            space_id = rooms.space_id
            announcements_room_id = rooms.announcements_room_id
            team_chat_room_id = rooms.team_chat_room_id

        level = role_to_power_level(
            membership.role,
            is_system_admin=member.is_system_admin,
        )

        for room_id in (space_id, announcements_room_id, team_chat_room_id):
            await _join_room(room_id)
            await client.set_user_power_level(room_id, user_id, level)
            power_level_updates[room_id] = level

    current_division_ids = {membership.division_id for membership in memberships}
    all_divisions = list(
        (await session.execute(select(Division).order_by(Division.slug.asc()))).scalars().all()
    )

    rooms_to_kick: list[str] = []
    seen_kick_candidates: set[str] = set()

    def _enqueue_kick(room_id: str | None) -> None:
        if room_id and room_id not in desired_rooms and room_id not in seen_kick_candidates:
            seen_kick_candidates.add(room_id)
            rooms_to_kick.append(room_id)

    for division in all_divisions:
        if division.id in current_division_ids:
            continue
        _enqueue_kick(division.team_chat_room_id)
        _enqueue_kick(division.announcements_room_id)
        _enqueue_kick(division.matrix_space_id)

    if not (is_admin_or_board or is_coach_anywhere):
        _enqueue_kick(club_structure.facility_room_id)

    for room_id in rooms_to_kick:
        if await _kick_if_present(
            client,
            room_id,
            user_id,
            reason="Mitgliedschaft aktualisiert",
        ):
            kicked_rooms.append(room_id)

    await append_audit_log(
        session,
        actor_id=actor_id,
        actor_type=actor_type,
        action="matrix.rooms_synced",
        target_resource=f"member:{member.id}",
        metadata_diff={
            "matrix_user_id": user_id,
            "joined_rooms": list(joined_rooms),
            "kicked_rooms": list(kicked_rooms),
            "power_level_updates": dict(power_level_updates),
        },
    )

    return MatrixSyncReport(
        matrix_user_id=user_id,
        joined_rooms=joined_rooms,
        kicked_rooms=kicked_rooms,
        power_level_updates=power_level_updates,
    )


async def offboard_member_matrix(
    client: MatrixAppserviceClient,
    session: AsyncSession,
    member: Member,
    *,
    club_name: str,
    actor_id: str,
    actor_type: ActorType = ActorType.ADMIN,
    reason: str = "offboarded",
    revoke_tokens: bool = True,
) -> MatrixOffboardReport:
    """Immediately revoke member tokens and kick their Matrix account from all rooms and spaces."""
    _ = club_name  # Kept in contract signature for parity with provisioning/sync callers.

    revoked_count = 0
    if revoke_tokens:
        revoked_count = await revoke_all_member_tokens(
            session,
            member.id,
            actor_id=actor_id,
            actor_type=actor_type,
            reason=reason,
        )

    matrix_user_id = member.matrix_user_id
    if not matrix_user_id:
        await append_audit_log(
            session,
            actor_id=actor_id,
            actor_type=actor_type,
            action="matrix.member_offboarded",
            target_resource=f"member:{member.id}",
            metadata_diff={
                "matrix_user_id": None,
                "kicked_rooms": [],
                "skipped_rooms": [],
                "revoked_tokens_count": revoked_count,
                "reason": reason,
            },
        )
        return MatrixOffboardReport(
            matrix_user_id=None,
            kicked_rooms=[],
            skipped_rooms=[],
            revoked_tokens_count=revoked_count,
        )

    all_divisions_by_id: dict[object, Division] = {}
    db_divisions = list(
        (await session.execute(select(Division).order_by(Division.slug.asc()))).scalars().all()
    )
    for division in db_divisions:
        all_divisions_by_id[division.id] = division

    state = sa_inspect(member)
    if "division_memberships" not in state.unloaded:
        for membership in member.division_memberships:
            if (
                "division" not in sa_inspect(membership).unloaded
                and membership.division is not None
            ):
                all_divisions_by_id.setdefault(membership.division.id, membership.division)

    ordered_divisions = sorted(
        all_divisions_by_id.values(),
        key=lambda item: (item.slug, str(item.id)),
    )

    facility_room_id = await client.resolve_room_alias(facility_room_alias(client.server_name))
    root_space_id = await client.resolve_room_alias(club_root_space_alias(client.server_name))

    # Rooms first so chat/announcement access is revoked immediately; spaces last.
    room_candidates: list[str | None] = []
    for division in ordered_divisions:
        room_candidates.append(division.team_chat_room_id)
        room_candidates.append(division.announcements_room_id)
    room_candidates.append(facility_room_id)
    for division in ordered_divisions:
        room_candidates.append(division.matrix_space_id)
    room_candidates.append(root_space_id)

    target_rooms: list[str] = []
    seen_rooms: set[str] = set()
    for candidate in room_candidates:
        if candidate and candidate not in seen_rooms:
            seen_rooms.add(candidate)
            target_rooms.append(candidate)

    kicked_rooms: list[str] = []
    skipped_rooms: list[str] = []

    for room_id in target_rooms:
        try:
            await client.kick_user(room_id, matrix_user_id, reason=reason)
        except MatrixClientError as exc:
            if _is_skippable_kick_error(exc):
                skipped_rooms.append(room_id)
                continue
            logger.error(
                "Unexpected Matrix error while kicking %s from %s (status=%s, errcode=%s)",
                matrix_user_id,
                room_id,
                exc.status_code,
                exc.errcode,
            )
            raise

        kicked_rooms.append(room_id)
        await append_audit_log(
            session,
            actor_id=actor_id,
            actor_type=actor_type,
            action="matrix.room_kicked",
            target_resource=f"member:{member.id}",
            metadata_diff={
                "matrix_user_id": matrix_user_id,
                "room_id": room_id,
                "reason": reason,
            },
        )

    matrix_sessions_revoked = False
    try:
        await client.logout_all_devices(matrix_user_id)
        matrix_sessions_revoked = True
    except MatrixClientError as exc:
        logger.warning(
            "Best-effort Matrix logout/all failed for %s (status=%s, errcode=%s)",
            matrix_user_id,
            exc.status_code,
            exc.errcode,
        )

    await append_audit_log(
        session,
        actor_id=actor_id,
        actor_type=actor_type,
        action="matrix.member_offboarded",
        target_resource=f"member:{member.id}",
        metadata_diff={
            "matrix_user_id": matrix_user_id,
            "kicked_rooms": list(kicked_rooms),
            "skipped_rooms": list(skipped_rooms),
            "revoked_tokens_count": revoked_count,
            "matrix_sessions_revoked": matrix_sessions_revoked,
            "reason": reason,
        },
    )

    return MatrixOffboardReport(
        matrix_user_id=matrix_user_id,
        kicked_rooms=kicked_rooms,
        skipped_rooms=skipped_rooms,
        revoked_tokens_count=revoked_count,
    )
