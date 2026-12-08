"""WebAuthn authentication: invite-gated registration and passkey login.

Ceremonies are tracked in the database (multi-worker safe):
- Challenges are single-use, scoped to one ceremony type, expire after
  WEBAUTHN_CHALLENGE_TTL_SECONDS (default 300) and are consumed atomically.
- The invite code is validated at options time (hash only, never logged) and
  consumed atomically at verify time, in the same transaction that creates the
  account — a failed ceremony never burns a code or leaves a partial account.
- The client never supplies identity: sessions are signed server-side and
  Blind_UID is derived only from verified credential material.
"""

from __future__ import annotations

import base64
import logging
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url, options_to_json_dict
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from .config import get_settings
from .constants import CEREMONY_LOGIN, CEREMONY_REGISTER, ROLES
from .db import get_db
from .invites import hash_invite_code
from .logging_security import record_event
from .models import InviteCode, User, WebAuthnChallenge
from .rate_limits import rate_limit
from .schemas import (
    LoginVerifyRequest,
    RegisterOptionsOut,
    RegisterOptionsRequest,
    RegisterVerifyRequest,
    SessionOut,
)
from .security import blind_uid_short, compute_blind_uid
from .sessions import (
    clear_session_cookie,
    get_current_user,
    session_summary,
    set_session_cookie,
)

logger = logging.getLogger("veritas.auth")

router = APIRouter(prefix="/api/auth", tags=["auth"])

CEREMONY_COOKIE = "veritas_ceremony"


# --------------------------------------------------------------------------- #
# Challenge helpers (DB-backed, single-use, 5-minute expiry)
# --------------------------------------------------------------------------- #
def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _create_challenge(
    db: Session,
    ceremony_type: str,
    challenge_bytes: bytes,
    invite_code_hash: str | None = None,
    user_handle_hex: str | None = None,
) -> WebAuthnChallenge:
    settings = get_settings()
    row = WebAuthnChallenge(
        challenge=bytes_to_base64url(challenge_bytes),
        ceremony_type=ceremony_type,
        invite_code_hash=invite_code_hash,
        ceremony_user_handle=user_handle_hex,
        used=False,
        expires_at=_utcnow() + timedelta(seconds=settings.challenge_ttl_seconds),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _consume_challenge(
    db: Session, ceremony_id: str, ceremony_type: str
) -> WebAuthnChallenge:
    """Atomically claim a pending challenge; 422 when missing/used/expired."""
    now = _utcnow()
    result = db.execute(
        update(WebAuthnChallenge)
        .where(
            WebAuthnChallenge.id == ceremony_id,
            WebAuthnChallenge.ceremony_type == ceremony_type,
            WebAuthnChallenge.used.is_(False),
            WebAuthnChallenge.expires_at > now,
        )
        .values(used=True)
    )
    db.commit()
    if result.rowcount != 1:
        raise _challenge_expired()
    row = db.get(WebAuthnChallenge, ceremony_id)
    if row is None:  # pragma: no cover - concurrent deletion
        raise _challenge_expired()
    return row


def _challenge_expired() -> HTTPException:
    return HTTPException(
        status_code=422,
        detail={
            "code": "challenge_expired",
            "message": "This attempt expired or was already used. Please start again.",
        },
    )


def purge_expired_challenges(db: Session, grace_seconds: int = 60) -> int:
    """Remove expired/used ceremony records (called at startup and periodically)."""
    from sqlalchemy import delete

    cutoff = _utcnow() - timedelta(seconds=grace_seconds)
    result = db.execute(
        delete(WebAuthnChallenge).where(
            (WebAuthnChallenge.expires_at < cutoff)
            | (WebAuthnChallenge.used.is_(True))
        )
    )
    db.commit()
    return int(result.rowcount or 0)


def _set_ceremony_cookie(response: Response, ceremony_id: str) -> None:
    settings = get_settings()
    response.set_cookie(
        CEREMONY_COOKIE,
        ceremony_id,
        max_age=settings.challenge_ttl_seconds,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )


def _expected_origins() -> list[str]:
    settings = get_settings()
    origins = [settings.allowed_origin]
    # Allow the backend origin itself in development (/docs-based testing).
    if not settings.is_production and settings.rp_id in {"localhost", "127.0.0.1"}:
        origins.append(f"http://{settings.rp_id}:8000")
        origins.append(f"http://127.0.0.1:8000")
    return list(dict.fromkeys(origins))


def _uv_required() -> bool:
    return get_settings().webauthn_user_verification == "required"


# --------------------------------------------------------------------------- #
# Registration
# --------------------------------------------------------------------------- #
@router.post("/register/options", response_model=RegisterOptionsOut)
def register_options(
    payload: RegisterOptionsRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    _rl: None = Depends(rate_limit("register_options")),
):
    settings = get_settings()

    if payload.role not in ROLES:  # pragma: no cover - schema enforces Literal
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_role", "message": "Choose student, staff or professor."},
        )

    # Validate the invite up-front (hash lookup; the code itself is never
    # logged or stored). Role binding is re-checked at consume time.
    invite_hash = hash_invite_code(payload.invite_code)
    invite = db.execute(
        select(InviteCode).where(InviteCode.code_hash == invite_hash)
    ).scalar_one_or_none()
    if invite is None or invite.used or invite.role != payload.role:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_invite",
                "message": "This invite code is invalid, already used, or does not match the selected role.",
            },
        )

    challenge_bytes = secrets.token_bytes(32)
    ceremony_user_handle = secrets.token_bytes(16)

    # Prevent re-registering a credential that already exists on this RP.
    existing_ids = (
        db.execute(select(User.credential_id)).scalars().all()
    )
    exclude = [
        PublicKeyCredentialDescriptor(id=base64url_to_bytes(cid))
        for cid in existing_ids
    ][:64]

    options = generate_registration_options(
        rp_id=settings.rp_id,
        rp_name=settings.rp_name,
        user_name="veritas-wall-member",
        user_id=ceremony_user_handle,
        challenge=challenge_bytes,
        timeout=settings.challenge_ttl_seconds * 1000,
        authenticator_selection=AuthenticatorSelectionCriteria(
            # Discoverable (resident) credentials enable usernameless login.
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=(
                UserVerificationRequirement.REQUIRED
                if settings.webauthn_user_verification == "required"
                else UserVerificationRequirement.PREFERRED
            ),
        ),
        exclude_credentials=exclude or None,
    )

    row = _create_challenge(
        db,
        CEREMONY_REGISTER,
        challenge_bytes,
        invite_code_hash=invite_hash,
        user_handle_hex=ceremony_user_handle.hex(),
    )
    _set_ceremony_cookie(response, row.id)
    return RegisterOptionsOut(
        ceremony_id=row.id, publicKey=options_to_json_dict(options)
    )


