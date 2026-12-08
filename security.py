"""Security primitives: Blind_UID derivation, invite hashing, origin/CSRF checks.

Blind_UID (normative):
    Blind_UID = HMAC-SHA256(key=PEPPER, message=canonical_credential_public_key_bytes)

The canonical representation is the raw COSE_Key byte string returned by the
webauthn library's registration verification (CBOR-encoded, as produced by the
authenticator's attested credential data). The same bytes are used at
registration, during login account resolution and for any recalculation, so the
pseudonym is stable for a given credential.
"""

from __future__ import annotations

import hashlib
import hmac
from urllib.parse import urlparse

from fastapi import Request

from .config import get_settings


def canonical_public_key_bytes(credential_public_key: bytes) -> bytes:
    """Canonical, deterministic byte representation of a credential public key.

    We use the exact COSE_Key bytes produced by attestation verification.
    """
    if not isinstance(credential_public_key, (bytes, bytearray)):
        raise TypeError("credential public key must be bytes")
    if len(credential_public_key) == 0:
        raise ValueError("credential public key must not be empty")
    return bytes(credential_public_key)


def compute_blind_uid(credential_public_key: bytes) -> str:
    """HMAC-SHA256(PEPPER, canonical public key bytes) -> lowercase hex."""
    key = get_settings().pepper.encode("utf-8")
    message = canonical_public_key_bytes(credential_public_key)
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def blind_uid_short(blind_uid: str) -> str:
    """First eight hex characters — the only part ever shown in the UI."""
    return blind_uid[:8]


def hash_invite_code(code: str) -> str:
    """SHA-256 of a high-entropy random invite code (hex).

    Invite codes are generated from a 160+ bit keyspace, so a fast hash is
    appropriate: brute force against the stored hash is infeasible.
    """
    normalized = normalize_invite_code(code)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def normalize_invite_code(code: str) -> str:
    """Canonical form: uppercase, all separators dropped.

    Humans transcribe codes with or without dashes/spaces; hashing the
    canonical form makes every equivalent spelling resolve to the same record.
    """
    return "".join(ch for ch in code.upper() if ch.isalnum())


# --------------------------------------------------------------------------- #
# Origin / CSRF strategy
# --------------------------------------------------------------------------- #
_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _origin_allowed(origin: str) -> bool:
    settings = get_settings()
    if origin == settings.allowed_origin:
        return True
    parsed = urlparse(origin)
    # In development also accept the backend's own origin (e.g. /docs usage).
    if not settings.is_production and parsed.scheme in {"http", "https"}:
        if parsed.hostname in {"localhost", "127.0.0.1", "[::1]"} and parsed.port in {
            5173,
            8000,
        }:
            return True
    return False


def origin_problem(request: Request) -> str | None:
    """Return a description if the request's Origin is disallowed, else None.

    Browsers always attach Origin (or Referer) to cross-site state-changing
    requests; absence of both is treated as a non-browser client and allowed.
    Combined with SameSite=Lax session cookies this implements the
    OWASP-recommended origin-checked CSRF strategy.
    """
    if request.method.upper() not in _UNSAFE_METHODS:
        return None
    origin = request.headers.get("origin")
    if origin:
        if origin == "null" or not _origin_allowed(origin):
            return "origin_not_allowed"
        return None
    referer = request.headers.get("referer")
    if referer:
        ref_origin = "{0.scheme}://{0.netloc}".format(urlparse(referer))
        if not _origin_allowed(ref_origin):
            return "origin_not_allowed"
    return None
