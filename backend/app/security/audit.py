"""Append-only tamper-evident audit log service, hash-chain verifier, and CSV exporter."""

import csv
import hashlib
import io
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit_log import ActorType, AuditLog

GENESIS_HASH = "0" * 64

AUDIT_CSV_COLUMNS: tuple[str, ...] = (
    "id",
    "timestamp",
    "actor_id",
    "actor_type",
    "action",
    "target_resource",
    "metadata_diff",
    "prev_hash",
    "entry_hash",
)


@dataclass(frozen=True, slots=True)
class AuditVerificationResult:
    """Result of verifying the cryptographic integrity of the audit log hash chain."""

    valid: bool
    checked_entries: int
    broken_entry_id: int | None = None
    reason: str | None = None


def _normalize_timestamp(timestamp: datetime) -> datetime:
    """Convert any datetime to a timezone-aware UTC datetime."""
    if timestamp.tzinfo is None:
        return timestamp.replace(tzinfo=UTC)
    return timestamp.astimezone(UTC)


def _format_timestamp(timestamp: datetime) -> str:
    """Format a datetime as canonical UTC ISO-8601 with fixed microsecond precision."""
    return _normalize_timestamp(timestamp).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _normalize_actor_type(actor_type: ActorType | str) -> str:
    """Return the canonical string value for an actor type."""
    if isinstance(actor_type, ActorType):
        return actor_type.value
    return str(actor_type)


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


def compute_entry_hash(
    *,
    prev_hash: str,
    timestamp: datetime,
    actor_id: str,
    actor_type: ActorType | str,
    action: str,
    target_resource: str,
    metadata_diff: dict[str, Any],
) -> str:
    """Compute a deterministic SHA-256 hex digest for an audit log entry payload."""
    payload = {
        "prev_hash": prev_hash,
        "timestamp": _format_timestamp(timestamp),
        "actor_id": actor_id,
        "actor_type": _normalize_actor_type(actor_type),
        "action": action,
        "target_resource": target_resource,
        "metadata_diff": metadata_diff,
    }
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def append_audit_log(
    session: AsyncSession,
    *,
    actor_id: str,
    actor_type: ActorType,
    action: str,
    target_resource: str,
    metadata_diff: dict[str, Any] | None = None,
    timestamp: datetime | None = None,
) -> AuditLog:
    """Append a new hash-chained audit log entry without allowing updates or deletes."""
    entry_ts = _normalize_timestamp(timestamp if timestamp is not None else datetime.now(UTC))
    diff: dict[str, Any] = dict(metadata_diff) if metadata_diff is not None else {}

    latest_stmt = select(AuditLog.entry_hash).order_by(AuditLog.id.desc()).limit(1)
    if _is_postgresql_session(session):
        latest_stmt = latest_stmt.with_for_update()

    latest_result = await session.execute(latest_stmt)
    latest_hash = latest_result.scalar_one_or_none()
    prev_hash = latest_hash if latest_hash is not None else GENESIS_HASH

    entry_hash = compute_entry_hash(
        prev_hash=prev_hash,
        timestamp=entry_ts,
        actor_id=actor_id,
        actor_type=actor_type,
        action=action,
        target_resource=target_resource,
        metadata_diff=diff,
    )

    entry = AuditLog(
        timestamp=entry_ts,
        actor_id=actor_id,
        actor_type=actor_type,
        action=action,
        target_resource=target_resource,
        metadata_diff=diff,
        prev_hash=prev_hash,
        entry_hash=entry_hash,
    )
    session.add(entry)
    await session.flush()
    return entry


def verify_audit_entries(entries: Sequence[AuditLog]) -> AuditVerificationResult:
    """Verify hash-chain linkage and payload hashes across ordered audit log entries."""
    expected_prev_hash = GENESIS_HASH
    checked = 0

    for entry in entries:
        checked += 1
        if entry.prev_hash != expected_prev_hash:
            reason = (
                "Genesis entry prev_hash does not match GENESIS_HASH"
                if checked == 1
                else "Entry prev_hash does not match previous entry_hash"
            )
            return AuditVerificationResult(
                valid=False,
                checked_entries=checked,
                broken_entry_id=entry.id,
                reason=reason,
            )

        recomputed_hash = compute_entry_hash(
            prev_hash=entry.prev_hash,
            timestamp=entry.timestamp,
            actor_id=entry.actor_id,
            actor_type=entry.actor_type,
            action=entry.action,
            target_resource=entry.target_resource,
            metadata_diff=entry.metadata_diff,
        )
        if entry.entry_hash != recomputed_hash:
            return AuditVerificationResult(
                valid=False,
                checked_entries=checked,
                broken_entry_id=entry.id,
                reason="Entry entry_hash does not match recomputed SHA-256 digest",
            )

        expected_prev_hash = entry.entry_hash

    return AuditVerificationResult(
        valid=True,
        checked_entries=checked,
        broken_entry_id=None,
        reason=None,
    )


async def verify_audit_chain(session: AsyncSession) -> AuditVerificationResult:
    """Load all audit log entries ordered by ID ascending and verify chain integrity."""
    stmt = select(AuditLog).order_by(AuditLog.id.asc())
    result = await session.execute(stmt)
    entries = list(result.scalars().all())
    return verify_audit_entries(entries)


async def query_audit_logs(
    session: AsyncSession,
    *,
    action: str | None = None,
    actor_type: ActorType | None = None,
    from_ts: datetime | None = None,
    to_ts: datetime | None = None,
    limit: int | None = 50,
    offset: int = 0,
) -> tuple[list[AuditLog], int]:
    """Query audit logs with optional filters and pagination."""
    conditions = []
    if action is not None:
        conditions.append(AuditLog.action == action)
    if actor_type is not None:
        conditions.append(AuditLog.actor_type == actor_type)
    if from_ts is not None:
        conditions.append(AuditLog.timestamp >= _normalize_timestamp(from_ts))
    if to_ts is not None:
        conditions.append(AuditLog.timestamp <= _normalize_timestamp(to_ts))

    count_stmt = select(func.count(AuditLog.id)).where(*conditions)
    count_result = await session.execute(count_stmt)
    total = int(count_result.scalar_one())

    items_stmt = select(AuditLog).where(*conditions).order_by(AuditLog.id.asc()).offset(offset)
    if limit is not None:
        items_stmt = items_stmt.limit(limit)

    items_result = await session.execute(items_stmt)
    items = list(items_result.scalars().all())
    return items, total


def serialize_audit_logs_csv(entries: Sequence[AuditLog]) -> str:
    """Serialize audit log entries into RFC-4180 CSV text."""
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=AUDIT_CSV_COLUMNS,
        lineterminator="\n",
    )
    writer.writeheader()
    for entry in entries:
        writer.writerow(
            {
                "id": entry.id,
                "timestamp": _format_timestamp(entry.timestamp),
                "actor_id": entry.actor_id,
                "actor_type": _normalize_actor_type(entry.actor_type),
                "action": entry.action,
                "target_resource": entry.target_resource,
                "metadata_diff": json.dumps(
                    entry.metadata_diff,
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                ),
                "prev_hash": entry.prev_hash,
                "entry_hash": entry.entry_hash,
            }
        )
    return buffer.getvalue()
