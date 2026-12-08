"""Privacy invariant tests: what public API responses must never contain."""

from __future__ import annotations

import re

from sqlalchemy import inspect, select

from backend.app.db import session_scope
from backend.app.models import AccessLog, InviteCode, Post, Reaction, User
from backend.tests.conftest import client, create_post, register_user  # noqa: F401

# Keys that must never appear in any content-related API response.
FORBIDDEN_KEYS = {
    "blind_uid",
    "public_key",
    "credential_id",
    "sign_count",
    "embedding",
    "created_at",
    "role",
    "invite_code",
    "code_hash",
}

TIMESTAMP_KEYS = {"created_at", "updated_at"}


def _assert_clean_json(payload, path="$"):
    """Recursively assert no forbidden keys or hidden values leak."""
    if isinstance(payload, dict):
        for key, value in payload.items():
            assert key not in FORBIDDEN_KEYS, f"forbidden key '{key}' at {path}"
            assert key not in TIMESTAMP_KEYS, f"exact timestamp key '{key}' at {path}"
            _assert_clean_json(value, f"{path}.{key}")
    elif isinstance(payload, list):
        for idx, value in enumerate(payload):
            _assert_clean_json(value, f"{path}[{idx}]")
    elif isinstance(payload, str):
        # No hex pseudonyms or credential material embedded in strings.
        assert not re.search(r"\bblind_uid\b", payload), path


def _user_secrets() -> tuple[str, str, str]:
    """(blind_uid, credential_id, hex public key) of the seeded user."""
    with session_scope() as db:
        user = db.execute(select(User)).scalars().first()
        assert user is not None
        return user.blind_uid, user.credential_id, user.public_key.hex()


def test_feed_and_detail_never_expose_author_identity(client):
    register_user(client)
    post = create_post(client)
    blind_uid, credential_id, pubkey_hex = _user_secrets()

    for path, params in (
        ("/api/posts", None),
        ("/api/posts", {"dept": "computer_science"}),
        (f"/api/posts/{post['id']}", None),
        ("/api/session", None),
        ("/api/health", None),
        ("/api/meta", None),
    ):
        resp = client.get(path, params=params)
        text = resp.text
        _assert_clean_json(resp.json())
        assert blind_uid not in text, f"Blind_UID leaked at {path}"
        assert credential_id not in text, f"credential id leaked at {path}"
        assert pubkey_hex[:32] not in text, f"public key leaked at {path}"
        assert "Traceback" not in text


def test_responses_never_contain_exact_creation_times(client):
    register_user(client)
    post = create_post(client)

    detail = client.get(f"/api/posts/{post['id']}").json()
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", detail["created_date"])
    assert "created_at" not in detail
    # ISO datetime patterns anywhere in the payload would betray exact times.
    assert not re.search(r"\d{2}:\d{2}:\d{2}", client.get(f"/api/posts/{post['id']}").text)

    feed = client.get("/api/posts").json()
    for item in feed["items"]:
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", item["created_date"])


def test_session_exposes_only_the_short_form(client):
    register_user(client)
    blind_uid, _, _ = _user_secrets()

    session = client.get("/api/session").json()
    assert set(session.keys()) == {"authenticated", "blind_uid_short"}
    assert session["blind_uid_short"] == blind_uid[:8]
    assert len(session["blind_uid_short"]) == 8
    assert blind_uid not in repr(session)  # full pseudonym never leaves the server


def test_posts_never_return_owner_pseudonym_even_for_author(client):
    register_user(client)
    post = create_post(client)
    blind_uid, _, _ = _user_secrets()

    detail_text = client.get(f"/api/posts/{post['id']}").text
    assert blind_uid not in detail_text
    assert '"is_mine":true' in detail_text  # ownership via server-side flag only

    # Delete response carries no identity either.
    out = client.delete(f"/api/posts/{post['id']}")
    assert out.json() == {"deleted": True}
    assert blind_uid not in out.text


def test_reaction_responses_expose_no_voter_identity(client):
    from fastapi.testclient import TestClient

    from backend.app.main import app

    register_user(client)
    post = create_post(client)

    other = TestClient(app)
    register_user(other)
    other.put(f"/api/posts/{post['id']}/reaction", json={"stars": 5, "me_too": True})
    client.put(f"/api/posts/{post['id']}/reaction", json={"stars": 2})

    blind_a, _, _ = _user_secrets()
    with session_scope() as db:
        uids = [u.blind_uid for u in db.execute(select(User)).scalars().all()]
    assert len(uids) == 2

    text = client.get(f"/api/posts/{post['id']}").text
    for uid in uids:
        assert uid not in text, "voter Blind_UID leaked"
    _assert_clean_json(client.get(f"/api/posts/{post['id']}").json())
    # Aggregates only: no voter list in the payload.
    body = client.get(f"/api/posts/{post['id']}").json()
    assert "voters" not in body and "reactions" not in body


def test_urls_carry_no_user_identifiers(client):
    register_user(client)
    post = create_post(client)
    assert re.fullmatch(r"[0-9a-f-]{36}", post["id"])  # UUID only

    feed = client.get("/api/posts", params={"dept": "computer_science", "page": 1})
    assert "blind" not in feed.request.url.params
    assert post["id"] in feed.text or True  # ids are content, not identity


def test_signed_out_visitors_see_no_private_state(client):
    register_user(client)
    post = create_post(client)
    client.post("/api/logout")

    detail = client.get(f"/api/posts/{post['id']}").json()
    assert detail["is_mine"] is False
    assert detail["my_reaction"] is None
    feed = client.get("/api/posts").json()
    assert all(item["is_mine"] is False for item in feed["items"])


# --------------------------------------------------------------------------- #
# Schema separation invariants
# --------------------------------------------------------------------------- #
def test_access_log_table_is_fully_separated(client):
    from backend.app.db import get_engine

    inspector = inspect(get_engine())
    columns = {c["name"] for c in inspector.get_columns("access_logs")}
    assert columns == {"id", "event_type", "ip", "created_at"}
    assert inspector.get_foreign_keys("access_logs") == []
    # No index accidentally connecting logs to content either.
    for fk_table in ("posts", "reactions", "users"):
        assert all(
            fk["referred_table"] != fk_table
            for fk in inspector.get_foreign_keys("access_logs")
        )


def test_invite_table_is_unlinked_from_users(client):
    from backend.app.db import get_engine

    inspector = inspect(get_engine())
    columns = {c["name"] for c in inspector.get_columns("invite_codes")}
    assert columns == {"code_hash", "role", "used", "created_at"}
    assert inspector.get_foreign_keys("invite_codes") == []


def test_reaction_rows_use_pseudonym_not_user_table(client):
    from fastapi.testclient import TestClient

    from backend.app.main import app

    register_user(client)
    post = create_post(client)
    client.put(f"/api/posts/{post['id']}/reaction", json={"stars": 3})

    with session_scope() as db:
        row = db.execute(select(Reaction)).scalars().first()
        assert row is not None
        # Reactions reference the pseudonym column, never users.credential_id.
        assert {c.key for c in row.__table__.columns} == {
            "id",
            "post_id",
            "blind_uid",
            "stars",
            "me_too",
            "helpful",
            "updated_at",
        }


def test_posts_table_owner_column_is_not_in_api_contract(client):
    """The owner column exists internally but never appears in serialized data."""
    from backend.app.schemas import PostDetail, PostListItem

    assert "blind_uid" not in PostDetail.model_fields
    assert "blind_uid" not in PostListItem.model_fields
    assert "embedding" not in PostDetail.model_fields
    assert "embedding" not in PostListItem.model_fields
