"""Reaction API tests: stars, Me too, Helpful, partial updates, statistics."""

from __future__ import annotations

import threading

from sqlalchemy import func, select

from backend.app.db import session_scope
from backend.app.models import Reaction
from backend.tests.conftest import client, create_post, register_user  # noqa: F401


def _extra_client():
    from fastapi.testclient import TestClient

    from backend.app.main import app

    return TestClient(app)


def test_reaction_requires_authentication(client):
    register_user(client)
    post = create_post(client)
    client.post("/api/logout")

    resp = client.put(f"/api/posts/{post['id']}/reaction", json={"stars": 3})
    assert resp.status_code == 401
    assert resp.json()["detail"]["code"] == "unauthenticated"


def test_reaction_to_missing_post_404(authed_client):
    resp = authed_client.put(
        "/api/posts/00000000-0000-0000-0000-000000000000/reaction",
        json={"stars": 3},
    )
    assert resp.status_code == 404


def test_full_reaction_and_statistics(authed_client):
    post = create_post(authed_client)
    resp = authed_client.put(
        f"/api/posts/{post['id']}/reaction",
        json={"stars": 4, "me_too": True, "helpful": False},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["my_reaction"] == {"stars": 4, "me_too": True, "helpful": False}
    assert data["star_count"] == 1
    assert data["avg_stars"] == 4.0
    assert data["star_distribution"] == {"1": 0, "2": 0, "3": 0, "4": 1, "5": 0}
    assert data["me_too_count"] == 1
    assert data["helpful_count"] == 0
    # Voter identity must never appear.
    assert "blind_uid" not in str(data)


def test_partial_update_preserves_other_signals(authed_client):
    post = create_post(authed_client)
    authed_client.put(
        f"/api/posts/{post['id']}/reaction", json={"stars": 5, "me_too": True}
    )
    # Update only helpful: stars and me_too must be preserved.
    resp = authed_client.put(
        f"/api/posts/{post['id']}/reaction", json={"helpful": True}
    )
    body = resp.json()
    assert body["my_reaction"] == {"stars": 5, "me_too": True, "helpful": True}
    assert body["me_too_count"] == 1
    assert body["helpful_count"] == 1
    assert body["star_count"] == 1


def test_explicit_null_clears_stars_but_keeps_flags(authed_client):
    post = create_post(authed_client)
    authed_client.put(
        f"/api/posts/{post['id']}/reaction", json={"stars": 2, "me_too": True}
    )
    resp = authed_client.put(f"/api/posts/{post['id']}/reaction", json={"stars": None})
    body = resp.json()
    assert body["my_reaction"]["stars"] is None
    assert body["my_reaction"]["me_too"] is True  # preserved
    assert body["star_count"] == 0  # cleared from statistics
    assert body["avg_stars"] is None


def test_rejects_invalid_payloads(authed_client):
    post = create_post(authed_client)
    base = f"/api/posts/{post['id']}/reaction"

    # Empty payload rejected.
    empty = authed_client.put(base, json={})
    assert empty.status_code == 422
    assert empty.json()["detail"]["code"] == "empty_reaction"

    # Stars out of range.
    assert authed_client.put(base, json={"stars": 0}).status_code == 422
    assert authed_client.put(base, json={"stars": 6}).status_code == 422
    assert authed_client.put(base, json={"stars": "5"}).status_code == 422
    assert authed_client.put(base, json={"stars": True}).status_code == 422

    # Booleans must be strict.
    assert authed_client.put(base, json={"me_too": "yes"}).status_code == 422
    assert authed_client.put(base, json={"me_too": 1}).status_code == 422
    assert authed_client.put(base, json={"helpful": None}).status_code == 422

    # Unknown fields rejected.
    assert authed_client.put(base, json={"stars": 3, "bogus": 1}).status_code == 422

    # Nothing was persisted by the rejected attempts.
    with session_scope() as db:
        count = db.execute(
            select(func.count(Reaction.id)).where(Reaction.post_id == post["id"])
        ).scalar_one()
        assert count == 0


def test_one_row_per_user_across_many_updates(authed_client):
    post = create_post(authed_client)
    base = f"/api/posts/{post['id']}/reaction"
    for payload in (
        {"stars": 1},
        {"stars": 3},
        {"me_too": True},
        {"helpful": True},
        {"stars": 5, "me_too": False},
    ):
        resp = authed_client.put(base, json=payload)
        assert resp.status_code == 200

    with session_scope() as db:
        rows = (
            db.execute(
                select(Reaction).where(Reaction.post_id == post["id"])
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1
        assert rows[0].stars == 5
        assert rows[0].me_too is False
        assert rows[0].helpful is True


def test_statistics_aggregate_multiple_voters(client):
    register_user(client)
    post = create_post(client)

    voters = [client]
    for _ in range(2):
        extra = _extra_client()
        register_user(extra)
        voters.append(extra)

    voters[0].put(f"/api/posts/{post['id']}/reaction", json={"stars": 5})
    voters[1].put(f"/api/posts/{post['id']}/reaction", json={"stars": 4})
    voters[2].put(
        f"/api/posts/{post['id']}/reaction", json={"stars": 4, "me_too": True}
    )

    detail = client.get(f"/api/posts/{post['id']}").json()
    assert detail["star_count"] == 3
    assert detail["avg_stars"] == 4.33  # (5+4+4)/3 rounded
    assert detail["star_distribution"] == {"1": 0, "2": 0, "3": 0, "4": 2, "5": 1}
    assert detail["me_too_count"] == 1
    assert detail["my_reaction"]["stars"] == 5  # this client's own vote


def test_author_may_react_to_own_post(authed_client):
    post = create_post(authed_client)
    resp = authed_client.put(
        f"/api/posts/{post['id']}/reaction", json={"stars": 5, "helpful": True}
    )
    assert resp.status_code == 200
    assert resp.json()["my_reaction"]["stars"] == 5


def test_concurrent_same_user_updates_do_not_duplicate_rows(client):
    """Two simultaneous partial updates from one user -> one row, both signals."""
    register_user(client)
    post = create_post(client)
    url = f"/api/posts/{post['id']}/reaction"

    errors: list[BaseException] = []

    def worker(payload):
        try:
            extra = _extra_client()
            extra.cookies.update(client.cookies)
            resp = extra.put(url, json=payload)
            assert resp.status_code == 200, resp.text
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    t1 = threading.Thread(target=worker, args=({"stars": 4},))
    t2 = threading.Thread(target=worker, args=({"me_too": True},))
    t1.start()
    t2.start()
    t1.join(timeout=30)
    t2.join(timeout=30)
    assert not errors, errors

    with session_scope() as db:
        rows = (
            db.execute(select(Reaction).where(Reaction.post_id == post["id"]))
            .scalars()
            .all()
        )
        assert len(rows) == 1
        # Both racing signals must survive (whichever committed last kept the
        # other's column via ON CONFLICT DO UPDATE of provided fields only).
        row = rows[0]
        # Neither racer clobbers the other's signal: partial ON CONFLICT
        # updates only touch provided columns.
        assert row.stars == 4
        assert row.me_too is True


def test_my_reaction_endpoint(authed_client):
    post = create_post(authed_client)
    authed_client.put(f"/api/posts/{post['id']}/reaction", json={"me_too": True})
    resp = authed_client.get(f"/api/posts/{post['id']}/my-reaction")
    assert resp.status_code == 200
    assert resp.json()["my_reaction"]["me_too"] is True
    assert resp.json()["me_too_count"] == 1
