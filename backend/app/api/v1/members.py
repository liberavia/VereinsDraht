"""Version 1 API endpoints for member CRUD, personal invites, and deactivation."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi import status as http_status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings, get_settings
from app.db.session import get_db_session
from app.matrix.client import MatrixClientError
from app.models.division import Division, DivisionRole
from app.models.member import Member, MemberDivision, MemberStatus
from app.schemas.onboarding import (
    MemberDeactivateRequest,
    MemberDeactivateResponse,
    MemberDetailResponse,
    MemberDirectCreateRequest,
    MemberDivisionAssignment,
    MemberInviteRequest,
    MemberInviteResponse,
    MemberReactivateRequest,
    MemberReactivateResponse,
    MemberUpdateRequest,
)
from app.security.audit import append_audit_log
from app.security.rbac import (
    DIVISION_MANAGEMENT_ROLES,
    AuthenticatedMember,
    get_current_member,
    require_board_or_admin,
)
from app.services.mailer import MailerProtocol, get_mailer
from app.services.onboarding import (
    OffboardHook,
    ReactivateHook,
    actor_type_for_authenticated,
    create_personal_invite,
    deactivate_member,
    get_offboard_hook,
    get_reactivate_hook,
    member_to_detail_response,
    reactivate_member,
)

router = APIRouter(prefix="/members", tags=["members"])
logger = logging.getLogger(__name__)


def _is_admin_or_board(current: AuthenticatedMember) -> bool:
    """Return True if the actor has club-wide admin or board permissions."""
    return current.member.is_system_admin or current.is_board_anywhere()


def _managed_division_ids(current: AuthenticatedMember) -> set[uuid.UUID]:
    """Return the set of division IDs where the actor holds DIVISION_HEAD or COACH."""
    return current.division_ids_with_roles(DIVISION_MANAGEMENT_ROLES)


def _head_division_ids(current: AuthenticatedMember) -> set[uuid.UUID]:
    """Return the set of division IDs where the actor holds the DIVISION_HEAD role."""
    return current.division_ids_with_roles({DivisionRole.DIVISION_HEAD})


async def require_member_manager(
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
) -> AuthenticatedMember:
    """Allow admins, board, division heads, or coaches; reject regular members with 403."""
    if _is_admin_or_board(current) or _managed_division_ids(current):
        return current
    raise HTTPException(
        status_code=http_status.HTTP_403_FORBIDDEN,
        detail="Board, division head, system administrator, or coach privileges required",
    )


def _ensure_division_manager_target_access(current: AuthenticatedMember, member: Member) -> None:
    """Ensure a division head/coach only operates on members in their managed divisions."""
    if _is_admin_or_board(current):
        return
    managed_ids = _managed_division_ids(current)
    member_division_ids = {membership.division_id for membership in member.division_memberships}
    if not (member_division_ids & managed_ids):
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions for this member",
        )


def _ensure_division_manager_assignments(
    current: AuthenticatedMember,
    assignments: list[MemberDivisionAssignment],
    *,
    existing_member: Member | None = None,
) -> None:
    """Enforce division-head/coach scope and prevent role escalation on assignments."""
    if _is_admin_or_board(current):
        return

    managed_ids = _managed_division_ids(current)
    head_ids = _head_division_ids(current)

    if existing_member is not None:
        existing_foreign = {
            membership.division_id: membership.role
            for membership in existing_member.division_memberships
            if membership.division_id not in managed_ids
        }
        submitted_foreign = {
            item.division_id: item.role
            for item in assignments
            if item.division_id not in managed_ids
        }
        if submitted_foreign != existing_foreign:
            raise HTTPException(
                status_code=http_status.HTTP_403_FORBIDDEN,
                detail="Cannot alter memberships in divisions you do not manage",
            )
    else:
        if any(item.division_id not in managed_ids for item in assignments):
            raise HTTPException(
                status_code=http_status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions to assign members to this division",
            )

    managed_assignments = [item for item in assignments if item.division_id in managed_ids]
    if existing_member is None and not managed_assignments:
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail="Division heads and coaches must assign at least one managed division",
        )
    if not assignments:
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail="Division heads and coaches must keep at least one division assignment",
        )

    for item in managed_assignments:
        if item.division_id in head_ids:
            if item.role not in {DivisionRole.MEMBER, DivisionRole.COACH}:
                raise HTTPException(
                    status_code=http_status.HTTP_403_FORBIDDEN,
                    detail="Division heads may only assign member or coach roles",
                )
        elif item.role != DivisionRole.MEMBER:
            raise HTTPException(
                status_code=http_status.HTTP_403_FORBIDDEN,
                detail="Coaches may only assign the member role",
            )


async def _load_divisions_map(
    session: AsyncSession,
    division_ids: list[uuid.UUID],
) -> dict[uuid.UUID, Division]:
    """Load requested divisions and raise HTTP 404 if any ID does not exist."""
    if not division_ids:
        return {}
    unique_ids = list(dict.fromkeys(division_ids))
    stmt = select(Division).where(Division.id.in_(unique_ids))
    divisions = (await session.execute(stmt)).scalars().all()
    by_id = {division.id: division for division in divisions}
    missing = [str(division_id) for division_id in unique_ids if division_id not in by_id]
    if missing:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail=f"Division not found: {', '.join(missing)}",
        )
    return by_id


async def _load_member_with_divisions(
    session: AsyncSession,
    member_id: uuid.UUID,
) -> Member | None:
    """Fetch a member with eagerly loaded division memberships."""
    stmt = (
        select(Member)
        .options(selectinload(Member.division_memberships).selectinload(MemberDivision.division))
        .where(Member.id == member_id)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def _ensure_unique_member_fields(
    session: AsyncSession,
    *,
    email: str | None,
    external_id: str | None,
    exclude_member_id: uuid.UUID | None = None,
) -> None:
    """Reject duplicate email or external_id values with HTTP 409."""
    if email is not None:
        email_stmt = select(Member).where(Member.email == email)
        if exclude_member_id is not None:
            email_stmt = email_stmt.where(Member.id != exclude_member_id)
        if (await session.execute(email_stmt)).scalar_one_or_none() is not None:
            raise HTTPException(
                status_code=http_status.HTTP_409_CONFLICT,
                detail="A member with this email already exists",
            )

    if external_id is not None:
        ext_stmt = select(Member).where(Member.external_id == external_id)
        if exclude_member_id is not None:
            ext_stmt = ext_stmt.where(Member.id != exclude_member_id)
        if (await session.execute(ext_stmt)).scalar_one_or_none() is not None:
            raise HTTPException(
                status_code=http_status.HTTP_409_CONFLICT,
                detail="A member with this external_id already exists",
            )


@router.get("", response_model=list[MemberDetailResponse])
async def list_members(
    current: Annotated[AuthenticatedMember, Depends(require_member_manager)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    division_id: Annotated[uuid.UUID | None, Query()] = None,
    status: Annotated[MemberStatus | None, Query()] = None,
    search: Annotated[str | None, Query()] = None,
) -> list[MemberDetailResponse]:
    """List club members filtered by division, status, search query, and actor RBAC scope."""
    stmt = (
        select(Member)
        .options(selectinload(Member.division_memberships).selectinload(MemberDivision.division))
        .order_by(Member.display_name.asc(), Member.id.asc())
    )

    if _is_admin_or_board(current):
        if division_id is not None:
            stmt = stmt.where(
                Member.division_memberships.any(MemberDivision.division_id == division_id)
            )
    else:
        managed_ids = _managed_division_ids(current)
        if division_id is not None:
            if division_id not in managed_ids:
                raise HTTPException(
                    status_code=http_status.HTTP_403_FORBIDDEN,
                    detail="Insufficient permissions for the requested division",
                )
            stmt = stmt.where(
                Member.division_memberships.any(MemberDivision.division_id == division_id)
            )
        else:
            stmt = stmt.where(
                Member.division_memberships.any(MemberDivision.division_id.in_(managed_ids))
            )

    if status is not None:
        stmt = stmt.where(Member.status == status)

    if search is not None and search.strip():
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Member.display_name.ilike(pattern),
                Member.email.ilike(pattern),
            )
        )

    members = (await session.execute(stmt)).scalars().all()
    return [member_to_detail_response(member) for member in members]


@router.post(
    "",
    status_code=http_status.HTTP_201_CREATED,
    response_model=MemberDetailResponse,
)
async def create_member(
    payload: MemberDirectCreateRequest,
    current: Annotated[AuthenticatedMember, Depends(require_member_manager)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MemberDetailResponse:
    """Directly create a club member with division assignments and audit logging."""
    _ensure_division_manager_assignments(current, payload.divisions)
    divisions_by_id = await _load_divisions_map(
        session,
        [assignment.division_id for assignment in payload.divisions],
    )
    await _ensure_unique_member_fields(
        session,
        email=payload.email,
        external_id=payload.external_id,
    )

    member = Member(
        display_name=payload.display_name,
        email=payload.email,
        external_id=payload.external_id,
        is_system_admin=False,
        status=payload.status,
    )
    member.division_memberships = [
        MemberDivision(
            division_id=assignment.division_id,
            role=assignment.role,
            division=divisions_by_id[assignment.division_id],
        )
        for assignment in payload.divisions
    ]
    session.add(member)

    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail="Member conflicts with an existing record",
        ) from exc

    await append_audit_log(
        session,
        actor_id=str(current.member.id),
        actor_type=actor_type_for_authenticated(current),
        action="member.created",
        target_resource=f"member:{member.id}",
        metadata_diff={
            "display_name": member.display_name,
            "email": member.email,
            "external_id": member.external_id,
            "status": member.status.value,
            "divisions": [
                {
                    "division_id": str(assignment.division_id),
                    "role": assignment.role.value,
                }
                for assignment in payload.divisions
            ],
        },
    )
    await session.commit()
    reloaded = await _load_member_with_divisions(session, member.id)
    return member_to_detail_response(reloaded or member)


@router.patch(
    "/{member_id}",
    status_code=http_status.HTTP_200_OK,
    response_model=MemberDetailResponse,
)
async def update_member(
    member_id: uuid.UUID,
    payload: MemberUpdateRequest,
    current: Annotated[AuthenticatedMember, Depends(require_member_manager)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sync_hook: Annotated[ReactivateHook, Depends(get_reactivate_hook)],
) -> MemberDetailResponse:
    """Update a club member's profile or division assignments with RBAC and audit diff."""
    member = await _load_member_with_divisions(session, member_id)
    if member is None:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail="Member not found",
        )

    _ensure_division_manager_target_access(current, member)
    if not _is_admin_or_board(current):
        head_ids = _head_division_ids(current)
        target_is_privileged = member.is_system_admin or any(
            m.role in {DivisionRole.BOARD, DivisionRole.DIVISION_HEAD}
            for m in member.division_memberships
        )
        target_is_unmanaged_coach = any(
            m.role == DivisionRole.COACH and m.division_id not in head_ids
            for m in member.division_memberships
        )
        if target_is_privileged or target_is_unmanaged_coach:
            raise HTTPException(
                status_code=http_status.HTTP_403_FORBIDDEN,
                detail="Insufficient role hierarchy to modify this member account",
            )
    if payload.status in (MemberStatus.SUSPENDED, MemberStatus.LEFT):
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail=(
                "Use POST /api/v1/members/{member_id}/deactivate "
                "to suspend or offboard a member"
            ),
        )
    if payload.divisions is not None:
        _ensure_division_manager_assignments(
            current,
            payload.divisions,
            existing_member=member,
        )

    email_to_check = (
        payload.email if payload.email is not None and payload.email != member.email else None
    )
    ext_to_check = (
        payload.external_id
        if "external_id" in payload.model_fields_set
        and payload.external_id is not None
        and payload.external_id != member.external_id
        else None
    )
    await _ensure_unique_member_fields(
        session,
        email=email_to_check,
        external_id=ext_to_check,
        exclude_member_id=member.id,
    )

    divisions_by_id: dict[uuid.UUID, Division] = {}
    if payload.divisions is not None:
        divisions_by_id = await _load_divisions_map(
            session,
            [assignment.division_id for assignment in payload.divisions],
        )

    diff: dict[str, dict[str, Any]] = {}
    if payload.display_name is not None and payload.display_name != member.display_name:
        diff["display_name"] = {"before": member.display_name, "after": payload.display_name}
        member.display_name = payload.display_name

    if payload.email is not None and payload.email != member.email:
        diff["email"] = {"before": member.email, "after": payload.email}
        member.email = payload.email

    if "external_id" in payload.model_fields_set and payload.external_id != member.external_id:
        diff["external_id"] = {"before": member.external_id, "after": payload.external_id}
        member.external_id = payload.external_id

    if payload.status is not None and payload.status != member.status:
        diff["status"] = {"before": member.status.value, "after": payload.status.value}
        member.status = payload.status

    if payload.divisions is not None:
        before_divisions = [
            {"division_id": str(m.division_id), "role": m.role.value}
            for m in sorted(member.division_memberships, key=lambda item: str(item.division_id))
        ]
        after_divisions = [
            {"division_id": str(d.division_id), "role": d.role.value}
            for d in sorted(payload.divisions, key=lambda item: str(item.division_id))
        ]
        target_roles = {
            assignment.division_id: assignment.role for assignment in payload.divisions
        }
        existing_by_div: dict[uuid.UUID, MemberDivision] = {}
        for membership in list(member.division_memberships):
            if membership.division_id in target_roles:
                membership.role = target_roles[membership.division_id]
                existing_by_div[membership.division_id] = membership
            else:
                member.division_memberships.remove(membership)

        await session.flush()

        for assignment in payload.divisions:
            if assignment.division_id not in existing_by_div:
                member.division_memberships.append(
                    MemberDivision(
                        member_id=member.id,
                        division_id=assignment.division_id,
                        role=assignment.role,
                        division=divisions_by_id[assignment.division_id],
                    )
                )

        if before_divisions != after_divisions:
            diff["divisions"] = {"before": before_divisions, "after": after_divisions}

    if diff:
        member.updated_at = datetime.now(UTC)

    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail="Member update conflicts with an existing record",
        ) from exc

    await append_audit_log(
        session,
        actor_id=str(current.member.id),
        actor_type=actor_type_for_authenticated(current),
        action="member.updated",
        target_resource=f"member:{member.id}",
        metadata_diff=diff,
    )
    await session.commit()
    reloaded = await _load_member_with_divisions(session, member.id)
    effective_member = reloaded or member

    if (
        "divisions" in diff
        and effective_member.status == MemberStatus.ACTIVE
        and effective_member.matrix_user_id
    ):
        try:
            await sync_hook(effective_member)
            await session.commit()
        except (MatrixClientError, httpx.HTTPError) as exc:
            logger.warning(
                "Matrix room/power-level sync failed after member %s update: %s",
                effective_member.id,
                exc,
            )

    return member_to_detail_response(effective_member)


