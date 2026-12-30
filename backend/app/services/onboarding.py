"""Onboarding invite generation and member deactivation/offboarding services."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated
from urllib.parse import urlencode

import httpx
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.session import get_db_session
from app.matrix.client import MatrixAppserviceClient, MatrixClientError
from app.matrix.membership_sync import (
    get_matrix_client,
    offboard_member_matrix,
    sync_member_rooms,
)
from app.models.audit_log import ActorType
from app.models.auth_token import TokenType
from app.models.member import Member, MemberStatus
from app.schemas.onboarding import (
    MemberDetailResponse,
    MemberDivisionDetail,
    MemberInviteResponse,
)
from app.security.audit import append_audit_log
from app.security.rbac import AuthenticatedMember, get_current_member
from app.security.tokens import create_auth_token, revoke_all_member_tokens
from app.services.mailer import MailerProtocol
from app.services.push_dispatcher import delete_member_push_subscriptions

INVITE_QR_TTL = timedelta(days=7)

logger = logging.getLogger(__name__)

OffboardHook = Callable[[Member], Awaitable[None]]
ReactivateHook = Callable[[Member], Awaitable[bool]]


def actor_type_for_authenticated(actor: AuthenticatedMember) -> ActorType:
    """Resolve the audit ActorType for an authenticated club actor."""
    if actor.member.is_system_admin or actor.is_board_anywhere():
        return ActorType.ADMIN
    return ActorType.USER


def member_to_detail_response(member: Member) -> MemberDetailResponse:
    """Serialize a Member ORM record and its loaded division memberships."""
    divisions = [
        MemberDivisionDetail(
            division_id=membership.division_id,
            slug=membership.division.slug,
            name=membership.division.name,
            role=membership.role,
        )
        for membership in sorted(
            member.division_memberships,
            key=lambda item: (
                item.division.slug if item.division is not None else str(item.division_id)
            ),
        )
        if membership.division is not None
    ]
    return MemberDetailResponse(
        id=member.id,
        external_id=member.external_id,
        display_name=member.display_name,
        email=member.email,
        matrix_user_id=member.matrix_user_id,
        is_system_admin=member.is_system_admin,
        status=member.status,
        divisions=divisions,
        created_at=member.created_at,
        updated_at=member.updated_at,
    )


async def noop_offboard_hook(_member: Member) -> None:
    """Default async no-op offboarding hook (placeholder for Matrix room removal)."""
    return None


def get_offboard_hook(
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    matrix_client: Annotated[MatrixAppserviceClient, Depends(get_matrix_client)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> OffboardHook:
    """FastAPI dependency returning the Matrix-backed member offboarding hook."""

    async def _matrix_offboard_hook(member: Member) -> None:
        if not member.matrix_user_id:
            return None
        await offboard_member_matrix(
            matrix_client,
            session,
            member,
            club_name=settings.club_name,
            actor_id=str(current.member.id),
            actor_type=actor_type_for_authenticated(current),
            reason=member.status.value,
            revoke_tokens=False,
        )

    return _matrix_offboard_hook


def get_reactivate_hook(
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    matrix_client: Annotated[MatrixAppserviceClient, Depends(get_matrix_client)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ReactivateHook:
    """FastAPI dependency returning the Matrix-backed member reactivation hook."""

    async def _matrix_reactivate_hook(member: Member) -> bool:
        if not member.matrix_user_id:
            return False
        await sync_member_rooms(
            matrix_client,
            session,
            member,
            club_name=settings.club_name,
            actor_id=str(current.member.id),
            actor_type=actor_type_for_authenticated(current),
        )
        return True

    return _matrix_reactivate_hook


def build_personal_join_url(settings: Settings, raw_token: str) -> str:
    """Build the URL-encoded personal onboarding link encoded in invite QR codes."""
    query = urlencode({"server": settings.club_domain, "token": raw_token})
    return f"https://{settings.club_domain}/join?{query}"


async def create_personal_invite(
    session: AsyncSession,
    mailer: MailerProtocol,
    *,
    member: Member,
    actor: AuthenticatedMember,
    settings: Settings,
    send_email: bool = False,
) -> MemberInviteResponse:
    """Create a personal 7-day INVITE_QR token, optionally email it, and append an audit log."""
    raw_token, token_record = await create_auth_token(
        session,
        token_type=TokenType.INVITE_QR,
        expires_in=INVITE_QR_TTL,
        member_id=member.id,
        metadata={"invited_by": str(actor.member.id)},
    )
    join_url = build_personal_join_url(settings, raw_token)

    email_sent = False
    if send_email:
        subject = f"Deine Einladung zu {settings.club_name} (VereinsDraht)"
        body_text = (
            f"Hallo {member.display_name},\n\n"
            f"du wurdest zu {settings.club_name} auf VereinsDraht eingeladen.\n"
            f"Nutze den folgenden persönlichen Einladungslink, um deinen Zugang einzurichten:\n\n"
            f"{join_url}\n\n"
            "Dieser Link ist 7 Tage gültig.\n"
        )
        await mailer.send_email(
            to_email=member.email,
            subject=subject,
            body_text=body_text,
        )
        email_sent = True

    await append_audit_log(
        session,
        actor_id=str(actor.member.id),
        actor_type=actor_type_for_authenticated(actor),
        action="member.invited",
        target_resource=f"member:{member.id}",
        metadata_diff={
            "token_id": str(token_record.id),
            "expires_at": token_record.expires_at.isoformat(),
            "email_sent": email_sent,
        },
    )

    return MemberInviteResponse(
        member_id=member.id,
        invite_token=raw_token,
        join_url=join_url,
        expires_at=token_record.expires_at,
        email_sent=email_sent,
    )


async def deactivate_member(
    session: AsyncSession,
    *,
    member: Member,
    target_status: MemberStatus,
    actor: AuthenticatedMember,
    reason: str | None = None,
    offboard_hook: OffboardHook | None = None,
) -> tuple[Member, int]:
    """Deactivate a member, revoke all tokens, run optional offboard hook, and log audit entry."""
    before_status = member.status.value
    member.status = target_status
    member.updated_at = datetime.now(UTC)

    actor_type = actor_type_for_authenticated(actor)
    revoked_count = await revoke_all_member_tokens(
        session,
        member.id,
        actor_id=str(actor.member.id),
        actor_type=actor_type,
        reason=reason or target_status.value,
    )
    deleted_push_subscriptions = await delete_member_push_subscriptions(session, member.id)

    if offboard_hook is not None:
        await offboard_hook(member)

    await append_audit_log(
        session,
        actor_id=str(actor.member.id),
        actor_type=actor_type,
        action="member.deactivated",
        target_resource=f"member:{member.id}",
        metadata_diff={
            "before_status": before_status,
            "after_status": target_status.value,
            "reason": reason,
            "revoked_tokens_count": revoked_count,
            "deleted_push_subscriptions_count": deleted_push_subscriptions,
        },
    )
    await session.flush()
    return member, revoked_count


async def reactivate_member(
    session: AsyncSession,
    *,
    member: Member,
    actor: AuthenticatedMember,
    reason: str | None = None,
    reactivate_hook: ReactivateHook | None = None,
) -> tuple[Member, bool, str | None]:
    """Reactivate a SUSPENDED/LEFT member, optionally sync Matrix rooms, and log audit entry."""
    if member.status not in (MemberStatus.SUSPENDED, MemberStatus.LEFT):
        raise ValueError(
            f"Cannot reactivate member with status {member.status.value}; "
            "only SUSPENDED or LEFT members can be reactivated"
        )

    before_status = member.status.value
    cleaned_reason = reason.strip() or None if reason is not None else None
    member.status = MemberStatus.ACTIVE
    member.updated_at = datetime.now(UTC)

    matrix_synced = False
    matrix_sync_warning: str | None = None
    if reactivate_hook is not None:
        try:
            matrix_synced = await reactivate_hook(member)
        except (MatrixClientError, httpx.HTTPError) as exc:
            logger.warning(
                "Matrix room sync failed during reactivation of member %s: %s",
                member.id,
                exc,
            )
            matrix_synced = False
            matrix_sync_warning = f"Matrix room sync failed: {exc}"[:300]

    await append_audit_log(
        session,
        actor_id=str(actor.member.id),
        actor_type=actor_type_for_authenticated(actor),
        action="member.reactivated",
        target_resource=f"member:{member.id}",
        metadata_diff={
            "before_status": before_status,
            "after_status": MemberStatus.ACTIVE.value,
            "reason": cleaned_reason,
            "matrix_synced": matrix_synced,
            "matrix_sync_warning": matrix_sync_warning,
        },
    )
    await session.flush()
    return member, matrix_synced, matrix_sync_warning
