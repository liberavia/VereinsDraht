"""Idempotent scheduler service generating upcoming TrainingSession occurrences."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.training import TrainingSeries, TrainingSession


def _normalize_utc(dt: datetime) -> datetime:
    """Convert any datetime to a timezone-aware UTC datetime."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _combine_utc(date_value: datetime, time_value: time) -> datetime:
    """Combine a date and wall-clock/UTC time into a UTC-aware datetime."""
    tz = time_value.tzinfo if time_value.tzinfo is not None else UTC
    return datetime.combine(date_value.date(), time_value, tzinfo=tz).astimezone(UTC)


async def generate_upcoming_sessions(
    session: AsyncSession,
    *,
    horizon_days: int = 14,
    now: datetime | None = None,
    division_id: uuid.UUID | None = None,
) -> list[TrainingSession]:
    """Generate missing TrainingSession rows for active series inside the horizon window."""
    if horizon_days < 0:
        raise ValueError("horizon_days must be non-negative")

    now_utc = _normalize_utc(now if now is not None else datetime.now(UTC))
    window_end = now_utc + timedelta(days=horizon_days)

    series_stmt = select(TrainingSeries).where(TrainingSeries.active.is_(True))
    if division_id is not None:
        series_stmt = series_stmt.where(TrainingSeries.division_id == division_id)
    series_stmt = series_stmt.order_by(TrainingSeries.created_at.asc(), TrainingSeries.id.asc())

    series_list = list((await session.execute(series_stmt)).scalars().all())
    if not series_list:
        return []

    total_days = (window_end.date() - now_utc.date()).days + 1
    candidates: list[tuple[TrainingSeries, datetime, datetime]] = []

    for series in series_list:
        for offset in range(total_days):
            day_dt = now_utc + timedelta(days=offset)
            if day_dt.weekday() != series.weekday:
                continue
            starts_at = _combine_utc(day_dt, series.start_time)
            ends_at = _combine_utc(day_dt, series.end_time)
            if now_utc <= starts_at <= window_end:
                candidates.append((series, starts_at, ends_at))

    if not candidates:
        return []

    series_ids = [series.id for series in series_list]
    existing_stmt = select(TrainingSession.series_id, TrainingSession.starts_at).where(
        TrainingSession.series_id.in_(series_ids),
        TrainingSession.starts_at >= now_utc,
        TrainingSession.starts_at <= window_end,
    )
    existing_rows = (await session.execute(existing_stmt)).all()
    existing_keys: set[tuple[uuid.UUID, datetime]] = {
        (row_series_id, _normalize_utc(row_starts_at))
        for row_series_id, row_starts_at in existing_rows
        if row_series_id is not None
    }

    created: list[TrainingSession] = []
    for series, starts_at, ends_at in candidates:
        key = (series.id, starts_at)
        if key in existing_keys:
            continue
        new_session = TrainingSession(
            series_id=series.id,
            division_id=series.division_id,
            facility_id=series.facility_id,
            title=series.title,
            starts_at=starts_at,
            ends_at=ends_at,
            cancelled=False,
        )
        session.add(new_session)
        existing_keys.add(key)
        created.append(new_session)

    if created:
        await session.flush()

    return created
