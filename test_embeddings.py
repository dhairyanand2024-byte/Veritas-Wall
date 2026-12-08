"""Embedding tests: serialization, cosine ranking, related lessons, degraded
posting — with a mocked embedding model for deterministic ranking."""

from __future__ import annotations

import re

import numpy as np
import pytest

from backend.app import embeddings
from backend.app.db import session_scope
from backend.app.models import Post
from backend.tests.conftest import client, create_post, register_user  # noqa: F401


def _vec(*pairs: tuple[int, float], dim: int = 384) -> np.ndarray:
    v = np.zeros(dim, dtype=np.float32)
    for idx, value in pairs:
        v[idx] = value
    return v


# --------------------------------------------------------------------------- #
# Serialization & math
# --------------------------------------------------------------------------- #
def test_serialize_roundtrip_is_portable_float32():
    vec = _vec((0, 1.0), (5, -0.5), (383, 0.25))
    blob = embeddings.serialize_embedding(vec)
    assert isinstance(blob, bytes)
    assert len(blob) == 384 * 4  # dimension * 4 bytes (float32)

    restored = embeddings.deserialize_embedding(blob)
    assert restored is not None
    assert restored.shape == (384,)
    assert np.allclose(restored, vec)
    # Little-endian float32 layout is stable across platforms.
    assert blob == vec.astype("<f4").tobytes()


@pytest.mark.parametrize("blob", [None, b"", b"abc", b"\x00\x00", "not-bytes"])  # type: ignore[list-item]
def test_deserialize_rejects_invalid_blobs(blob):
    assert embeddings.deserialize_embedding(blob) is None  # type: ignore[arg-type]


def test_deserialize_rejects_non_finite_values():
    vec = np.full(384, np.nan, dtype=np.float32)
    assert embeddings.deserialize_embedding(vec.tobytes()) is None


def test_cosine_similarity_math():
    a = _vec((0, 1.0))
    b = _vec((0, 1.0))
    c = _vec((1, 1.0))
    d = _vec((0, -1.0))
    assert embeddings.cosine_similarity(a, b) == pytest.approx(1.0)
    assert embeddings.cosine_similarity(a, c) == pytest.approx(0.0)
    assert embeddings.cosine_similarity(a, d) == pytest.approx(-1.0)
    assert embeddings.cosine_similarity(a, np.zeros(384, dtype=np.float32)) == 0.0
    assert embeddings.cosine_similarity(a, _vec((0, 1.0), dim=10)) == 0.0


def test_rank_related_threshold_topk_and_deterministic_order():
    query = _vec((0, 1.0))
    query_blob = embeddings.serialize_embedding(query)

    very_close = embeddings.serialize_embedding(_vec((0, 1.0)))          # sim 1.0
    close = embeddings.serialize_embedding(_vec((0, 0.99), (1, 0.1)))    # ~0.99
    below = embeddings.serialize_embedding(_vec((0, 0.30), (1, 0.95)))   # ~0.30
    unrelated = embeddings.serialize_embedding(_vec((1, 1.0)))           # 0.0

    candidates = [
        ("d-unrelated", unrelated),
        ("b-below", below),
        ("a-close", close),
        ("c-very-close", very_close),
        ("e-invalid", b"garbage!"),
    ]
    ranked = embeddings.rank_related(
        query_blob, candidates, threshold=0.35, top_k=3
    )
    ids = [rid for rid, _ in ranked]
    # Threshold excludes 'below' and 'unrelated'; invalid blob skipped;
    # sorted by score desc with id tie-break; capped at top_k.
    assert ids == ["c-very-close", "a-close"]
    assert all(0.35 <= score <= 1.0 for _, score in ranked)


def test_rank_related_with_missing_query_returns_empty():
    assert embeddings.rank_related(None, [("x", embeddings.serialize_embedding(_vec((0, 1.0))))], 0.1, 3) == []
    assert embeddings.rank_related(b"", [], 0.1, 3) == []


# --------------------------------------------------------------------------- #
# Model integration (mocked for determinism; degraded for resilience)
# --------------------------------------------------------------------------- #
def test_embed_text_uses_title_body_and_change(monkeypatch):
    captured: dict[str, str] = {}

    def fake_encode(text: str):
        captured["text"] = text
        return _vec((0, 1.0))

    monkeypatch.setattr(embeddings.model, "encode", fake_encode)
    blob = embeddings.embed_text("A titled subject", "Some body content.", "Do it better.")
    assert blob is not None
    assert "A titled subject" in captured["text"]
    assert "Some body content." in captured["text"]
    assert "Do it better." in captured["text"]
    assert "What should change:" in captured["text"]

    # Optional field omitted cleanly.
    embeddings.embed_text("Title", "Body only.", None)
    assert "What should change:" not in captured["text"]


