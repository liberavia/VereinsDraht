"""FastAPI application entrypoint for VereinsDraht companion backend."""

import os
from collections.abc import AsyncIterator
from contextlib import aclosing, asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.responses import FileResponse, JSONResponse

from app.api.v1.audit_logs import router as audit_logs_router
from app.api.v1.auth import router as auth_router
from app.api.v1.divisions import router as divisions_router
from app.api.v1.facilities import router as facilities_router
from app.api.v1.facility_issues import router as facility_issues_router
from app.api.v1.member_cards import did_well_known_router
from app.api.v1.member_cards import router as member_cards_router
from app.api.v1.members import router as members_router
from app.api.v1.members_import import router as members_import_router
from app.api.v1.onboarding_activate import router as onboarding_activate_router
from app.api.v1.push import router as push_router
from app.api.v1.self_join import router as self_join_router
from app.api.v1.settings import router as settings_router
from app.api.v1.settings import well_known_router
from app.api.v1.trainings import router as trainings_router
from app.core.config import get_settings
from app.db.session import check_db_connection, dispose_engine, get_db_session

DEFAULT_ADMIN_UI_DIST_DIR = Path(__file__).resolve().parents[2] / "admin-ui" / "dist"


def get_admin_ui_dist_dir() -> Path:
    """Resolve the built Admin-UI static bundle directory."""
    configured = os.environ.get("ADMIN_UI_DIST_DIR")
    return Path(configured) if configured else DEFAULT_ADMIN_UI_DIST_DIR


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
app.include_router(did_well_known_router)
app.include_router(auth_router, prefix="/api/v1")
app.include_router(divisions_router, prefix="/api/v1")
app.include_router(self_join_router, prefix="/api/v1")
app.include_router(onboarding_activate_router, prefix="/api/v1")
app.include_router(members_import_router, prefix="/api/v1")
app.include_router(members_router, prefix="/api/v1")
app.include_router(facilities_router, prefix="/api/v1")
app.include_router(facility_issues_router, prefix="/api/v1")
app.include_router(member_cards_router, prefix="/api/v1")
app.include_router(push_router, prefix="/api/v1")
app.include_router(trainings_router, prefix="/api/v1")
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


@app.get("/admin", include_in_schema=False)
@app.get("/admin/{full_path:path}", include_in_schema=False)
async def serve_admin_ui(full_path: str = "") -> FileResponse:
    """Serve the built Vue 3 Admin-UI static assets and SPA index.html fallback."""
    dist_dir = get_admin_ui_dist_dir().resolve()
    index_file = dist_dir / "index.html"
    if not index_file.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Admin UI bundle is not built (run npm run build in admin-ui/)",
        )

    cleaned = full_path.lstrip("/")
    if cleaned:
        candidate = (dist_dir / cleaned).resolve()
        if not candidate.is_relative_to(dist_dir):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Invalid asset path",
            )
        if candidate.is_file():
            return FileResponse(candidate)

    return FileResponse(index_file)
