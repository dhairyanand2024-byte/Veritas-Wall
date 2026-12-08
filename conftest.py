"""Shared test fixtures.

Each test gets a fresh file-backed SQLite database (thread-safe across the
TestClient's worker threads), reset rate limiters, and validated test secrets.

Authentication flows use a deterministic virtual authenticator producing real
attestations/assertions verified by the actual webauthn library.
"""

from __future__ import annotations

import os

# ---------------------------------------------------------------------------
# Environment is configured BEFORE any backend import (validated at startup).
# ---------------------------------------------------------------------------
os.environ["PEPPER"] = "test-pepper-" + "0123456789abcdef" * 3
os.environ["SESSION_SECRET"] = "test-session-secret-" + "abcdef0123456789" * 3
os.environ["APP_ENV"] = "development"
os.environ["ML_MODE"] = "off"  # fast default; ML tests opt in explicitly
os.environ["RATE_LIMIT_ENABLED"] = "true"
os.environ["COOKIE_SECURE"] = "false"
os.environ["RP_ID"] = "localhost"
os.environ["RP_NAME"] = "Veritas Wall"
os.environ["ALLOWED_ORIGIN"] = "http://localhost:5173"
os.environ["SESSION_TTL_MINUTES"] = "60"
os.environ["WEBAUTHN_CHALLENGE_TTL_SECONDS"] = "300"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend.app.config import reset_settings_for_tests  # noqa: E402
from backend.app.db import reset_engine_for_tests, session_scope  # noqa: E402
from backend.app.rate_limits import limiter  # noqa: E402
from backend.tests.virtual_authenticator import VirtualAuthenticator  # noqa: E402

__all__ = [
    "client",
    "make_invite",
    "register_user",
    "login_user",
    "create_post",
    "authed_client",
    "VirtualAuthenticator",
]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """TestClient with a fresh database and cleared rate limits."""
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    reset_settings_for_tests()
    reset_engine_for_tests()
    limiter.reset()

    from backend.app.main import app

    with TestClient(app) as test_client:
        yield test_client

    reset_engine_for_tests()


@pytest.fixture()
def set_env(monkeypatch):
    """Override environment configuration for one test (settings rebuilt)."""

    def _set(**kwargs):
        for key, value in kwargs.items():
            monkeypatch.setenv(key, str(value))
        reset_settings_for_tests()

    yield _set
    reset_settings_for_tests()


# ---------------------------------------------------------------------------
# Flow helpers (also imported by test modules)
# ---------------------------------------------------------------------------
def make_invite(role: str = "student", code: str | None = None) -> str:
    """Insert a valid unused invite directly; returns the plaintext code."""
    from backend.app.invites import generate_invite_code, hash_invite_code
    from backend.app.models import InviteCode

    code = code or generate_invite_code()
    with session_scope() as db:
        db.add(InviteCode(code_hash=hash_invite_code(code), role=role, used=False))
    return code


def register_user(
    client: TestClient,
    role: str = "student",
    invite_code: str | None = None,
    auth: VirtualAuthenticator | None = None,
) -> tuple[VirtualAuthenticator, dict]:
    """Complete a full invite + passkey registration; client stays signed in."""
    invite_code = invite_code or make_invite(role)
    auth = auth or VirtualAuthenticator()

    opts = client.post(
        "/api/auth/register/options",
        json={"role": role, "invite_code": invite_code},
    )
    assert opts.status_code == 200, opts.text
    payload = opts.json()
    attestation = auth.attestation_for_options(payload["publicKey"])
    attestation["ceremony_id"] = payload["ceremony_id"]

    verify = client.post("/api/auth/register/verify", json=attestation)
    assert verify.status_code == 200, verify.text
    # Stash the authenticator so tests can log back in on the same client.
    try:
        client._veritas_auth = auth  # type: ignore[attr-defined]
    except Exception:  # pragma: no cover - defensive
        pass
    return auth, verify.json()


def login_user(
    client: TestClient, auth: VirtualAuthenticator
) -> dict:
    """Complete a usernameless passkey login; client stays signed in."""
    opts = client.post("/api/auth/login/options")
    assert opts.status_code == 200, opts.text
    payload = opts.json()
    assertion = auth.assertion_for_options(payload["publicKey"])
    assertion["ceremony_id"] = payload["ceremony_id"]

    verify = client.post("/api/auth/login/verify", json=assertion)
    assert verify.status_code == 200, verify.text
    return verify.json()


def create_post(client: TestClient, **overrides) -> dict:
    """Create a post as the currently signed-in user."""
    payload = {
        "department": "computer_science",
        "topic": "course_design",
        "title": "The lab checklist was never updated after the migration",
        "body": (
            "Our lab onboarding checklist still references the retired submission "
            "portal, so new students waste a week finding the wrong upload page. "
            "Nobody owns the document, so the error survived three semesters."
        ),
        "what_should_change": "Assign an owner per checklist and review it each term.",
    }
    payload.update(overrides)
    response = client.post("/api/posts", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture()
def authed_client(client):
    """Client registered (and signed in) with a virtual passkey."""
    register_user(client)
    return client
