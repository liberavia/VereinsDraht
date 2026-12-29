#!/usr/bin/env python3
"""Deterministic demo seeder for VereinsDraht ("TSV Musterstadt").

Populates a realistic, ready-to-demo club dataset (branding, divisions, members
across all RBAC roles, facilities, recurring training series, upcoming sessions,
sample RSVPs, authentication/onboarding tokens, and a valid genesis audit entry).
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import sys
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

if TYPE_CHECKING:
    from app.core.config import Settings
    from app.models.club_settings import ClubSettings
    from app.models.division import Division
    from app.models.member import Member
    from app.models.training import Facility, TrainingSeries

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"


def _ensure_backend_on_path() -> None:
    """Ensure ``backend/`` and repo root are importable before loading ``app.*``."""
    for path in (str(BACKEND_DIR), str(REPO_ROOT)):
        if path not in sys.path:
            sys.path.insert(0, path)


SEED_NAMESPACE = uuid.uuid5(
    uuid.NAMESPACE_URL,
    "https://vereinsdraht.local/seed/tsv-musterstadt",
)
ADMIN_MAGIC_LINK_TTL = timedelta(minutes=60)
PERSONAL_INVITE_TTL = timedelta(days=7)


def seed_uuid(key: str) -> uuid.UUID:
    """Return a deterministic UUIDv5 derived from ``SEED_NAMESPACE`` and ``key``."""
    return uuid.uuid5(SEED_NAMESPACE, key)


def _normalize_utc(value: datetime) -> datetime:
    """Normalize any datetime to timezone-aware UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class SeedResult:
    """Structured summary of the deterministic TSV Musterstadt demo seed."""

    club_name: str
    reset: bool
    divisions_count: int
    members_count: int
    facilities_count: int
    training_series_count: int
    training_sessions_count: int
    rsvps_count: int
    division_ids: dict[str, str]
    member_ids: dict[str, str]
    facility_ids: dict[str, str]
    training_series_ids: dict[str, str]
    admin_magic_link_token: str
    admin_magic_link_url: str
    division_join_qr_code: str
    division_join_qr_url: str
    personal_invite_token: str
    personal_invite_url: str
    audit_entry_id: int

    def to_dict(self) -> dict[str, Any]:
        """Serialize the seed result to a JSON-compatible dictionary."""
        return asdict(self)


async def _reset_all_tables(session: AsyncSession) -> None:
    """Clear all Phase-1 tables in foreign-key-safe order before re-seeding."""
    from app.models.audit_log import AuditLog
    from app.models.auth_token import AuthToken
    from app.models.club_settings import ClubSettings
    from app.models.division import Division
    from app.models.member import Member, MemberDivision
    from app.models.training import (
        Facility,
        TrainingRsvp,
        TrainingSeries,
        TrainingSession,
    )

    for model in (
        TrainingRsvp,
        TrainingSession,
        TrainingSeries,
        Facility,
        AuthToken,
        MemberDivision,
        Member,
        Division,
        ClubSettings,
        AuditLog,
    ):
        await session.execute(delete(model))
    await session.flush()


async def _upsert_club_settings(
    session: AsyncSession,
    *,
    settings: Settings,
    now: datetime,
) -> ClubSettings:
    """Create or update singleton ClubSettings (id=1) for TSV Musterstadt."""
    from app.models.club_settings import ClubSettings

    club_settings = (
        await session.execute(select(ClubSettings).where(ClubSettings.id == 1))
    ).scalar_one_or_none()
    values = {
        "club_name": "TSV Musterstadt",
        "logo_url": None,
        "primary_color": "#1D4ED8",
        "secondary_color": "#0F172A",
        "matrix_homeserver_url": settings.continuwuity_url,
        "companion_api_url": f"https://{settings.club_domain}",
        "imprint_url": f"https://{settings.club_domain}/impressum",
        "privacy_url": f"https://{settings.club_domain}/datenschutz",
        "gdpr_controller_notice": "TSV Musterstadt e.V., Vereinsstraße 1, 12345 Musterstadt",
        "enabled_modules": ["chat", "trainings", "rsvp"],
        "updated_at": now,
    }
    if club_settings is None:
        club_settings = ClubSettings(id=1, **values)
        session.add(club_settings)
    else:
        for field_name, field_value in values.items():
            setattr(club_settings, field_name, field_value)
    await session.flush()
    return club_settings


