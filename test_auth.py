"""Authentication tests: invite-gated registration, WebAuthn login, sessions.

Uses a deterministic virtual authenticator that produces real attestation and
assertion objects verified by the real `webauthn` library. This covers the
server-side ceremony plumbing; the real browser ceremony has a manual test
procedure in docs/TESTING.md.
"""

from __future__ import annotations

import time
from unittest.mock import patch

import pytest
from sqlalchemy import select

from backend.app.models import AccessLog, InviteCode, User, WebAuthnChallenge
from backend.app.security import hash_invite_code
from backend.tests.conftest import create_post, login_user, make_invite, register_user
from backend.tests.virtual_authenticator import VirtualAuthenticator, unb64u


# --------------------------------------------------------------------------- #
# Registration
# --------------------------------------------------------------------------- #
def test_register_full_flow_returns_short_blind_uid(client):
    auth, session = register_user(client, role="student")
    assert session["authenticated"] is True
    assert len(session["blind_uid_short"]) == 8
    # Short form must be hex only and never the full pseudonym.
    int(session["blind_uid_short"], 16)

    me = client.get("/api/session").json()
    assert me == {"authenticated": True, "blind_uid_short": session["blind_uid_short"]}

    # Account persisted with expected shape.
    from backend.app.db import session_scope

    with session_scope() as db:
        users = db.execute(select(User)).scalars().all()
        assert len(users) == 1
        assert users[0].role == "student"
        assert len(users[0].blind_uid) == 64  # sha256 hex
        assert users[0].sign_count == 0
        assert users[0].public_key  # bytes, never sent to clients


def test_register_invalid_invite_rejected(client):
    resp = client.post(
        "/api/auth/register/options",
        json={"role": "student", "invite_code": "AAAA-BBBB-CCCC-DDDD-EEEE"},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "invalid_invite"


def test_register_role_mismatch_rejected_and_code_survives(client):
    code = make_invite(role="professor")
    bad = client.post(
        "/api/auth/register/options",
        json={"role": "student", "invite_code": code},
    )
    assert bad.status_code == 422
    assert bad.json()["detail"]["code"] == "invalid_invite"

    # The code was not consumed by the failed attempt.
    ok = client.post(
        "/api/auth/register/options",
        json={"role": "professor", "invite_code": code},
    )
    assert ok.status_code == 200


def test_invite_single_use_after_successful_registration(client):
    code = make_invite(role="staff")
    register_user(client, role="staff", invite_code=code)

    again = client.post(
        "/api/auth/register/options",
        json={"role": "staff", "invite_code": code},
    )
    assert again.status_code == 422
    assert again.json()["detail"]["code"] == "invalid_invite"

    from backend.app.db import session_scope

    with session_scope() as db:
        invite = db.get(InviteCode, hash_invite_code(code))
        assert invite.used is True


def test_failed_verification_does_not_burn_invite_or_create_account(client):
    code = make_invite(role="student")
    opts = client.post(
        "/api/auth/register/options",
        json={"role": "student", "invite_code": code},
    )
    assert opts.status_code == 200
    payload = opts.json()

    # An authenticator asserting a different origin must fail verification.
    auth = VirtualAuthenticator(origin="https://attacker.example")
    attestation = auth.attestation_for_options(payload["publicKey"])
    attestation["ceremony_id"] = payload["ceremony_id"]

    failed = client.post("/api/auth/register/verify", json=attestation)
    assert failed.status_code == 422
    assert failed.json()["detail"]["code"] in {
        "webauthn_verification_failed",
        "challenge_expired",
    }

    from backend.app.db import session_scope

    with session_scope() as db:
        invite = db.get(InviteCode, hash_invite_code(code))
        assert invite.used is False  # code NOT burned
        assert db.execute(select(User)).scalars().all() == []  # no partial account

    # Code still works for a proper registration afterwards.
    auth2, session = register_user(client, role="student", invite_code=code)
    assert session["authenticated"] is True


def test_challenge_is_single_use(client):
    code = make_invite()
    opts = client.post(
        "/api/auth/register/options",
        json={"role": "student", "invite_code": code},
    ).json()
    auth = VirtualAuthenticator()
    attestation = auth.attestation_for_options(opts["publicKey"])
    attestation["ceremony_id"] = opts["ceremony_id"]

    first = client.post("/api/auth/register/verify", json=attestation)
    assert first.status_code == 200

    replay = client.post("/api/auth/register/verify", json=attestation)
    assert replay.status_code == 422
    assert replay.json()["detail"]["code"] == "challenge_expired"


def test_challenge_expires_after_five_minutes(client):
    from backend.app.db import session_scope
    from datetime import datetime, timedelta, timezone

    opts = client.post(
        "/api/auth/register/options",
        json={"role": "student", "invite_code": make_invite()},
    ).json()
    auth = VirtualAuthenticator()
    attestation = auth.attestation_for_options(opts["publicKey"])
    attestation["ceremony_id"] = opts["ceremony_id"]

    # Age the challenge beyond the TTL.
    with session_scope() as db:
        row = db.get(WebAuthnChallenge, opts["ceremony_id"])
        row.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
            seconds=1
        )

    resp = client.post("/api/auth/register/verify", json=attestation)
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "challenge_expired"


