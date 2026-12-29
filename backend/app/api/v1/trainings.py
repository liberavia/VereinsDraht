"""Version 1 API endpoints for training series, session generation, and RSVPs."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.session import get_db_session
from app.models.division import Division, DivisionRole
from app.models.training import (
    Facility,
    RsvpStatus,
    TrainingRsvp,
    TrainingSeries,
    TrainingSession,
)
from app.schemas.training import (
    RsvpEntryRead,
    RsvpSubmitRequest,
    SessionRsvpSummaryResponse,
    TrainingSeriesCreate,
    TrainingSeriesRead,
    TrainingSeriesUpdate,
    TrainingSessionGenerateRequest,
    TrainingSessionGenerateResponse,
    TrainingSessionRead,
)
from app.security.audit import append_audit_log
from app.security.rbac import AuthenticatedMember, get_current_member
from app.services.onboarding import actor_type_for_authenticated
from app.services.training_scheduler import generate_upcoming_sessions

router = APIRouter(prefix="/trainings", tags=["trainings"])

_SERIES_UPDATE_FIELDS: tuple[str, ...] = (
    "facility_id",
    "title",
    "weekday",
    "start_time",
    "end_time",
    "lead_time_hours",
    "active",
)
_NON_NULLABLE_SERIES_FIELDS: frozenset[str] = frozenset(
    {"title", "weekday", "start_time", "end_time", "lead_time_hours", "active"}
)


def _is_admin_or_board(current: AuthenticatedMember) -> bool:
    """Return True if actor has club-wide admin or board privileges."""
    return current.member.is_system_admin or current.is_board_anywhere()


def _managed_division_ids(current: AuthenticatedMember) -> list[uuid.UUID]:
    """Return division IDs where the actor holds the COACH role."""
    return [
        div_id
        for div_id, role in current.division_roles.items()
        if role == DivisionRole.COACH
    ]


def _require_division_manager(current: AuthenticatedMember, division_id: uuid.UUID) -> None:
    """Ensure actor can manage training series/generation for the given division."""
    if _is_admin_or_board(current):
        return
    if current.has_division_role(division_id, {DivisionRole.COACH}):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Insufficient permissions to manage trainings for this division",
    )


def _require_division_member(current: AuthenticatedMember, division_id: uuid.UUID) -> None:
    """Ensure actor belongs to the given division or is admin/board."""
    if _is_admin_or_board(current):
        return
    if division_id in current.division_roles:
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Insufficient permissions for this division",
    )


def _normalize_utc(dt: datetime) -> datetime:
    """Convert any datetime to timezone-aware UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _serialize_audit_value(value: Any) -> Any:
    """Convert UUID/time objects into JSON-serializable audit log values."""
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, time):
        return value.isoformat()
    return value


def _session_to_read(
    training_session: TrainingSession,
    counts: dict[RsvpStatus, int] | None = None,
) -> TrainingSessionRead:
    """Serialize a TrainingSession ORM row along with aggregated RSVP counts."""
    status_counts = counts or {}
    return TrainingSessionRead(
        id=training_session.id,
        series_id=training_session.series_id,
        division_id=training_session.division_id,
        facility_id=training_session.facility_id,
        title=training_session.title,
        starts_at=training_session.starts_at,
        ends_at=training_session.ends_at,
        cancelled=training_session.cancelled,
        yes_count=status_counts.get(RsvpStatus.YES, 0),
        no_count=status_counts.get(RsvpStatus.NO, 0),
        maybe_count=status_counts.get(RsvpStatus.MAYBE, 0),
        created_at=training_session.created_at,
        updated_at=training_session.updated_at,
    )


@router.get("/series", response_model=list[TrainingSeriesRead])
async def list_training_series(
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    division_id: Annotated[uuid.UUID | None, Query()] = None,
) -> list[TrainingSeriesRead]:
    """List recurring training series within the actor's visible divisions."""
    stmt = select(TrainingSeries)

    if division_id is not None:
        _require_division_member(current, division_id)
        stmt = stmt.where(TrainingSeries.division_id == division_id)
    elif not _is_admin_or_board(current):
        visible_ids = list(current.division_roles.keys())
        if not visible_ids:
            return []
        stmt = stmt.where(TrainingSeries.division_id.in_(visible_ids))

    stmt = stmt.order_by(
        TrainingSeries.weekday.asc(),
        TrainingSeries.start_time.asc(),
        TrainingSeries.title.asc(),
    )
    series_rows = (await session.execute(stmt)).scalars().all()
    return [TrainingSeriesRead.model_validate(series) for series in series_rows]


