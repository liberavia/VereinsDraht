"""Unit, API, and live PostgreSQL integration tests for the tamper-evident AuditLog engine."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from alembic.config import Config
from fastapi import HTTPException, status
from sqlalchemy import Connection, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.api.v1.audit_logs as audit_logs_api
import app.security.audit as audit_module
from alembic import command
from app.api.v1.audit_logs import require_audit_access
from app.core.config import get_settings
from app.db.session import check_db_connection, create_engine_from_url, get_db_session
from app.main import app
from app.models.audit_log import ActorType, AuditLog
from app.security.audit import (
    AUDIT_CSV_COLUMNS,
    GENESIS_HASH,
    AuditVerificationResult,
    append_audit_log,
    compute_entry_hash,
    query_audit_logs,
    serialize_audit_logs_csv,
    verify_audit_chain,
    verify_audit_entries,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"


def _build_chain(count: int = 3) -> list[AuditLog]:
    """Construct a valid in-memory hash-chained sequence of AuditLog instances."""
    base_ts = datetime(2026, 6, 1, 10, 0, 0, 123456, tzinfo=UTC)
    prev_hash = GENESIS_HASH
    entries: list[AuditLog] = []
    actor_types = [ActorType.ADMIN, ActorType.MCP_TOKEN, ActorType.SYSTEM]

    for idx in range(1, count + 1):
        ts = base_ts + timedelta(seconds=idx * 5)
        actor_type = actor_types[(idx - 1) % len(actor_types)]
        actor_id = f"actor-{idx}"
        action = f"member.action_{idx}"
        target_resource = f"member:{idx}"
        metadata_diff: dict[str, Any] = {
            "step": idx,
            "role": "Übungsleiter, Jugend",
            "changed": ["status", "division"],
        }
        entry_hash = compute_entry_hash(
            prev_hash=prev_hash,
            timestamp=ts,
            actor_id=actor_id,
            actor_type=actor_type,
            action=action,
            target_resource=target_resource,
            metadata_diff=metadata_diff,
        )
        entry = AuditLog(
            id=idx,
            timestamp=ts,
            actor_id=actor_id,
            actor_type=actor_type,
            action=action,
            target_resource=target_resource,
            metadata_diff=metadata_diff,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
        )
        entries.append(entry)
        prev_hash = entry_hash

    return entries


class _FakeScalarResult:
    """Minimal stand-in for SQLAlchemy ScalarResult."""

    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)


class _FakeExecuteResult:
    """Minimal stand-in for SQLAlchemy Result."""

    def __init__(self, *, scalar: Any = None, scalars: list[Any] | None = None) -> None:
        self._scalar = scalar
        self._scalars = scalars if scalars is not None else []

    def scalar_one_or_none(self) -> Any:
        return self._scalar

    def scalar_one(self) -> Any:
        return self._scalar

    def scalars(self) -> _FakeScalarResult:
        return _FakeScalarResult(self._scalars)


class _FakeAsyncSession:
    """Lightweight in-memory fake AsyncSession for pure unit tests."""

    def __init__(self, *, dialect_name: str = "postgresql") -> None:
        self.bind = SimpleNamespace(dialect=SimpleNamespace(name=dialect_name))
        self.entries: list[AuditLog] = []
        self.executed_statements: list[Any] = []
        self.flushed_count = 0

    def add(self, instance: AuditLog) -> None:
        if getattr(instance, "id", None) is None:
            instance.id = len(self.entries) + 1
        self.entries.append(instance)

    async def flush(self) -> None:
        self.flushed_count += 1

    async def execute(self, statement: Any) -> _FakeExecuteResult:
        self.executed_statements.append(statement)
        compiled = str(
            statement.compile(dialect=postgresql.dialect())
        ).lower()
        if "count(" in compiled:
            return _FakeExecuteResult(scalar=len(self.entries))
        if "order by audit_logs.id desc" in compiled:
            latest = self.entries[-1].entry_hash if self.entries else None
            return _FakeExecuteResult(scalar=latest)
        return _FakeExecuteResult(scalars=list(self.entries))


def test_compute_entry_hash_is_deterministic_and_normalizes_inputs() -> None:
    """Verify SHA-256 hashing is deterministic across key order, timezone, and ActorType forms."""
    utc_ts = datetime(2026, 5, 10, 12, 30, 0, tzinfo=UTC)
    offset_ts = datetime(2026, 5, 10, 14, 30, 0, tzinfo=timezone(timedelta(hours=2)))
    naive_ts = datetime(2026, 5, 10, 12, 30, 0)

    digest_a = compute_entry_hash(
        prev_hash=GENESIS_HASH,
        timestamp=utc_ts,
        actor_id="admin-1",
        actor_type=ActorType.ADMIN,
        action="member.create",
        target_resource="member:42",
        metadata_diff={"b": 2, "a": {"z": True, "y": "Übung"}},
    )
    digest_b = compute_entry_hash(
        prev_hash=GENESIS_HASH,
        timestamp=offset_ts,
        actor_id="admin-1",
        actor_type="admin",
        action="member.create",
        target_resource="member:42",
        metadata_diff={"a": {"y": "Übung", "z": True}, "b": 2},
    )
    digest_c = compute_entry_hash(
        prev_hash=GENESIS_HASH,
        timestamp=naive_ts,
        actor_id="admin-1",
        actor_type=ActorType.ADMIN,
        action="member.create",
        target_resource="member:42",
        metadata_diff={"a": {"y": "Übung", "z": True}, "b": 2},
    )

    assert len(digest_a) == 64
    assert digest_a == digest_a.lower()
    assert digest_a == digest_b == digest_c

    modified = compute_entry_hash(
        prev_hash=GENESIS_HASH,
        timestamp=utc_ts + timedelta(microseconds=1),
        actor_id="admin-1",
        actor_type=ActorType.ADMIN,
        action="member.create",
        target_resource="member:42",
        metadata_diff={"a": {"y": "Übung", "z": True}, "b": 2},
    )
    assert modified != digest_a


def test_verify_audit_entries_empty_and_valid_chain() -> None:
    """Verify empty and intact hash chains report valid=True."""
    empty_result = verify_audit_entries([])
    assert empty_result == AuditVerificationResult(
        valid=True,
        checked_entries=0,
        broken_entry_id=None,
        reason=None,
    )

    chain = _build_chain(3)
    valid_result = verify_audit_entries(chain)
    assert valid_result == AuditVerificationResult(
        valid=True,
        checked_entries=3,
        broken_entry_id=None,
        reason=None,
    )


def test_verify_audit_entries_detects_tampering_and_deletions() -> None:
    """Verify hash-chain validation catches payload edits, timestamp/action edits, and deletions."""
    # 1. Modified metadata_diff
    chain = _build_chain(3)
    chain[1].metadata_diff = {"step": 999}
    result = verify_audit_entries(chain)
    assert result.valid is False
    assert result.broken_entry_id == 2
    assert result.reason is not None

    # 2. Modified action
    chain = _build_chain(3)
    chain[1].action = "member.tampered"
    result = verify_audit_entries(chain)
    assert result.valid is False
    assert result.broken_entry_id == 2

    # 3. Modified timestamp
    chain = _build_chain(3)
    chain[2].timestamp = chain[2].timestamp + timedelta(seconds=1)
    result = verify_audit_entries(chain)
    assert result.valid is False
    assert result.broken_entry_id == 3

    # 4. Deleted middle row
    chain = _build_chain(3)
    result = verify_audit_entries([chain[0], chain[2]])
    assert result.valid is False
    assert result.broken_entry_id == 3

    # 5. Deleted genesis row (first row no longer links to GENESIS_HASH)
    chain = _build_chain(3)
    result = verify_audit_entries([chain[1], chain[2]])
    assert result.valid is False
    assert result.broken_entry_id == 2


async def test_append_audit_log_chains_entries_and_uses_for_update_on_postgres() -> None:
    """Verify append_audit_log chains hashes, locks latest row on PostgreSQL, and is append-only."""
    fake_session = _FakeAsyncSession(dialect_name="postgresql")

    first = await append_audit_log(
        fake_session,  # type: ignore[arg-type]
        actor_id="board-1",
        actor_type=ActorType.ADMIN,
        action="division.create",
        target_resource="division:tennis",
        metadata_diff={"name": "Tennis"},
        timestamp=datetime(2026, 7, 1, 9, 0, 0, tzinfo=UTC),
    )
    second = await append_audit_log(
        fake_session,  # type: ignore[arg-type]
        actor_id="mcp-bot",
        actor_type=ActorType.MCP_TOKEN,
        action="member.invite",
        target_resource="member:101",
        timestamp=datetime(2026, 7, 1, 9, 1, 0, tzinfo=UTC),
    )

    assert first.prev_hash == GENESIS_HASH
    assert second.prev_hash == first.entry_hash
    assert second.metadata_diff == {}
    assert fake_session.flushed_count == 2

    first_select_sql = str(
        fake_session.executed_statements[0].compile(dialect=postgresql.dialect())
    ).upper()
    assert "FOR UPDATE" in first_select_sql

    verification = await verify_audit_chain(fake_session)  # type: ignore[arg-type]
    assert verification.valid is True
    assert verification.checked_entries == 2

    items, total = await query_audit_logs(fake_session)  # type: ignore[arg-type]
    assert total == 2
    assert [item.id for item in items] == [1, 2]

    # Ensure no mutation/deletion helpers are exposed in the audit service module.
    exported_names = set(dir(audit_module))
    assert not any(
        name.startswith(("update_", "delete_", "remove_", "purge_")) for name in exported_names
    )


def test_serialize_audit_logs_csv() -> None:
    """Verify CSV serialization emits exact columns and valid RFC-4180 rows."""
    chain = _build_chain(2)
    csv_text = serialize_audit_logs_csv(chain)

    reader = csv.DictReader(io.StringIO(csv_text))
    assert reader.fieldnames == list(AUDIT_CSV_COLUMNS)

    rows = list(reader)
    assert len(rows) == 2
    assert rows[0]["id"] == "1"
    assert rows[0]["actor_id"] == "actor-1"
    assert rows[0]["actor_type"] == "admin"
    assert rows[0]["action"] == "member.action_1"
    assert rows[0]["target_resource"] == "member:1"
    assert rows[0]["prev_hash"] == GENESIS_HASH
    assert rows[0]["entry_hash"] == chain[0].entry_hash
    assert json.loads(rows[0]["metadata_diff"]) == chain[0].metadata_diff
    assert rows[1]["prev_hash"] == chain[0].entry_hash


async def test_api_audit_logs_list_verify_and_export(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify GET /api/v1/audit-logs, /verify, and /export (JSON & CSV) via ASGI client."""
    chain = _build_chain(2)
    captured_query_kwargs: list[dict[str, Any]] = []

    async def _fake_db_session() -> AsyncIterator[object]:
        yield object()

    async def _fake_query_audit_logs(
        _session: AsyncSession,
        *,
        action: str | None = None,
        actor_type: ActorType | None = None,
        from_ts: datetime | None = None,
        to_ts: datetime | None = None,
        limit: int | None = 50,
        offset: int = 0,
    ) -> tuple[list[AuditLog], int]:
        captured_query_kwargs.append(
            {
                "action": action,
                "actor_type": actor_type,
                "from_ts": from_ts,
                "to_ts": to_ts,
                "limit": limit,
                "offset": offset,
            }
        )
        return chain, len(chain)

    async def _fake_verify_audit_chain(_session: AsyncSession) -> AuditVerificationResult:
        return AuditVerificationResult(
            valid=True,
            checked_entries=len(chain),
            broken_entry_id=None,
            reason=None,
        )

    monkeypatch.setattr(audit_logs_api, "query_audit_logs", _fake_query_audit_logs)
    monkeypatch.setattr(audit_logs_api, "verify_audit_chain", _fake_verify_audit_chain)
    app.dependency_overrides[get_db_session] = _fake_db_session
    app.dependency_overrides[require_audit_access] = lambda: None

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. List with filters and pagination
            list_response = await client.get(
                "/api/v1/audit-logs",
                params={
                    "action": "member.action_1",
                    "actor_type": "admin",
                    "from": "2026-06-01T09:00:00Z",
                    "to": "2026-06-01T12:00:00Z",
                    "limit": 25,
                    "offset": 5,
                },
            )
            assert list_response.status_code == 200
            list_body = list_response.json()
            assert list_body["total"] == 2
            assert list_body["limit"] == 25
            assert list_body["offset"] == 5
            assert len(list_body["items"]) == 2
            assert list_body["items"][0]["entry_hash"] == chain[0].entry_hash
            assert captured_query_kwargs[-1] == {
                "action": "member.action_1",
                "actor_type": ActorType.ADMIN,
                "from_ts": datetime(2026, 6, 1, 9, 0, 0, tzinfo=UTC),
                "to_ts": datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC),
                "limit": 25,
                "offset": 5,
            }

            # Validation bounds for limit
            bad_limit_response = await client.get("/api/v1/audit-logs", params={"limit": 501})
            assert bad_limit_response.status_code == 422

            # 2. Verify endpoint
            verify_response = await client.get("/api/v1/audit-logs/verify")
            assert verify_response.status_code == 200
            assert verify_response.json() == {
                "valid": True,
                "checked_entries": 2,
                "broken_entry_id": None,
                "reason": None,
            }

            # 3. Export JSON
            json_export_response = await client.get(
                "/api/v1/audit-logs/export",
                params={"format": "json", "actor_type": "admin"},
            )
            assert json_export_response.status_code == 200
            assert json_export_response.headers["content-type"].startswith("application/json")
            exported_json = json_export_response.json()
            assert len(exported_json) == 2
            assert exported_json[1]["prev_hash"] == chain[0].entry_hash
            assert captured_query_kwargs[-1]["limit"] is None
            assert captured_query_kwargs[-1]["actor_type"] is ActorType.ADMIN

            # 4. Export CSV
            csv_export_response = await client.get(
                "/api/v1/audit-logs/export",
                params={"format": "csv", "action": "member.action_1"},
            )
            assert csv_export_response.status_code == 200
            assert csv_export_response.headers["content-type"] == "text/csv; charset=utf-8"
            assert (
                csv_export_response.headers["content-disposition"]
                == 'attachment; filename="audit-logs.csv"'
            )
            parsed_rows = list(csv.DictReader(io.StringIO(csv_export_response.text)))
            assert len(parsed_rows) == 2
            assert parsed_rows[0]["entry_hash"] == chain[0].entry_hash
    finally:
        app.dependency_overrides.clear()


