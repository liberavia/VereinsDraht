"""Cryptographic primitives for VereinsDraht (Ed25519, did:web, SD-JWT)."""

from app.crypto.ed25519 import (
    b64url_decode,
    b64url_encode,
    build_did_document,
    club_did_for_domain,
    derive_club_ed25519_seed,
    derive_public_key,
    public_key_to_jwk,
    sign_ed25519,
    verify_ed25519,
)
from app.crypto.sd_jwt import (
    CardVerificationError,
    CredentialExpiredError,
    CredentialRevokedError,
    IssuedMemberCard,
    VerifiedMemberCard,
    create_selective_presentation,
    issue_member_card_sd_jwt,
    verify_member_card_sd_jwt,
)

__all__ = [
    "CardVerificationError",
    "CredentialExpiredError",
    "CredentialRevokedError",
    "IssuedMemberCard",
    "VerifiedMemberCard",
    "b64url_decode",
    "b64url_encode",
    "build_did_document",
    "club_did_for_domain",
    "create_selective_presentation",
    "derive_club_ed25519_seed",
    "derive_public_key",
    "issue_member_card_sd_jwt",
    "public_key_to_jwk",
    "sign_ed25519",
    "verify_ed25519",
    "verify_member_card_sd_jwt",
]
