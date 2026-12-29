"""Onboarding invite generation and member deactivation/offboarding services."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models.audit_log import ActorType
from app.models.auth_token import TokenType
from app.models.member import Member, MemberStatus
from app.schemas.onboarding import (
    MemberDetailResponse,
    MemberDivisionDetail,
    MemberInviteResponse,
)
from app.security.audit import append_audit_log
from app.security.rbac import AuthenticatedMember
from app.security.tokens import create_auth_token, revoke_all_member_tokens
from app.services.mailer import MailerProtocol

INVITE_QR_TTL = timedelta(days=7)

OffboardHook = Callable[[Member], Awaitable[None]]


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


def get_offboard_hook() -> OffboardHook:
    """FastAPI dependency returning the configured member offboarding hook."""
    return noop_offboard_hook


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
        },
    )
    await session.flush()
    return member, revoked_count