@router.post("/register/verify", response_model=SessionOut)
def register_verify(
    payload: RegisterVerifyRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    _rl: None = Depends(rate_limit("register_verify")),
):
    settings = get_settings()

    # 1. Claim the single-use challenge before doing any other work.
    challenge_row = _consume_challenge(db, payload.ceremony_id, CEREMONY_REGISTER)

    # 2. Verify the attestation with the established library.
    try:
        verified = verify_registration_response(
            credential=payload.model_dump(),
            expected_challenge=base64url_to_bytes(challenge_row.challenge),
            expected_rp_id=settings.rp_id,
            expected_origin=_expected_origins(),
            require_user_presence=True,
            require_user_verification=_uv_required(),
        )
    except WebAuthnException:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "webauthn_verification_failed",
                "message": "Passkey registration could not be verified. Please try again.",
            },
        )

    credential_id = bytes_to_base64url(verified.credential_id)
    blind_uid = compute_blind_uid(verified.credential_public_key)

    # 3. Reject duplicate credentials (this authenticator already registered).
    if db.get(User, credential_id) is not None:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "credential_exists",
                "message": "This passkey is already registered. Sign in instead.",
            },
        )

    invite_hash = challenge_row.invite_code_hash
    if not invite_hash:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_invite", "message": "This invite code is no longer valid."},
        )

    # 4. One transaction: create the account AND consume the invite atomically.
    try:
        # Role comes from the invite record (never from the client).
        invite = db.execute(
            select(InviteCode).where(
                InviteCode.code_hash == invite_hash,
                InviteCode.used.is_(False),
            )
        ).scalar_one_or_none()
        if invite is None:
            raise HTTPException(
                status_code=422,
                detail={"code": "invalid_invite", "message": "This invite code is no longer valid."},
            )

        user = User(
            credential_id=credential_id,
            public_key=verified.credential_public_key,
            sign_count=int(verified.sign_count or 0),
            blind_uid=blind_uid,
            role=invite.role,
        )
        db.add(user)

        consumed = db.execute(
            update(InviteCode)
            .where(InviteCode.code_hash == invite_hash, InviteCode.used.is_(False))
            .values(used=True)
        )
        if consumed.rowcount != 1:
            db.rollback()
            raise HTTPException(
                status_code=422,
                detail={"code": "invalid_invite", "message": "This invite code is no longer valid."},
            )
        db.commit()
    except HTTPException:
        raise
    except Exception:
        db.rollback()
        logger.exception("Registration transaction failed")
        raise HTTPException(
            status_code=500,
            detail={"code": "server_error", "message": "Registration failed. Please try again."},
        )

    db.refresh(user)
    set_session_cookie(response, blind_uid)
    record_event(db, "register", request)
    return session_summary(user)