async def _upsert_divisions(
    session: AsyncSession,
    *,
    now: datetime,
) -> dict[str, Division]:
    """Create or update the two demo divisions (Basketball, Turnen)."""
    from app.models.division import Division

    specs = (
        ("basketball", "Basketball"),
        ("turnen", "Turnen"),
    )
    divisions: dict[str, Division] = {}
    for slug, name in specs:
        target_id = seed_uuid(f"division:{slug}")
        division = (
            await session.execute(
                select(Division).where((Division.id == target_id) | (Division.slug == slug))
            )
        ).scalar_one_or_none()
        if division is None:
            division = Division(
                id=target_id,
                slug=slug,
                name=name,
                created_at=now,
                updated_at=now,
            )
            session.add(division)
        else:
            division.name = name
            division.updated_at = now
        await session.flush()
        divisions[slug] = division
    return divisions


async def _upsert_members(
    session: AsyncSession,
    *,
    divisions: dict[str, Division],
    now: datetime,
) -> dict[str, Member]:
    """Create or update the 7 deterministic demo members and their division roles."""
    from app.models.division import DivisionRole
    from app.models.member import Member, MemberDivision, MemberStatus

    member_specs: tuple[
        tuple[str, str, str, bool, str, tuple[tuple[str, DivisionRole], ...]],
        ...,
    ] = (
        ("admin", "System Admin", "admin@tsv-musterstadt.de", True, "EXT-001", ()),
        (
            "vorstand",
            "Sabine Vorstand",
            "vorstand@tsv-musterstadt.de",
            False,
            "EXT-002",
            (("basketball", DivisionRole.BOARD), ("turnen", DivisionRole.BOARD)),
        ),
        (
            "leitung.basketball",
            "Karin Abteilungsleitung",
            "leitung.basketball@tsv-musterstadt.de",
            False,
            "EXT-007",
            (("basketball", DivisionRole.DIVISION_HEAD),),
        ),
        (
            "trainer.basketball",
            "Lukas Coach",
            "trainer.basketball@tsv-musterstadt.de",
            False,
            "EXT-003",
            (("basketball", DivisionRole.COACH),),
        ),
        (
            "trainer.turnen",
            "Petra Trainerin",
            "trainer.turnen@tsv-musterstadt.de",
            False,
            "EXT-004",
            (("turnen", DivisionRole.COACH),),
        ),
        (
            "max.basketball",
            "Max Mustermann",
            "max.basketball@tsv-musterstadt.de",
            False,
            "EXT-005",
            (("basketball", DivisionRole.MEMBER),),
        ),
        (
            "anna.turnen",
            "Anna Beispiel",
            "anna.turnen@tsv-musterstadt.de",
            False,
            "EXT-006",
            (("turnen", DivisionRole.MEMBER),),
        ),
    )

    members: dict[str, Member] = {}
    for key, display_name, email, is_system_admin, external_id, role_bindings in member_specs:
        target_id = seed_uuid(f"member:{key}")
        member = (
            await session.execute(
                select(Member).where((Member.id == target_id) | (Member.email == email))
            )
        ).scalar_one_or_none()
        if member is None:
            member = Member(
                id=target_id,
                external_id=external_id,
                display_name=display_name,
                email=email,
                is_system_admin=is_system_admin,
                status=MemberStatus.ACTIVE,
                created_at=now,
                updated_at=now,
            )
            session.add(member)
        else:
            member.external_id = external_id
            member.display_name = display_name
            member.is_system_admin = is_system_admin
            member.status = MemberStatus.ACTIVE
            member.updated_at = now
        await session.flush()

        for div_slug, role in role_bindings:
            division = divisions[div_slug]
            membership = (
                await session.execute(
                    select(MemberDivision).where(
                        MemberDivision.member_id == member.id,
                        MemberDivision.division_id == division.id,
                    )
                )
            ).scalar_one_or_none()
            if membership is None:
                session.add(
                    MemberDivision(
                        id=seed_uuid(f"member_division:{key}:{div_slug}"),
                        member_id=member.id,
                        division_id=division.id,
                        role=role,
                        created_at=now,
                    )
                )
            else:
                membership.role = role
        await session.flush()
        members[email] = member

    return members


