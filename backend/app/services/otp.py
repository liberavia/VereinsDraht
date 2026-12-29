"""Self-service division join QR, 6-digit email OTP, and approval gate services."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models.audit_log import ActorType
from app.models.auth_token import AuthToken, TokenType
from app.models.division import Division, DivisionRole
from app.models.member import Member, MemberDivision, MemberStatus
from app.schemas.onboarding import MemberInviteResponse
from app.security.audit import append_audit_log
from app.security.rbac import AuthenticatedMember
from app.security.tokens import (
    _is_postgresql_session,
    _normalize_utc,
    create_auth_token,
    lookup_valid_token,
    revoke_all_member_tokens,
)
from app.services.mailer import MailerProtocol
from app.services.onboarding import actor_type_for_authenticated, create_personal_invite

OTP_LENGTH = 6
OTP_TTL = timedelta(minutes=10)
OTP_MAX_ATTEMPTS = 5
OTP_RATE_LIMIT_WINDOW = timedelta(minutes=15)
OTP_RATE_LIMIT_MAX_REQUESTS = 5
DEFAULT_JOIN_QR_TTL_HOURS = 72
MAX_JOIN_QR_TTL_HOURS = 168

DIVISION_JOIN_QR_KIND = "division_join_qr"
SELF_JOIN_OTP_KIND = "self_join_otp"


class SelfJoinError(Exception):
    """Base domain exception for self-service join, OTP, and approval workflows."""

    def __init__(self, detail: str, *, status_code: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


class InvalidJoinCodeError(SelfJoinError):
    """Raised when a division self-join QR code is invalid, expired, revoked, or wrong kind."""

    def __init__(self, detail: str = "Invalid, expired, or revoked division join code") -> None:
        super().__init__(detail, status_code=400)


class DuplicateMemberEmailError(SelfJoinError):
    """Raised when a member with the normalized email address already exists."""

    def __init__(self, detail: str = "A member with this email already exists") -> None:
        super().__init__(detail, status_code=409)


class OtpRateLimitExceededError(SelfJoinError):
    """Raised when OTP request rate limit for an email address is exceeded."""

    def __init__(
        self,
        detail: str = "Too many verification code requests; please try again later",
    ) -> None:
        super().__init__(detail, status_code=429)


class OtpLockedOutError(SelfJoinError):
    """Raised when an OTP challenge exceeds its maximum allowed verification attempts."""

    def __init__(
        self,
        detail: str = "Maximum OTP verification attempts exceeded; please request a new code",
    ) -> None:
        super().__init__(detail, status_code=429)


class InvalidOtpError(SelfJoinError):
    """Raised when an OTP code is missing, expired, or does not match."""

    def __init__(
        self,
        detail: str = "Invalid or expired OTP code",
        *,
        remaining_attempts: int | None = None,
    ) -> None:
        super().__init__(detail, status_code=400)
        self.remaining_attempts = remaining_attempts


class MemberStatusConflictError(SelfJoinError):
    """Raised when approve/reject is attempted on a member not in PENDING_APPROVAL status."""

    def __init__(self, detail: str = "Member is not pending approval") -> None:
        super().__init__(detail, status_code=409)


@dataclass(frozen=True, slots=True)
class DivisionJoinQrResult:
    """Issued division self-join QR token payload."""

    division_id: uuid.UUID
    join_code: str
    join_url: str
    expires_at: datetime
    label: str | None = None
    token_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class OtpRequestResult:
    """Result returned after issuing and emailing a self-join OTP."""

    division_id: uuid.UUID
    email: str
    expires_at: datetime


def generate_numeric_otp() -> str:
    """Generate a cryptographically secure 6-digit zero-padded numeric OTP string."""
    return f"{secrets.randbelow(10**OTP_LENGTH):0{OTP_LENGTH}d}"


def hash_otp_code(salt: str, otp_code: str) -> str:
    """Return the lowercase SHA-256 hex digest of ``join_otp:{salt}:{otp_code}``."""
    payload = f"join_otp:{salt}:{otp_code}".encode()
    return hashlib.sha256(payload).hexdigest()


def verify_otp_code(salt: str, otp_code: str, expected_hash: str) -> bool:
    """Verify an OTP code against its salted SHA-256 hex digest in constant time."""
    computed = hash_otp_code(salt, otp_code)
    return hmac.compare_digest(computed, expected_hash)


def build_division_join_url(settings: Settings, raw_code: str) -> str:
    """Build the URL encoded inside a division self-service join QR code."""
    query = urlencode({"server": settings.club_domain, "code": raw_code})
    return f"https://{settings.club_domain}/join?{query}"


async def create_division_join_qr(
    session: AsyncSession,
    *,
    division: Division,
    actor: AuthenticatedMember,
    settings: Settings,
    ttl_hours: int = DEFAULT_JOIN_QR_TTL_HOURS,
    label: str | None = None,
) -> DivisionJoinQrResult:
    """Create a reusable division join QR token (member_id=None) and append an audit log."""
    if ttl_hours < 1 or ttl_hours > MAX_JOIN_QR_TTL_HOURS:
        raise ValueError(f"ttl_hours must be between 1 and {MAX_JOIN_QR_TTL_HOURS}")

    cleaned_label = label.strip() if label is not None and label.strip() else None

    raw_token, token_record = await create_auth_token(
        session,
        token_type=TokenType.INVITE_QR,
        expires_in=timedelta(hours=ttl_hours),
        member_id=None,
        metadata={
            "kind": DIVISION_JOIN_QR_KIND,
            "division_id": str(division.id),
            "division_slug": division.slug,
            "issued_by": str(actor.member.id),
            "label": cleaned_label,
        },
    )
    join_url = build_division_join_url(settings, raw_token)

    await append_audit_log(
        session,
        actor_id=str(actor.member.id),
        actor_type=actor_type_for_authenticated(actor),
        action="division.join_qr_created",
        target_resource=f"division:{division.id}",
        metadata_diff={
            "token_id": str(token_record.id),
            "division_slug": division.slug,
            "expires_at": token_record.expires_at.isoformat(),
            "ttl_hours": ttl_hours,
            "label": cleaned_label,
        },
    )

    return DivisionJoinQrResult(
        division_id=division.id,
        join_code=raw_token,
        join_url=join_url,
        expires_at=token_record.expires_at,
        label=cleaned_label,
        token_id=token_record.id,
    )


async def validate_division_join_code(
    session: AsyncSession,
    raw_code: str,
) -> tuple[AuthToken, uuid.UUID] | None:
    """Validate an active division self-join QR code, rejecting personal invites."""
    cleaned_code = raw_code.strip()
    if not cleaned_code:
        return None

    token_record = await lookup_valid_token(
        session,
        raw_token=cleaned_code,
        expected_type=TokenType.INVITE_QR,
        consume=False,
    )
    if token_record is None or token_record.member_id is not None:
        return None

    meta = token_record.metadata_json
    if not isinstance(meta, dict) or meta.get("kind") != DIVISION_JOIN_QR_KIND:
        return None

    raw_division_id = meta.get("division_id")
    if not raw_division_id:
        return None
    try:
        division_id = uuid.UUID(str(raw_division_id))
    except (ValueError, TypeError):
        return None

    return token_record, division_id


async def request_join_otp(
    session: AsyncSession,
    mailer: MailerProtocol,
    *,
    join_code: str,
    email: str,
    display_name: str | None,
    settings: Settings,
) -> OtpRequestResult:
    """Validate join QR, enforce rate limit, issue a 6-digit OTP, email it, and audit."""
    validated = await validate_division_join_code(session, join_code)
    if validated is None:
        raise InvalidJoinCodeError()
    qr_token, division_id = validated

    division = await session.get(Division, division_id)
    if division is None:
        raise InvalidJoinCodeError("Division for join code no longer exists")

    normalized_email = email.strip().lower()
    cleaned_display_name = (
        display_name.strip() if display_name is not None and display_name.strip() else None
    )

    existing_member = (
        await session.execute(select(Member).where(Member.email == normalized_email))
    ).scalar_one_or_none()
    if existing_member is not None:
        raise DuplicateMemberEmailError()

    now = datetime.now(UTC)
    window_start = now - OTP_RATE_LIMIT_WINDOW

    # Enforce DB-backed per-email rate limit over the rolling window.
    rate_stmt = select(AuthToken).where(
        AuthToken.token_type == TokenType.JOIN_OTP,
        AuthToken.created_at >= window_start,
    )
    recent_otps = (await session.execute(rate_stmt)).scalars().all()
    recent_for_email = sum(
        1
        for tok in recent_otps
        if isinstance(tok.metadata_json, dict)
        and tok.metadata_json.get("email") == normalized_email
        and _normalize_utc(tok.created_at) >= window_start
    )
    if recent_for_email >= OTP_RATE_LIMIT_MAX_REQUESTS:
        raise OtpRateLimitExceededError()

    # Revoke any previously active JOIN_OTP for the same (email, division_id).
    active_otp_stmt = select(AuthToken).where(
        AuthToken.token_type == TokenType.JOIN_OTP,
        AuthToken.revoked_at.is_(None),
    )
    if _is_postgresql_session(session):
        active_otp_stmt = active_otp_stmt.with_for_update()

    active_otps = (await session.execute(active_otp_stmt)).scalars().all()
    division_id_str = str(division_id)
    for existing_otp in active_otps:
        meta = existing_otp.metadata_json
        if (
            isinstance(meta, dict)
            and meta.get("kind") == SELF_JOIN_OTP_KIND
            and meta.get("email") == normalized_email
            and meta.get("division_id") == division_id_str
        ):
            existing_otp.revoked_at = now
    await session.flush()

    otp_code = generate_numeric_otp()
    salt = secrets.token_hex(16)
    otp_hash = hash_otp_code(salt, otp_code)
    expires_at = now + OTP_TTL

    otp_record = AuthToken(
        member_id=None,
        token_hash=otp_hash,
        token_type=TokenType.JOIN_OTP,
        expires_at=expires_at,
        metadata_json={
            "kind": SELF_JOIN_OTP_KIND,
            "email": normalized_email,
            "division_id": division_id_str,
            "display_name": cleaned_display_name,
            "salt": salt,
            "attempts": 0,
            "max_attempts": OTP_MAX_ATTEMPTS,
            "join_code_token_id": str(qr_token.id),
        },
        created_at=now,
    )
    session.add(otp_record)
    await session.flush()

    greeting = f"Hallo {cleaned_display_name}," if cleaned_display_name else "Hallo,"
    subject = f"Dein Bestätigungscode für {settings.club_name} (VereinsDraht)"
    body_text = (
        f"{greeting}\n\n"
        f"dein 6-stelliger Bestätigungscode für den Beitritt zur Abteilung "
        f"„{division.name}“ bei {settings.club_name} lautet:\n\n"
        f"{otp_code}\n\n"
        "Dieser Code ist 10 Minuten gültig. Nach erfolgreicher Bestätigung prüft "
        "ein Trainer oder der Vorstand deinen Beitrittsantrag.\n"
    )
    await mailer.send_email(
        to_email=normalized_email,
        subject=subject,
        body_text=body_text,
    )

    await append_audit_log(
        session,
        actor_id=normalized_email,
        actor_type=ActorType.USER,
        action="join.otp_requested",
        target_resource=f"division:{division_id}",
        metadata_diff={
            "email": normalized_email,
            "division_id": division_id_str,
            "token_id": str(otp_record.id),
            "expires_at": expires_at.isoformat(),
        },
    )

    return OtpRequestResult(
        division_id=division_id,
        email=normalized_email,
        expires_at=expires_at,
    )


async def verify_join_otp(
    session: AsyncSession,
    *,
    join_code: str,
    email: str,
    otp: str,
    display_name: str,
) -> Member:
    """Verify 6-digit OTP with lockout protection and create a PENDING_APPROVAL member."""
    validated = await validate_division_join_code(session, join_code)
    if validated is None:
        raise InvalidJoinCodeError()
    _qr_token, division_id = validated

    division = await session.get(Division, division_id)
    if division is None:
        raise InvalidJoinCodeError("Division for join code no longer exists")

    normalized_email = email.strip().lower()
    cleaned_otp = otp.strip()
    cleaned_display_name = display_name.strip()
    division_id_str = str(division_id)

    stmt = (
        select(AuthToken)
        .where(
            AuthToken.token_type == TokenType.JOIN_OTP,
            AuthToken.revoked_at.is_(None),
        )
        .order_by(AuthToken.created_at.desc())
    )
    if _is_postgresql_session(session):
        stmt = stmt.with_for_update()

    candidates = (await session.execute(stmt)).scalars().all()
    record: AuthToken | None = None
    for candidate in candidates:
        meta = candidate.metadata_json
        if (
            isinstance(meta, dict)
            and meta.get("kind") == SELF_JOIN_OTP_KIND
            and meta.get("email") == normalized_email
            and meta.get("division_id") == division_id_str
        ):
            record = candidate
            break

    if record is None:
        raise InvalidOtpError("Invalid or expired OTP code")

    now = datetime.now(UTC)
    if _normalize_utc(record.expires_at) <= now:
        raise InvalidOtpError("OTP code has expired")

    meta = dict(record.metadata_json)
    attempts = int(meta.get("attempts", 0))
    max_attempts = int(meta.get("max_attempts", OTP_MAX_ATTEMPTS))
    salt = str(meta.get("salt", ""))

    if attempts >= max_attempts:
        record.revoked_at = now
        await session.flush()
        await session.commit()
        raise OtpLockedOutError()

    if not verify_otp_code(salt, cleaned_otp, record.token_hash):
        new_attempts = attempts + 1
        # Reassign a brand-new dict so SQLAlchemy detects JSON mutation reliably.
        record.metadata_json = {**meta, "attempts": new_attempts}
        locked_out = new_attempts >= max_attempts
        if locked_out:
            record.revoked_at = now
        await session.flush()
        await session.commit()

        if locked_out:
            raise OtpLockedOutError()
        remaining = max_attempts - new_attempts
        raise InvalidOtpError(
            f"Invalid OTP code ({remaining} attempts remaining)",
            remaining_attempts=remaining,
        )

    existing_member = (
        await session.execute(select(Member).where(Member.email == normalized_email))
    ).scalar_one_or_none()
    if existing_member is not None:
        raise DuplicateMemberEmailError()

    record.revoked_at = now

    member = Member(
        display_name=cleaned_display_name,
        email=normalized_email,
        status=MemberStatus.PENDING_APPROVAL,
        is_system_admin=False,
    )
    member.division_memberships = [
        MemberDivision(
            division_id=division_id,
            role=DivisionRole.MEMBER,
            division=division,
        )
    ]
    session.add(member)

    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise DuplicateMemberEmailError() from exc

    await append_audit_log(
        session,
        actor_id=str(member.id),
        actor_type=ActorType.USER,
        action="member.self_join_requested",
        target_resource=f"member:{member.id}",
        metadata_diff={
            "division_id": division_id_str,
            "division_slug": division.slug,
            "email": member.email,
            "display_name": member.display_name,
            "status": MemberStatus.PENDING_APPROVAL.value,
            "otp_token_id": str(record.id),
        },
    )
    await session.flush()
    return member


async def approve_pending_member(
    session: AsyncSession,
    mailer: MailerProtocol,
    *,
    member: Member,
    actor: AuthenticatedMember,
    settings: Settings,
    send_email: bool = False,
) -> tuple[Member, MemberInviteResponse]:
    """Approve a PENDING_APPROVAL member, issue a personal onboarding invite, and log audit."""
    if member.status != MemberStatus.PENDING_APPROVAL:
        raise MemberStatusConflictError(
            f"Member status is {member.status.value}; only PENDING_APPROVAL members can be approved"
        )

    before_status = member.status.value
    member.status = MemberStatus.ACTIVE
    member.updated_at = datetime.now(UTC)
    await session.flush()

    invite = await create_personal_invite(
        session,
        mailer,
        member=member,
        actor=actor,
        settings=settings,
        send_email=send_email,
    )

    await append_audit_log(
        session,
        actor_id=str(actor.member.id),
        actor_type=actor_type_for_authenticated(actor),
        action="member.approved",
        target_resource=f"member:{member.id}",
        metadata_diff={
            "before_status": before_status,
            "after_status": MemberStatus.ACTIVE.value,
            "invite_expires_at": invite.expires_at.isoformat(),
            "email_sent": invite.email_sent,
        },
    )
    await session.flush()
    return member, invite


async def reject_pending_member(
    session: AsyncSession,
    *,
    member: Member,
    actor: AuthenticatedMember,
    reason: str | None = None,
) -> tuple[Member, int]:
    """Reject a PENDING_APPROVAL member, set status LEFT, revoke tokens, and log audit."""
    if member.status != MemberStatus.PENDING_APPROVAL:
        raise MemberStatusConflictError(
            f"Member status is {member.status.value}; only PENDING_APPROVAL members can be rejected"
        )

    before_status = member.status.value
    cleaned_reason = reason.strip() if reason is not None and reason.strip() else None

    member.status = MemberStatus.LEFT
    member.updated_at = datetime.now(UTC)

    actor_type = actor_type_for_authenticated(actor)
    revoked_count = await revoke_all_member_tokens(
        session,
        member.id,
        actor_id=str(actor.member.id),
        actor_type=actor_type,
        reason=cleaned_reason or "rejected",
    )

    await append_audit_log(
        session,
        actor_id=str(actor.member.id),
        actor_type=actor_type,
        action="member.rejected",
        target_resource=f"member:{member.id}",
        metadata_diff={
            "reason": cleaned_reason,
            "before_status": before_status,
            "after_status": MemberStatus.LEFT.value,
            "revoked_tokens_count": revoked_count,
        },
    )
    await session.flush()
    return member, revoked_count
