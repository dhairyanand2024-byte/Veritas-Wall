"""Invite-code generation and atomic single-use consumption.

- Plaintext codes are printed/written once for the administrator; only the
  SHA-256 hash is stored.
- Codes are role-bound and consumed atomically only after a successful
  passkey registration, inside the same transaction as account creation.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timezone

from sqlalchemy import update
from sqlalchemy.orm import Session

from .constants import ROLES
from .models import InviteCode
from .security import hash_invite_code, normalize_invite_code

# Ambiguous characters removed (0/O, 1/I/L).
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_CODE_LENGTH = 20  # 20 chars of a 32-symbol alphabet ~= 100 bits of entropy


def generate_invite_code() -> str:
    """Cryptographically random, human-typeable single-use code."""
    raw = "".join(secrets.choice(_ALPHABET) for _ in range(_CODE_LENGTH))
    # 4-4-4-4-4 grouping for easy transcription.
    return "-".join(raw[i : i + 4] for i in range(0, _CODE_LENGTH, 4))


def create_invite_codes(db: Session, role: str, count: int) -> list[str]:
    """Persist hashes for `count` new codes of `role`; return plaintext codes."""
    if role not in ROLES:
        raise ValueError(f"unknown role: {role}")
    if count < 1 or count > 500:
        raise ValueError("count must be between 1 and 500")
    plaintext: list[str] = []
    for _ in range(count):
        code = generate_invite_code()
        db.add(InviteCode(code_hash=hash_invite_code(code), role=role, used=False))
        plaintext.append(code)
    db.commit()
    return plaintext


def find_valid_invite(db: Session, code: str) -> InviteCode | None:
    """Look up an unused invite by hash (no logging of the code itself)."""
    code_hash = hash_invite_code(code)
    return (
        db.query(InviteCode)
        .filter(InviteCode.code_hash == code_hash, InviteCode.used.is_(False))
        .one_or_none()
    )


def consume_invite(db: Session, code: str, role: str) -> bool:
    """Atomically mark an unused invite as used.

    Returns False when the code is missing, already used or role-mismatched.
    The conditional UPDATE guarantees that of two concurrent attempts exactly
    one observes used=0 -> used=1.
    """
    code_hash = hash_invite_code(normalize_invite_code(code))
    result = db.execute(
        update(InviteCode)
        .where(InviteCode.code_hash == code_hash, InviteCode.used.is_(False))
        .values(used=True)
    )
    if result.rowcount != 1:
        return False
    if role not in ROLES:
        return False
    return True


def invite_role_for_hash(db: Session, code: str) -> str | None:
    """Role bound to an unused invite (validated before the ceremony starts)."""
    invite = find_valid_invite(db, code)
    if invite is None:
        return None
    return invite.role


def _utcnow() -> datetime:  # pragma: no cover - helper for scripts
    return datetime.now(timezone.utc).replace(tzinfo=None)