# --------------------------------------------------------------------------- #
# Login
# --------------------------------------------------------------------------- #
@router.post("/login/options", response_model=RegisterOptionsOut)
def login_options(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    _rl: None = Depends(rate_limit("login_options")),
):
    settings = get_settings()
    challenge_bytes = secrets.token_bytes(32)
    options = generate_authentication_options(
        rp_id=settings.rp_id,
        challenge=challenge_bytes,
        timeout=settings.challenge_ttl_seconds * 1000,
        allow_credentials=[],
        user_verification=(
            UserVerificationRequirement.REQUIRED
            if settings.webauthn_user_verification == "required"
            else UserVerificationRequirement.PREFERRED
        ),
    )
    row = _create_challenge(db, CEREMONY_LOGIN, challenge_bytes)
    _set_ceremony_cookie(response, row.id)
    return RegisterOptionsOut(
        ceremony_id=row.id, publicKey=options_to_json_dict(options)
    )


@router.post("/login/verify", response_model=SessionOut)
def login_verify(
    payload: LoginVerifyRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    _rl: None = Depends(rate_limit("login_verify")),
):
    settings = get_settings()
    challenge_row = _consume_challenge(db, payload.ceremony_id, CEREMONY_LOGIN)

    # Discoverable credential: the credential id in the assertion identifies
    # which stored credential to verify against. No username is collected.
    user = db.get(User, payload.id)
    if user is None:
        record_event(db, "failed_login", request)
        raise HTTPException(
            status_code=401,
            detail={
                "code": "invalid_passkey",
                "message": "That passkey could not be verified.",
            },
        )

    try:
        verified = verify_authentication_response(
            credential=payload.model_dump(),
            expected_challenge=base64url_to_bytes(challenge_row.challenge),
            expected_rp_id=settings.rp_id,
            expected_origin=_expected_origins(),
            credential_public_key=user.public_key,
            credential_current_sign_count=int(user.sign_count or 0),
            require_user_verification=_uv_required(),
        )
    except WebAuthnException:
        record_event(db, "failed_login", request)
        raise HTTPException(
            status_code=401,
            detail={
                "code": "invalid_passkey",
                "message": "That passkey could not be verified.",
            },
        )

    # Signature-counter handling: never decrease; authenticators that always
    # report zero simply keep the stored zero.
    new_count = int(verified.new_sign_count or 0)
    if new_count > int(user.sign_count or 0):
        user.sign_count = new_count
        db.commit()

    set_session_cookie(response, user.blind_uid)
    record_event(db, "login", request)
    return session_summary(user)


# --------------------------------------------------------------------------- #
# Session (mounted at /api/session and /api/logout per the public API contract)
# --------------------------------------------------------------------------- #
session_router = APIRouter(prefix="/api", tags=["session"])


@session_router.get("/session", response_model=SessionOut)
def session_info(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    return session_summary(user)


@session_router.post("/logout")
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    _rl: None = Depends(rate_limit("logout")),
):
    user = get_current_user(request, db)
    if user is not None:
        record_event(db, "logout", request)
    clear_session_cookie(response)
    return {"ok": True, "blind_uid_short": blind_uid_short(user.blind_uid) if user else None}
