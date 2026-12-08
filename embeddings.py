"""Sentence embeddings and related-lesson discovery.

Model: sentence-transformers/all-MiniLM-L6-v2 (384-dim, CPU by default).
- Lazy load: a missing model never blocks posting or reading.
- Embeddings are L2-normalized float32 vectors serialized to bytes (BLOBs).
- Cosine similarity is plain NumPy dot product over normalized vectors.
- Vectors are never exposed through the API.

Run `python -m backend.scripts.warmup_models` once to pre-download weights so
the first request does not pay the download cost.
"""

from __future__ import annotations

import logging
import threading
from typing import Iterable

import numpy as np

from .constants import EMBEDDING_DIM, EMBEDDING_MODEL_NAME

ops_logger = logging.getLogger("veritas.ops")


class EmbeddingModel:
    """Thread-safe lazy wrapper around SentenceTransformer."""

    def __init__(self) -> None:
        self._model = None
        self._attempted = False
        self._error: str | None = None
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        self._ensure_loaded()
        return self._model is not None

    @property
    def load_error(self) -> str | None:
        return self._error

    def _ensure_loaded(self) -> None:
        if self._attempted:
            return
        with self._lock:
            if self._attempted:
                return
            try:
                from sentence_transformers import SentenceTransformer

                self._model = SentenceTransformer(
                    EMBEDDING_MODEL_NAME, device="cpu"
                )
                ops_logger.info("Embedding model loaded (%s)", EMBEDDING_MODEL_NAME)
            except Exception as exc:  # noqa: BLE001 - degrade, never crash
                self._model = None
                self._error = type(exc).__name__
                ops_logger.error(
                    "Embedding model unavailable (%s); posts store no embedding "
                    "and related lessons are disabled",
                    type(exc).__name__,
                )
            finally:
                self._attempted = True

    def encode(self, text: str) -> np.ndarray | None:
        """Normalized float32 vector, or None when the model is unavailable."""
        if not self.available:
            return None
        try:
            vec = self._model.encode(
                text,
                normalize_embeddings=True,
                show_progress_bar=False,
            )
            arr = np.asarray(vec, dtype=np.float32).reshape(-1)
            # Guard against NaN/inf garbage before persisting.
            if not np.all(np.isfinite(arr)):
                ops_logger.error("Embedding contained non-finite values; discarding")
                return None
            return arr
        except Exception as exc:  # noqa: BLE001
            ops_logger.error(
                "Embedding inference failed (%s); post saved without embedding",
                type(exc).__name__,
            )
            return None

    def reset_for_tests(self) -> None:
        with self._lock:
            self._model = None
            self._attempted = False
            self._error = None


model = EmbeddingModel()


def embed_text(title: str, body: str, what_should_change: str | None) -> bytes | None:
    """Build the canonical embed text (title + body + optional change) and
    serialize the normalized vector to portable float32 bytes. None on failure."""
    text = build_embed_text(title, body, what_should_change)
    vec = model.encode(text)
    if vec is None:
        return None
    return serialize_embedding(vec)


def build_embed_text(title: str, body: str, what_should_change: str | None) -> str:
    parts = [title.strip(), body.strip()]
    if what_should_change and what_should_change.strip():
        parts.append("What should change: " + what_should_change.strip())
    return "\n\n".join(p for p in parts if p)


def serialize_embedding(vec: np.ndarray) -> bytes:
    """Portable little-endian float32 byte representation (BLOB)."""
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    return arr.astype("<f4", copy=False).tobytes()


def deserialize_embedding(blob: bytes | None) -> np.ndarray | None:
    if not blob or len(blob) % 4 != 0:
        return None
    try:
        arr = np.frombuffer(blob, dtype="<f4").astype(np.float32)
    except Exception:  # pragma: no cover - defensive
        return None
    if arr.size == 0 or not np.all(np.isfinite(arr)):
        return None
    return arr


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Cosine similarity; assumes normalized vectors but recomputes safely."""
    if a.size == 0 or b.size == 0 or a.shape != b.shape:
        return 0.0
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def rank_related(
    query_blob: bytes | None,
    candidates: Iterable[tuple[str, bytes]],
    threshold: float,
    top_k: int,
) -> list[tuple[str, float]]:
    """Rank candidate (id, blob) pairs by cosine similarity.

    Missing/invalid embeddings are skipped silently; results below threshold
    are excluded; the current post must already be excluded by the caller.
    """
    query = deserialize_embedding(query_blob)
    if query is None:
        return []
    scored: list[tuple[str, float]] = []
    for post_id, blob in candidates:
        vec = deserialize_embedding(blob)
        if vec is None:
            continue
        score = cosine_similarity(query, vec)
        if score >= threshold:
            scored.append((post_id, score))
    # Deterministic: score desc, then id asc.
    scored.sort(key=lambda item: (-item[1], item[0]))
    return scored[:top_k]


def status() -> dict:
    return {
        "model": EMBEDDING_MODEL_NAME,
        "available": model.available,
        "dimension": EMBEDDING_DIM,
        "load_error": model.load_error,
    }
