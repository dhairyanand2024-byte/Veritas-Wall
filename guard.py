"""Privacy & harassment guard — the ML-assisted screening pipeline.

Layers (run in order, first rejection wins):

  A. Deterministic regex checks (always active): e-mail addresses, phone
     numbers, course codes, room/office numbers, @-handles, student ids.
  B. Named-entity detection with spaCy en_core_web_sm: likely person names.
  C. Targeted-harassment/toxicity classification with Detoxify (local).

Rejections are explainable, plain-language and deliberately avoid echoing the
detected content back to the client. This is a screening tool, not a
guarantee of anonymity and not a substitute for human moderation.

Failure behaviour: if an ML model cannot load, an operational error is logged
WITHOUT the submitted text, the deterministic layer keeps running, and the
pipeline reports degraded mode through /api/health.
"""

from __future__ import annotations

import logging
import os
import re
import threading
from dataclasses import dataclass

from .config import get_settings

ops_logger = logging.getLogger("veritas.ops")


# --------------------------------------------------------------------------- #
# Result type
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class GuardVerdict:
    allowed: bool
    category: str | None = None    # generalized bucket, safe to show
    reason: str | None = None      # plain-language, actionable
    layer: str | None = None       # regex | ner | toxicity


_REASONS = {
    "email_address": (
        "This post appears to contain an e-mail address. Remove it and try again."
    ),
    "phone_number": (
        "This post appears to contain a phone number. Remove it and try again."
    ),
    "course_code": (
        "This post appears to contain a course code. Generalize it "
        "(for example, \"a first-year algorithms course\") and try again."
    ),
    "room_number": (
        "This post appears to contain a room or office number. Remove it and "
        "try again."
    ),
    "direct_identifier": (
        "This post appears to contain identifying account details (such as a "
        "username handle or student number). Remove them and try again."
    ),
    "possible_person_identifier": (
        "This post may identify a specific person. Remove names or other "
        "identifying details and try again."
    ),
    "targeted_harassment": (
        "This post appears to contain a personal attack. Rephrase it as "
        "constructive criticism of the institution or process and try again."
    ),
}


# --------------------------------------------------------------------------- #
# Layer A — deterministic patterns (configurable)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Pattern:
    category: str
    regex: re.Pattern
    description: str


def _build_default_patterns() -> list[Pattern]:
    return [
        Pattern(
            "email_address",
            re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}\b"),
            "e-mail address",
        ),
        Pattern(
            "phone_number",
            re.compile(
                # +44 20 7123 4567 | (555) 123-4567 | 555-123-4567 | 555 123 4567
                r"(?:\+\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)|\b\d{2,4})?[\s.-]?"
                r"\d{3,4}[\s.-]\d{3,4}\b"
            ),
            "phone number (grouped)",
        ),
        Pattern(
            "phone_number",
            re.compile(r"\b\d{10,15}\b"),
            "long digit run",
        ),
        Pattern(
            "course_code",
            re.compile(r"\b[A-Z]{2,5}[ -]?\d{3,4}[A-Z]?\b"),
            "course code",
        ),
        Pattern(
            "room_number",
            re.compile(
                r"\b(?:room|office|lecture hall|building|hall)\s*"
                r"(?:no\.?\s*)?#?\s*[A-Z]?\d{1,4}(?:\.\d{1,2})?\b",
                re.IGNORECASE,
            ),
            "room/office number",
        ),
        Pattern(
            "direct_identifier",
            # @handle that is NOT part of an e-mail address
            re.compile(r"(?<![\w.])@(?=[A-Za-z0-9_]{2,32}\b)[A-Za-z0-9_]{2,32}\b"),
            "social handle",
        ),
        Pattern(
            "direct_identifier",
            re.compile(
                r"\bstudent\s*(?:id|number|no\.?)\s*(?:is|are|:|#|=)?\s*"
                r"[A-Z0-9][A-Z0-9-]{3,12}\b",
                re.IGNORECASE,
            ),
            "student id",
        ),
    ]


# Literal strings that should never trigger Layer A (configurable via env).
def _default_pattern_allowlist() -> set[str]:
    defaults = {
        "CS000",       # placeholder used in syllabus templates
        "ROOM000",     # placeholder room strings
    }
    env = os.getenv("GUARD_PATTERN_ALLOWLIST", "")
    for item in env.split(","):
        item = item.strip()
        if item:
            defaults.add(item.upper())
    return defaults


# Common false positives for PERSON entity detection (lowercase, normalized).
def _default_person_allowlist() -> set[str]:
    defaults = {
        "veritas wall",
        "blackboard",
        "canvas",
        "microsoft teams",
        "google docs",
        "web of science",
        "springer nature",
        "elsevier",
        "arxiv",
        "ieee",
        "acm",
        "nature",
        "science",
        "the wall street journal",
        "new york times",
        "wall street",
        "green paper",
        "white paper",
        "common sense",
    }
    env = os.getenv("GUARD_PERSON_ALLOWLIST", "")
    for item in env.split(","):
        item = item.strip().lower()
        if item:
            defaults.add(item)
    return defaults


