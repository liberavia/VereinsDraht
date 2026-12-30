"""Discovery (/.well-known/vereinsdraht.json) and club branding settings endpoints."""

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.session import get_db_session
from app.models.audit_log import ActorType
from app.models.club_settings import ClubSettings
from app.schemas.settings import BrandingUpdateRequest, WellKnownResponse
from app.security.audit import append_audit_log
from app.security.rbac import AuthenticatedMember, require_board_or_admin

BRANDING_FIELDS: tuple[str, ...] = (
    "club_name",
    "logo_url",
    "primary_color",
    "secondary_color",
    "matrix_homeserver_url",
    "companion_api_url",
    "imprint_url",
    "privacy_url",
    "gdpr_controller_notice",
    "enabled_modules",
)


async def require_branding_admin(
    current: Annotated[AuthenticatedMember, Depends(require_board_or_admin)],
) -> str:
    """Require board or system administrator privileges for club branding updates."""
    return str(current.member.id)


def _build_default_branding(settings: Settings) -> WellKnownResponse:
    """Build default well-known branding metadata from static application settings."""
    return WellKnownResponse(
        club_name=settings.club_name,
        logo_url=None,
        primary_color="#1e40af",
        secondary_color="#0f172a",
        matrix_homeserver_url=settings.continuwuity_url,
        companion_api_url=f"https://{settings.club_domain}",
        imprint_url=None,
        privacy_url=None,
        gdpr_controller_notice=None,
        enabled_modules=[],
    )


async def _load_singleton_settings(session: AsyncSession) -> ClubSettings | None:
    """Fetch the singleton ClubSettings row (id=1) if persisted."""
    stmt = select(ClubSettings).where(ClubSettings.id == 1)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def _get_effective_branding(session: AsyncSession) -> WellKnownResponse:
    """Return persisted club branding or fallback defaults from configuration."""
    record = await _load_singleton_settings(session)
    if record is None:
        return _build_default_branding(get_settings())
    return WellKnownResponse.model_validate(record)


def _copy_field_value(value: Any) -> Any:
    """Copy mutable list values before embedding them into audit diffs."""
    if isinstance(value, list):
        return list(value)
    return value


def _compute_branding_diff(
    existing: ClubSettings | None,
    new_values: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Compute {field: {before, after}} diff for changed branding fields."""
    diff: dict[str, dict[str, Any]] = {}
    for field in BRANDING_FIELDS:
        before_val = _copy_field_value(getattr(existing, field)) if existing is not None else None
        after_val = _copy_field_value(new_values[field])
        if before_val != after_val:
            diff[field] = {
                "before": before_val,
                "after": after_val,
            }
    return diff


well_known_router = APIRouter(tags=["discovery"])
router = APIRouter(prefix="/settings", tags=["settings"])


@well_known_router.get("/.well-known/vereinsdraht.json", response_model=WellKnownResponse)
async def get_well_known_vereinsdraht(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> WellKnownResponse:
    """Public discovery endpoint returning runtime club branding and endpoints."""
    return await _get_effective_branding(session)


@router.get("/branding", response_model=WellKnownResponse)
async def get_branding(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> WellKnownResponse:
    """Return the current club branding configuration."""
    return await _get_effective_branding(session)


@router.put("/branding", response_model=WellKnownResponse)
async def update_branding(
    payload: BrandingUpdateRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    actor_id: Annotated[str, Depends(require_branding_admin)],
) -> WellKnownResponse:
    """Upsert singleton club branding settings and append a tamper-evident audit entry."""
    existing = await _load_singleton_settings(session)
    defaults = _build_default_branding(get_settings())

    matrix_homeserver_url = (
        payload.matrix_homeserver_url
        if payload.matrix_homeserver_url is not None
        else (
            existing.matrix_homeserver_url
            if existing is not None
            else defaults.matrix_homeserver_url
        )
    )
    companion_api_url = (
        payload.companion_api_url
        if payload.companion_api_url is not None
        else (
            existing.companion_api_url if existing is not None else defaults.companion_api_url
        )
    )

    new_values: dict[str, Any] = {
        "club_name": payload.club_name,
        "logo_url": payload.logo_url,
        "primary_color": payload.primary_color,
        "secondary_color": payload.secondary_color,
        "matrix_homeserver_url": matrix_homeserver_url,
        "companion_api_url": companion_api_url,
        "imprint_url": payload.imprint_url,
        "privacy_url": payload.privacy_url,
        "gdpr_controller_notice": payload.gdpr_controller_notice,
        "enabled_modules": list(payload.enabled_modules),
    }

    diff = _compute_branding_diff(existing, new_values)
    now = datetime.now(UTC)

    if existing is None:
        record = ClubSettings(
            id=1,
            updated_at=now,
            **new_values,
        )
        session.add(record)
    else:
        for field, value in new_values.items():
            setattr(existing, field, value)
        existing.updated_at = now
        record = existing

    await append_audit_log(
        session,
        actor_id=actor_id,
        actor_type=ActorType.ADMIN,
        action="settings.branding.updated",
        target_resource="club_settings:1",
        metadata_diff=diff,
    )
    await session.commit()
    return WellKnownResponse.model_validate(record)
