"""Tests for PushSubscription CRUD, Zero-Payload wake-up dispatch, and offboarding cleanup."""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Connection, delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from alembic import command
from app.core.config import get_settings
from app.db.session import check_db_connection, create_engine_from_url, get_db_session
from app.main import app
from app.models.auth_token import TokenType
from app.models.division import Division, DivisionRole
from app.models.member import Member, MemberDivision, MemberStatus
from app.models.push import PushEvent, PushSubscription
from app.models.training import Facility, TrainingSession
from app.security.tokens import create_auth_token

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"
GATEWAY_PATH = REPO_ROOT / "sim" / "mock-push-gateway" / "app.py"

_spec = importlib.util.spec_from_file_location("mock_push_gateway_live", GATEWAY_PATH)
assert _spec is not None and _spec.loader is not None
_gateway_mod = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _gateway_mod
_spec.loader.exec_module(_gateway_mod)


@pytest.fixture()
def live_strict_push_gateway(monkeypatch: pytest.MonkeyPatch):
    """Run the real strict Zero-Payload Mock-Push-Gateway on an ephemeral localhost port."""
    monkeypatch.setenv("MOCK_PUSH_QUIET", "1")
    server, state = _gateway_mod.create_server("127.0.0.1", 0, strict_mode=True)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    gateway_url = f"http://127.0.0.1:{port}/_matrix/push/v1/notify"
    monkeypatch.setenv("PUSH_GATEWAY_URL", gateway_url)
    get_settings.cache_clear()
    try:
        yield gateway_url, state
    finally:
        get_settings.cache_clear()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


