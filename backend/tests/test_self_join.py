"""Unit, SQLite ASGI, and live PostgreSQL tests for self-service join QR, OTP & approval gate."""

from __future__ import annotations

import os
import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import BigInteger, Connection, create_engine, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from alembic import command
from app.api.v1.auth import router as auth_router
from app.api.v1.divisions import router as divisions_router
from app.api.v1.members import router as members_router
from app.api.v1.self_join import router as self_join_router
from app.core.config import Settings, get_settings
from app.db.base import Base
from app.db.session import check_db_connection, create_engine_from_url, get_db_session
from app.models.audit_log import AuditLog
from app.models.auth_token import AuthToken, TokenType
from app.models.division import Division, DivisionRole
from app.models.member import Member, MemberDivision, MemberStatus
from app.security.audit import verify_audit_chain
from app.security.tokens import generate_raw_token, hash_token
from app.services.mailer import get_mailer
from app.services.otp import (
    OTP_LENGTH,
    OTP_MAX_ATTEMPTS,
    OTP_RATE_LIMIT_MAX_REQUESTS,
    generate_numeric_otp,
    hash_otp_code,
    verify_otp_code,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"
OTP_CODE_REGEX = re.compile(r"\b(\d{6})\b")


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_type: Any, _compiler: Any, **_kw: Any) -> str:
    """Allow BigInteger autoincrement primary keys (e.g. audit_logs.id) in SQLite tests."""
    return "INTEGER"


class _RecordingMailer:
    """In-memory mailer double capturing sent emails for assertions."""

    def __init__(self) -> None:
        self.sent: list[dict[str, str]] = []

    async def send_email(self, *, to_email: str, subject: str, body_text: str) -> None:
        self.sent.append(
            {
                "to_email": to_email,
                "subject": subject,
                "body_text": body_text,
            }
        )


def _extract_otp(body_text: str) -> str:
    match = OTP_CODE_REGEX.search(body_text)
    assert match is not None, f"Expected 6-digit OTP in email body: {body_text!r}"
    return match.group(1)


class _AsyncSqliteSessionAdapter:
    """Minimal AsyncSession-compatible adapter backed by a real SQLAlchemy SQLite Session."""

    def __init__(self, sync_session: Session) -> None:
        self._session = sync_session

    @property
    def bind(self) -> Any:
        return self._session.get_bind()

    def get_bind(self) -> Any:
        return self._session.get_bind()

    def add(self, instance: Any) -> None:
        self._session.add(instance)

    def add_all(self, instances: list[Any]) -> None:
        self._session.add_all(instances)

    async def get(self, entity: type[Any], ident: Any) -> Any:
        return self._session.get(entity, ident)

    async def execute(self, statement: Any, params: Any = None) -> Any:
        if params is not None:
            return self._session.execute(statement, params)
        return self._session.execute(statement)

    async def flush(self) -> None:
        self._session.flush()

    async def commit(self) -> None:
        self._session.commit()

    async def rollback(self) -> None:
        self._session.rollback()

    async def close(self) -> None:
        self._session.close()


