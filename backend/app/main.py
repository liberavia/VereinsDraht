"""FastAPI application entrypoint for VereinsDraht companion backend."""

from fastapi import FastAPI

APP_VERSION = "0.1.0"

app = FastAPI(
    title="VereinsDraht Companion Backend",
    version=APP_VERSION,
)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    """Return service liveness status and version."""
    return {"status": "ok", "version": APP_VERSION}
