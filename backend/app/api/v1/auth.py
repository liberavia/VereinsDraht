"""Version 1 API endpoints for passwordless authentication (Magic-Link, QR-Login, Session)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.session import get_db_session
from app.schemas.auth import (
    AuthMeDivision,
    AuthMeResponse,
    DeviceSessionItem,
    MagicLinkAcceptedResponse,
    MagicLinkRequest,
    MagicLinkVerifyRequest,
    QrLoginApproveRequest,
    QrLoginApproveResponse,
    QrLoginStartResponse,
    QrLoginStatusResponse,
    RefreshTokenRequest,
    RefreshTokenResponse,
    TokenResponse,
)
from app.security.auth import (
    MOBILE_ACCESS_TTL,
    MOBILE_REFRESH_TTL,
    SESSION_TTL,
    AuthError,
    approve_qr_login,
    list_member_device_sessions,
    logout_session,
    poll_qr_login,
    request_magic_link,
    revoke_member_device,
    rotate_refresh_token,
    start_qr_login,
    verify_magic_link,
)
from app.security.rbac import AuthenticatedMember, get_current_member, http_bearer
from app.services.mailer import MailerProtocol, get_mailer

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/magic-link",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=MagicLinkAcceptedResponse,
)
async def create_magic_link(
    payload: MagicLinkRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    mailer: Annotated[MailerProtocol, Depends(get_mailer)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> MagicLinkAcceptedResponse:
    """Request a single-use Magic-Link login email.

    Always returns HTTP 202 to prevent account enumeration.
    """
    await request_magic_link(
        session,
        mailer,
        email=payload.email,
        settings=settings,
    )
    return MagicLinkAcceptedResponse()


@router.post(
    "/magic-link/verify",
    status_code=status.HTTP_200_OK,
    response_model=TokenResponse,
)
async def verify_magic_link_token(
    payload: MagicLinkVerifyRequest,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TokenResponse:
    """Verify and consume a Magic-Link token to obtain a Bearer session token."""
    try:
        access_token, _member = await verify_magic_link(session, raw_token=payload.token)
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    response.headers["Cache-Control"] = "no-store"
    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=int(SESSION_TTL.total_seconds()),
    )


@router.post(
    "/qr/start",
    status_code=status.HTTP_201_CREATED,
    response_model=QrLoginStartResponse,
)
async def start_qr_login_challenge(
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> QrLoginStartResponse:
    """Start a short-lived QR-code login challenge."""
    result = await start_qr_login(session, settings=settings)
    response.headers["Cache-Control"] = "no-store"
    return QrLoginStartResponse(
        challenge_id=result.challenge_id,
        qr_token=result.qr_token,
        qr_payload=result.qr_payload,
        expires_at=result.expires_at,
    )


@router.post(
    "/qr/approve",
    status_code=status.HTTP_200_OK,
    response_model=QrLoginApproveResponse,
)
async def approve_qr_login_challenge(
    payload: QrLoginApproveRequest,
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> QrLoginApproveResponse:
    """Approve a pending QR-code login challenge from an authenticated active session."""
    try:
        await approve_qr_login(
            session,
            raw_qr_token=payload.qr_token,
            approving_member=current.member,
        )
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return QrLoginApproveResponse(status="approved")


@router.get(
    "/qr/status/{qr_token}",
    status_code=status.HTTP_200_OK,
    response_model=QrLoginStatusResponse,
)
async def get_qr_login_status(
    qr_token: str,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> QrLoginStatusResponse:
    """Poll the status of a QR-code login challenge and claim the session token once."""
    result = await poll_qr_login(session, raw_qr_token=qr_token)
    response.headers["Cache-Control"] = "no-store"
    return QrLoginStatusResponse(
        status=result.status,
        access_token=result.access_token,
        token_type=result.token_type if result.access_token is not None else None,
        expires_at=result.expires_at,
    )


@router.post(
    "/refresh",
    status_code=status.HTTP_200_OK,
    response_model=RefreshTokenResponse,
)
async def refresh_mobile_session(
    payload: RefreshTokenRequest,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> RefreshTokenResponse:
    """Atomically rotate a mobile refresh token for a fresh access + refresh pair."""
    try:
        pair, _member = await rotate_refresh_token(
            session,
            raw_refresh_token=payload.refresh_token,
        )
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    response.headers["Cache-Control"] = "no-store"
    return RefreshTokenResponse(
        access_token=pair.access_token,
        token_type="bearer",
        expires_in=int(MOBILE_ACCESS_TTL.total_seconds()),
        expires_at=pair.access_expires_at,
        refresh_token=pair.refresh_token,
        refresh_expires_in=int(MOBILE_REFRESH_TTL.total_seconds()),
        refresh_expires_at=pair.refresh_expires_at,
        device_id=pair.device_id,
    )


@router.get(
    "/devices",
    status_code=status.HTTP_200_OK,
    response_model=list[DeviceSessionItem],
)
async def list_devices(
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[DeviceSessionItem]:
    """List active mobile device sessions belonging to the authenticated member."""
    raw_family = (current.session_token.metadata_json or {}).get("family_id")
    current_family = raw_family if isinstance(raw_family, str) else None
    devices = await list_member_device_sessions(
        session,
        member_id=current.member.id,
        current_family_id=current_family,
    )
    return [
        DeviceSessionItem(
            device_id=item.device_id,
            device_name=item.device_name,
            created_at=item.created_at,
            last_used_at=item.last_used_at,
            expires_at=item.expires_at,
            current=item.current,
        )
        for item in devices
    ]


@router.delete(
    "/devices/{device_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def revoke_device(
    device_id: str,
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """Revoke all active session and refresh tokens for a single mobile device."""
    revoked_count = await revoke_member_device(
        session,
        member=current.member,
        device_id=device_id,
    )
    if revoked_count == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device session not found",
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def logout(
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(http_bearer)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """Revoke the current Bearer session token."""
    raw_token = credentials.credentials if credentials is not None else ""
    await logout_session(session, raw_session_token=raw_token, member=current.member)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/me",
    status_code=status.HTTP_200_OK,
    response_model=AuthMeResponse,
)
async def get_me(
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
) -> AuthMeResponse:
    """Return profile and division role information for the authenticated member."""
    divisions = sorted(
        (
            AuthMeDivision(
                division_id=membership.division_id,
                slug=membership.division.slug,
                name=membership.division.name,
                role=membership.role,
            )
            for membership in current.member.division_memberships
            if membership.division is not None
        ),
        key=lambda item: item.slug,
    )
    return AuthMeResponse(
        id=current.member.id,
        display_name=current.member.display_name,
        email=current.member.email,
        matrix_user_id=current.member.matrix_user_id,
        is_system_admin=current.member.is_system_admin,
        status=current.member.status,
        divisions=divisions,
    )