def test_embed_text_returns_none_when_model_fails(monkeypatch):
    def broken_encode(text: str):
        return None

    monkeypatch.setattr(embeddings.model, "encode", broken_encode)
    assert embeddings.embed_text("Title", "Body", None) is None


def test_post_creation_degrades_when_model_unavailable(client, monkeypatch):
    """A missing model must never block posting (documented degraded mode)."""
    monkeypatch.setattr(embeddings.model, "_model", None)
    monkeypatch.setattr(embeddings.model, "_attempted", True)
    monkeypatch.setattr(embeddings.model, "_error", "TestFailure")

    register_user(client)
    created = create_post(client, title="Posting works even when embeddings are down")
    assert created["id"]

    with session_scope() as db:
        post = db.get(Post, created["id"])
        assert post.embedding is None  # degraded: stored without vector

    health = client.get("/api/health").json()
    assert health["embeddings"]["available"] is False
    assert health["embeddings"]["load_error"] == "TestFailure"

    # Reading and related lessons still behave (related returns empty list).
    assert client.get(f"/api/posts/{created['id']}").status_code == 200
    related = client.get(f"/api/posts/{created['id']}/related").json()
    assert related["items"] == []


# --------------------------------------------------------------------------- #
# Related lessons endpoint (deterministic mocked model end to end)
# --------------------------------------------------------------------------- #
def _install_fake_model(monkeypatch):
    """Map topic keywords to fixed vectors so similarity is deterministic."""

    def fake_encode(text: str):
        lowered = text.lower()
        if "database" in lowered:
            return _vec((0, 1.0))
        if "laboratory" in lowered:
            return _vec((0, 0.995), (1, 0.1))
        if "sports" in lowered:
            return _vec((1, 1.0))
        return np.zeros(384, dtype=np.float32)

    monkeypatch.setattr(embeddings.model, "encode", fake_encode)


def test_related_lessons_end_to_end_with_mocked_model(client, monkeypatch):
    _install_fake_model(monkeypatch)
    register_user(client)

    db_post = create_post(
        client,
        title="Our database migration lost a term of records",
        body=(
            "The departmental database migration ran without backups and lost a "
            "term of records. Rebuilding them took weeks of manual work."
        ),
    )
    lab_post = create_post(
        client,
        title="The laboratory scheduling system double books equipment",
        body=(
            "Our laboratory scheduling system double books equipment because two "
            "tabs can write the same slot at once."
        ),
    )
    sports_post = create_post(
        client,
        title="The sports facility booking policy is unclear",
        body=(
            "Facility booking rules change every term without notice, which is "
            "confusing for everyone involved in athletics."
        ),
    )

    related = client.get(f"/api/posts/{db_post['id']}/related")
    assert related.status_code == 200
    items = related.json()["items"]
    ids = [i["id"] for i in items]

    assert lab_post["id"] in ids  # similar lesson discovered
    assert sports_post["id"] not in ids  # unrelated content excluded
    assert db_post["id"] not in ids  # current post excluded
    assert len(items) <= 3
    assert items[0]["similarity"] >= 0.35
    # Public shape only: no embedding or owner data.
    for item in items:
        assert set(item.keys()) == {
            "id",
            "title",
            "excerpt",
            "department",
            "topic",
            "created_date",
            "similarity",
        }


def test_related_returns_empty_for_posts_without_embedding(client, monkeypatch):
    _install_fake_model(monkeypatch)
    register_user(client)
    # A post whose text matches no fake topic -> zero vector stored (no sim).
    post = create_post(
        client,
        title="Entirely unique subject line for this particular submission",
        body="Nothing here matches any fake topic keyword mapping at all.",
    )
    related = client.get(f"/api/posts/{post['id']}/related").json()
    assert related["items"] == []


def test_related_404_for_missing_or_invalid_post(client):
    assert client.get("/api/posts/00000000-0000-0000-0000-000000000000/related").status_code == 404
    assert client.get("/api/posts/not-a-uuid!/related").status_code == 404


def test_related_is_deterministic(client, monkeypatch):
    _install_fake_model(monkeypatch)
    register_user(client)
    a = create_post(client, title="Database rollback on enrolment day one")
    create_post(client, title="Database rollback repeated the following week")
    create_post(client, title="Database rollback was scripted badly by admins")

    first = client.get(f"/api/posts/{a['id']}/related").json()
    second = client.get(f"/api/posts/{a['id']}/related").json()
    assert [i["id"] for i in first["items"]] == [i["id"] for i in second["items"]]
    # Equal similarity -> deterministic id-based tie-break.
    scores = [i["similarity"] for i in first["items"]]
    assert scores == sorted(scores, reverse=True)


def test_post_ids_are_uuid_and_dates_have_no_time(client):
    register_user(client)
    post = create_post(client)
    assert re.fullmatch(
        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", post["id"]
    )
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", post["created_date"])
