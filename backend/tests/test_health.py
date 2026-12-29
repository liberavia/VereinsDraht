"""Tests for the health check endpoint."""

from collections.abc import AsyncIterator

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
