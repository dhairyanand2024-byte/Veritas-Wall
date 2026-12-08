"""Signed, HTTP-only session cookies (itsdangerous).

The cookie holds a signed payload {b: blind_uid, iat: issued_at}; the signature
is verified server-side with SESSION_SECRET. No secrets ever live in
localStorage. Session lifetime is enforced by the signer's timestamp check.
"""

from __future__ import annotations

from datetime import datetime, timezone

from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy.orm import Session

from .config import get_settings
from .models import User
from .security import blind_uid_short

SESSION_COOKIE_NAME = "veritas_session"
_SALT = "veritas-wall-session"


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(
        get_settings().session_secret,
        salt=_SALT,
    )


def create_session_token(blind_uid: str) -> str:
    now = datetime.now(timezone.utc).isoformat()
    return _serializer().dumps({"b": blind_uid, "i": now})


def read_session_token(token: str) -> str | None:
    """Return the Blind_UID if the signature and TTL are valid, else None."""
    settings = get_settings()
    try:
        payload = _serializer().loads(token, max_age=settings.session_ttl_minutes * 60)
    except BadSignature:
        return None
    if not isinstance(payload, dict):
        return None
    blind_uid = payload.get("b")
    if not isinstance(blind_uid, str) or not blind_uid:
        return None
    return blind_uid


def set_session_cookie(response, blind_uid: str) -> None:
    settings = get_settings()
    response.set_cookie(
        SESSION_COOKIE_NAME,
        create_session_token(blind_uid),
        max_age=settings.session_ttl_minutes * 60,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )


def clear_session_cookie(response) -> None:
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")


def get_session_blind_uid(request) -> str | None:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        return None
    return read_session_token(token)


def get_current_user(request, db: Session) -> User | None:
    """Resolve the authenticated user from the verified session cookie.

    The browser-supplied identity is never trusted: we only accept the signed
    cookie and then look the user up server-side.
    """
    blind_uid = get_session_blind_uid(request)
    if not blind_uid:
        return None
    return (
        db.query(User)
        .filter(User.blind_uid == blind_uid)
        .one_or_none()
    )


def session_summary(user: User | None) -> dict:
    if user is None:
        return {"authenticated": False, "blind_uid_short": None}
    return {
        "authenticated": True,
        "blind_uid_short": blind_uid_short(user.blind_uid),
    }
