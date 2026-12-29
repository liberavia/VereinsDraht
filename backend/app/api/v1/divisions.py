"""Version 1 API endpoints for club division CRUD operations."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.models.division import Division
from app.schemas.member import DivisionCreate, DivisionRead
from app.schemas.onboarding import DivisionUpdateRequest
from app.security.audit import append_audit_log
from app.security.rbac import (
    AuthenticatedMember,
    get_current_member,
    require_board_or_admin,
)
from app.services.onboarding import actor_type_for_authenticated

router = APIRouter(prefix="/divisions", tags=["divisions"])

_NULLABLE_DIVISION_FIELDS: tuple[str, ...] = (
    "matrix_space_id",
    "announcements_room_id",
    "team_chat_room_id",
)


@router.get("", response_model=list[DivisionRead])
async def list_divisions(
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[DivisionRead]:
    """List divisions visible to the authenticated member, ordered by slug."""
    if current.member.is_system_admin or current.is_board_anywhere():
        stmt = select(Division).order_by(Division.slug.asc())
    else:
        assigned_ids = list(current.division_roles.keys())
        if not assigned_ids:
            return []
        stmt = (
            select(Division)
            .where(Division.id.in_(assigned_ids))
            .order_by(Division.slug.asc())
        )

    result = await session.execute(stmt)
    divisions = result.scalars().all()
    return [DivisionRead.model_validate(division) for division in divisions]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=DivisionRead,
)
async def create_division(
    payload: DivisionCreate,
    current: Annotated[AuthenticatedMember, Depends(require_board_or_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> DivisionRead:
    """Create a new club division and append an audit log entry."""
    existing_stmt = select(Division).where(Division.slug == payload.slug)
    existing = (await session.execute(existing_stmt)).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A division with this slug already exists",
        )

    division = Division(
        slug=payload.slug,
        name=payload.name,
        matrix_space_id=payload.matrix_space_id,
        announcements_room_id=payload.announcements_room_id,
        team_chat_room_id=payload.team_chat_room_id,
    )
    session.add(division)

    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A division with this slug already exists",
        ) from exc

    await append_audit_log(
        session,
        actor_id=str(current.member.id),
        actor_type=actor_type_for_authenticated(current),
        action="division.created",
        target_resource=f"division:{division.id}",
        metadata_diff={
            "slug": division.slug,
            "name": division.name,
            "matrix_space_id": division.matrix_space_id,
            "announcements_room_id": division.announcements_room_id,
            "team_chat_room_id": division.team_chat_room_id,
        },
    )
    await session.commit()
    return DivisionRead.model_validate(division)


@router.patch(
    "/{division_id}",
    status_code=status.HTTP_200_OK,
    response_model=DivisionRead,
)
async def update_division(
    division_id: uuid.UUID,
    payload: DivisionUpdateRequest,
    current: Annotated[AuthenticatedMember, Depends(require_board_or_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> DivisionRead:
    """Update an existing club division and append an audit log diff."""
    division = await session.get(Division, division_id)
    if division is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Division not found",
        )

    diff: dict[str, dict[str, Any]] = {}
    if payload.name is not None and payload.name != division.name:
        diff["name"] = {"before": division.name, "after": payload.name}
        division.name = payload.name

    for field in _NULLABLE_DIVISION_FIELDS:
        if field in payload.model_fields_set:
            new_value = getattr(payload, field)
            old_value = getattr(division, field)
            if new_value != old_value:
                diff[field] = {"before": old_value, "after": new_value}
                setattr(division, field, new_value)

    if diff:
        division.updated_at = datetime.now(UTC)

    await append_audit_log(
        session,
        actor_id=str(current.member.id),
        actor_type=actor_type_for_authenticated(current),
        action="division.updated",
        target_resource=f"division:{division.id}",
        metadata_diff=diff,
    )
    await session.commit()
    return DivisionRead.model_validate(division)
