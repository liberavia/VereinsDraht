"""Version 1 API endpoints for onboarding invite activation and Matrix membership sync."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings, get_settings
from app.db.session import get_db_session
from app.matrix.client import MatrixAppserviceClient, MatrixClientError
from app.matrix.membership_sync import (
    get_matrix_client,
    provision_matrix_user,
    sync_member_rooms,
)
from app.models.audit_log import ActorType
from app.models.auth_token import TokenType
from app.models.member import Member, MemberDivision, MemberStatus
from app.schemas.onboarding import MemberDetailResponse
from app.security.audit import append_audit_log
from app.security.auth import issue_mobile_session_pair
from app.security.rbac import AuthenticatedMember, require_board_or_admin
from app.security.tokens import lookup_valid_token, revoke_token
from app.services.onboarding import actor_type_for_authenticated, member_to_detail_response

router = APIRouter(prefix="/onboarding", tags=["onboarding"])


class OnboardingActivateRequest(BaseModel):
    """Payload containing a personal onboarding invite QR token."""

    token: str = Field(min_length=1, max_length=512)
    device_name: str | None = Field(default=None, max_length=120)

    @field_validator("token")
    @classmethod
    def validate_token(cls, value: str) -> str:
        """Trim surrounding whitespace and reject blank tokens."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("token must not be blank")
        return stripped


class OnboardingActivateResponse(BaseModel):
    """Response returned after activating a personal invite token and provisioning Matrix."""

    access_token: str
    token_type: str = "bearer"
    expires_at: datetime
    refresh_token: str
    refresh_expires_at: datetime
    device_id: str
    matrix_user_id: str
    matrix_homeserver_url: str
    matrix_access_token: str
    matrix_device_id: str
    joined_rooms: list[str]
    power_level_updates: dict[str, int]
    member: MemberDetailResponse


class MatrixSyncResponse(BaseModel):
    """Response summarizing Matrix room synchronization for a member."""

    matrix_user_id: str
    joined_rooms: list[str]
    kicked_rooms: list[str]
    power_level_updates: dict[str, int]


async def _load_member_with_divisions(
    session: AsyncSession,
    member_id: uuid.UUID,
) -> Member | None:
    """Fetch a member along with eagerly loaded division memberships."""
    stmt = (
        select(Member)
        .options(selectinload(Member.division_memberships).selectinload(MemberDivision.division))
        .where(Member.id == member_id)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


@router.post(
    "/activate",
    status_code=status.HTTP_200_OK,
    response_model=OnboardingActivateResponse,
)
async def activate_onboarding_invite(
    payload: OnboardingActivateRequest,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    matrix_client: Annotated[MatrixAppserviceClient, Depends(get_matrix_client)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> OnboardingActivateResponse:
    """Exchange a personal INVITE_QR token for a Matrix account, room memberships, and session."""
    token_record = await lookup_valid_token(
        session,
        raw_token=payload.token,
        expected_type=TokenType.INVITE_QR,
        consume=False,
        lock_for_update=True,
    )
    metadata = dict(token_record.metadata_json or {}) if token_record is not None else {}
    if (
        token_record is None
        or token_record.member_id is None
        or metadata.get("kind") == "division_join_qr"
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid, expired, or non-personal invite token",
        )

    member = await _load_member_with_divisions(session, token_record.member_id)
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid, expired, or non-personal invite token",
        )
    if member.status != MemberStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Member account is not active",
        )

    try:
        await revoke_token(session, token_record)
        await provision_matrix_user(
            matrix_client,
            session,
            member,
            actor_id=str(member.id),
            actor_type=ActorType.USER,
        )
        report = await sync_member_rooms(
            matrix_client,
            session,
            member,
            club_name=settings.club_name,
            actor_id=str(member.id),
            actor_type=ActorType.USER,
        )
        localpart = report.matrix_user_id.removeprefix("@").split(":", 1)[0]
        device_label = (
            payload.device_name.strip()
            if isinstance(payload.device_name, str) and payload.device_name.strip()
            else "VereinsDraht App"
        )
        matrix_login = await matrix_client.login_as_user(
            localpart,
            initial_device_display_name=device_label,
        )
    except MatrixClientError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Matrix provisioning failed ({exc.errcode or exc.status_code})",
        ) from exc

    pair = await issue_mobile_session_pair(
        session,
        member=member,
        device_name=payload.device_name,
        auth_method="invite_qr_activate",
        extra_metadata={
            "invite_token_id": str(token_record.id),
            "matrix_device_id": matrix_login.device_id,
        },
    )

    await append_audit_log(
        session,
        actor_id=str(member.id),
        actor_type=ActorType.USER,
        action="onboarding.activated",
        target_resource=f"member:{member.id}",
        metadata_diff={
            "matrix_user_id": report.matrix_user_id,
            "matrix_device_id": matrix_login.device_id,
            "joined_rooms": list(report.joined_rooms),
            "device_id": pair.device_id,
        },
    )
    await session.commit()

    reloaded = await _load_member_with_divisions(session, member.id)
    response.headers["Cache-Control"] = "no-store"
    return OnboardingActivateResponse(
        access_token=pair.access_token,
        token_type="bearer",
        expires_at=pair.access_expires_at,
        refresh_token=pair.refresh_token,
        refresh_expires_at=pair.refresh_expires_at,
        device_id=pair.device_id,
        matrix_user_id=report.matrix_user_id,
        matrix_homeserver_url=matrix_client.homeserver_url,
        matrix_access_token=matrix_login.access_token,
        matrix_device_id=matrix_login.device_id,
        joined_rooms=report.joined_rooms,
        power_level_updates=report.power_level_updates,
        member=member_to_detail_response(reloaded or member),
    )


@router.post(
    "/sync/{member_id}",
    status_code=status.HTTP_200_OK,
    response_model=MatrixSyncResponse,
)
async def sync_member_matrix_rooms(
    member_id: uuid.UUID,
    current: Annotated[AuthenticatedMember, Depends(require_board_or_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    matrix_client: Annotated[MatrixAppserviceClient, Depends(get_matrix_client)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> MatrixSyncResponse:
    """Re-synchronize Matrix room memberships and power levels for an active member."""
    member = await _load_member_with_divisions(session, member_id)
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Member not found",
        )
    if member.status != MemberStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only active members can be synced to Matrix",
        )

    try:
        report = await sync_member_rooms(
            matrix_client,
            session,
            member,
            club_name=settings.club_name,
            actor_id=str(current.member.id),
            actor_type=actor_type_for_authenticated(current),
        )
    except MatrixClientError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Matrix room sync failed ({exc.errcode or exc.status_code})",
        ) from exc

    await session.commit()
    return MatrixSyncResponse(
        matrix_user_id=report.matrix_user_id,
        joined_rooms=report.joined_rooms,
        kicked_rooms=report.kicked_rooms,
        power_level_updates=report.power_level_updates,
    )
