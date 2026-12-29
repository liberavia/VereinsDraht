"""FastAPI application entrypoint for VereinsDraht companion backend."""

from collections.abc import AsyncIterator
from contextlib import aclosing, asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, status
from fastapi.responses import JSONResponse

from app.api.v1.audit_logs import router as audit_logs_router
from app.api.v1.auth import router as auth_router
from app.api.v1.divisions import router as divisions_router
from app.api.v1.members import router as members_router
from app.api.v1.settings import router as settings_router
from app.api.v1.settings import well_known_router
from app.core.config import get_settings
from app.db.session import check_db_connection, dispose_engine, get_db_session


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Manage application startup and shutdown lifecycle."""
    yield
    await dispose_engine()


async def check_db_health() -> bool:
    """Check PostgreSQL connectivity via SELECT 1 using the session dependency."""
    try:
        async with aclosing(get_db_session()) as sessions:
            session = await anext(sessions)
            return await check_db_connection(session)
    except Exception:
        return False


_initial_settings = get_settings()

app = FastAPI(
    title="VereinsDraht Companion Backend",
    version=_initial_settings.app_version,
    lifespan=lifespan,
)
app.include_router(well_known_router)
app.include_router(auth_router, prefix="/api/v1")
app.include_router(divisions_router, prefix="/api/v1")
app.include_router(members_router, prefix="/api/v1")
app.include_router(settings_router, prefix="/api/v1")
app.include_router(audit_logs_router, prefix="/api/v1")


@app.get("/healthz")
async def healthz(
    db_healthy: Annotated[bool, Depends(check_db_health)],
) -> JSONResponse:
    """Return service liveness and PostgreSQL database readiness status."""
    settings = get_settings()
    if db_healthy:
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                "status": "ok",
                "version": settings.app_version,
                "database": "ok",
            },
        )
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={
            "status": "degraded",
            "version": settings.app_version,
            "database": "error",
        },
    )
