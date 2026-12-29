"""Passwordless authentication flows: Magic-Link, QR-Login, and session logout."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import urlencode

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings
from app.models.audit_log import ActorType
from app.models.auth_token import AuthToken, TokenType
from app.models.member import Member, MemberDivision, MemberStatus
from app.security.audit import append_audit_log
from app.security.tokens import (
    create_auth_token,
    hash_token,
    lookup_valid_token,
    revoke_token,
    verify_token_hash,
)
from app.services.mailer import MailerProtocol

MAGIC_LINK_TTL = timedelta(minutes=15)
SESSION_TTL = timedelta(days=7)
QR_LOGIN_TTL = timedelta(minutes=5)


class AuthError(Exception):
    """Domain error raised for rejected authentication operations."""

    def __init__(self, detail: str, *, status_code: int = 401) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class QrLoginStartResult:
    """Result returned when initiating a QR-code login challenge."""

    challenge_id: str
    qr_token: str
    qr_payload: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class QrLoginStatusResult:
    """Result returned when polling the status of a QR-code login challenge."""

    status: Literal["pending", "approved", "expired"]
    access_token: str | None = None
    token_type: str = "bearer"
    expires_at: datetime | None = None


def _normalize_utc(value: datetime) -> datetime:
    """Convert any datetime to a timezone-aware UTC datetime."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _is_postgresql_session(session: AsyncSession) -> bool:
    """Return True if the session is bound to a PostgreSQL dialect."""
    bind = getattr(session, "bind", None)
    if bind is None and hasattr(session, "get_bind"):
        try:
            bind = session.get_bind()
        except Exception:
            bind = None
    dialect = getattr(bind, "dialect", None)
    return getattr(dialect, "name", None) == "postgresql"


def _actor_type_for_member(member: Member) -> ActorType:
    """Return ADMIN for system admins and USER for regular club members."""
    return ActorType.ADMIN if member.is_system_admin else ActorType.USER


def build_magic_link_url(settings: Settings, raw_token: str) -> str:
    """Construct the Admin-UI magic-link callback URL sent to the member."""
    query = urlencode({"token": raw_token})
    return f"{settings.effective_admin_ui_url}/auth/callback?{query}"


def build_qr_login_payload(raw_qr_token: str) -> str:
    """Construct the deep-link payload encoded in a QR login code."""
    return f"vereinsdraht://qr-login?token={raw_qr_token}"


async def request_magic_link(
    session: AsyncSession,
    mailer: MailerProtocol,
    *,
    email: str,
    settings: Settings,
) -> bool:
    """Create and email a single-use magic link if an active member matches the email.

    Returns ``False`` silently for unknown or non-active accounts to avoid enumeration.
    """
    normalized_email = email.strip().lower()
    stmt = select(Member).where(Member.email == normalized_email)
    result = await session.execute(stmt)
    member = result.scalar_one_or_none()

    if member is None or member.status != MemberStatus.ACTIVE:
        return False

    raw_token, token_record = await create_auth_token(
        session,
        token_type=TokenType.MAGIC_LINK,
        expires_in=MAGIC_LINK_TTL,
        member_id=member.id,
        metadata={"email": member.email},
    )

    magic_url = build_magic_link_url(settings, raw_token)
    subject = f"Dein Login-Link für {settings.club_name}"
    body_text = (
        f"Hallo {member.display_name},\n\n"
        f"nutze den folgenden einmaligen Link, um dich bei {settings.club_name} anzumelden:\n\n"
        f"{magic_url}\n\n"
        "Der Link ist 15 Minuten gültig und kann nur einmal verwendet werden.\n"
        "Falls du diese Anmeldung nicht angefordert hast, kannst du diese E-Mail ignorieren.\n"
    )
    await mailer.send_email(
        to_email=member.email,
        subject=subject,
        body_text=body_text,
    )

    await append_audit_log(
        session,
        actor_id=str(member.id),
        actor_type=_actor_type_for_member(member),
        action="auth.magic_link.requested",
        target_resource=f"member:{member.id}",
        metadata_diff={
            "token_id": str(token_record.id),
            "expires_at": token_record.expires_at.isoformat(),
        },
    )
    await session.commit()
    return True


async def verify_magic_link(
    session: AsyncSession,
    *,
    raw_token: str,
) -> tuple[str, Member]:
    """Consume a single-use magic-link token and issue a new session token."""
    magic_token = await lookup_valid_token(
        session,
        raw_token=raw_token,
        expected_type=TokenType.MAGIC_LINK,
        consume=True,
    )
    if magic_token is None or magic_token.member_id is None:
        raise AuthError("Invalid or expired magic-link token")

    member_stmt = (
        select(Member)
        .options(selectinload(Member.division_memberships).selectinload(MemberDivision.division))
        .where(Member.id == magic_token.member_id)
    )
    member_result = await session.execute(member_stmt)
    member = member_result.scalar_one_or_none()

    if member is None or member.status != MemberStatus.ACTIVE:
        await session.commit()
        raise AuthError("Member account is not active")

    session_raw_token, session_record = await create_auth_token(
        session,
        token_type=TokenType.SESSION,
        expires_in=SESSION_TTL,
        member_id=member.id,
        metadata={"auth_method": "magic_link"},
    )

    await append_audit_log(
        session,
        actor_id=str(member.id),
        actor_type=_actor_type_for_member(member),
        action="auth.login.magic_link",
        target_resource=f"member:{member.id}",
        metadata_diff={
            "magic_token_id": str(magic_token.id),
            "session_token_id": str(session_record.id),
        },
    )
    await session.commit()
    return session_raw_token, member


