"""Pure-Python RFC 8032 Ed25519 signing/verification and W3C did:web helpers.

Implements exact RFC 8032 Section 5.1 Edwards25519 arithmetic without external C/Rust
dependencies so VereinsDraht keeps a minimal CVE footprint while remaining 100%
interoperable with standard EdDSA/OKP JWK verifiers.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from typing import Any
from urllib.parse import quote

# RFC 8032 Section 5.1 curve constants
_P = 2**255 - 19
_L = 2**252 + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_I = pow(2, (_P - 1) // 4, _P)
_BY = (4 * pow(5, _P - 2, _P)) % _P


def _recover_x(y: int, sign_bit: int) -> int | None:
    if y >= _P:
        return None
    x2 = ((y * y - 1) * pow(_D * y * y + 1, _P - 2, _P)) % _P
    if x2 == 0:
        return None if sign_bit else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P != 0:
        x = (x * _I) % _P
    if (x * x - x2) % _P != 0:
        return None
    if (x & 1) != sign_bit:
        x = _P - x
    return x


_BX = _recover_x(_BY, 0)
assert _BX is not None
_BASE_POINT = (_BX, _BY, 1, (_BX * _BY) % _P)
_NEUTRAL_POINT = (0, 1, 1, 0)


def _point_add(
    p1: tuple[int, int, int, int],
    p2: tuple[int, int, int, int],
) -> tuple[int, int, int, int]:
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a = ((y1 - x1) * (y2 - x2)) % _P
    b = ((y1 + x1) * (y2 + x2)) % _P
    c = (2 * _D * t1 * t2) % _P
    d = (2 * z1 * z2) % _P
    e = (b - a) % _P
    f = (d - c) % _P
    g = (d + c) % _P
    h = (b + a) % _P
    return ((e * f) % _P, (g * h) % _P, (f * g) % _P, (e * h) % _P)


def _point_mul(scalar: int, point: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    result = _NEUTRAL_POINT
    addend = point
    s = scalar
    while s > 0:
        if s & 1:
            result = _point_add(result, addend)
        addend = _point_add(addend, addend)
        s >>= 1
    return result


def _encode_point(point: tuple[int, int, int, int]) -> bytes:
    x, y, z, _ = point
    z_inv = pow(z, _P - 2, _P)
    ax = (x * z_inv) % _P
    ay = (y * z_inv) % _P
    encoded = ay | ((ax & 1) << 255)
    return encoded.to_bytes(32, "little")


def _decode_point(data: bytes) -> tuple[int, int, int, int] | None:
    if len(data) != 32:
        return None
    raw = int.from_bytes(data, "little")
    y = raw & ((1 << 255) - 1)
    sign_bit = raw >> 255
    x = _recover_x(y, sign_bit)
    if x is None:
        return None
    return (x, y, 1, (x * y) % _P)


def _clamp_scalar(digest_low_32: bytes) -> int:
    buf = bytearray(digest_low_32)
    buf[0] &= 248
    buf[31] &= 127
    buf[31] |= 64
    return int.from_bytes(buf, "little")


def b64url_encode(raw: bytes) -> str:
    """Return unpadded RFC 4648 base64url string."""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64url_decode(encoded: str) -> bytes:
    """Decode unpadded RFC 4648 base64url string."""
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + padding)


def derive_public_key(seed: bytes) -> bytes:
    """Derive 32-byte Ed25519 public key from a 32-byte secret seed (RFC 8032)."""
    if len(seed) != 32:
        raise ValueError("Ed25519 secret seed must be exactly 32 bytes")
    digest = hashlib.sha512(seed).digest()
    scalar = _clamp_scalar(digest[:32])
    return _encode_point(_point_mul(scalar, _BASE_POINT))


def sign_ed25519(seed: bytes, message: bytes) -> bytes:
    """Create a deterministic 64-byte RFC 8032 Ed25519 signature."""
    if len(seed) != 32:
        raise ValueError("Ed25519 secret seed must be exactly 32 bytes")
    digest = hashlib.sha512(seed).digest()
    scalar = _clamp_scalar(digest[:32])
    prefix = digest[32:]
    public_key = _encode_point(_point_mul(scalar, _BASE_POINT))

    r_scalar = int.from_bytes(hashlib.sha512(prefix + message).digest(), "little") % _L
    r_encoded = _encode_point(_point_mul(r_scalar, _BASE_POINT))
    h_scalar = (
        int.from_bytes(hashlib.sha512(r_encoded + public_key + message).digest(), "little") % _L
    )
    s_scalar = (r_scalar + h_scalar * scalar) % _L
    return r_encoded + s_scalar.to_bytes(32, "little")


def verify_ed25519(public_key: bytes, message: bytes, signature: bytes) -> bool:
    """Verify a 64-byte RFC 8032 Ed25519 signature against a 32-byte public key."""
    if len(public_key) != 32 or len(signature) != 64:
        return False
    a_point = _decode_point(public_key)
    r_point = _decode_point(signature[:32])
    if a_point is None or r_point is None:
        return False
    s_scalar = int.from_bytes(signature[32:], "little")
    if s_scalar >= _L:
        return False
    h_scalar = (
        int.from_bytes(hashlib.sha512(signature[:32] + public_key + message).digest(), "little")
        % _L
    )
    lhs = _encode_point(_point_mul(s_scalar, _BASE_POINT))
    rhs = _encode_point(_point_add(r_point, _point_mul(h_scalar, a_point)))
    return hmac.compare_digest(lhs, rhs)


def derive_club_ed25519_seed(
    *,
    app_secret_key: str,
    club_domain: str,
    explicit_seed_hex: str | None = None,
) -> bytes:
    """Load configured 32-byte Ed25519 seed or derive a stable club seed via HMAC-SHA256."""
    if explicit_seed_hex and explicit_seed_hex.strip():
        raw = bytes.fromhex(explicit_seed_hex.strip())
        if len(raw) != 32:
            raise ValueError("CLUB_ED25519_SEED_HEX must decode to exactly 32 bytes (64 hex chars)")
        return raw
    context = f"vereinsdraht:ed25519:did-web:v1:{club_domain.strip().lower()}".encode()
    return hmac.new(app_secret_key.encode("utf-8"), context, hashlib.sha256).digest()


def club_did_for_domain(club_domain: str) -> str:
    """Encode a club domain as a W3C did:web identifier."""
    cleaned = club_domain.strip().lower().rstrip("/")
    return f"did:web:{quote(cleaned, safe='.-')}"


def public_key_to_jwk(public_key: bytes, *, kid: str) -> dict[str, Any]:
    """Serialize a 32-byte Ed25519 public key as an RFC 8037 OKP JWK."""
    if len(public_key) != 32:
        raise ValueError("Ed25519 public key must be 32 bytes")
    return {
        "kty": "OKP",
        "crv": "Ed25519",
        "x": b64url_encode(public_key),
        "kid": kid,
        "use": "sig",
        "alg": "EdDSA",
    }


def build_did_document(
    *,
    club_domain: str,
    public_key: bytes,
    key_fragment: str = "key-1",
) -> dict[str, Any]:
    """Build a standards-compliant W3C did:web document for /.well-known/did.json."""
    did = club_did_for_domain(club_domain)
    verification_method_id = f"{did}#{key_fragment}"
    return {
        "@context": [
            "https://www.w3.org/ns/did/v1",
            "https://w3id.org/security/suites/jws-2020/v1",
        ],
        "id": did,
        "verificationMethod": [
            {
                "id": verification_method_id,
                "type": "JsonWebKey2020",
                "controller": did,
                "publicKeyJwk": public_key_to_jwk(public_key, kid=verification_method_id),
            }
        ],
        "authentication": [verification_method_id],
        "assertionMethod": [verification_method_id],
    }
