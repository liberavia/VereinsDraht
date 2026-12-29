"""Unit, ASGI RBAC, and live PostgreSQL tests for facilities, trainings, and RSVPs."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import FastAPI, Header, HTTPException, status
from pydantic import ValidationError
from sqlalchemy import Connection, UniqueConstraint, inspect, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from alembic import command
from app.api.v1.facilities import router as facilities_router
from app.api.v1.trainings import router as trainings_router
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import check_db_connection, create_engine_from_url, get_db_session
from app.models.audit_log import AuditLog
from app.models.auth_token import AuthToken, TokenType
from app.models.division import Division, DivisionRole
from app.models.member import Member, MemberDivision, MemberStatus
from app.models.training import (
    Facility,
    RsvpStatus,
    TrainingRsvp,
    TrainingSeries,
    TrainingSession,
)
from app.schemas.training import (
    FacilityCreate,
    RsvpSubmitRequest,
    TrainingSeriesCreate,
    TrainingSeriesUpdate,
)
from app.security.audit import verify_audit_chain
from app.security.rbac import AuthenticatedMember, get_current_member
from app.security.tokens import generate_raw_token, hash_token
from app.services.training_scheduler import generate_upcoming_sessions

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"


def _create_test_app() -> FastAPI:
    """Build a standalone FastAPI test app mounting facilities and trainings routers."""
    test_app = FastAPI(title="VereinsDraht Facilities & Trainings Test App")
    test_app.include_router(facilities_router, prefix="/api/v1")
    test_app.include_router(trainings_router, prefix="/api/v1")
    return test_app


class _FakeScalarResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)


class _FakeResult:
    def __init__(
        self,
        *,
        scalar: Any = None,
        scalars: list[Any] | None = None,
        rows: list[Any] | None = None,
    ) -> None:
        self._scalar = scalar
        self._scalars = scalars if scalars is not None else []
        self._rows = rows if rows is not None else []

    def scalar_one_or_none(self) -> Any:
        return self._scalar

    def scalars(self) -> _FakeScalarResult:
        return _FakeScalarResult(self._scalars)

    def all(self) -> list[Any]:
        return list(self._rows)


def _normalize_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class _InMemoryTrainingSession:
    """In-memory AsyncSession double for unit testing scheduler and RBAC endpoints."""

    def __init__(
        self,
        *,
        divisions: list[Division] | None = None,
        facilities: list[Facility] | None = None,
        series: list[TrainingSeries] | None = None,
        sessions: list[TrainingSession] | None = None,
        rsvps: list[TrainingRsvp] | None = None,
        members: list[Member] | None = None,
    ) -> None:
        self.bind = SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))
        self.divisions: dict[uuid.UUID, Division] = {d.id: d for d in (divisions or [])}
        self.facilities: dict[uuid.UUID, Facility] = {f.id: f for f in (facilities or [])}
        self.series: dict[uuid.UUID, TrainingSeries] = {s.id: s for s in (series or [])}
        self.sessions: dict[uuid.UUID, TrainingSession] = {s.id: s for s in (sessions or [])}
        self.rsvps: dict[uuid.UUID, TrainingRsvp] = {r.id: r for r in (rsvps or [])}
        self.members: dict[uuid.UUID, Member] = {m.id: m for m in (members or [])}
        self.audit_logs: list[AuditLog] = []
        self.committed = 0

    def add(self, instance: Any) -> None:
        now = datetime.now(UTC)
        if isinstance(instance, Facility):
            if instance.id is None:
                instance.id = uuid.uuid4()
            if instance.created_at is None:
                instance.created_at = now
            if instance.updated_at is None:
                instance.updated_at = now
            self.facilities[instance.id] = instance
        elif isinstance(instance, TrainingSeries):
            if instance.id is None:
                instance.id = uuid.uuid4()
            if instance.lead_time_hours is None:
                instance.lead_time_hours = 24
            if instance.active is None:
                instance.active = True
            if instance.created_at is None:
                instance.created_at = now
            if instance.updated_at is None:
                instance.updated_at = now
            self.series[instance.id] = instance
        elif isinstance(instance, TrainingSession):
            if instance.id is None:
                instance.id = uuid.uuid4()
            if instance.cancelled is None:
                instance.cancelled = False
            if instance.created_at is None:
                instance.created_at = now
            if instance.updated_at is None:
                instance.updated_at = now
            self.sessions[instance.id] = instance
        elif isinstance(instance, TrainingRsvp):
            if instance.id is None:
                instance.id = uuid.uuid4()
            if instance.updated_at is None:
                instance.updated_at = now
            if instance.member is None and instance.member_id in self.members:
                instance.member = self.members[instance.member_id]
            self.rsvps[instance.id] = instance
        elif isinstance(instance, AuditLog):
            if instance.id is None:
                instance.id = len(self.audit_logs) + 1
            self.audit_logs.append(instance)

    async def get(self, model: type[Any], pk: uuid.UUID) -> Any:
        if model is Division:
            return self.divisions.get(pk)
        if model is Facility:
            return self.facilities.get(pk)
        if model is TrainingSeries:
            return self.series.get(pk)
        if model is TrainingSession:
            return self.sessions.get(pk)
        return None

    async def delete(self, instance: Any) -> None:
        if isinstance(instance, Facility):
            self.facilities.pop(instance.id, None)

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.committed += 1

    async def execute(self, stmt: Any) -> _FakeResult:
        compiled = stmt.compile()
        sql = str(compiled)
        params = compiled.params

        if "FROM audit_logs" in sql:
            latest = self.audit_logs[-1].entry_hash if self.audit_logs else None
            return _FakeResult(scalar=latest)

        if "FROM facilities" in sql:
            rows = sorted(self.facilities.values(), key=lambda f: (f.name, str(f.id)))
            return _FakeResult(scalars=rows)

        if "FROM training_series" in sql:
            rows = list(self.series.values())
            if "training_series.active IS true" in sql or "training_series.active = 1" in sql:
                rows = [item for item in rows if item.active]
            div_ids = self._extract_uuid_params(params, "division_id")
            if div_ids:
                rows = [item for item in rows if item.division_id in div_ids]
            rows.sort(key=lambda s: (s.weekday, s.start_time, s.title))
            return _FakeResult(scalars=rows)

        if "SELECT training_sessions.series_id, training_sessions.starts_at" in sql:
            series_ids = self._extract_uuid_params(params, "series_id")
            start_bound = params.get("starts_at_1")
            end_bound = params.get("starts_at_2")
            matched_rows = []
            for item in self.sessions.values():
                if series_ids and item.series_id not in series_ids:
                    continue
                item_start = _normalize_utc(item.starts_at)
                if start_bound is not None and item_start < _normalize_utc(start_bound):
                    continue
                if end_bound is not None and item_start > _normalize_utc(end_bound):
                    continue
                matched_rows.append((item.series_id, item.starts_at))
            return _FakeResult(rows=matched_rows)

        if "FROM training_sessions" in sql:
            rows = list(self.sessions.values())
            div_ids = self._extract_uuid_params(params, "division_id")
            if div_ids:
                rows = [item for item in rows if item.division_id in div_ids]
            for key, value in params.items():
                if key.startswith("starts_at_") and " >= " in sql:
                    if key == "starts_at_1" and "training_sessions.starts_at >=" in sql:
                        rows = [
                            item
                            for item in rows
                            if _normalize_utc(item.starts_at) >= _normalize_utc(value)
                        ]
                    elif "training_sessions.starts_at <=" in sql:
                        rows = [
                            item
                            for item in rows
                            if _normalize_utc(item.starts_at) <= _normalize_utc(value)
                        ]
                if key.startswith("ends_at_") and "training_sessions.ends_at >=" in sql:
                    rows = [
                        item
                        for item in rows
                        if _normalize_utc(item.ends_at) >= _normalize_utc(value)
                    ]
            rows.sort(key=lambda item: (item.starts_at, str(item.id)))
            return _FakeResult(scalars=rows)

        if "GROUP BY training_rsvps.session_id, training_rsvps.status" in sql:
            session_ids = self._extract_uuid_params(params, "session_id")
            counts: dict[tuple[uuid.UUID, RsvpStatus], int] = {}
            for rsvp in self.rsvps.values():
                if session_ids and rsvp.session_id not in session_ids:
                    continue
                key = (rsvp.session_id, rsvp.status)
                counts[key] = counts.get(key, 0) + 1
            return _FakeResult(rows=[(sid, st, cnt) for (sid, st), cnt in counts.items()])

        if "FROM training_rsvps" in sql:
            session_ids = self._extract_uuid_params(params, "session_id")
            member_ids = self._extract_uuid_params(params, "member_id")
            rows = [
                rsvp
                for rsvp in self.rsvps.values()
                if (not session_ids or rsvp.session_id in session_ids)
                and (not member_ids or rsvp.member_id in member_ids)
            ]
            for rsvp in rows:
                if rsvp.member is None and rsvp.member_id in self.members:
                    rsvp.member = self.members[rsvp.member_id]
            rows.sort(key=lambda r: (r.updated_at, str(r.id)), reverse=True)
            if member_ids:
                return _FakeResult(scalar=rows[0] if rows else None, scalars=rows)
            return _FakeResult(scalars=rows)

        raise AssertionError(f"Unhandled query in _InMemoryTrainingSession: {sql}")

    @staticmethod
    def _extract_uuid_params(params: dict[str, Any], prefix: str) -> set[uuid.UUID]:
        values: set[uuid.UUID] = set()
        for key, raw in params.items():
            if not key.startswith(prefix):
                continue
            if isinstance(raw, (list, tuple, set)):
                values.update(raw)
            elif raw is not None:
                values.add(raw)
        return values


def _build_authenticated_member(
    *,
    display_name: str,
    is_system_admin: bool = False,
    division_roles: list[tuple[Division, DivisionRole]] | None = None,
) -> tuple[Member, AuthenticatedMember]:
    member = Member(
        id=uuid.uuid4(),
        display_name=display_name,
        email=f"{uuid.uuid4().hex[:8]}@verein.localhost",
        is_system_admin=is_system_admin,
        status=MemberStatus.ACTIVE,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    memberships = []
    for division, role in division_roles or []:
        memberships.append(
            MemberDivision(
                id=uuid.uuid4(),
                member_id=member.id,
                division_id=division.id,
                role=role,
                member=member,
                division=division,
            )
        )
    member.division_memberships = memberships
    token = AuthToken(
        id=uuid.uuid4(),
        member_id=member.id,
        token_hash=hash_token(generate_raw_token()),
        token_type=TokenType.SESSION,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        metadata_json={},
        created_at=datetime.now(UTC),
    )
    return member, AuthenticatedMember.from_member(member=member, session_token=token)


def test_training_schemas_validation() -> None:
    """Validate Pydantic v2 constraints on Facility, TrainingSeries, and RSVP schemas."""
    series = TrainingSeriesCreate(
        division_id=uuid.uuid4(),
        title="  Mittwochstraining  ",
        weekday=2,
        start_time=time(18, 0),
        end_time=time(19, 30),
        lead_time_hours=24,
    )
    assert series.title == "Mittwochstraining"

    with pytest.raises(ValidationError):
        TrainingSeriesCreate(
            division_id=uuid.uuid4(),
            title="Bad weekday low",
            weekday=-1,
            start_time=time(18, 0),
            end_time=time(19, 0),
        )

    with pytest.raises(ValidationError):
        TrainingSeriesCreate(
            division_id=uuid.uuid4(),
            title="Bad weekday high",
            weekday=7,
            start_time=time(18, 0),
            end_time=time(19, 0),
        )

    with pytest.raises(ValidationError):
        TrainingSeriesCreate(
            division_id=uuid.uuid4(),
            title="Equal times",
            weekday=1,
            start_time=time(18, 0),
            end_time=time(18, 0),
        )

    with pytest.raises(ValidationError):
        TrainingSeriesCreate(
            division_id=uuid.uuid4(),
            title="End before start",
            weekday=1,
            start_time=time(19, 0),
            end_time=time(18, 0),
        )

    with pytest.raises(ValidationError):
        TrainingSeriesCreate(
            division_id=uuid.uuid4(),
            title="Negative lead time",
            weekday=1,
            start_time=time(18, 0),
            end_time=time(19, 0),
            lead_time_hours=-1,
        )

    with pytest.raises(ValidationError):
        TrainingSeriesUpdate(start_time=time(20, 0), end_time=time(19, 0))

    with pytest.raises(ValidationError):
        FacilityCreate(name="   ", address="Sportplatz 1")

    with pytest.raises(ValidationError):
        FacilityCreate(name="Sporthalle", address="   ")

    with pytest.raises(ValidationError):
        FacilityCreate(name="Sporthalle", address="Weg 1", geo_lat=95.0)

    rsvp = RsvpSubmitRequest(status=RsvpStatus.MAYBE, note="   ")
    assert rsvp.note is None


def test_training_models_metadata_and_constraints() -> None:
    """Inspect SQLAlchemy metadata tables, constraints, and cascade rules."""
    expected_tables = {
        "facilities",
        "training_series",
        "training_sessions",
        "training_rsvps",
    }
    assert expected_tables.issubset(set(Base.metadata.tables.keys()))

    sessions_table = Base.metadata.tables["training_sessions"]
    session_uq_names = {
        c.name for c in sessions_table.constraints if isinstance(c, UniqueConstraint)
    }
    assert "uq_training_sessions_series_id_starts_at" in session_uq_names

    rsvps_table = Base.metadata.tables["training_rsvps"]
    rsvp_uq_names = {
        c.name for c in rsvps_table.constraints if isinstance(c, UniqueConstraint)
    }
    assert "uq_training_rsvps_session_id_member_id" in rsvp_uq_names

    mapper = inspect(TrainingSession)
    rsvps_rel = mapper.relationships["rsvps"]
    assert "delete-orphan" in rsvps_rel.cascade
    assert rsvps_rel.passive_deletes is True
    assert [member.value for member in RsvpStatus] == ["YES", "NO", "MAYBE"]


def test_alembic_0004_revision_chain() -> None:
    """Verify migration 0004 links directly after 0003_club_settings."""
    cfg = Config(str(ALEMBIC_INI_PATH))
    script_dir = ScriptDirectory.from_config(cfg)
    rev = script_dir.get_revision("0004_facilities_trainings_rsvp")
    assert rev is not None
    assert rev.down_revision == "0003_club_settings"


async def test_scheduler_idempotency_unit() -> None:
    """Verify generate_upcoming_sessions skips inactive series and creates zero duplicates."""
    div_a = uuid.uuid4()
    div_b = uuid.uuid4()
    fac_id = uuid.uuid4()
    now = datetime(2026, 12, 28, 10, 0, tzinfo=UTC)  # Monday (weekday=0)

    series_wed = TrainingSeries(
        id=uuid.uuid4(),
        division_id=div_a,
        facility_id=fac_id,
        title="Herren Training",
        weekday=2,  # Wednesday -> 2026-12-30 and 2027-01-06
        start_time=time(18, 0),
        end_time=time(19, 30),
        lead_time_hours=24,
        active=True,
        created_at=now,
        updated_at=now,
    )
    series_inactive = TrainingSeries(
        id=uuid.uuid4(),
        division_id=div_a,
        facility_id=fac_id,
        title="Paused Training",
        weekday=2,
        start_time=time(20, 0),
        end_time=time(21, 0),
        lead_time_hours=24,
        active=False,
        created_at=now,
        updated_at=now,
    )
    series_div_b = TrainingSeries(
        id=uuid.uuid4(),
        division_id=div_b,
        facility_id=None,
        title="Tennis Training",
        weekday=4,  # Friday -> 2027-01-01 and 2027-01-08
        start_time=time(17, 0),
        end_time=time(18, 30),
        lead_time_hours=24,
        active=True,
        created_at=now,
        updated_at=now,
    )

    db = _InMemoryTrainingSession(series=[series_wed, series_inactive, series_div_b])

    created_div_a = await generate_upcoming_sessions(
        db,  # type: ignore[arg-type]
        horizon_days=14,
        now=now,
        division_id=div_a,
    )
    assert len(created_div_a) == 2
    assert [s.starts_at for s in created_div_a] == [
        datetime(2026, 12, 30, 18, 0, tzinfo=UTC),
        datetime(2027, 1, 6, 18, 0, tzinfo=UTC),
    ]
    assert all(s.facility_id == fac_id for s in created_div_a)

    # Repeated invocation must produce zero duplicates
    second_run = await generate_upcoming_sessions(
        db,  # type: ignore[arg-type]
        horizon_days=14,
        now=now,
        division_id=div_a,
    )
    assert second_run == []
    assert len(db.sessions) == 2

    # Generating globally only adds div_b's 2 sessions, still zero duplicates for div_a
    third_run = await generate_upcoming_sessions(
        db,  # type: ignore[arg-type]
        horizon_days=14,
        now=now + timedelta(hours=1),
    )
    assert len(third_run) == 2
    assert {s.division_id for s in third_run} == {div_b}
    assert len(db.sessions) == 4


async def test_rbac_facilities_and_trainings_unit() -> None:
    """Verify facility and training division-scoped RBAC rules via ASGI test app."""
    now = datetime.now(UTC)
    div_a = Division(
        id=uuid.uuid4(),
        slug="fussball",
        name="Fußball",
        created_at=now,
        updated_at=now,
    )
    div_b = Division(id=uuid.uuid4(), slug="tennis", name="Tennis", created_at=now, updated_at=now)

    member_a, auth_member_a = _build_authenticated_member(
        display_name="Member A",
        division_roles=[(div_a, DivisionRole.MEMBER)],
    )
    coach_a, auth_coach_a = _build_authenticated_member(
        display_name="Coach A",
        division_roles=[(div_a, DivisionRole.COACH)],
    )
    admin_member, auth_admin = _build_authenticated_member(
        display_name="Admin",
        is_system_admin=True,
    )

    series_b = TrainingSeries(
        id=uuid.uuid4(),
        division_id=div_b.id,
        facility_id=None,
        title="Tennis Herren",
        weekday=1,
        start_time=time(18, 0),
        end_time=time(19, 30),
        lead_time_hours=24,
        active=True,
        created_at=now,
        updated_at=now,
    )
    session_a = TrainingSession(
        id=uuid.uuid4(),
        series_id=None,
        division_id=div_a.id,
        facility_id=None,
        title="Fußball Einheit",
        starts_at=now + timedelta(days=1),
        ends_at=now + timedelta(days=1, hours=2),
        cancelled=False,
        created_at=now,
        updated_at=now,
    )
    session_b = TrainingSession(
        id=uuid.uuid4(),
        series_id=series_b.id,
        division_id=div_b.id,
        facility_id=None,
        title="Tennis Einheit",
        starts_at=now + timedelta(days=2),
        ends_at=now + timedelta(days=2, hours=2),
        cancelled=False,
        created_at=now,
        updated_at=now,
    )

    db = _InMemoryTrainingSession(
        divisions=[div_a, div_b],
        series=[series_b],
        sessions=[session_a, session_b],
        members=[member_a, coach_a, admin_member],
    )

    actors = {
        "member_a": auth_member_a,
        "coach_a": auth_coach_a,
        "admin": auth_admin,
    }

    async def _override_db() -> AsyncIterator[AsyncSession]:
        yield db  # type: ignore[misc]

    async def _override_actor(
        x_test_actor: str = Header(..., alias="X-Test-Actor"),
    ) -> AuthenticatedMember:
        actor = actors.get(x_test_actor)
        if actor is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unknown actor")
        return actor

    app = _create_test_app()
    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_current_member] = _override_actor

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Facility RBAC: regular member -> 403 on write, 200 on list; coach -> 201/200/204
        assert (
            await client.post(
                "/api/v1/facilities",
                headers={"X-Test-Actor": "member_a"},
                json={"name": "Halle Nord", "address": "Nordstr. 1"},
            )
        ).status_code == 403

        create_fac = await client.post(
            "/api/v1/facilities",
            headers={"X-Test-Actor": "coach_a"},
            json={"name": "Halle Nord", "address": "Nordstr. 1"},
        )
        assert create_fac.status_code == 201
        fac_id = create_fac.json()["id"]

        assert (
            await client.get("/api/v1/facilities", headers={"X-Test-Actor": "member_a"})
        ).status_code == 200
        assert (
            await client.patch(
                f"/api/v1/facilities/{fac_id}",
                headers={"X-Test-Actor": "member_a"},
                json={"notes": "forbidden"},
            )
        ).status_code == 403
        assert (
            await client.delete(
                f"/api/v1/facilities/{fac_id}",
                headers={"X-Test-Actor": "member_a"},
            )
        ).status_code == 403

        # 2. Coach foreign-division protections -> 403
        assert (
            await client.post(
                "/api/v1/trainings/series",
                headers={"X-Test-Actor": "coach_a"},
                json={
                    "division_id": str(div_b.id),
                    "title": "Foreign Series",
                    "weekday": 3,
                    "start_time": "18:00:00",
                    "end_time": "19:30:00",
                },
            )
        ).status_code == 403
        assert (
            await client.patch(
                f"/api/v1/trainings/series/{series_b.id}",
                headers={"X-Test-Actor": "coach_a"},
                json={"title": "Hijacked"},
            )
        ).status_code == 403
        assert (
            await client.post(
                f"/api/v1/trainings/series/generate?division_id={div_b.id}",
                headers={"X-Test-Actor": "coach_a"},
            )
        ).status_code == 403

        # 3. Regular member cannot create series or trigger generation
        assert (
            await client.post(
                "/api/v1/trainings/series",
                headers={"X-Test-Actor": "member_a"},
                json={
                    "division_id": str(div_a.id),
                    "title": "Member Series",
                    "weekday": 1,
                    "start_time": "18:00:00",
                    "end_time": "19:00:00",
                },
            )
        ).status_code == 403
        assert (
            await client.post(
                "/api/v1/trainings/series/generate",
                headers={"X-Test-Actor": "member_a"},
            )
        ).status_code == 403

        # 4. Member foreign division session list & RSVP -> 403; own division -> 200
        assert (
            await client.get(
                f"/api/v1/trainings/sessions?division_id={div_b.id}",
                headers={"X-Test-Actor": "member_a"},
            )
        ).status_code == 403
        assert (
            await client.post(
                f"/api/v1/trainings/sessions/{session_b.id}/rsvp",
                headers={"X-Test-Actor": "member_a"},
                json={"status": "YES"},
            )
        ).status_code == 403
        assert (
            await client.get(
                f"/api/v1/trainings/sessions/{session_b.id}/rsvps",
                headers={"X-Test-Actor": "member_a"},
            )
        ).status_code == 403

        rsvp_resp = await client.post(
            f"/api/v1/trainings/sessions/{session_a.id}/rsvp",
            headers={"X-Test-Actor": "member_a"},
            json={"status": "YES", "note": "Bin dabei"},
        )
        assert rsvp_resp.status_code == 200
        assert rsvp_resp.json()["status"] == "YES"

        summary_resp = await client.get(
            f"/api/v1/trainings/sessions/{session_a.id}/rsvps",
            headers={"X-Test-Actor": "member_a"},
        )
        assert summary_resp.status_code == 200
        assert summary_resp.json()["yes_count"] == 1
        assert summary_resp.json()["total_responses"] == 1

        # 5. Admin can manage foreign division series
        admin_patch = await client.patch(
            f"/api/v1/trainings/series/{series_b.id}",
            headers={"X-Test-Actor": "admin"},
            json={"title": "Tennis Herren Update"},
        )
        assert admin_patch.status_code == 200
        assert admin_patch.json()["title"] == "Tennis Herren Update"


async def test_live_postgres_facilities_trainings_rsvp_and_downgrade() -> None:
    """Live PostgreSQL integration test covering migrations, scheduler, RSVPs, RBAC, & downgrade."""
    settings = get_settings()
    engine = create_engine_from_url(settings.database_url)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    created_facility_ids: list[uuid.UUID] = []
    created_division_ids: list[uuid.UUID] = []
    created_member_ids: list[uuid.UUID] = []
    audit_id_before = 0

    try:
        try:
            async with session_factory() as session:
                is_alive = await check_db_connection(session)
        except (OSError, TimeoutError) as exc:
            pytest.skip(f"PostgreSQL is not reachable at configured DATABASE_URL: {exc}")

        assert is_alive is True

        def _run_upgrade(sync_conn: Connection) -> None:
            alembic_cfg = Config(str(ALEMBIC_INI_PATH))
            alembic_cfg.attributes["connection"] = sync_conn
            command.upgrade(alembic_cfg, "head")

        async with engine.begin() as conn:
            await conn.run_sync(_run_upgrade)

        suffix = uuid.uuid4().hex[:8]
        async with session_factory() as setup_session:
            max_id_res = await setup_session.execute(
                text("SELECT COALESCE(MAX(id), 0) FROM audit_logs")
            )
            audit_id_before = int(max_id_res.scalar_one())

            div_own = Division(slug=f"tr-own-{suffix}", name="Training Own")
            div_foreign = Division(slug=f"tr-for-{suffix}", name="Training Foreign")
            setup_session.add_all([div_own, div_foreign])
            await setup_session.flush()

            coach = Member(
                display_name="Coach Live",
                email=f"tr-coach-{suffix}@verein.localhost",
                status=MemberStatus.ACTIVE,
            )
            member_one = Member(
                display_name="Player One",
                email=f"tr-m1-{suffix}@verein.localhost",
                status=MemberStatus.ACTIVE,
            )
            member_two = Member(
                display_name="Player Two",
                email=f"tr-m2-{suffix}@verein.localhost",
                status=MemberStatus.ACTIVE,
            )
            member_three = Member(
                display_name="Player Three",
                email=f"tr-m3-{suffix}@verein.localhost",
                status=MemberStatus.ACTIVE,
            )
            foreign_member = Member(
                display_name="Foreign Player",
                email=f"tr-foreign-{suffix}@verein.localhost",
                status=MemberStatus.ACTIVE,
            )
            setup_session.add_all([coach, member_one, member_two, member_three, foreign_member])
            await setup_session.flush()

            setup_session.add_all(
                [
                    MemberDivision(
                        member_id=coach.id,
                        division_id=div_own.id,
                        role=DivisionRole.COACH,
                    ),
                    MemberDivision(
                        member_id=member_one.id,
                        division_id=div_own.id,
                        role=DivisionRole.MEMBER,
                    ),
                    MemberDivision(
                        member_id=member_two.id,
                        division_id=div_own.id,
                        role=DivisionRole.MEMBER,
                    ),
                    MemberDivision(
                        member_id=member_three.id,
                        division_id=div_own.id,
                        role=DivisionRole.MEMBER,
                    ),
                    MemberDivision(
                        member_id=foreign_member.id,
                        division_id=div_foreign.id,
                        role=DivisionRole.MEMBER,
                    ),
                ]
            )

            now = datetime.now(UTC)
            raw_tokens: dict[str, str] = {}
            for key, member_obj in (
                ("coach", coach),
                ("m1", member_one),
                ("m2", member_two),
                ("m3", member_three),
                ("foreign", foreign_member),
            ):
                raw = generate_raw_token()
                raw_tokens[key] = raw
                setup_session.add(
                    AuthToken(
                        member_id=member_obj.id,
                        token_hash=hash_token(raw),
                        token_type=TokenType.SESSION,
                        expires_at=now + timedelta(hours=2),
                        metadata_json={"test": "live_training"},
                        created_at=now,
                    )
                )

            await setup_session.commit()
            div_own_id = div_own.id
            div_foreign_id = div_foreign.id
            created_division_ids.extend([div_own.id, div_foreign.id])
            created_member_ids.extend(
                [coach.id, member_one.id, member_two.id, member_three.id, foreign_member.id]
            )

        async def _override_db() -> AsyncIterator[AsyncSession]:
            async with session_factory() as db_session:
                yield db_session

        app = _create_test_app()
        app.dependency_overrides[get_db_session] = _override_db

        headers = {k: {"Authorization": f"Bearer {v}"} for k, v in raw_tokens.items()}
        target_weekday = (datetime.now(UTC) + timedelta(days=2)).weekday()

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Create facility as coach
            fac_resp = await client.post(
                "/api/v1/facilities",
                headers=headers["coach"],
                json={
                    "name": f"Dreifachhalle {suffix}",
                    "address": "Sportallee 10",
                    "hall_section": "Feld B",
                    "geo_lat": 48.1351,
                    "geo_lng": 11.5820,
                },
            )
            assert fac_resp.status_code == 201
            facility_id = uuid.UUID(fac_resp.json()["id"])
            created_facility_ids.append(facility_id)

            # 2. Create training series in div_own
            series_resp = await client.post(
                "/api/v1/trainings/series",
                headers=headers["coach"],
                json={
                    "division_id": str(div_own_id),
                    "facility_id": str(facility_id),
                    "title": "Abendtraining",
                    "weekday": target_weekday,
                    "start_time": "18:00:00",
                    "end_time": "19:30:00",
                    "lead_time_hours": 24,
                },
            )
            assert series_resp.status_code == 201

            # 3. Generate upcoming sessions TWICE -> idempotent (0 duplicates on second run)
            gen1 = await client.post(
                f"/api/v1/trainings/series/generate?horizon_days=14&division_id={div_own_id}",
                headers=headers["coach"],
            )
            assert gen1.status_code == 200
            assert gen1.json()["created_count"] >= 2

            gen2 = await client.post(
                f"/api/v1/trainings/series/generate?horizon_days=14&division_id={div_own_id}",
                headers=headers["coach"],
            )
            assert gen2.status_code == 200
            assert gen2.json()["created_count"] == 0

            sessions_resp = await client.get(
                f"/api/v1/trainings/sessions?division_id={div_own_id}",
                headers=headers["m1"],
            )
            assert sessions_resp.status_code == 200
            sessions_data = sessions_resp.json()
            assert len(sessions_data) == gen1.json()["created_count"]
            session_id = sessions_data[0]["id"]

            # 4. Submit RSVPs (YES, NO, MAYBE) and upsert NO -> YES
            assert (
                await client.post(
                    f"/api/v1/trainings/sessions/{session_id}/rsvp",
                    headers=headers["m1"],
                    json={"status": "YES", "note": "Pünktlich"},
                )
            ).status_code == 200
            assert (
                await client.post(
                    f"/api/v1/trainings/sessions/{session_id}/rsvp",
                    headers=headers["m2"],
                    json={"status": "NO", "note": "Noch unsicher"},
                )
            ).status_code == 200
            assert (
                await client.post(
                    f"/api/v1/trainings/sessions/{session_id}/rsvp",
                    headers=headers["m3"],
                    json={"status": "MAYBE"},
                )
            ).status_code == 200
            # Upsert m2 from NO -> YES
            assert (
                await client.post(
                    f"/api/v1/trainings/sessions/{session_id}/rsvp",
                    headers=headers["m2"],
                    json={"status": "YES", "note": "Komme doch"},
                )
            ).status_code == 200

            # 5. Foreign-division member must get 403 on RSVP and summary
            assert (
                await client.post(
                    f"/api/v1/trainings/sessions/{session_id}/rsvp",
                    headers=headers["foreign"],
                    json={"status": "YES"},
                )
            ).status_code == 403
            assert (
                await client.get(
                    f"/api/v1/trainings/sessions/{session_id}/rsvps",
                    headers=headers["foreign"],
                )
            ).status_code == 403

            # 6. Verify live RSVP summary aggregation
            summary_resp = await client.get(
                f"/api/v1/trainings/sessions/{session_id}/rsvps",
                headers=headers["m1"],
            )
            assert summary_resp.status_code == 200
            summary = summary_resp.json()
            assert summary["yes_count"] == 2
            assert summary["no_count"] == 0
            assert summary["maybe_count"] == 1
            assert summary["total_responses"] == 3
            assert {entry["display_name"] for entry in summary["entries"]} == {
                "Player One",
                "Player Two",
                "Player Three",
            }

            sessions_after = await client.get(
                f"/api/v1/trainings/sessions?division_id={div_own_id}",
                headers=headers["m1"],
            )
            assert sessions_after.status_code == 200
            first_after = next(s for s in sessions_after.json() if s["id"] == session_id)
            assert first_after["yes_count"] == 2
            assert first_after["no_count"] == 0
            assert first_after["maybe_count"] == 1

            # Verify foreign division check works on sessions filter too
            assert (
                await client.get(
                    f"/api/v1/trainings/sessions?division_id={div_foreign_id}",
                    headers=headers["m1"],
                )
            ).status_code == 403

        # 7. Verify AuditLog chain remains valid
        async with session_factory() as audit_session:
            chain = await verify_audit_chain(audit_session)
            assert chain.valid is True
            logs = (
                await audit_session.execute(
                    select(AuditLog)
                    .where(AuditLog.id > audit_id_before)
                    .order_by(AuditLog.id.asc())
                )
            ).scalars().all()
            actions = [entry.action for entry in logs]
            assert "facility.created" in actions
            assert "training_series.created" in actions
            assert "training_sessions.generated" in actions

        # 8. Clean up test rows before verifying Alembic downgrade -> upgrade
        async with session_factory() as cleanup_session:
            for member_id in created_member_ids:
                await cleanup_session.execute(
                    text("DELETE FROM members WHERE id = :id"),
                    {"id": member_id},
                )
            for division_id in created_division_ids:
                await cleanup_session.execute(
                    text("DELETE FROM divisions WHERE id = :id"),
                    {"id": division_id},
                )
            for facility_id in created_facility_ids:
                await cleanup_session.execute(
                    text("DELETE FROM facilities WHERE id = :id"),
                    {"id": facility_id},
                )
            await cleanup_session.execute(
                text("DELETE FROM audit_logs WHERE id > :id"),
                {"id": audit_id_before},
            )
            await cleanup_session.commit()
            created_member_ids.clear()
            created_division_ids.clear()
            created_facility_ids.clear()

        def _run_downgrade_and_reupgrade(sync_conn: Connection) -> None:
            alembic_cfg = Config(str(ALEMBIC_INI_PATH))
            alembic_cfg.attributes["connection"] = sync_conn
            command.downgrade(alembic_cfg, "0003_club_settings")
            command.upgrade(alembic_cfg, "head")

        async with engine.begin() as conn:
            await conn.run_sync(_run_downgrade_and_reupgrade)
    finally:
        if created_member_ids or created_division_ids or created_facility_ids:
            async with session_factory() as cleanup_session:
                for member_id in created_member_ids:
                    await cleanup_session.execute(
                        text("DELETE FROM members WHERE id = :id"),
                        {"id": member_id},
                    )
                for division_id in created_division_ids:
                    await cleanup_session.execute(
                        text("DELETE FROM divisions WHERE id = :id"),
                        {"id": division_id},
                    )
                for facility_id in created_facility_ids:
                    await cleanup_session.execute(
                        text("DELETE FROM facilities WHERE id = :id"),
                        {"id": facility_id},
                    )
                await cleanup_session.execute(
                    text("DELETE FROM audit_logs WHERE id > :id"),
                    {"id": audit_id_before},
                )
                await cleanup_session.commit()
        await engine.dispose()