@router.post("/series", status_code=status.HTTP_201_CREATED, response_model=TrainingSeriesRead)
async def create_training_series(
    payload: TrainingSeriesCreate,
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TrainingSeriesRead:
    """Create a recurring training series for a division and append an audit log."""
    _require_division_manager(current, payload.division_id)

    division = await session.get(Division, payload.division_id)
    if division is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Division not found",
        )

    if payload.facility_id is not None:
        facility = await session.get(Facility, payload.facility_id)
        if facility is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Facility not found",
            )

    series = TrainingSeries(
        division_id=payload.division_id,
        facility_id=payload.facility_id,
        title=payload.title,
        weekday=payload.weekday,
        start_time=payload.start_time,
        end_time=payload.end_time,
        lead_time_hours=payload.lead_time_hours,
        active=payload.active,
    )
    session.add(series)
    await session.flush()

    await append_audit_log(
        session,
        actor_id=str(current.member.id),
        actor_type=actor_type_for_authenticated(current),
        action="training_series.created",
        target_resource=f"training_series:{series.id}",
        metadata_diff={
            "division_id": str(series.division_id),
            "facility_id": str(series.facility_id) if series.facility_id is not None else None,
            "title": series.title,
            "weekday": series.weekday,
            "start_time": series.start_time.isoformat(),
            "end_time": series.end_time.isoformat(),
            "lead_time_hours": series.lead_time_hours,
            "active": series.active,
        },
    )
    await session.commit()
    return TrainingSeriesRead.model_validate(series)


@router.patch(
    "/series/{series_id}",
    status_code=status.HTTP_200_OK,
    response_model=TrainingSeriesRead,
)
async def update_training_series(
    series_id: uuid.UUID,
    payload: TrainingSeriesUpdate,
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TrainingSeriesRead:
    """Update a recurring training series within the actor's division scope."""
    series = await session.get(TrainingSeries, series_id)
    if series is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Training series not found",
        )

    _require_division_manager(current, series.division_id)

    if "facility_id" in payload.model_fields_set and payload.facility_id is not None:
        facility = await session.get(Facility, payload.facility_id)
        if facility is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Facility not found",
            )

    diff: dict[str, dict[str, Any]] = {}
    for field in _SERIES_UPDATE_FIELDS:
        if field not in payload.model_fields_set:
            continue
        new_value = getattr(payload, field)
        if field in _NON_NULLABLE_SERIES_FIELDS and new_value is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"{field} must not be null",
            )
        old_value = getattr(series, field)
        if new_value != old_value:
            diff[field] = {
                "before": _serialize_audit_value(old_value),
                "after": _serialize_audit_value(new_value),
            }
            setattr(series, field, new_value)

    if series.end_time.replace(tzinfo=None) <= series.start_time.replace(tzinfo=None):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="end_time must be after start_time",
        )

    if diff:
        series.updated_at = datetime.now(UTC)

    await append_audit_log(
        session,
        actor_id=str(current.member.id),
        actor_type=actor_type_for_authenticated(current),
        action="training_series.updated",
        target_resource=f"training_series:{series.id}",
        metadata_diff=diff,
    )
    await session.commit()
    return TrainingSeriesRead.model_validate(series)


@router.post(
    "/series/generate",
    status_code=status.HTTP_200_OK,
    response_model=TrainingSessionGenerateResponse,
)
async def generate_sessions_endpoint(
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    horizon_days: Annotated[int | None, Query(ge=1, le=365)] = None,
    division_id: Annotated[uuid.UUID | None, Query()] = None,
    payload: TrainingSessionGenerateRequest | None = None,
) -> TrainingSessionGenerateResponse:
    """Materialize upcoming training sessions idempotently within permitted division scope."""
    effective_horizon = (
        horizon_days
        if horizon_days is not None
        else (payload.horizon_days if payload is not None else 14)
    )
    effective_division_id = (
        division_id
        if division_id is not None
        else (payload.division_id if payload is not None else None)
    )

    is_club_admin = _is_admin_or_board(current)
    coached_division_ids = _managed_division_ids(current)
    if not is_club_admin and not coached_division_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Coach, board, or system administrator privileges required",
        )

    created_sessions: list[TrainingSession] = []
    if effective_division_id is not None:
        _require_division_manager(current, effective_division_id)
        created_sessions = await generate_upcoming_sessions(
            session,
            horizon_days=effective_horizon,
            division_id=effective_division_id,
        )
    elif is_club_admin:
        created_sessions = await generate_upcoming_sessions(
            session,
            horizon_days=effective_horizon,
        )
    else:
        for coached_id in coached_division_ids:
            created_sessions.extend(
                await generate_upcoming_sessions(
                    session,
                    horizon_days=effective_horizon,
                    division_id=coached_id,
                )
            )
        created_sessions.sort(key=lambda item: (item.starts_at, str(item.id)))

    await append_audit_log(
        session,
        actor_id=str(current.member.id),
        actor_type=actor_type_for_authenticated(current),
        action="training_sessions.generated",
        target_resource=(
            f"division:{effective_division_id}"
            if effective_division_id is not None
            else "training_series:all"
        ),
        metadata_diff={
            "horizon_days": effective_horizon,
            "division_id": (
                str(effective_division_id) if effective_division_id is not None else None
            ),
            "created_count": len(created_sessions),
        },
    )
    await session.commit()

    return TrainingSessionGenerateResponse(
        created_count=len(created_sessions),
        sessions=[_session_to_read(item) for item in created_sessions],
    )


