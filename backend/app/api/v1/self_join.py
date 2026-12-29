"""Version 1 API endpoints for self-service join QR, 6-digit email OTP, and approval gate."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi import status as http_status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings, get_settings
from app.db.session import get_db_session
from app.models.division import Division, DivisionRole
from app.models.member import Member, MemberDivision, MemberStatus
from app.schemas.member import _normalize_and_validate_email
from app.schemas.onboarding import MemberDetailResponse
from app.security.rbac import (
    DIVISION_MANAGEMENT_ROLES,
    AuthenticatedMember,
    get_current_member,
    require_division_role,
)
from app.services.mailer import MailerProtocol, get_mailer
from app.services.onboarding import member_to_detail_response
from app.services.otp import (
    DEFAULT_JOIN_QR_TTL_HOURS,
    MAX_JOIN_QR_TTL_HOURS,
    SelfJoinError,
    approve_pending_member,
    create_division_join_qr,
    reject_pending_member,
    request_join_otp,
    verify_join_otp,
)

router = APIRouter(tags=["self-join"])


def _strip_non_blank(value: str, field_name: str) -> str:
    """Trim surrounding whitespace and reject blank strings."""
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{field_name} must not be blank")
    return stripped


class DivisionJoinQrCreateRequest(BaseModel):
    """Optional configuration payload for creating a division self-join QR code."""

    ttl_hours: int = Field(
        default=DEFAULT_JOIN_QR_TTL_HOURS,
        ge=1,
        le=MAX_JOIN_QR_TTL_HOURS,
    )
    label: str | None = Field(default=None, max_length=200)


class DivisionJoinQrResponse(BaseModel):
    """Response containing the reusable division self-join QR code and join URL."""

    division_id: uuid.UUID
    join_code: str
    join_url: str
    expires_at: datetime
    label: str | None = None


class JoinOtpRequest(BaseModel):
    """Public request payload to dispatch a 6-digit self-join email OTP."""

    join_code: str = Field(min_length=1, max_length=256)
    email: str = Field(min_length=3, max_length=320)
    display_name: str | None = Field(default=None, max_length=200)

    @field_validator("join_code")
    @classmethod
    def validate_join_code(cls, value: str) -> str:
        """Trim surrounding whitespace and reject blank join codes."""
        return _strip_non_blank(value, "join_code")

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        """Normalize and validate the applicant email address."""
        return _normalize_and_validate_email(value)


class JoinOtpRequestedResponse(BaseModel):
    """Response acknowledging OTP email dispatch without exposing the plaintext code."""

    detail: str = "Verification code sent"
    division_id: uuid.UUID
    expires_at: datetime


class JoinOtpVerifyRequest(BaseModel):
    """Public request payload to verify a 6-digit OTP and submit a join request."""

    join_code: str = Field(min_length=1, max_length=256)
    email: str = Field(min_length=3, max_length=320)
    otp: str = Field(min_length=1, max_length=32)
    display_name: str = Field(min_length=1, max_length=200)

    @field_validator("join_code")
    @classmethod
    def validate_join_code(cls, value: str) -> str:
        """Trim surrounding whitespace and reject blank join codes."""
        return _strip_non_blank(value, "join_code")

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        """Normalize and validate the applicant email address."""
        return _normalize_and_validate_email(value)

    @field_validator("otp")
    @classmethod
    def validate_otp(cls, value: str) -> str:
        """Trim surrounding whitespace and reject blank OTP values."""
        return _strip_non_blank(value, "otp")

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, value: str) -> str:
        """Trim surrounding whitespace and reject blank display names."""
        return _strip_non_blank(value, "display_name")


class MemberApproveRequest(BaseModel):
    """Optional request payload when approving a pending member."""

    send_email: bool = False


class MemberApproveResponse(BaseModel):
    """Response returned after approving a pending member and issuing an onboarding invite."""

    member: MemberDetailResponse
    invite_token: str
    join_url: str
    invite_expires_at: datetime
    email_sent: bool


class MemberRejectRequest(BaseModel):
    """Optional request payload when rejecting a pending member."""

    reason: str | None = Field(default=None, max_length=500)


def _is_admin_or_board(current: AuthenticatedMember) -> bool:
    """Return True if the actor has club-wide admin or board permissions."""
    return current.member.is_system_admin or current.is_board_anywhere()


def _managed_division_ids(current: AuthenticatedMember) -> set[uuid.UUID]:
    """Return the set of division IDs where the actor holds DIVISION_HEAD or COACH."""
    return current.division_ids_with_roles(DIVISION_MANAGEMENT_ROLES)


async def _require_approval_manager(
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


@router.post(
    "/divisions/{division_id}/join-qr",
    status_code=http_status.HTTP_201_CREATED,
    response_model=DivisionJoinQrResponse,
)
async def create_join_qr_endpoint(
    division_id: uuid.UUID,
    response: Response,
    current: Annotated[
        AuthenticatedMember,
        Depends(
            require_division_role(
                {DivisionRole.COACH, DivisionRole.DIVISION_HEAD, DivisionRole.BOARD},
                allow_global_board=True,
            )
        ),
    ],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    payload: DivisionJoinQrCreateRequest | None = None,
) -> DivisionJoinQrResponse:
    """Issue a reusable division self-service join QR code (Coach for division or Board/Admin)."""
    division = await session.get(Division, division_id)
    if division is None:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail="Division not found",
        )

    effective_payload = payload or DivisionJoinQrCreateRequest()
    result = await create_division_join_qr(
        session,
        division=division,
        actor=current,
        settings=settings,
        ttl_hours=effective_payload.ttl_hours,
        label=effective_payload.label,
    )
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return DivisionJoinQrResponse(
        division_id=result.division_id,
        join_code=result.join_code,
        join_url=result.join_url,
        expires_at=result.expires_at,
        label=result.label,
    )


@router.post(
    "/join/request-otp",
    status_code=http_status.HTTP_202_ACCEPTED,
    response_model=JoinOtpRequestedResponse,
)
async def request_join_otp_endpoint(
    payload: JoinOtpRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    mailer: Annotated[MailerProtocol, Depends(get_mailer)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> JoinOtpRequestedResponse:
    """Public endpoint to request a 6-digit email OTP using a valid division join QR code."""
    try:
        result = await request_join_otp(
            session,
            mailer,
            join_code=payload.join_code,
            email=payload.email,
            display_name=payload.display_name,
            settings=settings,
        )
    except SelfJoinError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    await session.commit()
    return JoinOtpRequestedResponse(
        detail="Verification code sent",
        division_id=result.division_id,
        expires_at=result.expires_at,
    )


@router.post(
    "/join/verify-otp",
    status_code=http_status.HTTP_201_CREATED,
    response_model=MemberDetailResponse,
)
async def verify_join_otp_endpoint(
    payload: JoinOtpVerifyRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MemberDetailResponse:
    """Public endpoint to verify a 6-digit email OTP and create a PENDING_APPROVAL member."""
    try:
        member = await verify_join_otp(
            session,
            join_code=payload.join_code,
            email=payload.email,
            otp=payload.otp,
            display_name=payload.display_name,
        )
    except SelfJoinError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    await session.commit()
    reloaded = await _load_member_with_divisions(session, member.id)
    return member_to_detail_response(reloaded or member)


@router.get(
    "/members/pending",
    status_code=http_status.HTTP_200_OK,
    response_model=list[MemberDetailResponse],
)
async def list_pending_members_endpoint(
    current: Annotated[AuthenticatedMember, Depends(_require_approval_manager)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    division_id: Annotated[uuid.UUID | None, Query()] = None,
) -> list[MemberDetailResponse]:
    """List PENDING_APPROVAL members scoped to coached divisions (or all for Board/Admin)."""
    stmt = (
        select(Member)
        .options(selectinload(Member.division_memberships).selectinload(MemberDivision.division))
        .where(Member.status == MemberStatus.PENDING_APPROVAL)
        .order_by(Member.created_at.asc(), Member.id.asc())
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

    members = (await session.execute(stmt)).scalars().all()
    return [member_to_detail_response(member) for member in members]


@router.post(
    "/members/{member_id}/approve",
    status_code=http_status.HTTP_200_OK,
    response_model=MemberApproveResponse,
)
async def approve_pending_member_endpoint(
    member_id: uuid.UUID,
    response: Response,
    current: Annotated[AuthenticatedMember, Depends(_require_approval_manager)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    mailer: Annotated[MailerProtocol, Depends(get_mailer)],
    settings: Annotated[Settings, Depends(get_settings)],
    payload: MemberApproveRequest | None = None,
) -> MemberApproveResponse:
    """Approve a PENDING_APPROVAL member, activate them, and issue a personal invite QR."""
    member = await _load_member_with_divisions(session, member_id)
    if member is None:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail="Member not found",
        )

    _ensure_division_manager_target_access(current, member)
    effective_payload = payload or MemberApproveRequest()

    try:
        updated_member, invite = await approve_pending_member(
            session,
            mailer,
            member=member,
            actor=current,
            settings=settings,
            send_email=effective_payload.send_email,
        )
    except SelfJoinError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    await session.commit()
    reloaded = await _load_member_with_divisions(session, updated_member.id)
    response.headers["Cache-Control"] = "no-store"
    return MemberApproveResponse(
        member=member_to_detail_response(reloaded or updated_member),
        invite_token=invite.invite_token,
        join_url=invite.join_url,
        invite_expires_at=invite.expires_at,
        email_sent=invite.email_sent,
    )


@router.post(
    "/members/{member_id}/reject",
    status_code=http_status.HTTP_200_OK,
    response_model=MemberDetailResponse,
)
async def reject_pending_member_endpoint(
    member_id: uuid.UUID,
    current: Annotated[AuthenticatedMember, Depends(_require_approval_manager)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    payload: MemberRejectRequest | None = None,
) -> MemberDetailResponse:
    """Reject a PENDING_APPROVAL member, set status LEFT, revoke tokens, and audit."""
    member = await _load_member_with_divisions(session, member_id)
    if member is None:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail="Member not found",
        )

    _ensure_division_manager_target_access(current, member)
    effective_payload = payload or MemberRejectRequest()

    try:
        updated_member, _revoked_count = await reject_pending_member(
            session,
            member=member,
            actor=current,
            reason=effective_payload.reason,
        )
    except SelfJoinError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    await session.commit()
    reloaded = await _load_member_with_divisions(session, updated_member.id)
    return member_to_detail_response(reloaded or updated_member)