# --------------------------------------------------------------------------- #
# Layer B — spaCy NER (lazy, degrades safely)
# --------------------------------------------------------------------------- #
class NerLayer:
    def __init__(self) -> None:
        self._nlp = None
        self._attempted = False
        self._error: str | None = None
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        self._ensure_loaded()
        return self._nlp is not None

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
                import spacy

                from .constants import SPACY_MODEL_NAME

                self._nlp = spacy.load(SPACY_MODEL_NAME)
                ops_logger.info("spaCy NER model loaded (%s)", SPACY_MODEL_NAME)
            except Exception as exc:  # noqa: BLE001 - degrade, never crash
                self._nlp = None
                self._error = type(exc).__name__
                ops_logger.error(
                    "spaCy NER unavailable (%s); Layer B inactive", type(exc).__name__
                )
            finally:
                self._attempted = True

    def find_person(self, text: str) -> str | None:
        """Return a generalized marker if a likely person name is present."""
        if not self.available:
            return None
        try:
            doc = self._nlp(text)
        except Exception as exc:  # noqa: BLE001
            ops_logger.error(
                "NER inference failed (%s); continuing degraded", type(exc).__name__
            )
            return None
        allow = _default_person_allowlist()
        for ent in doc.ents:
            if ent.label_ != "PERSON":
                continue
            normalized = " ".join(ent.text.lower().split())
            if not normalized or normalized in allow:
                continue
            if len(normalized) < 3:
                continue
            # Reject whole-entity matches that overlap allowlist phrases.
            if any(a in normalized for a in allow if len(a) > 8):
                continue
            return ent.text  # caller never echoes this to the client
        return None

    def reset_for_tests(self) -> None:
        with self._lock:
            self._nlp = None
            self._attempted = False
            self._error = None


# --------------------------------------------------------------------------- #
# Pipeline
# --------------------------------------------------------------------------- #
class PrivacyGuard:
    """Runs layers A -> B -> C and returns an explainable verdict."""

    def __init__(self) -> None:
        self.patterns = _build_default_patterns()
        self.ner = NerLayer()

    # -- Layer A ----------------------------------------------------------- #
    def _regex_check(self, text: str) -> str | None:
        allow = _default_pattern_allowlist()
        for pattern in self.patterns:
            for match in pattern.regex.finditer(text):
                matched = match.group(0)
                if matched.upper() in allow:
                    continue
                # Phone heuristic: grouped form needs at least 10 digits total
                # to avoid flagging dates like 2024-05-01 or small numbers.
                if pattern.category == "phone_number":
                    digits = re.sub(r"\D", "", matched)
                    if len(digits) < 10:
                        continue
                # Course-code heuristic: at least 3 digits and not part of a
                # longer alphanumeric token (already bounded by \b).
                return pattern.category
        return None

    # -- Layer C ----------------------------------------------------------- #
    def _toxicity_check(self, text: str) -> str | None:
        settings = get_settings()
        if settings.ml_mode != "local":
            return None
        from .moderation import toxicity_model

        score = toxicity_model.target_score(text)
        if score is None:
            return None
        if score >= settings.toxicity_threshold:
            return "targeted_harassment"
        return None

    # -- Public API -------------------------------------------------------- #
    def scan(
        self,
        title: str,
        body: str,
        what_should_change: str | None = None,
    ) -> GuardVerdict:
        """Screen all three fields together. Deterministic and side-effect free."""
        settings = get_settings()
        title = title or ""
        body = body or ""
        change = what_should_change or ""
        combined = f"{title}\n\n{body}\n\n{change}".strip()

        # Layer A — always runs
        category = self._regex_check(combined)
        if category:
            return GuardVerdict(
                allowed=False,
                category=category,
                reason=_REASONS.get(category, _REASONS["direct_identifier"]),
                layer="regex",
            )

        if settings.ml_mode == "local":
            # Layer B — spaCy person names
            person = self.ner.find_person(combined)
            if person:
                return GuardVerdict(
                    allowed=False,
                    category="possible_person_identifier",
                    reason=_REASONS["possible_person_identifier"],
                    layer="ner",
                )

            # Layer C — targeted harassment
            category = self._toxicity_check(combined)
            if category:
                return GuardVerdict(
                    allowed=False,
                    category=category,
                    reason=_REASONS[category],
                    layer="toxicity",
                )

        return GuardVerdict(allowed=True)

    # -- Health ------------------------------------------------------------ #
    def status(self) -> dict:
        """Degraded-mode health, exposed to admins via /api/health."""
        settings = get_settings()
        ml_off = settings.ml_mode != "local"
        ner_ok = ml_off or self.ner.available
        from .moderation import toxicity_model

        tox_ok = ml_off or toxicity_model.available
        degraded = not (ner_ok and tox_ok)
        return {
            "regex": "active",
            "ner": "unavailable" if not ner_ok else ("disabled" if ml_off else "active"),
            "toxicity": (
                "unavailable" if not tox_ok else ("disabled" if ml_off else "active")
            ),
            "degraded": degraded,
            "ml_mode": settings.ml_mode,
            "toxicity_threshold": settings.toxicity_threshold,
        }


guard = PrivacyGuard()


def guard_rejection_http_exception(verdict: GuardVerdict):
    """Build the FastAPI 422 used by POST /api/posts (no sensitive echo)."""
    from fastapi import HTTPException

    return HTTPException(
        status_code=422,
        detail={
            "code": "privacy_guard_rejected",
            "reason": verdict.reason or _REASONS["direct_identifier"],
            "category": verdict.category or "direct_identifier",
        },
    )