async def _upsert_facilities(
    session: AsyncSession,
    *,
    now: datetime,
) -> dict[str, Facility]:
    """Create or update the 2 deterministic demo sports facilities."""
    from app.models.training import Facility

    facility_specs = (
        (
            "sporthalle-nord",
            "Sporthalle Nord",
            "Jahnstraße 12, 12345 Musterstadt",
            "Feld A",
            "https://maps.example.org/sporthalle-nord",
            48.1351,
            11.5820,
            "Haupteingang über den Parkplatz Nord",
        ),
        (
            "turnhalle-sued",
            "Turnhalle Süd",
            "Schulweg 4, 12345 Musterstadt",
            "Gerätehalle",
            "https://maps.example.org/turnhalle-sued",
            48.1300,
            11.5750,
            "Bitte Hallenschuhe mit heller Sohle mitbringen",
        ),
    )

    facilities: dict[str, Facility] = {}
    for slug, name, address, hall_section, maps_url, geo_lat, geo_lng, notes in facility_specs:
        target_id = seed_uuid(f"facility:{slug}")
        facility = (
            await session.execute(
                select(Facility).where((Facility.id == target_id) | (Facility.name == name))
            )
        ).scalar_one_or_none()
        if facility is None:
            facility = Facility(
                id=target_id,
                name=name,
                address=address,
                hall_section=hall_section,
                geo_lat=geo_lat,
                geo_lng=geo_lng,
                maps_url=maps_url,
                notes=notes,
                created_at=now,
                updated_at=now,
            )
            session.add(facility)
        else:
            facility.name = name
            facility.address = address
            facility.hall_section = hall_section
            facility.geo_lat = geo_lat
            facility.geo_lng = geo_lng
            facility.maps_url = maps_url
            facility.notes = notes
            facility.updated_at = now
        await session.flush()
        facilities[slug] = facility
    return facilities


async def _upsert_training_series(
    session: AsyncSession,
    *,
    divisions: dict[str, Division],
    facilities: dict[str, Facility],
    now: datetime,
) -> dict[str, TrainingSeries]:
    """Create or update the 2 recurring weekly training series."""
    from app.models.training import TrainingSeries

    series_specs = (
        (
            "basketball-herren-jugend",
            "basketball",
            "sporthalle-nord",
            "Basketball Herren/Jugend",
            1,  # Tuesday
            time(18, 30),
            time(20, 0),
            24,
        ),
        (
            "geraetturnen",
            "turnen",
            "turnhalle-sued",
            "Gerätturnen",
            3,  # Thursday
            time(17, 30),
            time(19, 0),
            24,
        ),
    )

    series_map: dict[str, TrainingSeries] = {}
    for (
        slug,
        div_slug,
        facility_slug,
        title,
        weekday,
        start_time,
        end_time,
        lead_time_hours,
    ) in series_specs:
        target_id = seed_uuid(f"series:{slug}")
        division = divisions[div_slug]
        facility = facilities[facility_slug]
        series = (
            await session.execute(
                select(TrainingSeries).where(
                    (TrainingSeries.id == target_id)
                    | (
                        (TrainingSeries.division_id == division.id)
                        & (TrainingSeries.title == title)
                    )
                )
            )
        ).scalar_one_or_none()
        if series is None:
            series = TrainingSeries(
                id=target_id,
                division_id=division.id,
                facility_id=facility.id,
                title=title,
                weekday=weekday,
                start_time=start_time,
                end_time=end_time,
                lead_time_hours=lead_time_hours,
                active=True,
                created_at=now,
                updated_at=now,
            )
            session.add(series)
        else:
            series.facility_id = facility.id
            series.title = title
            series.weekday = weekday
            series.start_time = start_time
            series.end_time = end_time
            series.lead_time_hours = lead_time_hours
            series.active = True
            series.updated_at = now
        await session.flush()
        series_map[slug] = series
    return series_map


