"""IETF SD-JWT (vc+sd-jwt) issuance, selective disclosure, and offline verification."""

from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.crypto.ed25519 import (
    b64url_decode,
    b64url_encode,
    club_did_for_domain,
    sign_ed25519,
    verify_ed25519,
)

MEMBER_CARD_VCT = "https://vereinsdraht.org/credentials/MemberCard/v1"
DEFAULT_CARD_TTL = timedelta(days=30)


class CardVerificationError(ValueError):
    """Raised when an SD-JWT member card fails offline cryptographic or structural checks."""


class CredentialExpiredError(CardVerificationError):
    """Raised when an SD-JWT member card has passed its expiration timestamp."""


class CredentialRevokedError(CardVerificationError):
    """Raised when an SD-JWT member card appears on the club's revocation list."""


@dataclass(frozen=True)
class IssuedMemberCard:
    """Issued SD-JWT member card bundle ready to be stored offline in the mobile app."""

    sd_jwt: str
    issuer_did: str
    key_id: str
    credential_id: str
    issued_at: datetime
    expires_at: datetime
    disclosed_claims: dict[str, Any]
    disclosures: dict[str, str]


@dataclass(frozen=True)
class VerifiedMemberCard:
    """Result of offline verification of an SD-JWT member card against a did:web document."""

    issuer_did: str
    subject: str
    member_id: str
    credential_id: str
    issued_at: datetime
    expires_at: datetime
    disclosed_claims: dict[str, Any]


def _canonical_json_bytes(data: Any) -> bytes:
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False, sort_keys=True).encode(
        "utf-8"
    )


