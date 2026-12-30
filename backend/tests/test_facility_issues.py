"""Unit, API, EXIF stripping, Matrix bridge, and live PostgreSQL tests for FacilityIssue (#51)."""

from __future__ import annotations

import base64
import struct
import uuid
import zlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from alembic import command
from app.api.v1.facility_issues import router as facility_issues_router
from app.core.config import get_settings
from app.db.session import check_db_connection, create_engine_from_url, get_db_session
from app.matrix.client import MatrixClientError
from app.models.auth_token import AuthToken, TokenType
from app.models.division import Division, DivisionRole
from app.models.facility_issue import (
    FacilityIssue,
    FacilityIssueCategory,
    FacilityIssueStatus,
)
from app.models.member import Member, MemberDivision, MemberStatus
from app.models.training import Facility
from app.security.audit import verify_audit_chain
from app.security.tokens import generate_raw_token, hash_token
from app.services.facility_issues import (
    ImageValidationError,
    get_facility_issue_notify_hook,
    sanitize_photo_attachment,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"


def _make_sample_jpeg_with_exif() -> bytes:
    """Build a minimal valid JPEG containing an APP1 EXIF segment with fake GPS data."""
    exif_payload = b"Exif\x00\x00GPS_SECRET_COORDS_52.5200N"
    app1_len = len(exif_payload) + 2
    app1 = b"\xff\xe1" + struct.pack(">H", app1_len) + exif_payload
    app0 = b"\xff\xe0" + struct.pack(">H", 7) + b"JFIF\x00"
    sos = b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\xaa\xbb\xcc\xff\xd9"
    return b"\xff\xd8" + app0 + app1 + sos


def _make_png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _make_sample_png_with_metadata() -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = _make_png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    text_meta = _make_png_chunk(b"tEXt", b"Comment\x00GPS_SECRET_META")
    exif_meta = _make_png_chunk(b"eXIf", b"EXIF_CAMERA_MODEL")
    idat = _make_png_chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
    iend = _make_png_chunk(b"IEND", b"")
    return sig + ihdr + text_meta + exif_meta + idat + iend


def test_photo_sanitization_strips_jpeg_exif_and_png_metadata() -> None:
    """Verify EXIF/text metadata is removed and unsafe MIME/sizes are rejected."""
    jpeg_raw = _make_sample_jpeg_with_exif()
    assert b"GPS_SECRET_COORDS" in jpeg_raw
    mime, cleaned_b64 = sanitize_photo_attachment("image/jpeg", base64.b64encode(jpeg_raw).decode())
    cleaned_jpeg = base64.b64decode(cleaned_b64)
    assert mime == "image/jpeg"
    assert cleaned_jpeg.startswith(b"\xff\xd8")
    assert cleaned_jpeg.endswith(b"\xff\xd9")
    assert b"GPS_SECRET_COORDS" not in cleaned_jpeg

    png_raw = _make_sample_png_with_metadata()
    assert b"GPS_SECRET_META" in png_raw
    assert b"EXIF_CAMERA_MODEL" in png_raw
    png_mime, cleaned_png_b64 = sanitize_photo_attachment(
        "image/png",
        base64.b64encode(png_raw).decode(),
    )
    cleaned_png = base64.b64decode(cleaned_png_b64)
    assert png_mime == "image/png"
    assert cleaned_png.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"GPS_SECRET_META" not in cleaned_png
    assert b"EXIF_CAMERA_MODEL" not in cleaned_png

    with pytest.raises(ImageValidationError, match="Unsupported photo_mime_type"):
        sanitize_photo_attachment("image/svg+xml", base64.b64encode(b"<svg/>").decode())

    with pytest.raises(ImageValidationError, match="Invalid base64"):
        sanitize_photo_attachment("image/png", "%%%not-base64%%%")


async def test_live_postgres_facility_issues_rbac_matrix_bridge_and_sportamt_export() -> None:
    """Live PostgreSQL integration test covering Alembic 0005, RBAC, EXIF strip, Matrix & CSV."""
    settings = get_settings()
    engine = create_engine_from_url(settings.database_url)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    created_member_ids: list[uuid.UUID] = []
    created_division_ids: list[uuid.UUID] = []
    created_facility_ids: list[uuid.UUID] = []
    audit_id_before = 0

    try:
        try:
            async with session_factory() as probe_session:
                if not await check_db_connection(probe_session):
                    pytest.skip("PostgreSQL not reachable")
        except Exception as exc:
            pytest.skip(f"PostgreSQL unavailable: {exc}")

        def _run_upgrade(sync_conn: Connection) -> None:
            cfg = Config(str(ALEMBIC_INI_PATH))
            cfg.attributes["connection"] = sync_conn
            command.upgrade(cfg, "head")

        async with engine.begin() as conn:
            await conn.run_sync(_run_upgrade)

        async with session_factory() as setup_session:
            latest_id = (
                await setup_session.execute(text("SELECT COALESCE(MAX(id), 0) FROM audit_logs"))
            ).scalar_one()
            audit_id_before = int(latest_id)

            now = datetime.now(UTC)
            suffix = uuid.uuid4().hex[:8]
            div = Division(slug=f"iss-{suffix}", name=f"Turnen {suffix}")
            fac = Facility(
                name=f"Sporthalle Test {suffix}",
                address="Testweg 1, Musterstadt",
                hall_section="Feld B",
            )
            setup_session.add_all([div, fac])
            await setup_session.flush()
            created_division_ids.append(div.id)
            created_facility_ids.append(fac.id)

            def _mk_user(name: str, email: str, role: DivisionRole) -> tuple[Member, str]:
                m = Member(
                    display_name=name,
                    email=email,
                    status=MemberStatus.ACTIVE,
                    is_system_admin=False,
                )
                m.division_memberships = [MemberDivision(division_id=div.id, role=role)]
                raw_tok = generate_raw_token()
                setup_session.add(m)
                return m, raw_tok

            head, head_tok = _mk_user("Leitung", f"head.{suffix}@v.de", DivisionRole.DIVISION_HEAD)
            coach, coach_tok = _mk_user("Coach", f"coach.{suffix}@v.de", DivisionRole.COACH)
            plain, plain_tok = _mk_user("Member", f"mem.{suffix}@v.de", DivisionRole.MEMBER)
            await setup_session.flush()

            for member_obj, tok in ((head, head_tok), (coach, coach_tok), (plain, plain_tok)):
                created_member_ids.append(member_obj.id)
                setup_session.add(
                    AuthToken(
                        member_id=member_obj.id,
                        token_hash=hash_token(tok),
                        token_type=TokenType.SESSION,
                        expires_at=now + timedelta(hours=2),
                        metadata_json={"auth_method": "test"},
                    )
                )
            await setup_session.commit()

        notified_issues: list[uuid.UUID] = []
        fail_matrix = False

        async def _fake_notify(issue: FacilityIssue) -> str | None:
            if fail_matrix:
                raise MatrixClientError(status_code=503, message="Matrix down")
            notified_issues.append(issue.id)
            return f"$evt_{issue.id.hex[:8]}"

        test_app = FastAPI()
        test_app.include_router(facility_issues_router, prefix="/api/v1")

        async def _override_db() -> AsyncIterator[AsyncSession]:
            async with session_factory() as s:
                yield s

        test_app.dependency_overrides[get_db_session] = _override_db
        test_app.dependency_overrides[get_facility_issue_notify_hook] = lambda: _fake_notify

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=test_app),
            base_url="http://testserver",
        ) as client:
            # 1. Plain member gets 403 everywhere
            assert (
                await client.get(
                    "/api/v1/facility-issues",
                    headers={"Authorization": f"Bearer {plain_tok}"},
                )
            ).status_code == 403
            assert (
                await client.post(
                    "/api/v1/facility-issues",
                    headers={"Authorization": f"Bearer {plain_tok}"},
                    json={
                        "facility_id": str(fac.id),
                        "category": "SAFETY",
                        "title": "Lockeres Netz",
                        "description": "Beschreibung",
                    },
                )
            ).status_code == 403

            # 2. Coach creates issue with EXIF-laden JPEG -> 201, EXIF stripped, Matrix notified
            jpeg_b64 = base64.b64encode(_make_sample_jpeg_with_exif()).decode()
            create_resp = await client.post(
                "/api/v1/facility-issues",
                headers={"Authorization": f"Bearer {coach_tok}"},
                json={
                    "facility_id": str(fac.id),
                    "category": FacilityIssueCategory.SAFETY.value,
                    "title": "=Defekte Hallenbeleuchtung",
                    "description": "Zwei Leuchten in Feld B flackern stark.",
                    "photo_mime_type": "image/jpeg",
                    "photo_base64": jpeg_b64,
                },
            )
            assert create_resp.status_code == 201
            created = create_resp.json()
            issue_id = created["id"]
            assert created["status"] == FacilityIssueStatus.OPEN.value
            assert created["has_photo"] is True
            assert created["matrix_event_id"] is not None
            assert b"GPS_SECRET_COORDS" not in base64.b64decode(created["photo_base64"])
            assert len(notified_issues) == 1

            # 3. Coach CANNOT update status or export Sportamt report (403)
            assert (
                await client.patch(
                    f"/api/v1/facility-issues/{issue_id}",
                    headers={"Authorization": f"Bearer {coach_tok}"},
                    json={"status": "REPORTED_TO_MUNICIPALITY"},
                )
            ).status_code == 403
            assert (
                await client.get(
                    "/api/v1/facility-issues/export?format=csv",
                    headers={"Authorization": f"Bearer {coach_tok}"},
                )
            ).status_code == 403

            # 4. Division head transitions OPEN -> REPORTED_TO_MUNICIPALITY -> RESOLVED
            report_resp = await client.patch(
                f"/api/v1/facility-issues/{issue_id}",
                headers={"Authorization": f"Bearer {head_tok}"},
                json={
                    "status": "REPORTED_TO_MUNICIPALITY",
                    "municipality_reference": "SA-2026-4711",
                },
            )
            assert report_resp.status_code == 200
            assert report_resp.json()["municipality_reference"] == "SA-2026-4711"
            assert report_resp.json()["resolved_at"] is None

            resolve_resp = await client.patch(
                f"/api/v1/facility-issues/{issue_id}",
                headers={"Authorization": f"Bearer {head_tok}"},
                json={
                    "status": "RESOLVED",
                    "resolution_note": "Leuchten durch Hausmeister getauscht.",
                },
            )
            assert resolve_resp.status_code == 200
            assert resolve_resp.json()["resolved_at"] is not None

            # 5. Sportamt CSV export escapes formula injection ('=Defekte...) and JSON export works
            csv_resp = await client.get(
                f"/api/v1/facility-issues/export?format=csv&facility_id={fac.id}",
                headers={"Authorization": f"Bearer {head_tok}"},
            )
            assert csv_resp.status_code == 200
            assert "'=Defekte Hallenbeleuchtung" in csv_resp.text
            assert "SA-2026-4711" in csv_resp.text

            json_resp = await client.get(
                f"/api/v1/facility-issues/export?format=json&facility_id={fac.id}",
                headers={"Authorization": f"Bearer {head_tok}"},
            )
            assert json_resp.status_code == 200
            assert len(json_resp.json()["items"]) == 1
            assert json_resp.json()["items"][0]["photo_base64"] is None

            # 6. Matrix failure degrades gracefully without losing issue creation
            fail_matrix = True
            degraded_resp = await client.post(
                "/api/v1/facility-issues",
                headers={"Authorization": f"Bearer {coach_tok}"},
                json={
                    "facility_id": str(fac.id),
                    "category": "CLEANLINESS",
                    "title": "Umkleide verschmutzt",
                    "description": "Nach Spieltag bitte reinigen.",
                },
            )
            assert degraded_resp.status_code == 201
            assert degraded_resp.json()["matrix_event_id"] is None

        async with session_factory() as check_session:
            chain = await verify_audit_chain(check_session)
            assert chain.valid is True
            rows = (
                await check_session.execute(
                    text("SELECT action FROM audit_logs WHERE id > :id ORDER BY id ASC"),
                    {"id": audit_id_before},
                )
            ).scalars().all()
            assert "facility_issue.created" in rows
            assert "facility_issue.updated" in rows
            assert "facility_issue.exported" in rows
    finally:
        async with session_factory() as cleanup:
            for fid in created_facility_ids:
                await cleanup.execute(text("DELETE FROM facilities WHERE id = :id"), {"id": fid})
            for mid in created_member_ids:
                await cleanup.execute(text("DELETE FROM members WHERE id = :id"), {"id": mid})
            for did in created_division_ids:
                await cleanup.execute(text("DELETE FROM divisions WHERE id = :id"), {"id": did})
            await cleanup.execute(
                text("DELETE FROM audit_logs WHERE id > :id"),
                {"id": audit_id_before},
            )
            await cleanup.commit()
        await engine.dispose()
