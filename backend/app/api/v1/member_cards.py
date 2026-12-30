"""Public did:web / revocation list endpoints and SD-JWT member card issuance API (#56)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings, get_settings
from app.crypto.ed25519 import (
    b64url_encode,
    build_did_document,
    club_did_for_domain,
    derive_club_ed25519_seed,
    derive_public_key,
    sign_ed25519,
)
from app.crypto.sd_jwt import (
    CardVerificationError,
    issue_member_card_sd_jwt,
    verify_member_card_sd_jwt,
)
from app.db.session import get_db_session
from app.models.auth_token import TokenType
from app.models.club_settings import ClubSettings
from app.models.member import Member, MemberDivision, MemberStatus
from app.security.audit import append_audit_log
from app.security.rbac import AuthenticatedMember, http_bearer
from app.security.tokens import lookup_valid_token
from app.services.onboarding import actor_type_for_authenticated

did_well_known_router = APIRouter(tags=["did-web"])
router = APIRouter(prefix="/member-card", tags=["member-card"])


class MemberCardIssueResponse(BaseModel):
    """Issued offline-verifiable SD-JWT digital membership card."""

    sd_jwt: str
    issuer_did: str
    key_id: str
    credential_id: str
    issued_at: datetime
    expires_at: datetime
    disclosed_claims: dict[str, Any]
    club_name: str
    primary_color: str
    secondary_color: str
    logo_url: str | None = None


class MemberCardVerifyRequest(BaseModel):
    """Request payload for verifying an SD-JWT member card against did:web & revocation list."""

    sd_jwt: str = Field(min_length=20)


class MemberCardVerifyResponse(BaseModel):
    """Verification result for an SD-JWT member card."""

    valid: bool
    reason: str | None = None
    issuer_did: str | None = None
    member_id: str | None = None
    credential_id: str | None = None
    expires_at: datetime | None = None
    disclosed_claims: dict[str, Any] = Field(default_factory=dict)


def _club_signing_keypair(settings: Settings) -> tuple[bytes, bytes]:
    seed = derive_club_ed25519_seed(
        app_secret_key=settings.app_secret_key,
        club_domain=settings.club_domain,
        explicit_seed_hex=settings.club_ed25519_seed_hex,
    )
    return seed, derive_public_key(seed)


async def _load_revoked_member_ids(session: AsyncSession) -> list[str]:
    stmt = (
        select(Member.id)
        .where(Member.status.in_([MemberStatus.SUSPENDED, MemberStatus.LEFT]))
        .order_by(Member.id.asc())
    )
    rows = (await session.execute(stmt)).scalars().all()
    return [str(member_id) for member_id in rows]


@did_well_known_router.get("/.well-known/did.json")
async def get_well_known_did() -> dict[str, Any]:
    """Return the club's public W3C did:web document with Ed25519 JWK."""
    settings = get_settings()
    _, public_key = _club_signing_keypair(settings)
    return build_did_document(
        club_domain=settings.club_domain,
        public_key=public_key,
    )


@did_well_known_router.get("/.well-known/member-card-revocations.json")
async def get_member_card_revocations(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Return the privacy-preserving, Ed25519-signed revocation list (opaque member IDs only)."""
    settings = get_settings()
    seed, _ = _club_signing_keypair(settings)
    issuer_did = club_did_for_domain(settings.club_domain)
    revoked_ids = await _load_revoked_member_ids(session)
    generated_at = datetime.now(UTC).isoformat()

    payload = {
        "issuer": issuer_did,
        "generated_at": generated_at,
        "revoked_member_ids": revoked_ids,
    }
    canonical = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    signature = b64url_encode(sign_ed25519(seed, canonical))
    return {
        **payload,
        "signature": signature,
        "alg": "EdDSA",
        "kid": f"{issuer_did}#key-1",
    }


@router.post("/issue", response_model=MemberCardIssueResponse)
async def issue_my_member_card(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(http_bearer)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MemberCardIssueResponse:
    """Issue a signed EdDSA SD-JWT membership card for the authenticated ACTIVE member."""
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token_record = await lookup_valid_token(
        session,
        raw_token=credentials.credentials,
        expected_type=TokenType.SESSION,
    )
    if token_record is None or token_record.member_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    member = (
        await session.execute(
            select(Member)
            .options(selectinload(Member.division_memberships).selectinload(MemberDivision.division))
            .where(Member.id == token_record.member_id)
        )
    ).scalar_one_or_none()

    if member is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Member not found",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if member.status != MemberStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Digital membership card is only available for ACTIVE members",
        )

    current = AuthenticatedMember.from_member(member=member, session_token=token_record)

    settings = get_settings()
    seed, _ = _club_signing_keypair(settings)

    club_settings = (
        await session.execute(select(ClubSettings).where(ClubSettings.id == 1))
    ).scalar_one_or_none()
    club_name = club_settings.club_name if club_settings is not None else settings.club_name
    primary_color = club_settings.primary_color if club_settings is not None else "#1e40af"
    secondary_color = club_settings.secondary_color if club_settings is not None else "#0f172a"
    logo_url = club_settings.logo_url if club_settings is not None else None

    divisions = sorted(
        {
            membership.division.name
            for membership in member.division_memberships
            if membership.division is not None
        }
    )

    issued = issue_member_card_sd_jwt(
        seed=seed,
        club_domain=settings.club_domain,
        club_name=club_name,
        member_id=str(member.id),
        display_name=member.display_name,
        divisions=divisions,
        membership_status=member.status.value,
    )

    await append_audit_log(
        session,
        actor_id=str(member.id),
        actor_type=actor_type_for_authenticated(current),
        action="member_card.issued",
        target_resource=f"member:{member.id}",
        metadata_diff={
            "credential_id": issued.credential_id,
            "issuer_did": issued.issuer_did,
            "expires_at": issued.expires_at.isoformat(),
        },
    )
    await session.commit()

    return MemberCardIssueResponse(
        sd_jwt=issued.sd_jwt,
        issuer_did=issued.issuer_did,
        key_id=issued.key_id,
        credential_id=issued.credential_id,
        issued_at=issued.issued_at,
        expires_at=issued.expires_at,
        disclosed_claims=issued.disclosed_claims,
        club_name=club_name,
        primary_color=primary_color,
        secondary_color=secondary_color,
        logo_url=logo_url,
    )


@router.post("/verify", response_model=MemberCardVerifyResponse)
async def verify_member_card_endpoint(
    payload: MemberCardVerifyRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MemberCardVerifyResponse:
    """Verify an SD-JWT member card against the club's did:web key and live revocation list."""
    settings = get_settings()
    _, public_key = _club_signing_keypair(settings)
    did_doc = build_did_document(club_domain=settings.club_domain, public_key=public_key)
    revoked_ids = set(await _load_revoked_member_ids(session))

    try:
        verified = verify_member_card_sd_jwt(
            payload.sd_jwt,
            did_doc,
            revoked_member_ids=revoked_ids,
        )
    except CardVerificationError as exc:
        return MemberCardVerifyResponse(valid=False, reason=str(exc))

    return MemberCardVerifyResponse(
        valid=True,
        issuer_did=verified.issuer_did,
        member_id=verified.member_id,
        credential_id=verified.credential_id,
        expires_at=verified.expires_at,
        disclosed_claims=verified.disclosed_claims,
    )