def _encode_disclosure(claim_name: str, claim_value: Any) -> tuple[str, str]:
    """Encode an SD-JWT disclosure `[salt, claim_name, claim_value]` and its SHA-256 digest."""
    salt = secrets.token_urlsafe(16)
    raw_disclosure = json.dumps(
        [salt, claim_name, claim_value],
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    encoded = b64url_encode(raw_disclosure)
    digest = b64url_encode(hashlib.sha256(encoded.encode("ascii")).digest())
    return encoded, digest


def issue_member_card_sd_jwt(
    *,
    seed: bytes,
    club_domain: str,
    club_name: str,
    member_id: str,
    display_name: str,
    divisions: list[str],
    membership_status: str = "ACTIVE",
    key_fragment: str = "key-1",
    ttl: timedelta = DEFAULT_CARD_TTL,
    now: datetime | None = None,
) -> IssuedMemberCard:
    """Issue a signed EdDSA SD-JWT (`vc+sd-jwt`) digital club membership card."""
    issued_at = (now or datetime.now(UTC)).astimezone(UTC)
    expires_at = issued_at + ttl
    issuer_did = club_did_for_domain(club_domain)
    key_id = f"{issuer_did}#{key_fragment}"
    credential_id = f"card_{secrets.token_hex(12)}"

    selective_claims: dict[str, Any] = {
        "display_name": display_name,
        "divisions": list(divisions),
        "membership_status": membership_status,
        "club_name": club_name,
    }

    disclosures_by_name: dict[str, str] = {}
    sd_digests: list[str] = []
    for claim_name in sorted(selective_claims.keys()):
        encoded_disc, digest = _encode_disclosure(claim_name, selective_claims[claim_name])
        disclosures_by_name[claim_name] = encoded_disc
        sd_digests.append(digest)
    sd_digests.sort()

    header = {
        "alg": "EdDSA",
        "typ": "vc+sd-jwt",
        "kid": key_id,
    }
    payload = {
        "iss": issuer_did,
        "sub": f"urn:vereinsdraht:member:{member_id}",
        "jti": credential_id,
        "vct": MEMBER_CARD_VCT,
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
        "_sd_alg": "sha-256",
        "_sd": sd_digests,
        "status": {
            "status_list": {
                "uri": f"https://{club_domain}/.well-known/member-card-revocations.json",
                "id": member_id,
            }
        },
    }

    header_b64 = b64url_encode(_canonical_json_bytes(header))
    payload_b64 = b64url_encode(_canonical_json_bytes(payload))
    signing_input = f"{header_b64}.{payload_b64}"
    signature = sign_ed25519(seed, signing_input.encode("ascii"))
    jwt_part = f"{signing_input}.{b64url_encode(signature)}"

    ordered_disclosures = [disclosures_by_name[k] for k in sorted(disclosures_by_name.keys())]
    sd_jwt = "~".join([jwt_part, *ordered_disclosures]) + "~"

    return IssuedMemberCard(
        sd_jwt=sd_jwt,
        issuer_did=issuer_did,
        key_id=key_id,
        credential_id=credential_id,
        issued_at=issued_at,
        expires_at=expires_at,
        disclosed_claims=selective_claims,
        disclosures=disclosures_by_name,
    )


def create_selective_presentation(sd_jwt: str, reveal_claims: set[str]) -> str:
    """Create a holder presentation revealing only the selected claims from an SD-JWT."""
    parts = sd_jwt.split("~")
    if len(parts) < 2:
        raise CardVerificationError("Malformed SD-JWT format")
    jwt_part = parts[0]
    kept: list[str] = []
    for raw_disc in parts[1:]:
        if not raw_disc:
            continue
        decoded = json.loads(b64url_decode(raw_disc).decode("utf-8"))
        if isinstance(decoded, list) and len(decoded) == 3 and decoded[1] in reveal_claims:
            kept.append(raw_disc)
    return "~".join([jwt_part, *kept]) + "~"


def _resolve_public_key_from_did_doc(did_document: dict[str, Any], kid: str) -> bytes:
    methods = did_document.get("verificationMethod")
    if not isinstance(methods, list):
        raise CardVerificationError("DID document has no verificationMethod list")
    for method in methods:
        if not isinstance(method, dict):
            continue
        jwk = method.get("publicKeyJwk")
        if not isinstance(jwk, dict):
            continue
        if method.get("id") == kid or jwk.get("kid") == kid:
            if jwk.get("kty") != "OKP" or jwk.get("crv") != "Ed25519":
                raise CardVerificationError("Unsupported JWK key type in DID document")
            x_val = jwk.get("x")
            if not isinstance(x_val, str):
                raise CardVerificationError("Missing 'x' coordinate in Ed25519 JWK")
            return b64url_decode(x_val)
    raise CardVerificationError(f"Signing key '{kid}' not found in DID document")


def verify_member_card_sd_jwt(
    sd_jwt: str,
    did_document: dict[str, Any],
    *,
    revoked_member_ids: set[str] | None = None,
    now: datetime | None = None,
) -> VerifiedMemberCard:
    """Verify an SD-JWT member card completely offline against a club's did:web document."""
    parts = sd_jwt.split("~")
    if len(parts) < 2 or not parts[0]:
        raise CardVerificationError("Invalid SD-JWT format")

    jwt_segments = parts[0].split(".")
    if len(jwt_segments) != 3:
        raise CardVerificationError("Invalid JWT structure inside SD-JWT")

    header_b64, payload_b64, sig_b64 = jwt_segments
    try:
        header = json.loads(b64url_decode(header_b64).decode("utf-8"))
        payload = json.loads(b64url_decode(payload_b64).decode("utf-8"))
        signature = b64url_decode(sig_b64)
    except Exception as exc:
        raise CardVerificationError(f"Failed to decode SD-JWT segments: {exc}") from exc

    if header.get("alg") != "EdDSA" or header.get("typ") != "vc+sd-jwt":
        raise CardVerificationError("Unexpected SD-JWT header alg/typ")
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise CardVerificationError("Missing 'kid' in SD-JWT header")

    issuer_did = payload.get("iss")
    if issuer_did != did_document.get("id"):
        raise CardVerificationError("SD-JWT issuer does not match DID document id")

    public_key = _resolve_public_key_from_did_doc(did_document, kid)
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    if not verify_ed25519(public_key, signing_input, signature):
        raise CardVerificationError("Ed25519 signature verification failed")

    check_time = (now or datetime.now(UTC)).astimezone(UTC)
    exp = payload.get("exp")
    iat = payload.get("iat")
    if not isinstance(exp, int) or not isinstance(iat, int):
        raise CardVerificationError("Missing or invalid iat/exp claims")
    if int(check_time.timestamp()) > exp:
        raise CredentialExpiredError("Member card credential has expired")

    subject = str(payload.get("sub") or "")
    prefix = "urn:vereinsdraht:member:"
    if not subject.startswith(prefix):
        raise CardVerificationError("Unexpected subject URN format")
    member_id = subject[len(prefix) :]

    if revoked_member_ids and member_id in revoked_member_ids:
        raise CredentialRevokedError("Member card is revoked on club status list")

    if payload.get("_sd_alg") != "sha-256" or not isinstance(payload.get("_sd"), list):
        raise CardVerificationError("Invalid _sd / _sd_alg claims")
    allowed_digests = set(payload["_sd"])

    disclosed_claims: dict[str, Any] = {}
    seen_digests: set[str] = set()
    for raw_disc in parts[1:]:
        if not raw_disc:
            continue
        digest = b64url_encode(hashlib.sha256(raw_disc.encode("ascii")).digest())
        if digest not in allowed_digests:
            raise CardVerificationError("Disclosure digest not signed in _sd claim")
        if digest in seen_digests:
            raise CardVerificationError("Duplicate disclosure in presentation")
        seen_digests.add(digest)
        try:
            decoded = json.loads(b64url_decode(raw_disc).decode("utf-8"))
        except Exception as exc:
            raise CardVerificationError(f"Invalid disclosure encoding: {exc}") from exc
        if not isinstance(decoded, list) or len(decoded) != 3 or not isinstance(decoded[1], str):
            raise CardVerificationError("Disclosure must be a 3-element [salt, name, value] array")
        claim_name = decoded[1]
        if claim_name in disclosed_claims:
            raise CardVerificationError(f"Duplicate disclosed claim '{claim_name}'")
        disclosed_claims[claim_name] = decoded[2]

    return VerifiedMemberCard(
        issuer_did=issuer_did,
        subject=subject,
        member_id=member_id,
        credential_id=str(payload.get("jti") or ""),
        issued_at=datetime.fromtimestamp(iat, tz=UTC),
        expires_at=datetime.fromtimestamp(exp, tz=UTC),
        disclosed_claims=disclosed_claims,
    )
