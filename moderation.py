"""Layer C of the privacy guard: locally-running toxicity/harassment screening.

Uses Detoxify when available (ML_MODE=local). Every model access is lazy and
guarded: a model that cannot load never blocks posting — the pipeline records a
degraded-mode flag instead and the deterministic layers still run.

The classifier is never sent any text over a network here; weights are loaded
from the local Hugging Face cache (see docs/TESTING.md for download steps).
"""

from __future__ import annotations

import logging
import threading
from typing import Any

ops_logger = logging.getLogger("veritas.ops")

# Categories feeding the targeted score: harassment-specific heads plus the
# overall toxicity head as a backstop (it catches targeted abuse whose
# insult/threat heads under-score, while institutional criticism in our
# validation corpus scores <= 0.06 — far below the 0.80 threshold).
TARGETED_KEYS = ("threat", "insult", "identity_attack", "severe_toxicity", "toxicity")


class ToxicityModel:
    """Thread-safe lazy wrapper around Detoxify."""

    def __init__(self) -> None:
        self._model: Any = None
        self._load_attempted = False
        self._load_error: str | None = None
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        self._ensure_loaded()
        return self._model is not None

    @property
    def load_error(self) -> str | None:
        return self._load_error

    def _ensure_loaded(self) -> None:
        if self._load_attempted:
            return
        with self._lock:
            if self._load_attempted:
                return
            try:
                from detoxify import Detoxify  # type: ignore

                # Detoxify weights download on first use and are then cached
                # locally. Never logged: model init takes no user content.
                self._model = Detoxify("original-small", device="cpu")
                ops_logger.info("Toxicity model loaded (Detoxify original-small)")
            except Exception as exc:  # noqa: BLE001 - degrade, never crash
                self._model = None
                self._load_error = type(exc).__name__
                # Operational error only — no submitted text is ever logged.
                ops_logger.error(
                    "Toxicity model unavailable (%s); guard running in "
                    "degraded mode without Layer C",
                    type(exc).__name__,
                )
            finally:
                self._load_attempted = True

    def scores(self, text: str) -> dict[str, float] | None:
        """Return category scores, or None when the model is unavailable."""
        if not self.available:
            return None
        try:
            raw = self._model.predict(text)
            out: dict[str, float] = {}
            for key, value in dict(raw).items():
                try:
                    out[str(key)] = float(value)
                except (TypeError, ValueError):
                    continue
            return out
        except Exception as exc:  # noqa: BLE001
            ops_logger.error(
                "Toxicity inference failed (%s); continuing degraded", type(exc).__name__
            )
            return None

    def target_score(self, text: str) -> float | None:
        """Highest targeted-harassment score across relevant categories."""
        scores = self.scores(text)
        if not scores:
            return None
        values = [scores[k] for k in TARGETED_KEYS if k in scores]
        if not values:
            values = list(scores.values())
        return max(values) if values else None

    def reset_for_tests(self) -> None:
        with self._lock:
            self._model = None
            self._load_attempted = False
            self._load_error = None


toxicity_model = ToxicityModel()