async def start_qr_login(
    session: AsyncSession,
    *,
    settings: Settings,
) -> QrLoginStartResult:
    """Create a pending QR-code login challenge."""
    challenge_id = str(uuid.uuid4())
    raw_qr_token, qr_record = await create_auth_token(
        session,
        token_type=TokenType.QR_LOGIN,
        expires_in=QR_LOGIN_TTL,
        member_id=None,
        metadata={
            "status": "pending",
            "challenge_id": challenge_id,
            "club_domain": settings.club_domain,
        },
    )
    await session.commit()
    return QrLoginStartResult(
        challenge_id=challenge_id,
        qr_token=raw_qr_token,
        qr_payload=build_qr_login_payload(raw_qr_token),
        expires_at=_normalize_utc(qr_record.expires_at),
    )


async def approve_qr_login(
    session: AsyncSession,
    *,
    raw_qr_token: str,
    approving_member: Member,
) -> None:
    """Approve a pending QR login challenge from an already-authenticated active member."""
    if approving_member.status != MemberStatus.ACTIVE:
        raise AuthError("Approving member account is not active")

    qr_record = await lookup_valid_token(
        session,
        raw_token=raw_qr_token,
        expected_type=TokenType.QR_LOGIN,
        consume=False,
        lock_for_update=True,
    )
    if qr_record is None:
        raise AuthError("Invalid or expired QR login token")

    current_metadata = dict(qr_record.metadata_json or {})
    if current_metadata.get("status") != "pending":
        raise AuthError("QR login token is no longer pending")

    session_raw_token, session_record = await create_auth_token(
        session,
        token_type=TokenType.SESSION,
        expires_in=SESSION_TTL,
        member_id=approving_member.id,
        metadata={
            "auth_method": "qr_login",
            "challenge_id": current_metadata.get("challenge_id"),
        },
    )

    updated_metadata = {
        **current_metadata,
        "status": "approved",
        "approved_member_id": str(approving_member.id),
        "session_token": session_raw_token,
        "session_expires_at": session_record.expires_at.isoformat(),
    }
    qr_record.member_id = approving_member.id
    qr_record.metadata_json = updated_metadata
    await session.flush()

    await append_audit_log(
        session,
        actor_id=str(approving_member.id),
        actor_type=_actor_type_for_member(approving_member),
        action="auth.login.qr_approved",
        target_resource=f"member:{approving_member.id}",
        metadata_diff={
            "qr_token_id": str(qr_record.id),
            "challenge_id": current_metadata.get("challenge_id"),
            "session_token_id": str(session_record.id),
        },
    )
    await session.commit()


async def poll_qr_login(
    session: AsyncSession,
    *,
    raw_qr_token: str,
) -> QrLoginStatusResult:
    """Poll the status of a QR login challenge, claiming the session token at most once."""
    if not raw_qr_token:
        return QrLoginStatusResult(status="expired")

    token_hash = hash_token(raw_qr_token)
    stmt = select(AuthToken).where(
        AuthToken.token_hash == token_hash,
        AuthToken.token_type == TokenType.QR_LOGIN,
    )
    if _is_postgresql_session(session):
        stmt = stmt.with_for_update()

    result = await session.execute(stmt)
    qr_record = result.scalar_one_or_none()
    if qr_record is None or not verify_token_hash(raw_qr_token, qr_record.token_hash):
        return QrLoginStatusResult(status="expired")

    now = datetime.now(UTC)
    expires_at = _normalize_utc(qr_record.expires_at)
    if qr_record.revoked_at is not None or expires_at <= now:
        return QrLoginStatusResult(status="expired")

    metadata = dict(qr_record.metadata_json or {})
    qr_status = metadata.get("status")

    if qr_status == "pending":
        return QrLoginStatusResult(status="pending", expires_at=expires_at)

    if qr_status == "approved":
        session_token = metadata.pop("session_token", None)
        if not isinstance(session_token, str) or not session_token:
            qr_record.revoked_at = now
            await session.commit()
            return QrLoginStatusResult(status="expired")

        session_expires_raw = metadata.get("session_expires_at")
        session_expires_at = (
            datetime.fromisoformat(session_expires_raw)
            if isinstance(session_expires_raw, str)
            else None
        )

        metadata["claimed_at"] = now.isoformat()
        qr_record.metadata_json = metadata
        qr_record.revoked_at = now
        await session.commit()

        return QrLoginStatusResult(
            status="approved",
            access_token=session_token,
            token_type="bearer",
            expires_at=session_expires_at,
        )

    return QrLoginStatusResult(status="expired")


async def logout_session(
    session: AsyncSession,
    *,
    raw_session_token: str,
    member: Member,
) -> None:
    """Revoke the current session token and append an audit log entry."""
    token_record = await lookup_valid_token(
        session,
        raw_token=raw_session_token,
        expected_type=TokenType.SESSION,
        consume=False,
    )
    if token_record is not None and token_record.member_id == member.id:
        await revoke_token(session, token_record)

    await append_audit_log(
        session,
        actor_id=str(member.id),
        actor_type=_actor_type_for_member(member),
        action="auth.logout",
        target_resource=f"member:{member.id}",
        metadata_diff={
            "session_token_id": str(token_record.id) if token_record is not None else None,
        },
    )
    await session.commit()