@router.get("/sessions", response_model=list[TrainingSessionRead])
async def list_training_sessions(
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    division_id: Annotated[uuid.UUID | None, Query()] = None,
    from_ts: Annotated[datetime | None, Query(alias="from")] = None,
    to_ts: Annotated[datetime | None, Query(alias="to")] = None,
) -> list[TrainingSessionRead]:
    """List upcoming training sessions with live RSVP counts."""
    stmt = select(TrainingSession)

    if division_id is not None:
        _require_division_member(current, division_id)
        stmt = stmt.where(TrainingSession.division_id == division_id)
    elif not _is_admin_or_board(current):
        visible_ids = list(current.division_roles.keys())
        if not visible_ids:
            return []
        stmt = stmt.where(TrainingSession.division_id.in_(visible_ids))

    if from_ts is not None:
        stmt = stmt.where(TrainingSession.starts_at >= _normalize_utc(from_ts))
    else:
        stmt = stmt.where(TrainingSession.ends_at >= datetime.now(UTC))

    if to_ts is not None:
        stmt = stmt.where(TrainingSession.starts_at <= _normalize_utc(to_ts))

    stmt = stmt.order_by(TrainingSession.starts_at.asc(), TrainingSession.id.asc())
    sessions_list = list((await session.execute(stmt)).scalars().all())
    if not sessions_list:
        return []

    session_ids = [item.id for item in sessions_list]
    counts_stmt = (
        select(TrainingRsvp.session_id, TrainingRsvp.status, func.count(TrainingRsvp.id))
        .where(TrainingRsvp.session_id.in_(session_ids))
        .group_by(TrainingRsvp.session_id, TrainingRsvp.status)
    )
    counts_by_session: dict[uuid.UUID, dict[RsvpStatus, int]] = {}
    for row_session_id, row_status, row_count in (await session.execute(counts_stmt)).all():
        counts_by_session.setdefault(row_session_id, {})[row_status] = int(row_count)

    return [
        _session_to_read(item, counts_by_session.get(item.id))
        for item in sessions_list
    ]


@router.post(
    "/sessions/{session_id}/rsvp",
    status_code=status.HTTP_200_OK,
    response_model=RsvpEntryRead,
)
async def submit_session_rsvp(
    session_id: uuid.UUID,
    payload: RsvpSubmitRequest,
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> RsvpEntryRead:
    """Create or update the authenticated member's RSVP for a training session."""
    training_session = await session.get(TrainingSession, session_id)
    if training_session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Training session not found",
        )

    _require_division_member(current, training_session.division_id)

    existing_stmt = select(TrainingRsvp).where(
        TrainingRsvp.session_id == training_session.id,
        TrainingRsvp.member_id == current.member.id,
    )
    rsvp = (await session.execute(existing_stmt)).scalar_one_or_none()
    now = datetime.now(UTC)

    if rsvp is None:
        rsvp = TrainingRsvp(
            session_id=training_session.id,
            member_id=current.member.id,
            status=payload.status,
            note=payload.note,
            updated_at=now,
        )
        session.add(rsvp)
    else:
        rsvp.status = payload.status
        rsvp.note = payload.note
        rsvp.updated_at = now

    await session.commit()

    return RsvpEntryRead(
        member_id=current.member.id,
        display_name=current.member.display_name,
        status=rsvp.status,
        note=rsvp.note,
        updated_at=rsvp.updated_at,
    )


@router.get(
    "/sessions/{session_id}/rsvps",
    status_code=status.HTTP_200_OK,
    response_model=SessionRsvpSummaryResponse,
)
async def get_session_rsvps(
    session_id: uuid.UUID,
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> SessionRsvpSummaryResponse:
    """Return live RSVP counts and full respondent list for a training session."""
    training_session = await session.get(TrainingSession, session_id)
    if training_session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Training session not found",
        )

    _require_division_member(current, training_session.division_id)

    rsvps_stmt = (
        select(TrainingRsvp)
        .options(selectinload(TrainingRsvp.member))
        .where(TrainingRsvp.session_id == training_session.id)
        .order_by(TrainingRsvp.updated_at.desc(), TrainingRsvp.id.asc())
    )
    rsvps = list((await session.execute(rsvps_stmt)).scalars().all())

    yes_count = sum(1 for item in rsvps if item.status == RsvpStatus.YES)
    no_count = sum(1 for item in rsvps if item.status == RsvpStatus.NO)
    maybe_count = sum(1 for item in rsvps if item.status == RsvpStatus.MAYBE)

    entries = [
        RsvpEntryRead(
            member_id=item.member_id,
            display_name=item.member.display_name if item.member is not None else "",
            status=item.status,
            note=item.note,
            updated_at=item.updated_at,
        )
        for item in rsvps
    ]

    return SessionRsvpSummaryResponse(
        session_id=training_session.id,
        title=training_session.title,
        starts_at=training_session.starts_at,
        ends_at=training_session.ends_at,
        yes_count=yes_count,
        no_count=no_count,
        maybe_count=maybe_count,
        total_responses=len(entries),
        entries=entries,
    )
