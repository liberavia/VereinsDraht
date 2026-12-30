"""Cryptographic token generation, hashing, lookup, and revocation helpers."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit_log import ActorType
from app.models.auth_token import AuthToken, TokenType
from app.security.audit import append_audit_log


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


def generate_raw_token() -> str:
    """Generate a high-entropy URL-safe random token."""
    return secrets.token_urlsafe(32)


def hash_token(raw_token: str) -> str:
    """Return the lowercase 64-character SHA-256 hex digest of a raw token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def verify_token_hash(raw_token: str, expected_hash: str) -> bool:
    """Verify a raw token against an expected SHA-256 hex digest in constant time."""
    computed = hash_token(raw_token)
    return hmac.compare_digest(computed, expected_hash)


async def create_auth_token(
    session: AsyncSession,
    *,
    token_type: TokenType,
    expires_in: timedelta,
    member_id: uuid.UUID | None = None,
    metadata: dict[str, Any] | None = None,
) -> tuple[str, AuthToken]:
    """Create and persist a hashed authentication token, returning (raw_token, record)."""
    raw_token = generate_raw_token()
    token_hash = hash_token(raw_token)
    now = datetime.now(UTC)

    token_record = AuthToken(
        member_id=member_id,
        token_hash=token_hash,
        token_type=token_type,
        expires_at=now + expires_in,
        metadata_json=dict(metadata) if metadata is not None else {},
        created_at=now,
    )
    session.add(token_record)
    await session.flush()
    return raw_token, token_record


async def lookup_valid_token(
    session: AsyncSession,
    *,
    raw_token: str,
    expected_type: TokenType,
    consume: bool = False,
    lock_for_update: bool = False,
) -> AuthToken | None:
    """Look up an active, unexpired token by hash and type, optionally consuming it."""
    if not raw_token:
        return None

    token_hash = hash_token(raw_token)
    stmt = select(AuthToken).where(
        AuthToken.token_hash == token_hash,
        AuthToken.token_type == expected_type,
    )
    if (consume or lock_for_update) and _is_postgresql_session(session):
        stmt = stmt.with_for_update()

    result = await session.execute(stmt)
    token_record = result.scalar_one_or_none()
    if token_record is None:
        return None

    if not verify_token_hash(raw_token, token_record.token_hash):
        return None

    now = datetime.now(UTC)
    if token_record.revoked_at is not None:
        return None
    if _normalize_utc(token_record.expires_at) <= now:
        return None

    if consume:
        token_record.revoked_at = now
        await session.flush()

    return token_record


async def revoke_token(session: AsyncSession, token: AuthToken) -> None:
    """Revoke a single authentication token if not already revoked."""
    if token.revoked_at is None:
        token.revoked_at = datetime.now(UTC)
        await session.flush()


async def revoke_all_member_tokens(
    session: AsyncSession,
    member_id: uuid.UUID,
    *,
    actor_id: str,
    actor_type: ActorType = ActorType.SYSTEM,
    reason: str = "revoked",
) -> int:
    """Revoke all unrevoked tokens belonging to a member and write an audit log entry."""
    stmt = select(AuthToken).where(
        AuthToken.member_id == member_id,
        AuthToken.revoked_at.is_(None),
    )
    if _is_postgresql_session(session):
        stmt = stmt.with_for_update()

    result = await session.execute(stmt)
    active_tokens = list(result.scalars().all())

    now = datetime.now(UTC)
    for token in active_tokens:
        token.revoked_at = now

    revoked_count = len(active_tokens)
    await session.flush()

    await append_audit_log(
        session,
        actor_id=actor_id,
        actor_type=actor_type,
        action="auth.tokens.revoked",
        target_resource=f"member:{member_id}",
        metadata_diff={
            "revoked_count": revoked_count,
            "reason": reason,
        },
    )
    return revoked_count