def test_login_ceremony_cannot_be_used_for_registration(client):
    login_opts = client.post("/api/auth/login/options").json()
    reg = client.post(
        "/api/auth/register/options",
        json={"role": "student", "invite_code": make_invite()},
    ).json()
    auth = VirtualAuthenticator()
    attestation = auth.attestation_for_options(reg["publicKey"])
    # Swap in the login ceremony id: type mismatch must fail.
    attestation["ceremony_id"] = login_opts["ceremony_id"]
    resp = client.post("/api/auth/register/verify", json=attestation)
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "challenge_expired"


def test_duplicate_credential_registration_rejected(client):
    auth, _ = register_user(client)
    client.post("/api/logout")

    second_invite = make_invite()
    opts = client.post(
        "/api/auth/register/options",
        json={"role": "student", "invite_code": second_invite},
    ).json()
    attestation = auth.attestation_for_options(opts["publicKey"])
    attestation["ceremony_id"] = opts["ceremony_id"]
    resp = client.post("/api/auth/register/verify", json=attestation)
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "credential_exists"

    # The second invite was not consumed by the rejected attempt.
    from backend.app.db import session_scope

    with session_scope() as db:
        invite = db.get(InviteCode, hash_invite_code(second_invite))
        assert invite.used is False


def test_user_verification_required_when_configured(client, set_env):
    set_env(WEBAUTHN_USER_VERIFICATION="required")
    code = make_invite()
    opts = client.post(
        "/api/auth/register/options",
        json={"role": "student", "invite_code": code},
    ).json()
    auth = VirtualAuthenticator()
    # Authenticator that does NOT set the UV flag.
    attestation = auth.make_attestation(
        unb64u(opts["publicKey"]["challenge"]),
        include_uv_flag=False,
    )
    attestation["ceremony_id"] = opts["ceremony_id"]
    resp = client.post("/api/auth/register/verify", json=attestation)
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "webauthn_verification_failed"


# --------------------------------------------------------------------------- #
# Login
# --------------------------------------------------------------------------- #
def test_login_with_passkey_and_logout(client):
    auth, _ = register_user(client)
    client.post("/api/logout")
    assert client.get("/api/session").json()["authenticated"] is False

    session = login_user(client, auth)
    assert session["authenticated"] is True
    assert client.get("/api/session").json()["authenticated"] is True

    out = client.post("/api/logout")
    assert out.status_code == 200
    assert client.get("/api/session").json()["authenticated"] is False