def _create_sqlite_session_factory() -> tuple[Any, sessionmaker[Session]]:
    """Create an in-memory SQLite engine with all ORM tables and a sessionmaker."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return engine, factory


def _create_test_app() -> FastAPI:
    """Build a standalone FastAPI test app mounting self_join BEFORE members_router."""
    test_app = FastAPI(title="VereinsDraht Self-Join Test App")
    test_app.include_router(auth_router, prefix="/api/v1")
    test_app.include_router(divisions_router, prefix="/api/v1")
    test_app.include_router(self_join_router, prefix="/api/v1")
    test_app.include_router(members_router, prefix="/api/v1")
    return test_app


def _build_sqlite_client(
    factory: sessionmaker[Session],
    *,
    mailer: _RecordingMailer,
    settings: Settings | None = None,
) -> httpx.AsyncClient:
    """Build an AsyncClient wired to the SQLite-backed FastAPI app."""
    test_app = _create_test_app()

    async def _override_db() -> AsyncIterator[_AsyncSqliteSessionAdapter]:
        sync_session = factory()
        adapter = _AsyncSqliteSessionAdapter(sync_session)
        try:
            yield adapter
        finally:
            await adapter.close()

    test_app.dependency_overrides[get_db_session] = _override_db
    test_app.dependency_overrides[get_mailer] = lambda: mailer
    test_app.dependency_overrides[get_settings] = lambda: (
        settings or Settings(club_domain="tsv.example.org", club_name="TSV Beispiel")
    )
    transport = httpx.ASGITransport(app=test_app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


def _seed_sqlite_actors(factory: sessionmaker[Session]) -> dict[str, Any]:
    """Seed two divisions and board, coach_a, coach_b, and regular member accounts with sessions."""
    now = datetime.now(UTC)
    with factory() as session:
        div_a = Division(slug="fussball", name="Fußball")
        div_b = Division(slug="tennis", name="Tennis")
        session.add_all([div_a, div_b])
        session.flush()

        board = Member(
            display_name="Vorstand",
            email="board@verein.localhost",
            status=MemberStatus.ACTIVE,
        )
        coach_a = Member(
            display_name="Trainer Fußball",
            email="coach-a@verein.localhost",
            status=MemberStatus.ACTIVE,
        )
        coach_b = Member(
            display_name="Trainer Tennis",
            email="coach-b@verein.localhost",
            status=MemberStatus.ACTIVE,
        )
        regular = Member(
            display_name="Mitglied",
            email="member@verein.localhost",
            status=MemberStatus.ACTIVE,
        )
        session.add_all([board, coach_a, coach_b, regular])
        session.flush()

        session.add_all(
            [
                MemberDivision(
                    member_id=board.id,
                    division_id=div_a.id,
                    role=DivisionRole.BOARD,
                ),
                MemberDivision(
                    member_id=coach_a.id,
                    division_id=div_a.id,
                    role=DivisionRole.COACH,
                ),
                MemberDivision(
                    member_id=coach_b.id,
                    division_id=div_b.id,
                    role=DivisionRole.COACH,
                ),
                MemberDivision(
                    member_id=regular.id,
                    division_id=div_a.id,
                    role=DivisionRole.MEMBER,
                ),
            ]
        )

        tokens: dict[str, str] = {}
        for key, member in (
            ("board", board),
            ("coach_a", coach_a),
            ("coach_b", coach_b),
            ("regular", regular),
        ):
            raw = generate_raw_token()
            tokens[key] = raw
            session.add(
                AuthToken(
                    member_id=member.id,
                    token_hash=hash_token(raw),
                    token_type=TokenType.SESSION,
                    expires_at=now + timedelta(hours=2),
                    metadata_json={"auth_method": "test"},
                    created_at=now,
                )
            )
        session.commit()

        return {
            "div_a_id": div_a.id,
            "div_b_id": div_b.id,
            "board_id": board.id,
            "coach_a_id": coach_a.id,
            "coach_b_id": coach_b.id,
            "regular_id": regular.id,
            "board_headers": {"Authorization": f"Bearer {tokens['board']}"},
            "coach_a_headers": {"Authorization": f"Bearer {tokens['coach_a']}"},
            "coach_b_headers": {"Authorization": f"Bearer {tokens['coach_b']}"},
            "regular_headers": {"Authorization": f"Bearer {tokens['regular']}"},
        }


def test_otp_generation_and_salted_hashing() -> None:
    """Verify cryptographic 6-digit OTP generation and constant-time salted SHA-256 verification."""
    samples = {generate_numeric_otp() for _ in range(50)}
    assert len(samples) > 1
    for code in samples:
        assert len(code) == OTP_LENGTH
        assert code.isdigit()

    digest_a = hash_otp_code("salt-one", "012345")
    digest_b = hash_otp_code("salt-two", "012345")
    assert len(digest_a) == 64
    assert digest_a != digest_b
    assert "012345" not in digest_a
    assert verify_otp_code("salt-one", "012345", digest_a) is True
    assert verify_otp_code("salt-one", "012346", digest_a) is False
    assert verify_otp_code("salt-two", "012345", digest_a) is False


async def test_join_qr_creation_rbac_and_validation_rejections() -> None:
    """Verify join-QR RBAC and rejection of invalid, expired, revoked, and personal invite QRs."""
    engine, factory = _create_sqlite_session_factory()
    try:
        seed = _seed_sqlite_actors(factory)
        mailer = _RecordingMailer()

        async with _build_sqlite_client(factory, mailer=mailer) as client:
            div_a_id = seed["div_a_id"]
            div_b_id = seed["div_b_id"]

            # Unauthenticated -> 401
            assert (await client.post(f"/api/v1/divisions/{div_a_id}/join-qr")).status_code == 401

            # Regular member -> 403
            assert (
                await client.post(
                    f"/api/v1/divisions/{div_a_id}/join-qr",
                    headers=seed["regular_headers"],
                )
            ).status_code == 403

            # Coach of division B cannot issue join-QR for division A -> 403
            assert (
                await client.post(
                    f"/api/v1/divisions/{div_a_id}/join-qr",
                    headers=seed["coach_b_headers"],
                )
            ).status_code == 403

            # Unknown division for Board -> 404
            assert (
                await client.post(
                    f"/api/v1/divisions/{uuid.uuid4()}/join-qr",
                    headers=seed["board_headers"],
                )
            ).status_code == 404

            # Invalid TTL bounds -> 422
            assert (
                await client.post(
                    f"/api/v1/divisions/{div_a_id}/join-qr",
                    headers=seed["board_headers"],
                    json={"ttl_hours": 0},
                )
            ).status_code == 422
            assert (
                await client.post(
                    f"/api/v1/divisions/{div_a_id}/join-qr",
                    headers=seed["board_headers"],
                    json={"ttl_hours": 169},
                )
            ).status_code == 422

            # Coach of division A -> 201
            coach_qr_resp = await client.post(
                f"/api/v1/divisions/{div_a_id}/join-qr",
                headers=seed["coach_a_headers"],
                json={"ttl_hours": 48, "label": "Schnuppertraining"},
            )
            assert coach_qr_resp.status_code == 201
            assert coach_qr_resp.headers.get("cache-control") == "no-store"
            qr_data = coach_qr_resp.json()
            assert qr_data["division_id"] == str(div_a_id)
            assert qr_data["label"] == "Schnuppertraining"
            parsed = urlparse(qr_data["join_url"])
            assert parsed.scheme == "https"
            assert parsed.netloc == "tsv.example.org"
            assert parsed.path == "/join"
            qs = parse_qs(parsed.query)
            assert qs["server"] == ["tsv.example.org"]
            assert qs["code"] == [qr_data["join_code"]]

            # Board can issue join-QR for division B even though board role is on division A
            board_qr_resp = await client.post(
                f"/api/v1/divisions/{div_b_id}/join-qr",
                headers=seed["board_headers"],
            )
            assert board_qr_resp.status_code == 201

            # Create a personal invite QR (member_id != None) via members router
            personal_inv = await client.post(
                f"/api/v1/members/{seed['regular_id']}/invite",
                headers=seed["board_headers"],
                json={"send_email": False},
            )
            assert personal_inv.status_code == 201
            personal_token = personal_inv.json()["invite_token"]

            # Create an expired and a revoked division join QR directly in DB
            expired_code = generate_raw_token()
            revoked_code = generate_raw_token()
            now = datetime.now(UTC)
            with factory() as session:
                session.add_all(
                    [
                        AuthToken(
                            member_id=None,
                            token_hash=hash_token(expired_code),
                            token_type=TokenType.INVITE_QR,
                            expires_at=now - timedelta(minutes=1),
                            metadata_json={
                                "kind": "division_join_qr",
                                "division_id": str(div_a_id),
                                "division_slug": "fussball",
                            },
                            created_at=now - timedelta(hours=2),
                        ),
                        AuthToken(
                            member_id=None,
                            token_hash=hash_token(revoked_code),
                            token_type=TokenType.INVITE_QR,
                            expires_at=now + timedelta(hours=24),
                            revoked_at=now - timedelta(seconds=5),
                            metadata_json={
                                "kind": "division_join_qr",
                                "division_id": str(div_a_id),
                                "division_slug": "fussball",
                            },
                            created_at=now - timedelta(hours=1),
                        ),
                    ]
                )
                session.commit()

            # All invalid/expired/revoked/personal codes rejected on request-otp AND verify-otp
            for bad_code in ("totally-invalid-code", expired_code, revoked_code, personal_token):
                req_resp = await client.post(
                    "/api/v1/join/request-otp",
                    json={"join_code": bad_code, "email": "new@verein.localhost"},
                )
                assert req_resp.status_code == 400
                ver_resp = await client.post(
                    "/api/v1/join/verify-otp",
                    json={
                        "join_code": bad_code,
                        "email": "new@verein.localhost",
                        "otp": "123456",
                        "display_name": "Neu",
                    },
                )
                assert ver_resp.status_code == 400

            # Existing member email rejected with 409 on request-otp
            dup_resp = await client.post(
                "/api/v1/join/request-otp",
                json={"join_code": qr_data["join_code"], "email": "MEMBER@VEREIN.LOCALHOST"},
            )
            assert dup_resp.status_code == 409
            assert len(mailer.sent) == 0
    finally:
        engine.dispose()


async def test_otp_rate_limiting_superseding_and_expiry() -> None:
    """Verify request-otp rate limit (429), revocation of older OTPs, and expired OTP rejection."""
    engine, factory = _create_sqlite_session_factory()
    try:
        seed = _seed_sqlite_actors(factory)
        mailer = _RecordingMailer()

        async with _build_sqlite_client(factory, mailer=mailer) as client:
            qr_resp = await client.post(
                f"/api/v1/divisions/{seed['div_a_id']}/join-qr",
                headers=seed["coach_a_headers"],
            )
            assert qr_resp.status_code == 201
            join_code = qr_resp.json()["join_code"]

            # Issue OTPs up to the max limit; each response must NOT expose the plaintext OTP
            issued_otps: list[str] = []
            for idx in range(OTP_RATE_LIMIT_MAX_REQUESTS):
                resp = await client.post(
                    "/api/v1/join/request-otp",
                    json={
                        "join_code": join_code,
                        "email": "rate-test@verein.localhost",
                        "display_name": "Rate User",
                    },
                )
                assert resp.status_code == 202
                body = resp.json()
                assert body["division_id"] == str(seed["div_a_id"])
                assert "expires_at" in body
                otp = _extract_otp(mailer.sent[-1]["body_text"])
                assert otp not in resp.text
                issued_otps.append(otp)
                assert len(mailer.sent) == idx + 1

            # Next request within 15-minute window is rate limited with 429
            blocked = await client.post(
                "/api/v1/join/request-otp",
                json={"join_code": join_code, "email": "rate-test@verein.localhost"},
            )
            assert blocked.status_code == 429
            assert len(mailer.sent) == OTP_RATE_LIMIT_MAX_REQUESTS

            # An older superseded OTP must fail (and NOT accept verification)
            old_otp = issued_otps[0]
            newest_otp = issued_otps[-1]
            if old_otp != newest_otp:
                stale_resp = await client.post(
                    "/api/v1/join/verify-otp",
                    json={
                        "join_code": join_code,
                        "email": "rate-test@verein.localhost",
                        "otp": old_otp,
                        "display_name": "Rate User",
                    },
                )
                assert stale_resp.status_code == 400

            # Force the newest OTP to be expired in DB -> verify-otp must reject with 400
            with factory() as session:
                active_tokens = (
                    session.execute(
                        select(AuthToken).where(
                            AuthToken.token_type == TokenType.JOIN_OTP,
                            AuthToken.revoked_at.is_(None),
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(active_tokens) == 1
                active_tokens[0].expires_at = datetime.now(UTC) - timedelta(seconds=10)
                session.commit()

            expired_verify = await client.post(
                "/api/v1/join/verify-otp",
                json={
                    "join_code": join_code,
                    "email": "rate-test@verein.localhost",
                    "otp": newest_otp,
                    "display_name": "Rate User",
                },
            )
            assert expired_verify.status_code == 400
    finally:
        engine.dispose()


async def test_wrong_otp_attempt_persistence_and_lockout() -> None:
    """Verify failed OTP attempts persist in DB and lock out after 5 failures even for right OTP."""
    engine, factory = _create_sqlite_session_factory()
    try:
        seed = _seed_sqlite_actors(factory)
        mailer = _RecordingMailer()

        async with _build_sqlite_client(factory, mailer=mailer) as client:
            qr_resp = await client.post(
                f"/api/v1/divisions/{seed['div_a_id']}/join-qr",
                headers=seed["coach_a_headers"],
            )
            assert qr_resp.status_code == 201
            join_code = qr_resp.json()["join_code"]

            req_resp = await client.post(
                "/api/v1/join/request-otp",
                json={"join_code": join_code, "email": "brute@verein.localhost"},
            )
            assert req_resp.status_code == 202
            real_otp = _extract_otp(mailer.sent[0]["body_text"])
            wrong_otp = "000000" if real_otp != "000000" else "999999"

            # Attempts 1..4 -> HTTP 400, attempts counter persists in DB each time
            for expected_attempt in range(1, OTP_MAX_ATTEMPTS):
                resp = await client.post(
                    "/api/v1/join/verify-otp",
                    json={
                        "join_code": join_code,
                        "email": "brute@verein.localhost",
                        "otp": wrong_otp,
                        "display_name": "Brute Tester",
                    },
                )
                assert resp.status_code == 400

                with factory() as check_session:
                    otp_tok = check_session.execute(
                        select(AuthToken).where(AuthToken.token_type == TokenType.JOIN_OTP)
                    ).scalar_one()
                    assert otp_tok.metadata_json["attempts"] == expected_attempt
                    assert otp_tok.revoked_at is None

            # 5th wrong attempt -> HTTP 429 lockout & revoked_at set
            fifth_resp = await client.post(
                "/api/v1/join/verify-otp",
                json={
                    "join_code": join_code,
                    "email": "brute@verein.localhost",
                    "otp": wrong_otp,
                    "display_name": "Brute Tester",
                },
            )
            assert fifth_resp.status_code == 429

            with factory() as check_session:
                otp_tok = check_session.execute(
                    select(AuthToken).where(AuthToken.token_type == TokenType.JOIN_OTP)
                ).scalar_one()
                assert otp_tok.metadata_json["attempts"] == OTP_MAX_ATTEMPTS
                assert otp_tok.revoked_at is not None

            # 6th attempt with the CORRECT OTP must STILL fail!
            correct_after_lockout = await client.post(
                "/api/v1/join/verify-otp",
                json={
                    "join_code": join_code,
                    "email": "brute@verein.localhost",
                    "otp": real_otp,
                    "display_name": "Brute Tester",
                },
            )
            assert correct_after_lockout.status_code in (400, 429)

            # Confirm no member was created
            with factory() as check_session:
                assert (
                    check_session.execute(
                        select(Member).where(Member.email == "brute@verein.localhost")
                    ).scalar_one_or_none()
                    is None
                )
    finally:
        engine.dispose()


async def test_self_join_happy_path_pending_gate_rbac_approve_and_reject() -> None:
    """Verify full self-join flow: OTP, PENDING_APPROVAL, RBAC, approve/reject, and audit."""
    engine, factory = _create_sqlite_session_factory()
    try:
        seed = _seed_sqlite_actors(factory)
        mailer = _RecordingMailer()

        async with _build_sqlite_client(factory, mailer=mailer) as client:
            div_a_id = seed["div_a_id"]
            div_b_id = seed["div_b_id"]

            # Issue join QRs for division A and division B
            qr_a = (
                await client.post(
                    f"/api/v1/divisions/{div_a_id}/join-qr",
                    headers=seed["coach_a_headers"],
                )
            ).json()["join_code"]
            qr_b = (
                await client.post(
                    f"/api/v1/divisions/{div_b_id}/join-qr",
                    headers=seed["coach_b_headers"],
                )
            ).json()["join_code"]

            # Applicant 1 requests OTP for division A
            req_a = await client.post(
                "/api/v1/join/request-otp",
                json={
                    "join_code": qr_a,
                    "email": "  Anna.Neu@Verein.Localhost ",
                    "display_name": "Anna Neu",
                },
            )
            assert req_a.status_code == 202
            otp_a = _extract_otp(mailer.sent[-1]["body_text"])
            assert otp_a not in req_a.text

            # Applicant 2 requests OTP for division B
            req_b = await client.post(
                "/api/v1/join/request-otp",
                json={
                    "join_code": qr_b,
                    "email": "bernd.neu@verein.localhost",
                    "display_name": "Bernd Neu",
                },
            )
            assert req_b.status_code == 202
            otp_b = _extract_otp(mailer.sent[-1]["body_text"])
            assert otp_b not in req_b.text

            # Verify plaintext OTPs are NEVER stored in auth_tokens or audit_logs
            with factory() as check_session:
                all_tokens = check_session.execute(select(AuthToken)).scalars().all()
                for tok in all_tokens:
                    assert otp_a not in tok.token_hash
                    assert otp_b not in tok.token_hash
                    assert otp_a not in str(tok.metadata_json)
                    assert otp_b not in str(tok.metadata_json)
                all_logs = check_session.execute(select(AuditLog)).scalars().all()
                for entry in all_logs:
                    assert otp_a not in str(entry.metadata_diff)
                    assert otp_b not in str(entry.metadata_diff)

            # Verify OTP for Applicant 1 -> creates PENDING_APPROVAL member
            ver_a = await client.post(
                "/api/v1/join/verify-otp",
                json={
                    "join_code": qr_a,
                    "email": "ANNA.NEU@verein.localhost",
                    "otp": otp_a,
                    "display_name": "  Anna Neu  ",
                },
            )
            assert ver_a.status_code == 201
            anna = ver_a.json()
            assert anna["email"] == "anna.neu@verein.localhost"
            assert anna["display_name"] == "Anna Neu"
            assert anna["status"] == "PENDING_APPROVAL"
            assert anna["is_system_admin"] is False
            assert len(anna["divisions"]) == 1
            assert anna["divisions"][0]["division_id"] == str(div_a_id)
            assert anna["divisions"][0]["role"] == "member"

            # Replaying the already-consumed OTP must fail
            replay_a = await client.post(
                "/api/v1/join/verify-otp",
                json={
                    "join_code": qr_a,
                    "email": "anna.neu@verein.localhost",
                    "otp": otp_a,
                    "display_name": "Anna Neu",
                },
            )
            assert replay_a.status_code == 400

            # Verify OTP for Applicant 2 -> creates PENDING_APPROVAL member in division B
            ver_b = await client.post(
                "/api/v1/join/verify-otp",
                json={
                    "join_code": qr_b,
                    "email": "bernd.neu@verein.localhost",
                    "otp": otp_b,
                    "display_name": "Bernd Neu",
                },
            )
            assert ver_b.status_code == 201
            bernd = ver_b.json()
            assert bernd["status"] == "PENDING_APPROVAL"
            assert bernd["divisions"][0]["division_id"] == str(div_b_id)

            # Pending member CANNOT log in via magic-link before approval (no email sent)
            sent_before_ml = len(mailer.sent)
            ml_pending = await client.post(
                "/api/v1/auth/magic-link",
                json={"email": "anna.neu@verein.localhost"},
            )
            assert ml_pending.status_code == 202
            assert len(mailer.sent) == sent_before_ml

            # GET /members/pending RBAC scoping (and no collision with /members/{member_id})
            assert (
                await client.get("/api/v1/members/pending", headers=seed["regular_headers"])
            ).status_code == 403

            coach_a_pending = await client.get(
                "/api/v1/members/pending",
                headers=seed["coach_a_headers"],
            )
            assert coach_a_pending.status_code == 200
            assert [m["email"] for m in coach_a_pending.json()] == ["anna.neu@verein.localhost"]

            # Coach A querying foreign division -> 403
            assert (
                await client.get(
                    f"/api/v1/members/pending?division_id={div_b_id}",
                    headers=seed["coach_a_headers"],
                )
            ).status_code == 403

            coach_b_pending = await client.get(
                "/api/v1/members/pending",
                headers=seed["coach_b_headers"],
            )
            assert coach_b_pending.status_code == 200
            assert [m["email"] for m in coach_b_pending.json()] == ["bernd.neu@verein.localhost"]

            board_all_pending = await client.get(
                "/api/v1/members/pending",
                headers=seed["board_headers"],
            )
            assert board_all_pending.status_code == 200
            assert {m["email"] for m in board_all_pending.json()} == {
                "anna.neu@verein.localhost",
                "bernd.neu@verein.localhost",
            }

            board_filtered = await client.get(
                f"/api/v1/members/pending?division_id={div_b_id}",
                headers=seed["board_headers"],
            )
            assert board_filtered.status_code == 200
            assert [m["email"] for m in board_filtered.json()] == ["bernd.neu@verein.localhost"]

            # Cross-division coach and regular member cannot approve or reject Anna
            assert (
                await client.post(
                    f"/api/v1/members/{anna['id']}/approve",
                    headers=seed["regular_headers"],
                )
            ).status_code == 403
            assert (
                await client.post(
                    f"/api/v1/members/{anna['id']}/approve",
                    headers=seed["coach_b_headers"],
                )
            ).status_code == 403
            assert (
                await client.post(
                    f"/api/v1/members/{anna['id']}/reject",
                    headers=seed["coach_b_headers"],
                )
            ).status_code == 403

            # Coach A approves Anna -> ACTIVE + personal activation invite token/URL
            approve_resp = await client.post(
                f"/api/v1/members/{anna['id']}/approve",
                headers=seed["coach_a_headers"],
                json={"send_email": True},
            )
            assert approve_resp.status_code == 200
            assert approve_resp.headers.get("cache-control") == "no-store"
            approved = approve_resp.json()
            assert approved["member"]["status"] == "ACTIVE"
            assert approved["invite_token"]
            assert approved["email_sent"] is True
            inv_parsed = urlparse(approved["join_url"])
            assert parse_qs(inv_parsed.query)["token"] == [approved["invite_token"]]
            assert approved["join_url"] in mailer.sent[-1]["body_text"]

            # Approving Anna a second time -> 409 conflict
            assert (
                await client.post(
                    f"/api/v1/members/{anna['id']}/approve",
                    headers=seed["coach_a_headers"],
                )
            ).status_code == 409

            # Approved Anna CAN now request a magic-link email
            sent_before_active_ml = len(mailer.sent)
            ml_active = await client.post(
                "/api/v1/auth/magic-link",
                json={"email": "anna.neu@verein.localhost"},
            )
            assert ml_active.status_code == 202
            assert len(mailer.sent) == sent_before_active_ml + 1

            # Board rejects Bernd with reason -> status LEFT
            reject_resp = await client.post(
                f"/api/v1/members/{bernd['id']}/reject",
                headers=seed["board_headers"],
                json={"reason": "Unbekannte Person"},
            )
            assert reject_resp.status_code == 200
            rejected = reject_resp.json()
            assert rejected["status"] == "LEFT"

            # Rejecting Bernd a second time -> 409 conflict
            assert (
                await client.post(
                    f"/api/v1/members/{bernd['id']}/reject",
                    headers=seed["board_headers"],
                )
            ).status_code == 409

            # Pending list is now empty
            assert (
                await client.get("/api/v1/members/pending", headers=seed["board_headers"])
            ).json() == []

        # Verify audit log actions, chain integrity, and zero OTP leakage
        with factory() as sync_session:
            adapter = _AsyncSqliteSessionAdapter(sync_session)
            chain = await verify_audit_chain(adapter)  # type: ignore[arg-type]
            assert chain.valid is True
            assert chain.broken_entry_id is None

            logs = (
                sync_session.execute(select(AuditLog).order_by(AuditLog.id.asc())).scalars().all()
            )
            actions = [entry.action for entry in logs]
            assert "division.join_qr_created" in actions
            assert "join.otp_requested" in actions
            assert "member.self_join_requested" in actions
            assert "member.approved" in actions
            assert "member.rejected" in actions

            rejected_log = next(entry for entry in logs if entry.action == "member.rejected")
            assert rejected_log.metadata_diff["reason"] == "Unbekannte Person"
            assert rejected_log.metadata_diff["before_status"] == "PENDING_APPROVAL"
            assert rejected_log.metadata_diff["after_status"] == "LEFT"

            for entry in logs:
                assert otp_a not in str(entry.metadata_diff)
                assert otp_b not in str(entry.metadata_diff)
    finally:
        engine.dispose()


async def test_live_postgres_self_join_otp_and_approval_gate() -> None:
    """Live PostgreSQL integration test for join QR, OTP lockout, approval, rejection & audit."""
    db_url = os.environ.get("TEST_DATABASE_URL") or get_settings().database_url
    engine = create_engine_from_url(db_url)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    created_member_ids: list[uuid.UUID] = []
    created_division_ids: list[uuid.UUID] = []
    created_orphan_token_ids: list[uuid.UUID] = []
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

            div = Division(slug=f"selfjoin-{suffix}", name="SelfJoin Test Abteilung")
            setup_session.add(div)
            await setup_session.flush()

            coach = Member(
                display_name="Live SelfJoin Coach",
                email=f"sj-coach-{suffix}@verein.localhost",
                status=MemberStatus.ACTIVE,
            )
            setup_session.add(coach)
            await setup_session.flush()

            setup_session.add(
                MemberDivision(
                    member_id=coach.id,
                    division_id=div.id,
                    role=DivisionRole.COACH,
                )
            )

            coach_raw = generate_raw_token()
            now = datetime.now(UTC)
            setup_session.add(
                AuthToken(
                    member_id=coach.id,
                    token_hash=hash_token(coach_raw),
                    token_type=TokenType.SESSION,
                    expires_at=now + timedelta(hours=2),
                    metadata_json={"test": "live-self-join"},
                    created_at=now,
                )
            )
            await setup_session.commit()

            created_division_ids.append(div.id)
            created_member_ids.append(coach.id)
            div_id = div.id

        mailer = _RecordingMailer()

        async def _override_db() -> AsyncIterator[AsyncSession]:
            async with session_factory() as db_session:
                yield db_session

        test_app = _create_test_app()
        test_app.dependency_overrides[get_db_session] = _override_db
        test_app.dependency_overrides[get_mailer] = lambda: mailer
        coach_headers = {"Authorization": f"Bearer {coach_raw}"}

        transport = httpx.ASGITransport(app=test_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Coach creates division join QR
            qr_resp = await client.post(
                f"/api/v1/divisions/{div_id}/join-qr",
                headers=coach_headers,
                json={"ttl_hours": 24, "label": "Live Test"},
            )
            assert qr_resp.status_code == 201
            join_code = qr_resp.json()["join_code"]

            # 2. Request OTP & verify wrong-attempt persistence on real PostgreSQL JSONB
            applicant_email = f"sj-applicant-{suffix}@verein.localhost"
            req_resp = await client.post(
                "/api/v1/join/request-otp",
                json={
                    "join_code": join_code,
                    "email": applicant_email,
                    "display_name": "Live Applicant",
                },
            )
            assert req_resp.status_code == 202
            otp_code = _extract_otp(mailer.sent[-1]["body_text"])
            wrong_code = "000000" if otp_code != "000000" else "999999"

            bad_verify = await client.post(
                "/api/v1/join/verify-otp",
                json={
                    "join_code": join_code,
                    "email": applicant_email,
                    "otp": wrong_code,
                    "display_name": "Live Applicant",
                },
            )
            assert bad_verify.status_code == 400

            # Confirm JSONB attempts incremented to 1 on PostgreSQL
            async with session_factory() as check_session:
                otp_row = (
                    await check_session.execute(
                        select(AuthToken).where(
                            AuthToken.token_type == TokenType.JOIN_OTP,
                            AuthToken.revoked_at.is_(None),
                        )
                    )
                ).scalars().all()
                matching = [
                    tok for tok in otp_row if tok.metadata_json.get("email") == applicant_email
                ]
                assert len(matching) == 1
                assert matching[0].metadata_json["attempts"] == 1

            # 3. Verify with correct OTP -> creates PENDING_APPROVAL member
            good_verify = await client.post(
                "/api/v1/join/verify-otp",
                json={
                    "join_code": join_code,
                    "email": applicant_email,
                    "otp": otp_code,
                    "display_name": "Live Applicant",
                },
            )
            assert good_verify.status_code == 201
            applicant_id = uuid.UUID(good_verify.json()["id"])
            created_member_ids.append(applicant_id)
            assert good_verify.json()["status"] == "PENDING_APPROVAL"

            # 4. Coach sees pending member and approves
            pending_resp = await client.get("/api/v1/members/pending", headers=coach_headers)
            assert pending_resp.status_code == 200
            assert any(item["id"] == str(applicant_id) for item in pending_resp.json())

            approve_resp = await client.post(
                f"/api/v1/members/{applicant_id}/approve",
                headers=coach_headers,
                json={"send_email": False},
            )
            assert approve_resp.status_code == 200
            assert approve_resp.json()["member"]["status"] == "ACTIVE"
            assert approve_resp.json()["invite_token"]

        async with session_factory() as audit_session:
            chain = await verify_audit_chain(audit_session)
            assert chain.valid is True
            assert chain.broken_entry_id is None

            logs = (
                await audit_session.execute(
                    select(AuditLog)
                    .where(AuditLog.id > audit_id_before)
                    .order_by(AuditLog.id.asc())
                )
            ).scalars().all()
            actions = [entry.action for entry in logs]
            assert "division.join_qr_created" in actions
            assert "join.otp_requested" in actions
            assert "member.self_join_requested" in actions
            assert "member.approved" in actions

            # Collect orphan tokens (member_id IS NULL) created during this test for cleanup
            orphan_tokens = (
                await audit_session.execute(
                    select(AuthToken).where(AuthToken.member_id.is_(None))
                )
            ).scalars().all()
            for tok in orphan_tokens:
                meta = tok.metadata_json or {}
                if meta.get("division_id") == str(div_id):
                    created_orphan_token_ids.append(tok.id)
    finally:
        if created_member_ids or created_division_ids or created_orphan_token_ids:
            async with session_factory() as cleanup_session:
                for token_id in created_orphan_token_ids:
                    await cleanup_session.execute(
                        text("DELETE FROM auth_tokens WHERE id = :id"),
                        {"id": token_id},
                    )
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
                await cleanup_session.execute(
                    text("DELETE FROM audit_logs WHERE id > :id"),
                    {"id": audit_id_before},
                )
                await cleanup_session.commit()
        await engine.dispose()
