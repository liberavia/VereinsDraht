"""Tests for the health check endpoint."""

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

import app.main as main_module
from app.main import app, check_db_health


async def test_healthz_healthy() -> None:
    """Verify GET /healthz returns HTTP 200 when the database check succeeds."""

    async def _db_ok() -> bool:
        return True

    app.dependency_overrides[check_db_health] = _db_ok
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get("/healthz")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "version": "0.1.0",
        "database": "ok",
    }


async def test_healthz_degraded_when_db_check_fails() -> None:
    """Verify GET /healthz returns HTTP 503 when the database check fails."""

    async def _db_fail() -> bool:
        return False

    app.dependency_overrides[check_db_health] = _db_fail
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get("/healthz")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json() == {
        "status": "degraded",
        "version": "0.1.0",
        "database": "error",
    }


async def test_healthz_catches_db_exception_without_leaking_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify unexpected DB errors yield HTTP 503 without leaking credentials or traces."""

    async def _broken_db_session() -> AsyncIterator[object]:
        raise RuntimeError(
            "connection failed for postgresql+asyncpg://user:top-secret-password@localhost:5432/db"
        )
        yield  # pragma: no cover

    monkeypatch.setattr(main_module, "get_db_session", _broken_db_session)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/healthz")

    assert response.status_code == 503
    assert response.json() == {
        "status": "degraded",
        "version": "0.1.0",
        "database": "error",
    }
    assert "top-secret-password" not in response.text


async def test_admin_ui_spa_static_mount_and_traversal_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify /admin serves static assets, SPA fallback index.html, and blocks traversal."""
    dist_dir = tmp_path / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>Admin SPA</body></html>", encoding="utf-8")
    (assets_dir / "app.js").write_text("console.log('ok');", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("top-secret", encoding="utf-8")

    monkeypatch.setenv("ADMIN_UI_DIST_DIR", str(dist_dir))

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        root_resp = await client.get("/admin")
        assert root_resp.status_code == 200
        assert "Admin SPA" in root_resp.text

        spa_resp = await client.get("/admin/login")
        assert spa_resp.status_code == 200
        assert "Admin SPA" in spa_resp.text

        asset_resp = await client.get("/admin/assets/app.js")
        assert asset_resp.status_code == 200
        assert "console.log('ok');" in asset_resp.text

        traversal_resp = await client.get("/admin/%2e%2e/secret.txt")
        assert traversal_resp.status_code == 404
        assert "top-secret" not in traversal_resp.text