@router.post(
    "/{member_id}/invite",
    status_code=http_status.HTTP_201_CREATED,
    response_model=MemberInviteResponse,
)
async def invite_member(
    member_id: uuid.UUID,
    current: Annotated[AuthenticatedMember, Depends(require_member_manager)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    mailer: Annotated[MailerProtocol, Depends(get_mailer)],
    settings: Annotated[Settings, Depends(get_settings)],
    payload: MemberInviteRequest | None = None,
) -> MemberInviteResponse:
    """Issue a personal 7-day onboarding QR token and optionally email the join link."""
    member = await _load_member_with_divisions(session, member_id)
    if member is None:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail="Member not found",
        )

    _ensure_division_manager_target_access(current, member)
    effective_payload = payload or MemberInviteRequest()

    invite = await create_personal_invite(
        session,
        mailer,
        member=member,
        actor=current,
        settings=settings,
        send_email=effective_payload.send_email,
    )
    await session.commit()
    return invite


@router.post(
    "/{member_id}/deactivate",
    status_code=http_status.HTTP_200_OK,
    response_model=MemberDeactivateResponse,
)
async def deactivate_member_endpoint(
    member_id: uuid.UUID,
    current: Annotated[AuthenticatedMember, Depends(require_board_or_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    offboard_hook: Annotated[OffboardHook, Depends(get_offboard_hook)],
    payload: MemberDeactivateRequest | None = None,
) -> MemberDeactivateResponse:
    """Suspend or mark a member as left, revoke active tokens, and run offboarding hook."""
    member = await _load_member_with_divisions(session, member_id)
    if member is None:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail="Member not found",
        )

    effective_payload = payload or MemberDeactivateRequest()
    updated_member, revoked_count = await deactivate_member(
        session,
        member=member,
        target_status=effective_payload.status,
        actor=current,
        reason=effective_payload.reason,
        offboard_hook=offboard_hook,
    )
    await session.commit()
    reloaded = await _load_member_with_divisions(session, updated_member.id)
    return MemberDeactivateResponse(
        member=member_to_detail_response(reloaded or updated_member),
        revoked_tokens_count=revoked_count,
    )


@router.post(
    "/{member_id}/reactivate",
    status_code=http_status.HTTP_200_OK,
    response_model=MemberReactivateResponse,
)
async def reactivate_member_endpoint(
    member_id: uuid.UUID,
    current: Annotated[AuthenticatedMember, Depends(require_board_or_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    reactivate_hook: Annotated[ReactivateHook, Depends(get_reactivate_hook)],
    payload: MemberReactivateRequest | None = None,
) -> MemberReactivateResponse:
    """Reactivate a SUSPENDED or LEFT member back to ACTIVE and re-sync Matrix rooms."""
    member = await _load_member_with_divisions(session, member_id)
    if member is None:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail="Member not found",
        )

    effective_payload = payload or MemberReactivateRequest()
    try:
        updated_member, matrix_synced, matrix_sync_warning = await reactivate_member(
            session,
            member=member,
            actor=current,
            reason=effective_payload.reason,
            reactivate_hook=reactivate_hook,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    await session.commit()
    reloaded = await _load_member_with_divisions(session, updated_member.id)
    return MemberReactivateResponse(
        member=member_to_detail_response(reloaded or updated_member),
        matrix_synced=matrix_synced,
        matrix_sync_warning=matrix_sync_warning,
    )
