"""Tests for the health check endpoint."""

import httpx

from app.main import app


async def test_healthz() -> None:
    """Verify GET /healthz returns HTTP 200 and expected JSON payload."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "0.1.0"}