def test_login_with_unknown_credential_fails_generically(client):
    stranger = VirtualAuthenticator(credential_id=b"\x99" * 16)
    opts = client.post("/api/auth/login/options").json()
    assertion = stranger.assertion_for_options(opts["publicKey"])
    assertion["ceremony_id"] = opts["ceremony_id"]

    resp = client.post("/api/auth/login/verify", json=assertion)
    assert resp.status_code == 401
    detail = resp.json()["detail"]
    assert detail["code"] == "invalid_passkey"
    # Generic failure: no credential ids or internals leaked.
    assert "credential" not in detail["message"].lower() or "passkey" in detail["message"].lower()


def test_login_with_tampered_signature_rejected(client):
    auth, _ = register_user(client)
    client.post("/api/logout")

    opts = client.post("/api/auth/login/options").json()
    assertion = auth.assertion_for_options(opts["publicKey"], tamper_signature=True)
    assertion["ceremony_id"] = opts["ceremony_id"]

    resp = client.post("/api/auth/login/verify", json=assertion)
    assert resp.status_code == 401
    assert resp.json()["detail"]["code"] == "invalid_passkey"


def test_login_challenge_single_use(client):
    auth, _ = register_user(client)
    client.post("/api/logout")

    opts = client.post("/api/auth/login/options").json()
    assertion = auth.assertion_for_options(opts["publicKey"])
    assertion["ceremony_id"] = opts["ceremony_id"]
    assert client.post("/api/auth/login/verify", json=assertion).status_code == 200

    client.post("/api/logout")
    replay = client.post("/api/auth/login/verify", json=assertion)
    assert replay.status_code == 422
    assert replay.json()["detail"]["code"] == "challenge_expired"


def test_login_updates_signature_counter(client):
    auth, _ = register_user(client)
    client.post("/api/logout")
    login_user(client, auth)

    from backend.app.db import session_scope

    with session_scope() as db:
        (user,) = db.execute(select(User)).scalars().all()
        assert user.sign_count == 1  # virtual authenticator incremented

    client.post("/api/logout")
    login_user(client, auth)  # second use increments again
    with session_scope() as db:
        (user,) = db.execute(select(User)).scalars().all()
        assert user.sign_count == 2


def test_zero_counter_authenticator_is_accepted(client):
    """Authenticators that legitimately report counter=0 must keep working."""
    auth, _ = register_user(client)
    client.post("/api/logout")

    # Force stored counter to a value, then submit counter=0 assertion would
    # violate the WebAuthn rule (regression); instead verify the pure-zero
    # case: a fresh credential that always reports 0.
    from backend.app.db import session_scope

    with session_scope() as db:
        (user,) = db.execute(select(User)).scalars().all()
        user.sign_count = 0

    opts = client.post("/api/auth/login/options").json()
    assertion = auth.assertion_for_options(opts["publicKey"], increment=0)
    assertion["ceremony_id"] = opts["ceremony_id"]
    resp = client.post("/api/auth/login/verify", json=assertion)
    assert resp.status_code == 200

    with session_scope() as db:
        (user,) = db.execute(select(User)).scalars().all()
        assert user.sign_count == 0  # never forced upward


# --------------------------------------------------------------------------- #
# Sessions
# --------------------------------------------------------------------------- #
def test_missing_session_yields_401_on_protected_routes(client):
    resp = client.post(
        "/api/posts",
        json={
            "department": "physics",
            "topic": "lesson_learned",
            "title": "A title that passes every guard check cleanly",
            "body": "Body text long enough to satisfy validation requirements for the test.",
        },
    )
    assert resp.status_code == 401
    assert resp.json()["detail"]["code"] == "unauthenticated"


def test_expired_session_cookie_rejected(client):
    import itsdangerous

    register_user(client)
    from backend.app import sessions as S

    blind_uid = None
    from backend.app.db import session_scope
    from sqlalchemy import select as _select

    with session_scope() as db:
        blind_uid = db.execute(_select(User.blind_uid)).scalar_one()

    # Craft a correctly signed but stale cookie (issued 70 minutes ago).
    old = int(time.time()) - 70 * 60
    with patch.object(
        itsdangerous.TimestampSigner, "get_timestamp", return_value=old
    ):
        stale_token = S.create_session_token(blind_uid)

    client.cookies.clear()
    client.cookies.set(
        S.SESSION_COOKIE_NAME, stale_token, domain="testserver", path="/"
    )
    assert client.get("/api/session").json()["authenticated"] is False
    assert create_post_status(client) == 401


