"""Unit, ASGI, and live PostgreSQL integration tests for club branding and /.well-known."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from alembic.config import Config
from fastapi import FastAPI, HTTPException, status
from sqlalchemy import Connection, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from alembic import command
from app.api.v1.settings import require_branding_admin, well_known_router
from app.api.v1.settings import router as settings_router
from app.core.config import get_settings
from app.db.session import check_db_connection, create_engine_from_url, get_db_session
from app.models.audit_log import ActorType, AuditLog
from app.models.club_settings import ClubSettings
from app.schemas.settings import WellKnownResponse
from app.security.audit import verify_audit_chain, verify_audit_entries

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"


def _create_test_app() -> FastAPI:
    """Create an isolated FastAPI test app mounting discovery and settings routers."""
    test_app = FastAPI()
    test_app.include_router(well_known_router)
    test_app.include_router(settings_router, prefix="/api/v1")
    return test_app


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
    """In-memory fake AsyncSession supporting ClubSettings and AuditLog operations."""

    def __init__(self) -> None:
        self.bind = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
        self.club_settings: dict[int, ClubSettings] = {}
        self.audit_entries: list[AuditLog] = []
        self.committed_count = 0
        self.flushed_count = 0

    def add(self, instance: Any) -> None:
        if isinstance(instance, ClubSettings):
            row_id = instance.id or 1
            instance.id = row_id
            self.club_settings[row_id] = instance
            return
        if isinstance(instance, AuditLog):
            if getattr(instance, "id", None) is None:
                instance.id = len(self.audit_entries) + 1
            self.audit_entries.append(instance)
            return
        raise AssertionError(f"Unexpected model added: {type(instance)!r}")

    async def flush(self) -> None:
        self.flushed_count += 1

    async def commit(self) -> None:
        self.committed_count += 1

    async def execute(self, statement: Any) -> _FakeExecuteResult:
        compiled = str(statement.compile(dialect=postgresql.dialect())).lower()
        if "from club_settings" in compiled:
            return _FakeExecuteResult(scalar=self.club_settings.get(1))
        if "order by audit_logs.id desc" in compiled:
            latest = self.audit_entries[-1].entry_hash if self.audit_entries else None
            return _FakeExecuteResult(scalar=latest)
        if "from audit_logs" in compiled:
            return _FakeExecuteResult(scalars=list(self.audit_entries))
        raise AssertionError(f"Unexpected SQL statement in fake session: {compiled}")


async def test_well_known_returns_defaults_without_auth() -> None:
    """GET /.well-known/vereinsdraht.json returns 200 with valid schema when unauthenticated."""
    test_app = _create_test_app()
    fake_session = _FakeAsyncSession()

    async def _override_db() -> AsyncIterator[_FakeAsyncSession]:
        yield fake_session

    test_app.dependency_overrides[get_db_session] = _override_db
    try:
        transport = httpx.ASGITransport(app=test_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get("/.well-known/vereinsdraht.json")
            assert response.status_code == 200

            parsed = WellKnownResponse.model_validate(response.json())
            settings = get_settings()
            assert parsed.club_name == settings.club_name
            assert parsed.primary_color == "#1e40af"
            assert parsed.secondary_color == "#0f172a"
            assert parsed.matrix_homeserver_url == settings.continuwuity_url
            assert parsed.companion_api_url == f"https://{settings.club_domain}"
            assert parsed.enabled_modules == []

            branding_response = await client.get("/api/v1/settings/branding")
            assert branding_response.status_code == 200
            assert branding_response.json() == response.json()
    finally:
        test_app.dependency_overrides.clear()


async def test_update_branding_validates_hex_color_and_blank_club_name() -> None:
    """PUT /api/v1/settings/branding returns 422 on invalid hex color or blank club_name."""
    test_app = _create_test_app()
    fake_session = _FakeAsyncSession()

    async def _override_db() -> AsyncIterator[_FakeAsyncSession]:
        yield fake_session

    test_app.dependency_overrides[get_db_session] = _override_db
    test_app.dependency_overrides[require_branding_admin] = lambda: "system-admin"
    try:
        transport = httpx.ASGITransport(app=test_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            bad_color = await client.put(
                "/api/v1/settings/branding",
                json={
                    "club_name": "TSV Test",
                    "primary_color": "not-a-color",
                    "secondary_color": "#0f172a",
                },
            )
            assert bad_color.status_code == 422

            bad_name = await client.put(
                "/api/v1/settings/branding",
                json={
                    "club_name": "   ",
                    "primary_color": "#1e40af",
                    "secondary_color": "#0f172a",
                },
            )
            assert bad_name.status_code == 422
            assert fake_session.committed_count == 0
            assert len(fake_session.audit_entries) == 0
    finally:
        test_app.dependency_overrides.clear()


async def test_update_branding_upserts_and_appends_audit_log() -> None:
    """PUT /api/v1/settings/branding upserts id=1, writes audit diff, and updates discovery."""
    test_app = _create_test_app()
    fake_session = _FakeAsyncSession()

    async def _override_db() -> AsyncIterator[_FakeAsyncSession]:
        yield fake_session

    test_app.dependency_overrides[get_db_session] = _override_db
    test_app.dependency_overrides[require_branding_admin] = lambda: "system-admin"
    try:
        transport = httpx.ASGITransport(app=test_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            first_payload = {
                "club_name": "SC Eintracht Beispiel",
                "logo_url": "https://cdn.example.org/logo.svg",
                "primary_color": "#b91c1c",
                "secondary_color": "#111827",
                "matrix_homeserver_url": "https://matrix.example.org",
                "companion_api_url": "https://api.example.org",
                "imprint_url": "https://example.org/impressum",
                "privacy_url": "https://example.org/datenschutz",
                "gdpr_controller_notice": "Verantwortlich: SC Eintracht Beispiel e.V.",
                "enabled_modules": ["members", "trainings"],
            }
            put_one = await client.put("/api/v1/settings/branding", json=first_payload)
            assert put_one.status_code == 200
            assert put_one.json() == first_payload
            assert 1 in fake_session.club_settings
            assert fake_session.committed_count == 1

            well_known_resp = await client.get("/.well-known/vereinsdraht.json")
            assert well_known_resp.status_code == 200
            assert well_known_resp.json() == first_payload

            second_payload = {
                **first_payload,
                "club_name": "SC Eintracht Beispiel e.V.",
                "primary_color": "#15803d",
                "enabled_modules": ["members", "trainings", "audit"],
            }
            put_two = await client.put("/api/v1/settings/branding", json=second_payload)
            assert put_two.status_code == 200
            assert put_two.json() == second_payload
            assert len(fake_session.club_settings) == 1
            assert fake_session.committed_count == 2

            assert len(fake_session.audit_entries) == 2
            first_audit, second_audit = fake_session.audit_entries

            assert first_audit.actor_id == "system-admin"
            assert first_audit.actor_type == ActorType.ADMIN
            assert first_audit.action == "settings.branding.updated"
            assert first_audit.target_resource == "club_settings:1"
            assert first_audit.metadata_diff["club_name"] == {
                "before": None,
                "after": "SC Eintracht Beispiel",
            }

            assert second_audit.action == "settings.branding.updated"
            assert second_audit.target_resource == "club_settings:1"
            assert second_audit.metadata_diff == {
                "club_name": {
                    "before": "SC Eintracht Beispiel",
                    "after": "SC Eintracht Beispiel e.V.",
                },
                "primary_color": {
                    "before": "#b91c1c",
                    "after": "#15803d",
                },
                "enabled_modules": {
                    "before": ["members", "trainings"],
                    "after": ["members", "trainings", "audit"],
                },
            }

            chain_result = verify_audit_entries(fake_session.audit_entries)
            assert chain_result.valid is True
            assert chain_result.checked_entries == 2
    finally:
        test_app.dependency_overrides.clear()


async def test_require_branding_admin_hook_guards_put_only() -> None:
    """Overriding require_branding_admin blocks PUT while keeping well-known public."""
    test_app = _create_test_app()
    fake_session = _FakeAsyncSession()

    async def _override_db() -> AsyncIterator[_FakeAsyncSession]:
        yield fake_session

    async def _deny_admin() -> str:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Board or admin role required",
        )

    test_app.dependency_overrides[get_db_session] = _override_db
    test_app.dependency_overrides[require_branding_admin] = _deny_admin
    try:
        transport = httpx.ASGITransport(app=test_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            discovery = await client.get("/.well-known/vereinsdraht.json")
            assert discovery.status_code == 200

            update = await client.put(
                "/api/v1/settings/branding",
                json={"club_name": "Blocked Club"},
            )
            assert update.status_code == 403
    finally:
        test_app.dependency_overrides.clear()


async def test_live_postgres_club_settings_and_audit_log() -> None:
    """Verify Alembic migration, branding upsert, discovery, and audit hash chain on Postgres."""
    settings = get_settings()
    engine = create_engine_from_url(settings.database_url)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    created_audit_ids: list[int] = []
    previous_club_settings_snapshot: dict[str, Any] | None = None
    had_existing_row = False
    db_connected = False

    try:
        try:
            async with session_factory() as session:
                is_alive = await check_db_connection(session)
        except (OSError, TimeoutError) as exc:
            pytest.skip(f"PostgreSQL is not reachable at configured DATABASE_URL: {exc}")

        assert is_alive is True
        db_connected = True

        def _run_upgrade(sync_conn: Connection) -> None:
            alembic_cfg = Config(str(ALEMBIC_INI_PATH))
            alembic_cfg.attributes["connection"] = sync_conn
            command.upgrade(alembic_cfg, "head")

        async with engine.begin() as conn:
            await conn.run_sync(_run_upgrade)

        async with session_factory() as session:
            existing_row = (
                await session.execute(select(ClubSettings).where(ClubSettings.id == 1))
            ).scalar_one_or_none()
            if existing_row is not None:
                had_existing_row = True
                previous_club_settings_snapshot = {
                    "club_name": existing_row.club_name,
                    "logo_url": existing_row.logo_url,
                    "primary_color": existing_row.primary_color,
                    "secondary_color": existing_row.secondary_color,
                    "matrix_homeserver_url": existing_row.matrix_homeserver_url,
                    "companion_api_url": existing_row.companion_api_url,
                    "imprint_url": existing_row.imprint_url,
                    "privacy_url": existing_row.privacy_url,
                    "gdpr_controller_notice": existing_row.gdpr_controller_notice,
                    "enabled_modules": list(existing_row.enabled_modules),
                    "matrix_root_space_id": existing_row.matrix_root_space_id,
                    "matrix_facility_room_id": existing_row.matrix_facility_room_id,
                    "updated_at": existing_row.updated_at,
                }
            max_audit_id = (
                await session.execute(text("SELECT COALESCE(MAX(id), 0) FROM audit_logs"))
            ).scalar_one()

        test_app = _create_test_app()

        async def _override_live_db() -> AsyncIterator[AsyncSession]:
            async with session_factory() as session:
                yield session

        test_app.dependency_overrides[get_db_session] = _override_live_db
        test_app.dependency_overrides[require_branding_admin] = lambda: "system-admin"
        try:
            transport = httpx.ASGITransport(app=test_app)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
            ) as client:
                updated_payload = {
                    "club_name": "TSV Live Integration",
                    "logo_url": "https://tsv.example.org/assets/logo.png",
                    "primary_color": "#0284c7",
                    "secondary_color": "#1e293b",
                    "matrix_homeserver_url": "https://matrix.tsv.example.org",
                    "companion_api_url": "https://api.tsv.example.org",
                    "imprint_url": "https://tsv.example.org/impressum",
                    "privacy_url": "https://tsv.example.org/datenschutz",
                    "gdpr_controller_notice": "DSGVO Verantwortlicher: TSV Live Integration e.V.",
                    "enabled_modules": ["members", "facilities"],
                }
                put_response = await client.put(
                    "/api/v1/settings/branding",
                    json=updated_payload,
                )
                assert put_response.status_code == 200
                assert put_response.json() == updated_payload

                well_known_response = await client.get("/.well-known/vereinsdraht.json")
                assert well_known_response.status_code == 200
                assert well_known_response.json() == updated_payload
        finally:
            test_app.dependency_overrides.clear()

        async with session_factory() as session:
            audit_rows = list(
                (
                    await session.execute(
                        select(AuditLog)
                        .where(AuditLog.id > max_audit_id)
                        .order_by(AuditLog.id.asc())
                    )
                )
                .scalars()
                .all()
            )
            created_audit_ids.extend(row.id for row in audit_rows)
            assert len(audit_rows) == 1
            assert audit_rows[0].action == "settings.branding.updated"
            assert audit_rows[0].target_resource == "club_settings:1"
            assert audit_rows[0].metadata_diff["club_name"]["after"] == "TSV Live Integration"

            chain_check = await verify_audit_chain(session)
            assert chain_check.valid is True
            assert chain_check.broken_entry_id is None
    finally:
        if db_connected:
            async with session_factory() as cleanup_session:
                if created_audit_ids:
                    for audit_id in reversed(created_audit_ids):
                        await cleanup_session.execute(
                            text("DELETE FROM audit_logs WHERE id = :id"),
                            {"id": audit_id},
                        )
                if had_existing_row and previous_club_settings_snapshot is not None:
                    row = (
                        await cleanup_session.execute(
                            select(ClubSettings).where(ClubSettings.id == 1)
                        )
                    ).scalar_one_or_none()
                    if row is not None:
                        for key, value in previous_club_settings_snapshot.items():
                            setattr(row, key, value)
                else:
                    await cleanup_session.execute(text("DELETE FROM club_settings WHERE id = 1"))
                await cleanup_session.commit()
        await engine.dispose()