async def test_api_require_audit_access_hook_guards_all_endpoints() -> None:
    """Verify overriding require_audit_access blocks all audit log routes."""

    async def _deny_access() -> None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Board or admin role required",
        )

    app.dependency_overrides[require_audit_access] = _deny_access
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            for path in (
                "/api/v1/audit-logs",
                "/api/v1/audit-logs/verify",
                "/api/v1/audit-logs/export?format=json",
            ):
                response = await client.get(path)
                assert response.status_code == 403
    finally:
        app.dependency_overrides.clear()


async def test_live_postgres_audit_chain_and_tamper_detection() -> None:
    """Verify migration, append, chain check, and SQL tamper detection on live PostgreSQL."""
    settings = get_settings()
    engine = create_engine_from_url(settings.database_url)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    created_ids: list[int] = []

    try:
        try:
            async with session_factory() as session:
                is_alive = await check_db_connection(session)
        except (OSError, TimeoutError) as exc:
            pytest.skip(f"PostgreSQL is not reachable at configured DATABASE_URL: {exc}")

        assert is_alive is True

        def _run_upgrade(sync_conn: Connection) -> None:
            alembic_cfg = Config(str(ALEMBIC_INI_PATH))
            alembic_cfg.attributes["connection"] = sync_conn
            command.upgrade(alembic_cfg, "head")

        async with engine.begin() as conn:
            await conn.run_sync(_run_upgrade)

        async with session_factory() as session:
            row1 = await append_audit_log(
                session,
                actor_id="integration-admin",
                actor_type=ActorType.ADMIN,
                action="member.created",
                target_resource="member:1001",
                metadata_diff={"first_name": "Anna", "division": "Fußball"},
            )
            row2 = await append_audit_log(
                session,
                actor_id="integration-mcp",
                actor_type=ActorType.MCP_TOKEN,
                action="member.updated",
                target_resource="member:1001",
                metadata_diff={"division": "Tennis"},
            )
            row3 = await append_audit_log(
                session,
                actor_id="integration-system",
                actor_type=ActorType.SYSTEM,
                action="backup.completed",
                target_resource="backup:2026-06-01",
                metadata_diff={"bytes": 4096},
            )
            await session.commit()
            created_ids.extend([row1.id, row2.id, row3.id])

        async with session_factory() as session:
            valid_check = await verify_audit_chain(session)
            assert valid_check.valid is True
            assert valid_check.checked_entries >= 3
            assert valid_check.broken_entry_id is None

        async with session_factory() as session:
            await session.execute(
                text("UPDATE audit_logs SET action = 'tampered' WHERE id = :id"),
                {"id": row2.id},
            )
            await session.commit()

        async with session_factory() as session:
            tampered_check = await verify_audit_chain(session)
            assert tampered_check.valid is False
            assert tampered_check.broken_entry_id == row2.id
            assert tampered_check.reason is not None
    finally:
        if created_ids:
            async with session_factory() as cleanup_session:
                for entry_id in reversed(created_ids):
                    await cleanup_session.execute(
                        text("DELETE FROM audit_logs WHERE id = :id"),
                        {"id": entry_id},
                    )
                await cleanup_session.commit()
        await engine.dispose()
