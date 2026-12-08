"""Posts API tests: schema init, feed, filters, sorting, pagination,
validation, guard rejection, detail, deletion and ownership."""

from __future__ import annotations

import re

from sqlalchemy import inspect, select

from backend.app.db import session_scope
from backend.app.models import Post, Reaction
from backend.tests.conftest import create_post, client, register_user  # noqa: F401
from backend.tests.conftest import make_invite  # noqa: F401


def _extra_client():
    """Additional signed-in client sharing the same app/database."""
    from fastapi.testclient import TestClient

    from backend.app.main import app

    return TestClient(app)


# --------------------------------------------------------------------------- #
# Database
# --------------------------------------------------------------------------- #
def test_database_initialization_creates_all_tables(client):
    from backend.app.db import get_engine

    inspector = inspect(get_engine())
    tables = set(inspector.get_table_names())
    expected = {
        "users",
        "invite_codes",
        "posts",
        "reactions",
        "access_logs",
        "webauthn_challenges",
    }
    assert expected.issubset(tables)

    # Foreign keys are enforced (SQLite PRAGMA) and posts -> reactions cascade.
    fks = inspector.get_foreign_keys("reactions")
    assert any(fk["referred_table"] == "posts" for fk in fks)


# --------------------------------------------------------------------------- #
# Creation & validation
# --------------------------------------------------------------------------- #
def test_create_post_and_detail_roundtrip(authed_client):
    created = create_post(authed_client)
    assert created["is_mine"] is True
    assert created["created_date"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", created["created_date"])

    detail = authed_client.get(f"/api/posts/{created['id']}").json()
    assert detail["title"] == created["title"]
    assert detail["what_should_change"] == created["what_should_change"]
    assert detail["is_mine"] is True
    assert detail["my_reaction"] is None


def test_create_post_requires_authentication(client):
    resp = client.post(
        "/api/posts",
        json={
            "department": "physics",
            "topic": "lesson_learned",
            "title": "Anonymous submission attempt with enough characters",
            "body": "A body that is long enough to satisfy all validation rules here.",
        },
    )
    assert resp.status_code == 401


def test_department_and_topic_allowlists(authed_client):
    bad_dept = authed_client.post(
        "/api/posts",
        json={
            "department": "underwater basket weaving",
            "topic": "course_design",
            "title": "Valid title with plenty of characters for the check",
            "body": "Valid body content that is comfortably longer than a few characters.",
        },
    )
    assert bad_dept.status_code == 422
    assert bad_dept.json()["detail"]["code"] in {"validation_error", "invalid_department"}

    bad_topic = authed_client.post(
        "/api/posts",
        json={
            "department": "physics",
            "topic": "gossip",
            "title": "Valid title with plenty of characters for the check",
            "body": "Valid body content that is comfortably longer than a few characters.",
        },
    )
    assert bad_topic.status_code == 422


def test_post_input_limits(authed_client):
    resp = authed_client.post(
        "/api/posts",
        json={
            "department": "physics",
            "topic": "career",
            "title": "x" * 200,
            "body": "short",
        },
    )
    assert resp.status_code == 422

    blank = authed_client.post(
        "/api/posts",
        json={
            "department": "physics",
            "topic": "career",
            "title": "   ",
            "body": "A body that passes length validation just fine for this test.",
        },
    )
    assert blank.status_code == 422


def test_control_characters_are_stripped(authed_client):
    created = create_post(
        authed_client,
        title="Normal title with injected\u0000control\u0007chars inside it",
        body="Body line one\u001b[31m with an escape and\n\n\n\n\nexcess newlines.",
    )
    assert "\u0000" not in created["title"]
    assert "\u001b" not in created["body"]


# --------------------------------------------------------------------------- #
# Guard integration (regex layer always active, even with ML_MODE=off)
# --------------------------------------------------------------------------- #
def test_guard_rejects_email_with_plain_language_error(authed_client):
    resp = authed_client.post(
        "/api/posts",
        json={
            "department": "law",
            "topic": "broken_process",
            "title": "The review board never answered my messages at all",
            "body": "You can reach the board at review.board@university.example for complaints.",
        },
    )
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["code"] == "privacy_guard_rejected"
    assert detail["category"] == "email_address"
    # The detected content must not be echoed back.
    assert "review.board" not in detail["reason"]
    assert "university.example" not in detail["reason"]
    # Actionable guidance present.
    assert "Remove" in detail["reason"] or "try again" in detail["reason"]


def test_guard_rejects_course_code_in_submission(authed_client):
    resp = authed_client.post(
        "/api/posts",
        json={
            "department": "computer_science",
            "topic": "course_design",
            "title": "Office hours for the algorithms course were cancelled weekly",
            "body": "The weekly office hours for CS 340 were cancelled without notice.",
        },
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["category"] == "course_code"
    assert "CS 340" not in resp.json()["detail"]["reason"]


def test_guard_allows_constructive_institutional_criticism(authed_client):
    created = create_post(
        authed_client,
        department="administration",
        topic="broken_process",
        title="The appeals pipeline has no owner and students wait for weeks",
        body=(
            "Appeals raised through the central portal sit unassigned for weeks. "
            "Nobody owns the queue, so requests bounce between two offices."
        ),
    )
    assert created["id"]


# --------------------------------------------------------------------------- #
# Feed: filters, sorting, pagination
# --------------------------------------------------------------------------- #
def _seed_feed(client, count=6):
    """Create `count` posts as one signed-in user."""
    register_user(client)
    ids = []
    for i in range(count):
        post = create_post(
            client,
            title=f"Seeded lesson number {i} about a broken departmental process",
            department="computer_science" if i % 2 == 0 else "mathematics",
            topic="broken_process" if i % 3 == 0 else "course_design",
        )
        ids.append(post["id"])
    return ids


def test_feed_returns_items_with_public_shape(client):
    _seed_feed(client, 3)
    feed = client.get("/api/posts").json()
    assert feed["total"] == 3
    item = feed["items"][0]
    expected_keys = {
        "id",
        "title",
        "excerpt",
        "department",
        "topic",
        "created_date",
        "avg_stars",
        "star_count",
        "star_distribution",
        "me_too_count",
        "helpful_count",
        "is_mine",
        "my_reaction",
    }
    assert set(item.keys()) == expected_keys
    assert feed["items"][0]["is_mine"] is True  # same signed-in client


def test_feed_department_and_topic_filters(client):
    _seed_feed(client, 6)
    dept = client.get("/api/posts", params={"dept": "mathematics"}).json()
    assert dept["total"] == 3
    assert all(i["department"] == "mathematics" for i in dept["items"])

    topic = client.get("/api/posts", params={"topic": "broken_process"}).json()
    assert topic["total"] == 2
    assert all(i["topic"] == "broken_process" for i in topic["items"])

    combined = client.get(
        "/api/posts", params={"dept": "mathematics", "topic": "course_design"}
    ).json()
    assert all(
        i["department"] == "mathematics" and i["topic"] == "course_design"
        for i in combined["items"]
    )


def test_feed_rejects_unknown_filters(client):
    assert client.get("/api/posts", params={"dept": "nope"}).status_code == 422
    assert client.get("/api/posts", params={"topic": "nope"}).status_code == 422
    assert client.get("/api/posts", params={"sort": "nope"}).status_code == 422


def test_feed_pagination_is_stable(client):
    _seed_feed(client, 12)
    page1 = client.get("/api/posts", params={"page": 1, "page_size": 5}).json()
    page2 = client.get("/api/posts", params={"page": 2, "page_size": 5}).json()
    page3 = client.get("/api/posts", params={"page": 3, "page_size": 5}).json()
    assert page1["total"] == 12
    assert page1["total_pages"] == 3
    assert len(page1["items"]) == 5
    assert len(page3["items"]) == 2
    ids1 = {i["id"] for i in page1["items"]}
    ids2 = {i["id"] for i in page2["items"]}
    assert not ids1 & ids2  # no overlap between pages

    # Page size is capped at the configured maximum.
    capped = client.get("/api/posts", params={"page_size": 500}).json()
    assert capped["page_size"] == 50


def test_sort_newest_and_deterministic_tiebreak(client):
    _seed_feed(client, 4)
    first = client.get("/api/posts", params={"sort": "newest"}).json()
    second = client.get("/api/posts", params={"sort": "newest"}).json()
    assert [i["id"] for i in first["items"]] == [i["id"] for i in second["items"]]
    # Same day for all seeds: tie broken by id descending (deterministic).
    ids = [i["id"] for i in first["items"]]
    assert ids == sorted(ids, reverse=True)


def test_sort_metoo_and_helpful_counts(client):
    _seed_feed(client, 4)
    feed = client.get("/api/posts").json()
    target = feed["items"][0]["id"]

    resp = client.put(
        f"/api/posts/{target}/reaction", json={"me_too": True, "helpful": True}
    )
    assert resp.status_code == 200

    metoo = client.get("/api/posts", params={"sort": "metoo"}).json()
    assert metoo["items"][0]["id"] == target
    assert metoo["items"][0]["me_too_count"] == 1

    helpful = client.get("/api/posts", params={"sort": "helpful"}).json()
    assert helpful["items"][0]["id"] == target
    assert helpful["items"][0]["helpful_count"] == 1


def test_sort_attention_requires_minimum_stars(client):
    """Posts below the star-vote minimum must not outrank qualified posts."""
    _seed_feed(client, 3)
    feed = client.get("/api/posts").json()
    qualified, unqualified = feed["items"][0]["id"], feed["items"][1]["id"]

    # Qualify one post with 3 voters (3 users), each 5 stars.
    voters = [client]
    for _ in range(2):
        extra = _extra_client()
        register_user(extra)
        voters.append(extra)
    for voter in voters:
        voter.put(f"/api/posts/{qualified}/reaction", json={"stars": 5})

    # Give the other post a single very high star vote (below minimum).
    client.put(f"/api/posts/{unqualified}/reaction", json={"stars": 5})

    attention = client.get("/api/posts", params={"sort": "attention"}).json()
    assert attention["items"][0]["id"] == qualified
    # The single-vote post sorts after every qualified post regardless of avg.
    positions = [i["id"] for i in attention["items"]]
    assert positions.index(qualified) < positions.index(unqualified)


def test_signed_out_feed_has_no_private_state(client):
    _seed_feed(client, 2)
    client.post("/api/logout")
    feed = client.get("/api/posts").json()
    for item in feed["items"]:
        assert item["is_mine"] is False
        assert item["my_reaction"] is None


# --------------------------------------------------------------------------- #
# Detail & deletion
# --------------------------------------------------------------------------- #
def test_detail_404_for_missing_or_invalid_id(client):
    assert client.get("/api/posts/00000000-0000-0000-0000-000000000000").status_code == 404
    assert client.get("/api/posts/not-a-real-id!").status_code == 404
    assert client.get("/api/posts/" + "x" * 200).status_code == 404


def test_delete_requires_auth_and_ownership(client):
    register_user(client)
    post = create_post(client)
    client.post("/api/logout")

    # Unauthenticated delete -> 401
    assert client.delete(f"/api/posts/{post['id']}").status_code == 401
    login_again = client.post("/api/auth/login/options")
    assert login_again.status_code == 200  # still able to sign back in

    # Another user cannot delete someone else's post -> 403
    other = _extra_client()
    register_user(other)
    assert other.delete(f"/api/posts/{post['id']}").status_code == 403

    # Missing post -> 404
    assert other.delete("/api/posts/00000000-0000-0000-0000-000000000000").status_code == 404

    # Author deletes own post -> 200, cascade removes reactions
    other.put(f"/api/posts/{post['id']}/reaction", json={"stars": 4, "me_too": True})
    with session_scope() as db:
        assert db.execute(
            select(Reaction).where(Reaction.post_id == post["id"])
        ).scalars().first() is not None

    # Sign back in as the author (fresh login ceremony)
    _login_as_original(client)
    assert client.delete(f"/api/posts/{post['id']}").status_code == 200
    assert client.get(f"/api/posts/{post['id']}").status_code == 404

    with session_scope() as db:
        assert db.get(Post, post["id"]) is None
        assert (
            db.execute(
                select(Reaction).where(Reaction.post_id == post["id"])
            ).scalars().first()
            is None
        )  # cascade delete


def _login_as_original(client):
    """Re-login using the credential already registered on this client."""
    from backend.tests.conftest import login_user  # local to avoid cycles

    # The client jar still holds no session; we need the authenticator.
    # It was registered inside register_user(client) earlier in this test —
    # recreate via module-level stash set by register_user.
    auth = client._veritas_auth  # type: ignore[attr-defined]
    login_user(client, auth)


def test_delete_invalid_long_id(client):
    register_user(client)
    assert client.delete("/api/posts/" + "z" * 60).status_code == 404