async def _seed_sample_rsvps(
    session: AsyncSession,
    *,
    series_map: dict[str, TrainingSeries],
    members: dict[str, Member],
    now: datetime,
) -> int:
    """Idempotently populate initial YES/MAYBE RSVPs on upcoming demo sessions."""
    from app.models.training import RsvpStatus, TrainingRsvp, TrainingSession

    rsvp_plan: tuple[tuple[str, str, RsvpStatus, str], ...] = (
        (
            "basketball-herren-jugend",
            "max.basketball@tsv-musterstadt.de",
            RsvpStatus.YES,
            "Bin dabei!",
        ),
        (
            "basketball-herren-jugend",
            "trainer.basketball@tsv-musterstadt.de",
            RsvpStatus.YES,
            "Hallenaufbau ab 18:15 Uhr",
        ),
        (
            "basketball-herren-jugend",
            "vorstand@tsv-musterstadt.de",
            RsvpStatus.MAYBE,
            "Komme eventuell etwas später",
        ),
        (
            "geraetturnen",
            "anna.turnen@tsv-musterstadt.de",
            RsvpStatus.YES,
            "Freue mich aufs Training!",
        ),
        (
            "geraetturnen",
            "trainer.turnen@tsv-musterstadt.de",
            RsvpStatus.MAYBE,
            "Geräteplan wird vorbereitet",
        ),
    )

    first_session_by_series: dict[str, TrainingSession | None] = {}
    for series_slug, series in series_map.items():
        first_session_by_series[series_slug] = (
            await session.execute(
                select(TrainingSession)
                .where(TrainingSession.series_id == series.id)
                .order_by(TrainingSession.starts_at.asc(), TrainingSession.id.asc())
                .limit(1)
            )
        ).scalar_one_or_none()

    for series_slug, member_email, rsvp_status, note in rsvp_plan:
        training_session = first_session_by_series.get(series_slug)
        member = members.get(member_email)
        if training_session is None or member is None:
            continue
        existing = (
            await session.execute(
                select(TrainingRsvp).where(
                    TrainingRsvp.session_id == training_session.id,
                    TrainingRsvp.member_id == member.id,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                TrainingRsvp(
                    id=seed_uuid(f"rsvp:{series_slug}:{member_email}"),
                    session_id=training_session.id,
                    member_id=member.id,
                    status=rsvp_status,
                    note=note,
                    updated_at=now,
                )
            )
        else:
            existing.status = rsvp_status
            existing.note = note
            existing.updated_at = now
    await session.flush()

    total_rsvps = (await session.execute(select(func.count(TrainingRsvp.id)))).scalar_one()
    return int(total_rsvps)


async def seed_demo_data(
    session: AsyncSession,
    *,
    reset: bool = False,
    settings: Settings | None = None,
    reference_now: datetime | None = None,
) -> SeedResult:
    """Seed the deterministic TSV Musterstadt Phase-1 demo dataset."""
    _ensure_backend_on_path()
    importlib.import_module("app.models")

    from app.core.config import Settings as AppSettings
    from app.models.audit_log import ActorType
    from app.models.auth_token import TokenType
    from app.models.training import TrainingSession
    from app.security.audit import append_audit_log
    from app.security.tokens import create_auth_token
    from app.services.onboarding import build_personal_join_url
    from app.services.otp import (
        DEFAULT_JOIN_QR_TTL_HOURS,
        DIVISION_JOIN_QR_KIND,
        build_division_join_url,
    )
    from app.services.training_scheduler import generate_upcoming_sessions

    effective_settings = settings or AppSettings()
    effective_now = _normalize_utc(
        reference_now if reference_now is not None else datetime.now(UTC)
    )

    if reset:
        await _reset_all_tables(session)

    club_settings = await _upsert_club_settings(
        session,
        settings=effective_settings,
        now=effective_now,
    )
    divisions = await _upsert_divisions(session, now=effective_now)
    members = await _upsert_members(session, divisions=divisions, now=effective_now)
    facilities = await _upsert_facilities(session, now=effective_now)
    series_map = await _upsert_training_series(
        session,
        divisions=divisions,
        facilities=facilities,
        now=effective_now,
    )

    await generate_upcoming_sessions(session, horizon_days=14, now=effective_now)
    total_sessions = int(
        (await session.execute(select(func.count(TrainingSession.id)))).scalar_one()
    )
    total_rsvps = await _seed_sample_rsvps(
        session,
        series_map=series_map,
        members=members,
        now=effective_now,
    )

    admin_member = members["admin@tsv-musterstadt.de"]
    basketball = divisions["basketball"]
    sample_member = members["max.basketball@tsv-musterstadt.de"]

    admin_magic_token, _ = await create_auth_token(
        session,
        token_type=TokenType.MAGIC_LINK,
        expires_in=ADMIN_MAGIC_LINK_TTL,
        member_id=admin_member.id,
        metadata={"email": admin_member.email, "source": "seed"},
    )
    admin_magic_link_url = (
        f"{effective_settings.effective_admin_ui_url}/auth/callback?"
        f"{urlencode({'token': admin_magic_token})}"
    )

    division_join_code, _ = await create_auth_token(
        session,
        token_type=TokenType.INVITE_QR,
        expires_in=timedelta(hours=DEFAULT_JOIN_QR_TTL_HOURS),
        member_id=None,
        metadata={
            "kind": DIVISION_JOIN_QR_KIND,
            "division_id": str(basketball.id),
            "division_slug": basketball.slug,
            "issued_by": str(admin_member.id),
            "label": "Basketball Demo-Beitritt",
        },
    )
    division_join_qr_url = build_division_join_url(effective_settings, division_join_code)

    personal_invite_token, _ = await create_auth_token(
        session,
        token_type=TokenType.INVITE_QR,
        expires_in=PERSONAL_INVITE_TTL,
        member_id=sample_member.id,
        metadata={"invited_by": str(admin_member.id), "source": "seed"},
    )
    personal_invite_url = build_personal_join_url(effective_settings, personal_invite_token)

    audit_entry = await append_audit_log(
        session,
        actor_id=str(admin_member.id),
        actor_type=ActorType.SYSTEM,
        action="seed.completed",
        target_resource="club_settings:1",
        metadata_diff={
            "club_name": club_settings.club_name,
            "reset": reset,
            "divisions": sorted(divisions.keys()),
            "members_count": len(members),
            "facilities_count": len(facilities),
            "training_series_count": len(series_map),
            "training_sessions_count": total_sessions,
            "rsvps_count": total_rsvps,
        },
        timestamp=effective_now if reference_now is not None else None,
    )

    await session.commit()

    return SeedResult(
        club_name=club_settings.club_name,
        reset=reset,
        divisions_count=len(divisions),
        members_count=len(members),
        facilities_count=len(facilities),
        training_series_count=len(series_map),
        training_sessions_count=total_sessions,
        rsvps_count=total_rsvps,
        division_ids={slug: str(div.id) for slug, div in divisions.items()},
        member_ids={email: str(member.id) for email, member in members.items()},
        facility_ids={slug: str(fac.id) for slug, fac in facilities.items()},
        training_series_ids={slug: str(series.id) for slug, series in series_map.items()},
        admin_magic_link_token=admin_magic_token,
        admin_magic_link_url=admin_magic_link_url,
        division_join_qr_code=division_join_code,
        division_join_qr_url=division_join_qr_url,
        personal_invite_token=personal_invite_token,
        personal_invite_url=personal_invite_url,
        audit_entry_id=audit_entry.id,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Deterministischer Demo-Seeder für VereinsDraht (TSV Musterstadt).",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Bestehende Daten in FK-sicherer Reihenfolge löschen und neu seeden.",
    )
    parser.add_argument(
        "--database-url",
        default=None,
        help="Optionale Datenbank-URL (überschreibt DATABASE_URL / Settings).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="output_json",
        help="Zusammenfassung als maschinenlesbares JSON auf stdout ausgeben.",
    )
    return parser


def _print_german_summary(result: SeedResult) -> None:
    print(f"=== VereinsDraht Demo-Seed abgeschlossen ({result.club_name}) ===")
    print(
        f"Datenbestand: {result.divisions_count} Abteilungen, "
        f"{result.members_count} Mitglieder, {result.facilities_count} Hallen, "
        f"{result.training_series_count} Trainingsserien, "
        f"{result.training_sessions_count} Termine, {result.rsvps_count} RSVPs"
    )
    print(f"Admin Magic-Link: {result.admin_magic_link_url}")
    print(f"Abteilungs-Beitritts-QR (Basketball): {result.division_join_qr_url}")
    print(f"Persönlicher Einladungs-Link: {result.personal_invite_url}")


async def _run_cli(args: argparse.Namespace) -> int:
    _ensure_backend_on_path()
    from app.core.config import Settings as AppSettings
    from app.db.session import create_engine_from_url

    settings = AppSettings()
    if args.database_url:
        settings = settings.model_copy(update={"database_url": args.database_url})

    engine = create_engine_from_url(settings.database_url)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with session_factory() as session:
            result = await seed_demo_data(session, reset=args.reset, settings=settings)
    finally:
        await engine.dispose()

    if args.output_json:
        print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    else:
        _print_german_summary(result)
    return 0


def main() -> int:
    """CLI entrypoint for seeding TSV Musterstadt demo data."""
    parser = _build_parser()
    args = parser.parse_args()
    return asyncio.run(_run_cli(args))


if __name__ == "__main__":
    raise SystemExit(main())
