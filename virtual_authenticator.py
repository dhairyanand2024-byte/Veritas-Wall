"""A deterministic virtual WebAuthn authenticator for tests.

It produces *real* attestation objects (fmt="none") and *real* ECDSA P-256
assertions verified by the actual `webauthn` library — no verification code is
monkeypatched. Keys and credential ids are deterministic (derived from hashed
counters) yet unique per instance, because Blind_UID is derived from the
credential public key.

This proves the server-side ceremony plumbing (challenge binding, origin, RP
ID, signature, sign-count) end to end; it does NOT prove that a real browser
+ platform authenticator works — see docs/TESTING.md for the manual passkey
procedure that covers that.
"""

from __future__ import annotations

import base64
import hashlib
import itertools
import json
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from webauthn.helpers.encode_cbor import encode_cbor

# Deterministic-but-unique key material per instance. Registration derives
# Blind_UID from the public key, so distinct users MUST hold distinct keys.
_KEY_COUNTER = itertools.count(1)
_CREDENTIAL_COUNTER = itertools.count(1)


def _next_credential_id() -> bytes:
    seed = f"veritas-test-credential-{next(_CREDENTIAL_COUNTER)}".encode()
    return hashlib.sha256(seed).digest()[:16]


# P-256 (secp256r1) group order — standard constant for scalar range checks.
_P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551


def _next_private_key():
    seed = f"veritas-test-key-{next(_KEY_COUNTER)}".encode()
    scalar = int.from_bytes(hashlib.sha256(seed).digest(), "big") % (_P256_N - 1) + 1
    return ec.derive_private_key(scalar, ec.SECP256R1())

# Authenticator data flags
_FLAG_UP = 0x01
_FLAG_UV = 0x04
_FLAG_AT = 0x40


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unb64u(value: str) -> bytes:
    pad = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + pad)


class VirtualAuthenticator:
    """Simulates one device with one discoverable credential."""

    def __init__(
        self,
        rp_id: str = "localhost",
        origin: str = "http://localhost:5173",
        credential_id: bytes | None = None,
    ) -> None:
        self.rp_id = rp_id
        self.origin = origin
        self.credential_id = credential_id or _next_credential_id()
        self.private_key = _next_private_key()
        self.sign_count = 0
        self.user_handle: bytes = b"\x01" * 16
        self.transports = ["internal"]

    # ------------------------------------------------------------------ #
    # Registration (attestation)
    # ------------------------------------------------------------------ #
    def _client_data(self, kind: str, challenge: bytes) -> bytes:
        return json.dumps(
            {
                "type": kind,
                "challenge": b64u(challenge),
                "origin": self.origin,
                "crossOrigin": False,
            },
            separators=(",", ":"),
        ).encode("utf-8")

    def _auth_data_flags(self, *, attestation: bool, uv: bool) -> int:
        flags = _FLAG_UP
        if uv:
            flags |= _FLAG_UV
        if attestation:
            flags |= _FLAG_AT
        return flags

    def _rp_id_hash(self) -> bytes:
        return hashlib.sha256(self.rp_id.encode("utf-8")).digest()

    def make_attestation(
        self, challenge: bytes, *, uv: bool = True, include_uv_flag: bool = True
    ) -> dict[str, Any]:
        """Build a registration credential the server can verify."""
        client_data_json = self._client_data("webauthn.create", challenge)

        pub = self.private_key.public_key().public_numbers()
        cose_key = encode_cbor(
            {
                1: 2,  # kty: EC2
                3: -7,  # alg: ES256
                -1: 1,  # crv: P-256
                -2: pub.x.to_bytes(32, "big"),
                -3: pub.y.to_bytes(32, "big"),
            }
        )
        attested_credential_data = (
            b"\x00" * 16  # aaguid
            + len(self.credential_id).to_bytes(2, "big")
            + self.credential_id
            + cose_key
        )
        auth_data = (
            self._rp_id_hash()
            + bytes(
                [self._auth_data_flags(attestation=True, uv=include_uv_flag and uv)]
            )
            + self.sign_count.to_bytes(4, "big")
            + attested_credential_data
        )
        attestation_object = encode_cbor(
            {"fmt": "none", "attStmt": {}, "authData": auth_data}
        )
        cred_id_b64 = b64u(self.credential_id)
        return {
            "id": cred_id_b64,
            "rawId": cred_id_b64,
            "type": "public-key",
            "response": {
                "clientDataJSON": b64u(client_data_json),
                "attestationObject": b64u(attestation_object),
                "transports": list(self.transports),
            },
            "clientExtensionResults": {},
        }

    # ------------------------------------------------------------------ #
    # Authentication (assertion)
    # ------------------------------------------------------------------ #
    def make_assertion(
        self,
        challenge: bytes,
        *,
        uv: bool = True,
        increment: int = 1,
        user_handle: bytes | None = None,
        credential_id: bytes | None = None,
        tamper_signature: bool = False,
    ) -> dict[str, Any]:
        """Build an authentication assertion the server can verify."""
        client_data_json = self._client_data("webauthn.get", challenge)
        cred_id = credential_id or self.credential_id

        self.sign_count += increment
        auth_data = (
            self._rp_id_hash()
            + bytes([self._auth_data_flags(attestation=False, uv=uv)])
            + self.sign_count.to_bytes(4, "big")
        )
        signature_base = auth_data + hashlib.sha256(client_data_json).digest()
        signature = self.private_key.sign(signature_base, ec.ECDSA(hashes.SHA256()))
        if tamper_signature:
            signature = signature[:-1] + bytes([signature[-1] ^ 0xFF])

        cred_id_b64 = b64u(cred_id)
        handle = user_handle if user_handle is not None else self.user_handle
        return {
            "id": cred_id_b64,
            "rawId": cred_id_b64,
            "type": "public-key",
            "response": {
                "clientDataJSON": b64u(client_data_json),
                "authenticatorData": b64u(auth_data),
                "signature": b64u(signature),
                "userHandle": b64u(handle) if handle else None,
            },
            "clientExtensionResults": {},
        }

    # ------------------------------------------------------------------ #
    # Helpers for the test flows
    # ------------------------------------------------------------------ #
    def attestation_for_options(self, options: dict[str, Any], **kwargs) -> dict[str, Any]:
        """Create an attestation bound to the server's registration options."""
        challenge = unb64u(options["challenge"])
        if "user" in options and options.get("user", {}).get("id"):
            self.user_handle = unb64u(options["user"]["id"])
        return self.make_attestation(challenge, **kwargs)

    def assertion_for_options(self, options: dict[str, Any], **kwargs) -> dict[str, Any]:
        """Create an assertion bound to the server's login options."""
        challenge = unb64u(options["challenge"])
        return self.make_assertion(challenge, **kwargs)