def create_post_status(client) -> int:
    resp = client.post(
        "/api/posts",
        json={
            "department": "physics",
            "topic": "lesson_learned",
            "title": "Checking that expired sessions cannot create posts",
            "body": "A sufficiently long body for the post creation validation rules.",
        },
    )
    return resp.status_code


def test_logout_clears_cookie_and_records_event(client):
    register_user(client)
    client.post("/api/logout")
    assert client.cookies.get("veritas_session") is None

    from backend.app.db import session_scope

    with session_scope() as db:
        events = [
            row for row in db.execute(select(AccessLog)).scalars()
        ]
        types = [e.event_type for e in events]
        assert "register" in types
        assert "logout" in types


def test_tampered_session_cookie_rejected(client):
    register_user(client)
    token = client.cookies.get("veritas_session")
    assert token
    tampered = token[:-2] + ("AA" if not token.endswith("AA") else "BB")
    client.cookies.clear()
    client.cookies.set(
        "veritas_session", tampered, domain="testserver", path="/"
    )
    assert client.get("/api/session").json()["authenticated"] is False


# --------------------------------------------------------------------------- #
# CSRF / origin, rate limits, security logs
# --------------------------------------------------------------------------- #
def test_disallowed_origin_rejected_on_writes(client):
    register_user(client)
    resp = client.post(
        "/api/auth/logout",
        headers={"Origin": "https://evil.example"},
    )
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "csrf_origin_rejected"


def test_allowed_origin_accepted_on_writes(client):
    register_user(client)
    resp = client.post(
        "/api/auth/logout",
        headers={"Origin": "http://localhost:5173"},
    )
    # /api/auth/logout is not a mounted path (logout lives at /api/logout),
    # but origin checking happens first regardless of path resolution.
    assert resp.status_code in (200, 404)


def test_registration_rate_limited(client):
    # 10 register/options attempts allowed per window per IP.
    for i in range(10):
        resp = client.post(
            "/api/auth/register/options",
            json={"role": "student", "invite_code": f"NOPE{i:04d}-NOPE-NOPE-NOPE-NOPE"},
        )
        assert resp.status_code == 422, resp.text
    blocked = client.post(
        "/api/auth/register/options",
        json={"role": "student", "invite_code": "NOPE-NOPE-NOPE-NOPE-NOPE"},
    )
    assert blocked.status_code == 429
    assert blocked.json()["detail"]["code"] == "rate_limited"
    assert "Retry-After" in blocked.headers


def test_failed_login_recorded_in_access_log(client):
    register_user(client)
    client.post("/api/logout")

    stranger = VirtualAuthenticator(credential_id=b"\x77" * 16)
    opts = client.post("/api/auth/login/options").json()
    assertion = stranger.assertion_for_options(opts["publicKey"])
    assertion["ceremony_id"] = opts["ceremony_id"]
    client.post("/api/auth/login/verify", json=assertion)

    from backend.app.db import session_scope

    with session_scope() as db:
        types = [e.event_type for e in db.execute(select(AccessLog)).scalars()]
        assert "failed_login" in types


def test_security_log_rows_contain_only_event_ip_time(client):
    register_user(client)
    from backend.app.db import session_scope

    with session_scope() as db:
        rows = db.execute(select(AccessLog)).scalars().all()
        assert rows, "expected at least the register event"
        for row in rows:
            allowed = {"id", "event_type", "ip", "created_at"}
            stored = {c.key for c in row.__table__.columns}
            assert stored == allowed
            assert row.event_type in {"register", "login", "logout", "failed_login"}
            assert row.ip  # ip captured for the security log
