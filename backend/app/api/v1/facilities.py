"""Version 1 API endpoints for training facility master data."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.models.training import Facility
from app.schemas.training import FacilityCreate, FacilityRead, FacilityUpdate
from app.security.audit import append_audit_log
from app.security.rbac import (
    DIVISION_MANAGEMENT_ROLES,
    AuthenticatedMember,
    get_current_member,
)
from app.services.onboarding import actor_type_for_authenticated

router = APIRouter(prefix="/facilities", tags=["facilities"])

_FACILITY_FIELDS: tuple[str, ...] = (
    "name",
    "address",
    "hall_section",
    "geo_lat",
    "geo_lng",
    "maps_url",
    "notes",
)
_NON_NULLABLE_FACILITY_FIELDS: frozenset[str] = frozenset({"name", "address"})


async def require_facility_manager(
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
) -> AuthenticatedMember:
    """Require admin, board, division head, or coach privileges to mutate facilities."""
    has_division_management = bool(current.division_ids_with_roles(DIVISION_MANAGEMENT_ROLES))
    if current.member.is_system_admin or current.is_board_anywhere() or has_division_management:
        return current
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Coach, division head, board, or system administrator privileges required",
    )


@router.get("", response_model=list[FacilityRead])
async def list_facilities(
    _current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[FacilityRead]:
    """List all configured training facilities ordered by name."""
    stmt = select(Facility).order_by(Facility.name.asc(), Facility.id.asc())
    facilities = (await session.execute(stmt)).scalars().all()
    return [FacilityRead.model_validate(facility) for facility in facilities]


@router.post("", status_code=status.HTTP_201_CREATED, response_model=FacilityRead)
async def create_facility(
    payload: FacilityCreate,
    current: Annotated[AuthenticatedMember, Depends(require_facility_manager)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FacilityRead:
    """Create a new training facility and record an audit log entry."""
    facility = Facility(
        name=payload.name,
        address=payload.address,
        hall_section=payload.hall_section,
        geo_lat=payload.geo_lat,
        geo_lng=payload.geo_lng,
        maps_url=payload.maps_url,
        notes=payload.notes,
    )
    session.add(facility)
    await session.flush()

    await append_audit_log(
        session,
        actor_id=str(current.member.id),
        actor_type=actor_type_for_authenticated(current),
        action="facility.created",
        target_resource=f"facility:{facility.id}",
        metadata_diff={
            "name": facility.name,
            "address": facility.address,
            "hall_section": facility.hall_section,
            "geo_lat": facility.geo_lat,
            "geo_lng": facility.geo_lng,
            "maps_url": facility.maps_url,
        },
    )
    await session.commit()
    return FacilityRead.model_validate(facility)


@router.patch("/{facility_id}", status_code=status.HTTP_200_OK, response_model=FacilityRead)
async def update_facility(
    facility_id: uuid.UUID,
    payload: FacilityUpdate,
    current: Annotated[AuthenticatedMember, Depends(require_facility_manager)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FacilityRead:
    """Update an existing training facility and record an audit diff."""
    facility = await session.get(Facility, facility_id)
    if facility is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Facility not found",
        )

    diff: dict[str, dict[str, Any]] = {}
    for field in _FACILITY_FIELDS:
        if field not in payload.model_fields_set:
            continue
        new_value = getattr(payload, field)
        if field in _NON_NULLABLE_FACILITY_FIELDS and new_value is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"{field} must not be null",
            )
        old_value = getattr(facility, field)
        if new_value != old_value:
            diff[field] = {"before": old_value, "after": new_value}
            setattr(facility, field, new_value)

    if diff:
        facility.updated_at = datetime.now(UTC)

    await append_audit_log(
        session,
        actor_id=str(current.member.id),
        actor_type=actor_type_for_authenticated(current),
        action="facility.updated",
        target_resource=f"facility:{facility.id}",
        metadata_diff=diff,
    )
    await session.commit()
    return FacilityRead.model_validate(facility)


@router.delete("/{facility_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_facility(
    facility_id: uuid.UUID,
    current: Annotated[AuthenticatedMember, Depends(require_facility_manager)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """Delete a training facility and record an audit log entry."""
    facility = await session.get(Facility, facility_id)
    if facility is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Facility not found",
        )

    metadata_diff = {
        "name": facility.name,
        "address": facility.address,
    }
    await session.delete(facility)
    await session.flush()

    await append_audit_log(
        session,
        actor_id=str(current.member.id),
        actor_type=actor_type_for_authenticated(current),
        action="facility.deleted",
        target_resource=f"facility:{facility_id}",
        metadata_diff=metadata_diff,
    )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