async def test_live_postgres_push_subscriptions_zero_payload_and_offboarding(
    live_strict_push_gateway,
) -> None:
    """Verify Alembic 0006, CRUD, strict Zero-Payload gateway proof, TLS resolve & offboarding."""
    _, gateway_state = live_strict_push_gateway
    settings = get_settings()
    engine = create_engine_from_url(settings.database_url)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    created_member_ids: list[uuid.UUID] = []
    created_division_ids: list[uuid.UUID] = []
    created_facility_ids: list[uuid.UUID] = []
    created_session_ids: list[uuid.UUID] = []
    created_event_ids: list[str] = []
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

            basketball = Division(name="Basketball", slug=f"bball-{uuid.uuid4().hex[:6]}")
            swimming = Division(name="Schwimmen", slug=f"swim-{uuid.uuid4().hex[:6]}")
            facility = Facility(
                name="Sporthalle Nord Geheime Straße 42",
                address="Geheime Straße 42",
            )
            coach = Member(
                display_name="Trainer Klaus Geheim",
                email=f"klaus.{uuid.uuid4().hex[:6]}@verein.de",
                status=MemberStatus.ACTIVE,
            )
            member = Member(
                display_name="Max Mustermann Privat",
                email=f"max.{uuid.uuid4().hex[:6]}@verein.de",
                status=MemberStatus.ACTIVE,
            )
            outsider = Member(
                display_name="Otto Outsider",
                email=f"otto.{uuid.uuid4().hex[:6]}@verein.de",
                status=MemberStatus.ACTIVE,
            )
            admin = Member(
                display_name="Admin Alice",
                email=f"admin.{uuid.uuid4().hex[:6]}@verein.de",
                status=MemberStatus.ACTIVE,
                is_system_admin=True,
            )
            setup_session.add_all([basketball, swimming, facility, coach, member, outsider, admin])
            await setup_session.flush()

            created_division_ids.extend([basketball.id, swimming.id])
            created_facility_ids.append(facility.id)
            created_member_ids.extend([coach.id, member.id, outsider.id, admin.id])

            setup_session.add_all(
                [
                    MemberDivision(
                        member_id=coach.id,
                        division_id=basketball.id,
                        role=DivisionRole.COACH,
                    ),
                    MemberDivision(
                        member_id=member.id,
                        division_id=basketball.id,
                        role=DivisionRole.MEMBER,
                    ),
                    MemberDivision(
                        member_id=outsider.id,
                        division_id=swimming.id,
                        role=DivisionRole.MEMBER,
                    ),
                ]
            )
            now = datetime.now(UTC)
            training = TrainingSession(
                division_id=basketball.id,
                facility_id=facility.id,
                title="Basketball Herren Geheimtraining",
                starts_at=now + timedelta(hours=3),
                ends_at=now + timedelta(hours=5),
            )
            setup_session.add(training)
            await setup_session.flush()
            created_session_ids.append(training.id)

            coach_token, _ = await create_auth_token(
                setup_session,
                member_id=coach.id,
                token_type=TokenType.SESSION,
                expires_in=timedelta(hours=1),
            )
            member_token, _ = await create_auth_token(
                setup_session,
                member_id=member.id,
                token_type=TokenType.SESSION,
                expires_in=timedelta(hours=1),
            )
            outsider_token, _ = await create_auth_token(
                setup_session,
                member_id=outsider.id,
                token_type=TokenType.SESSION,
                expires_in=timedelta(hours=1),
            )
            admin_token, _ = await create_auth_token(
                setup_session,
                member_id=admin.id,
                token_type=TokenType.SESSION,
                expires_in=timedelta(hours=1),
            )
            await setup_session.commit()

        async def override_get_db():
            async with session_factory() as req_session:
                yield req_session

        app.dependency_overrides[get_db_session] = override_get_db
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                pk_phone = f"pk_phone_{uuid.uuid4().hex[:8]}"
                pk_tablet = f"pk_tablet_{uuid.uuid4().hex[:8]}"
                pk_outsider = f"pk_outsider_{uuid.uuid4().hex[:8]}"

                # 1. Register & manage subscriptions
                r_sub1 = await client.post(
                    "/api/v1/push/subscriptions",
                    headers={"Authorization": f"Bearer {member_token}"},
                    json={
                        "pushkey": pk_phone,
                        "app_id": "org.vereinsdraht.app.android",
                        "platform": "fcm",
                        "device_label": "Pixel 9",
                    },
                )
                assert r_sub1.status_code == 201, r_sub1.text
                assert r_sub1.json()["pushkey"] == pk_phone

                r_sub2 = await client.post(
                    "/api/v1/push/subscriptions",
                    headers={"Authorization": f"Bearer {member_token}"},
                    json={
                        "pushkey": pk_tablet,
                        "app_id": "org.vereinsdraht.app.ios",
                        "platform": "apns",
                    },
                )
                assert r_sub2.status_code == 201

                r_out = await client.post(
                    "/api/v1/push/subscriptions",
                    headers={"Authorization": f"Bearer {outsider_token}"},
                    json={
                        "pushkey": pk_outsider,
                        "app_id": "org.vereinsdraht.app.android",
                        "platform": "fcm",
                    },
                )
                assert r_out.status_code == 201

                r_list = await client.get(
                    "/api/v1/push/subscriptions",
                    headers={"Authorization": f"Bearer {member_token}"},
                )
                assert r_list.status_code == 200
                assert len(r_list.json()) == 2

                r_del = await client.delete(
                    f"/api/v1/push/subscriptions/{pk_tablet}",
                    headers={"Authorization": f"Bearer {member_token}"},
                )
                assert r_del.status_code == 204

                # 2. Coach triggers wake-up push -> verified against LIVE strict gateway
                r_disp = await client.post(
                    f"/api/v1/push/dispatch/training/{training.id}",
                    headers={"Authorization": f"Bearer {coach_token}"},
                    json={"event_type": "training_reminder"},
                )
                assert r_disp.status_code == 200, r_disp.text
                disp_data = r_disp.json()
                assert disp_data["recipients_count"] == 1
                assert disp_data["delivered_count"] == 1
                assert disp_data["gateway_skipped"] is False
                event_id = disp_data["event_id"]
                created_event_ids.append(event_id)

                # 3. Inspect raw HTTP body received by gateway: ZERO PII / plaintext!
                captured = gateway_state.list_events()
                assert len(captured) == 1
                assert captured[0]["accepted"] is True
                assert captured[0]["violations"] == []
                raw_json_str = json.dumps(captured[0]["raw_payload"]).lower()
                for forbidden_pii in (
                    "max mustermann",
                    "klaus",
                    member.email.lower(),
                    "basketball",
                    "geheimtraining",
                    "sporthalle nord",
                    "geheime straße",
                ):
                    assert forbidden_pii not in raw_json_str, (
                        f"PII/plaintext '{forbidden_pii}' leaked to push gateway!"
                    )
                assert captured[0]["pushkeys"] == [pk_phone]

                # 4. Member resolves event_id directly from club server over TLS
                r_evt = await client.get(
                    f"/api/v1/push/events/{event_id}",
                    headers={"Authorization": f"Bearer {member_token}"},
                )
                assert r_evt.status_code == 200
                evt_json = r_evt.json()
                assert evt_json["event_id"] == event_id
                assert evt_json["training_session_id"] == str(training.id)
                assert "Basketball Herren Geheimtraining" in evt_json["title"]
                assert "Sporthalle Nord" in evt_json["body"]
                assert evt_json["actions"] == ["rsvp_yes", "rsvp_no"]

                # Outsider in different division receives 403
                r_evt_forbidden = await client.get(
                    f"/api/v1/push/events/{event_id}",
                    headers={"Authorization": f"Bearer {outsider_token}"},
                )
                assert r_evt_forbidden.status_code == 403

                # 5. Offboarding immediately deletes all push subscriptions of deactivated member
                r_deact = await client.post(
                    f"/api/v1/members/{member.id}/deactivate",
                    headers={"Authorization": f"Bearer {admin_token}"},
                    json={"status": "LEFT", "reason": "Vereinsaustritt"},
                )
                assert r_deact.status_code == 200, r_deact.text

                async with session_factory() as verify_session:
                    remaining = (
                        (
                            await verify_session.execute(
                                select(PushSubscription).where(
                                    PushSubscription.member_id == member.id
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    assert remaining == []
        finally:
            app.dependency_overrides.clear()
    finally:
        async with session_factory() as cleanup_session:
            if created_event_ids:
                await cleanup_session.execute(
                    delete(PushEvent).where(PushEvent.event_id.in_(created_event_ids))
                )
            if created_session_ids:
                await cleanup_session.execute(
                    delete(TrainingSession).where(TrainingSession.id.in_(created_session_ids))
                )
            if created_member_ids:
                await cleanup_session.execute(
                    delete(PushSubscription).where(
                        PushSubscription.member_id.in_(created_member_ids)
                    )
                )
                await cleanup_session.execute(
                    delete(Member).where(Member.id.in_(created_member_ids))
                )
            if created_division_ids:
                await cleanup_session.execute(
                    delete(Division).where(Division.id.in_(created_division_ids))
                )
            if created_facility_ids:
                await cleanup_session.execute(
                    delete(Facility).where(Facility.id.in_(created_facility_ids))
                )
            if audit_id_before:
                await cleanup_session.execute(
                    text("DELETE FROM audit_logs WHERE id > :last_id"),
                    {"last_id": audit_id_before},
                )
            await cleanup_session.commit()
        await engine.dispose()
