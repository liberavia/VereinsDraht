"""Crypto (RFC 8032 Ed25519), did:web, SD-JWT selective disclosure, and revocation tests (#56)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Connection, delete, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from alembic import command
from app.core.config import get_settings
from app.crypto.ed25519 import (
    build_did_document,
    derive_public_key,
    sign_ed25519,
    verify_ed25519,
)
from app.crypto.sd_jwt import (
    CardVerificationError,
    CredentialExpiredError,
    CredentialRevokedError,
    create_selective_presentation,
    issue_member_card_sd_jwt,
    verify_member_card_sd_jwt,
)
from app.db.session import check_db_connection, create_engine_from_url, get_db_session
from app.main import app
from app.models.auth_token import TokenType
from app.models.division import Division, DivisionRole
from app.models.member import Member, MemberDivision, MemberStatus
from app.security.tokens import create_auth_token

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"


def test_ed25519_matches_rfc8032_section_7_1_test_vectors() -> None:
    """Prove pure-Python Ed25519 implementation matches official RFC 8032 Section 7.1 vectors."""
    # Vector 1: empty message
    seed1 = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    pub1 = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
    sig1 = bytes.fromhex(
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
        "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
    )
    assert derive_public_key(seed1) == pub1
    assert sign_ed25519(seed1, b"") == sig1
    assert verify_ed25519(pub1, b"", sig1) is True
    assert verify_ed25519(pub1, b"tampered", sig1) is False

    # Vector 2: 1-byte message 0x72
    seed2 = bytes.fromhex("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb")
    pub2 = bytes.fromhex("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c")
    sig2 = bytes.fromhex(
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
        "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"
    )
    assert derive_public_key(seed2) == pub2
    assert sign_ed25519(seed2, b"\x72") == sig2
    assert verify_ed25519(pub2, b"\x72", sig2) is True


def test_sd_jwt_offline_verification_selective_disclosure_expiry_and_revocation() -> None:
    """Verify SD-JWT offline check against did:web, selective disclosure, tamper & revocation."""
    seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    pub = derive_public_key(seed)
    did_doc = build_did_document(club_domain="tsv.example.org", public_key=pub)
    assert did_doc["id"] == "did:web:tsv.example.org"

    now = datetime(2026, 12, 30, 18, 0, tzinfo=UTC)
    member_id = str(uuid.uuid4())
    issued = issue_member_card_sd_jwt(
        seed=seed,
        club_domain="tsv.example.org",
        club_name="TSV Beispiel",
        member_id=member_id,
        display_name="Erika Muster",
        divisions=["Basketball", "Turnen"],
        now=now,
    )

    # Full offline verification
    verified = verify_member_card_sd_jwt(issued.sd_jwt, did_doc, now=now + timedelta(days=1))
    assert verified.member_id == member_id
    assert verified.disclosed_claims == {
        "club_name": "TSV Beispiel",
        "display_name": "Erika Muster",
        "divisions": ["Basketball", "Turnen"],
        "membership_status": "ACTIVE",
    }

    # Selective disclosure: reveal ONLY membership_status & club_name (hide display_name/divisions)
    minimal_presentation = create_selective_presentation(
        issued.sd_jwt,
        {"membership_status", "club_name"},
    )
    verified_min = verify_member_card_sd_jwt(
        minimal_presentation,
        did_doc,
        now=now + timedelta(days=1),
    )
    assert verified_min.disclosed_claims == {
        "club_name": "TSV Beispiel",
        "membership_status": "ACTIVE",
    }
    assert "display_name" not in verified_min.disclosed_claims

    # Tampered signature fails
    tampered = issued.sd_jwt[:10] + ("A" if issued.sd_jwt[10] != "A" else "B") + issued.sd_jwt[11:]
    with pytest.raises(CardVerificationError):
        verify_member_card_sd_jwt(tampered, did_doc, now=now)

    # Expired credential fails
    with pytest.raises(CredentialExpiredError):
        verify_member_card_sd_jwt(issued.sd_jwt, did_doc, now=now + timedelta(days=45))

    # Revoked member fails
    with pytest.raises(CredentialRevokedError):
        verify_member_card_sd_jwt(
            issued.sd_jwt,
            did_doc,
            revoked_member_ids={member_id},
            now=now + timedelta(days=1),
        )


async def test_live_postgres_did_web_sd_jwt_issuance_and_revocation_api() -> None:
    """Verify /.well-known/did.json, /api/v1/member-card/issue, 403 for inactive, & revocations."""
    settings = get_settings()
    engine = create_engine_from_url(settings.database_url)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    created_member_ids: list[uuid.UUID] = []
    created_division_ids: list[uuid.UUID] = []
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

            div = Division(name="Handball", slug=f"hball-{uuid.uuid4().hex[:6]}")
            active_member = Member(
                display_name="Lena Aktiv",
                email=f"lena.{uuid.uuid4().hex[:6]}@verein.de",
                status=MemberStatus.ACTIVE,
            )
            admin = Member(
                display_name="Admin Alex",
                email=f"admin.{uuid.uuid4().hex[:6]}@verein.de",
                status=MemberStatus.ACTIVE,
                is_system_admin=True,
            )
            setup_session.add_all([div, active_member, admin])
            await setup_session.flush()
            created_division_ids.append(div.id)
            created_member_ids.extend([active_member.id, admin.id])

            setup_session.add(
                MemberDivision(
                    member_id=active_member.id,
                    division_id=div.id,
                    role=DivisionRole.MEMBER,
                )
            )
            member_token, _ = await create_auth_token(
                setup_session,
                member_id=active_member.id,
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
                # 1. Public /.well-known/did.json
                r_did = await client.get("/.well-known/did.json")
                assert r_did.status_code == 200
                did_doc = r_did.json()
                assert did_doc["id"].startswith("did:web:")
                jwk = did_doc["verificationMethod"][0]["publicKeyJwk"]
                assert jwk["kty"] == "OKP"
                assert jwk["crv"] == "Ed25519"

                # 1b. Board/admin can update card_template.json and member-card/issue returns it
                r_tpl_put = await client.put(
                    "/api/v1/member-card/template",
                    headers={"Authorization": f"Bearer {admin_token}"},
                    json={
                        "accent_color": "#0f766e",
                        "subtitle": "TSV Ausweis 2027",
                        "validity_notice": "Gültig bei aktiver Mitgliedschaft.",
                        "show_divisions": True,
                        "show_member_id": True,
                        "show_status_badge": True,
                    },
                )
                assert r_tpl_put.status_code == 200, r_tpl_put.text
                assert r_tpl_put.json()["accent_color"] == "#0f766e"

                # Member cannot update template (403)
                r_tpl_forbid = await client.put(
                    "/api/v1/member-card/template",
                    headers={"Authorization": f"Bearer {member_token}"},
                    json={"accent_color": "#000000"},
                )
                assert r_tpl_forbid.status_code == 403

                # 2. Issue SD-JWT card for ACTIVE member
                r_issue = await client.post(
                    "/api/v1/member-card/issue",
                    headers={"Authorization": f"Bearer {member_token}"},
                )
                assert r_issue.status_code == 200, r_issue.text
                card_data = r_issue.json()
                assert card_data["card_template"]["accent_color"] == "#0f766e"
                assert card_data["card_template"]["subtitle"] == "TSV Ausweis 2027"
                sd_jwt = card_data["sd_jwt"]
                assert card_data["disclosed_claims"]["display_name"] == "Lena Aktiv"
                assert card_data["disclosed_claims"]["divisions"] == ["Handball"]

                # 3. Verify offline against did.json AND online via /verify
                offline_verified = verify_member_card_sd_jwt(sd_jwt, did_doc)
                assert offline_verified.member_id == str(active_member.id)

                r_verify_ok = await client.post(
                    "/api/v1/member-card/verify",
                    json={"sd_jwt": sd_jwt},
                )
                assert r_verify_ok.status_code == 200
                assert r_verify_ok.json()["valid"] is True

                # 4. Deactivate member -> appears in revocation list & card verification fails!
                r_deact = await client.post(
                    f"/api/v1/members/{active_member.id}/deactivate",
                    headers={"Authorization": f"Bearer {admin_token}"},
                    json={"status": "LEFT", "reason": "Austritt"},
                )
                assert r_deact.status_code == 200

                r_rev = await client.get("/.well-known/member-card-revocations.json")
                assert r_rev.status_code == 200
                rev_json = r_rev.json()
                assert str(active_member.id) in rev_json["revoked_member_ids"]
                assert "Lena Aktiv" not in str(rev_json)

                r_verify_revoked = await client.post(
                    "/api/v1/member-card/verify",
                    json={"sd_jwt": sd_jwt},
                )
                assert r_verify_revoked.status_code == 200
                assert r_verify_revoked.json()["valid"] is False
                assert "revoked" in r_verify_revoked.json()["reason"].lower()

                # Issuing a card for a SUSPENDED/LEFT member is rejected (403)
                async with session_factory() as tok_session:
                    fresh_left_tok, _ = await create_auth_token(
                        tok_session,
                        member_id=active_member.id,
                        token_type=TokenType.SESSION,
                        expires_in=timedelta(hours=1),
                    )
                    await tok_session.commit()

                r_issue_blocked = await client.post(
                    "/api/v1/member-card/issue",
                    headers={"Authorization": f"Bearer {fresh_left_tok}"},
                )
                assert r_issue_blocked.status_code == 403
        finally:
            app.dependency_overrides.clear()
    finally:
        async with session_factory() as cleanup_session:
            if created_member_ids:
                await cleanup_session.execute(
                    delete(Member).where(Member.id.in_(created_member_ids))
                )
            if created_division_ids:
                await cleanup_session.execute(
                    delete(Division).where(Division.id.in_(created_division_ids))
                )
            if audit_id_before:
                await cleanup_session.execute(
                    text("DELETE FROM audit_logs WHERE id > :last_id"),
                    {"last_id": audit_id_before},
                )
            await cleanup_session.commit()
        await engine.dispose()
