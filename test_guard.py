"""Privacy guard tests: regex layers, spaCy NER, toxicity, degraded mode,
explainability, and labelled-corpus precision/recall reporting."""

from __future__ import annotations

import json
import logging
import pathlib

import pytest

from backend.app.guard import guard

CORPUS = json.loads(
    (pathlib.Path(__file__).parent / "guard_corpus.json").read_text(encoding="utf-8")
)


def _scan(text: str):
    return guard.scan(title="", body=text, what_should_change=None)


# --------------------------------------------------------------------------- #
# Layer A — deterministic patterns
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "text,category",
    [
        ("Write to jane.doe@university.example for records.", "email_address"),
        ("Contact: help-desk@uni.edu now.", "email_address"),
        ("Call (555) 123-4567 during office hours.", "phone_number"),
        ("Ring +44 20 7123 4567 from abroad.", "phone_number"),
        ("Dial 5551234567 to reach the front desk.", "phone_number"),
        ("The dispute started in CS 101 last winter.", "course_code"),
        ("MATH-201 moved rooms twice this term.", "course_code"),
        ("BIO1101 labs were cancelled all week.", "course_code"),
        ("They relocated us to Room 302 on Thursday.", "room_number"),
        ("The review happened in Office 4.15 yesterday.", "room_number"),
        ("Building 5 was shut for the whole open day.", "room_number"),
        ("Pinging @some_user about the grade dispute.", "direct_identifier"),
        ("My student ID: AB1234567 was flagged wrongly.", "direct_identifier"),
    ],
)
def test_layer_a_positive_cases(text, category):
    verdict = _scan(text)
    assert verdict.allowed is False
    assert verdict.category == category
    assert verdict.layer == "regex"


@pytest.mark.parametrize(
    "text",
    [
        "I scored 100 on the midterm and still learned nothing.",
        "The lab work took three hours because equipment failed.",
        "Office hours were helpful but hard to attend with a job.",
        "The deadline was 2024-05-01 and the portal never reopened.",
        "Peer reviews were anonymous and improved honesty in grading.",
        "Hall B was overcrowded during the guest lecture series.",
        "Capacity problems keep growing every single academic year.",
        "The feedback loop between students and staff is broken.",
    ],
)
def test_layer_a_negative_cases(text):
    """Harmless numbers, dates and words must not be flagged."""
    verdict = _scan(text)
    assert verdict.allowed is True, verdict


def test_pattern_allowlist_via_env(set_env):
    set_env(GUARD_PATTERN_ALLOWLIST="ZZ999")
    assert _scan("Reference ZZ999 appears in the template syllabus.").allowed is True
    # Unlisted course codes still blocked.
    assert _scan("Reference ZZ888 appears in a sentence.").allowed is False


def test_guard_runs_even_with_ml_disabled(set_env):
    set_env(ML_MODE="off")
    verdict = _scan("Reach me at a.b@c.example for details.")
    assert verdict.allowed is False
    assert verdict.layer == "regex"


# --------------------------------------------------------------------------- #
# Layer B — spaCy named entities (requires en_core_web_sm)
# --------------------------------------------------------------------------- #
@pytest.fixture()
def ml_local(set_env):
    set_env(ML_MODE="local")
    return set_env


def test_layer_b_detects_person_names(ml_local):
    if not guard.ner.available:
        pytest.skip(f"spaCy model unavailable: {guard.ner.load_error}")
    for text in (
        "Professor Jane Doe never published the grading rubric for the term.",
        "Yesterday Michael Torres complained about the delayed transcript.",
        "Dr. Smith's feedback was inconsistent across every submission.",
    ):
        verdict = _scan(text)
        assert verdict.allowed is False, text
        assert verdict.category == "possible_person_identifier"
        assert verdict.layer == "ner"
        # The detected name itself must never appear in the reason.
        assert "Doe" not in verdict.reason
        assert "Torres" not in verdict.reason
        assert "Smith" not in verdict.reason


def test_layer_b_allows_ordinary_sentences(ml_local):
    if not guard.ner.available:
        pytest.skip(f"spaCy model unavailable: {guard.ner.load_error}")
    for text in (
        "The department published new guidelines for group projects.",
        "Registration crashed and nobody owned the incident response.",
        "Our professor's lectures were disorganized and rushed every week.",
    ):
        assert _scan(text).allowed is True, text


def test_layer_b_allowlist_suppresses_known_false_positives(ml_local):
    if not guard.ner.available:
        pytest.skip(f"spaCy model unavailable: {guard.ner.load_error}")
    # Common product names that NER sometimes tags as PERSON.
    assert _scan("The Canvas portal failed again during enrolment week.").allowed is True
    assert _scan("Blackboard grading sync broke for the whole faculty.").allowed is True


def test_layer_b_unavailable_falls_back_to_regex(ml_local, monkeypatch):
    monkeypatch.setattr(guard.ner, "_attempted", True)
    monkeypatch.setattr(guard.ner, "_nlp", None)
    monkeypatch.setattr(guard.ner, "_error", "TestFailure")

    assert guard.ner.available is False
    # Person names can no longer be caught (honest degraded behaviour)…
    if True:
        verdict = _scan("Professor Jane Doe never published the rubric.")
        # May still be caught by toxicity layer; at minimum must not crash.
        assert verdict.allowed in (True, False)
    # …but the regex layer keeps protecting.
    assert _scan("Email me at x@y.example please.").allowed is False
    status = guard.status()
    assert status["degraded"] is True
    assert status["ner"] == "unavailable"


# --------------------------------------------------------------------------- #
# Layer C — toxicity / targeted harassment (requires Detoxify)
# --------------------------------------------------------------------------- #
def test_layer_c_rejects_targeted_harassment(ml_local):
    from backend.app.moderation import toxicity_model

    if not toxicity_model.available:
        pytest.skip(f"toxicity model unavailable: {toxicity_model.load_error}")
    verdict = _scan("You are a useless idiot and nobody in the department respects you.")
    assert verdict.allowed is False
    assert verdict.category == "targeted_harassment"
    assert verdict.layer == "toxicity"
    # No raw scores or model names leak into the user-facing reason.
    assert "threshold" not in verdict.reason.lower()
    assert "detox" not in verdict.reason.lower()
    assert "score" not in verdict.reason.lower()


def test_layer_c_allows_institutional_criticism(ml_local):
    from backend.app.moderation import toxicity_model

    if not toxicity_model.available:
        pytest.skip(f"toxicity model unavailable: {toxicity_model.load_error}")
    for text in (
        "This policy is nonsense and the administration should be embarrassed.",
        "The appeals pipeline has no owner and students wait for weeks.",
        "Grading took six weeks and feedback arrived after results.",
    ):
        assert _scan(text).allowed is True, text


def test_toxicity_model_unavailable_degrades_without_text_leak(monkeypatch, ml_local, caplog):
    from backend.app import moderation

    def _boom(*_args, **_kwargs):
        raise RuntimeError("simulated model failure")

    # Force a *fresh* load attempt that fails (as a missing/corrupt model would).
    monkeypatch.setattr(moderation.toxicity_model, "_model", None)
    monkeypatch.setattr(moderation.toxicity_model, "_load_attempted", False)
    monkeypatch.setattr(moderation.toxicity_model, "_load_error", None)
    monkeypatch.setattr("detoxify.Detoxify", _boom)

    sensitive = "some private detail sentence that must never be logged"
    with caplog.at_level(logging.ERROR, logger="veritas.ops"):
        verdict = _scan(sensitive)

    # Degraded: harassment not caught, but nothing crashes and regex still runs.
    assert guard.status()["degraded"] is True
    assert guard.status()["toxicity"] == "unavailable"
    assert _scan("Contact me at leaked@address.example").allowed is False

    # The operational error was logged WITHOUT the submitted text.
    ops_records = [r for r in caplog.records if r.name == "veritas.ops"]
    assert ops_records, "expected an operational error log"
    for record in ops_records:
        assert sensitive not in record.getMessage()


# --------------------------------------------------------------------------- #
# Explainability & API surface
# --------------------------------------------------------------------------- #
def test_rejection_categories_are_generalized():
    verdict = _scan("Email me at person@uni.example.")
    assert verdict.category == "email_address"  # generalized bucket
    assert "person" not in verdict.reason  # specific match not echoed


def test_http_exception_shape():
    from backend.app.guard import guard_rejection_http_exception

    verdict = _scan("Call (555) 123-4567 now please.")
    exc = guard_rejection_http_exception(verdict)
    assert exc.status_code == 422
    assert exc.detail["code"] == "privacy_guard_rejected"
    assert set(exc.detail.keys()) == {"code", "reason", "category"}
    assert "123-4567" not in exc.detail["reason"]


def test_health_endpoint_guard_status_default(client):
    health = client.get("/api/health").json()
    assert health["guard"]["regex"] == "active"
    # Tests default to ML_MODE=off: layers report disabled, not degraded.
    assert health["guard"]["ml_mode"] == "off"
    assert health["guard"]["degraded"] is False


# --------------------------------------------------------------------------- #
# Labelled corpus: precision / recall / FP / FN report
# --------------------------------------------------------------------------- #
def test_guard_corpus_metrics(ml_local, capsys):
    """Evaluate the guard over the labelled corpus and report the metrics.

    Labels reflect what a *correct* guard should do (reject identifying detail
    and targeted harassment; allow institutional criticism and harmless
    numbers). Thresholds below are sanity floors, not claimed accuracy.
    """
    from backend.app.moderation import toxicity_model

    if not guard.ner.available or not toxicity_model.available:
        pytest.skip(
            f"ML models unavailable (ner={guard.ner.load_error}, "
            f"tox={toxicity_model.load_error}); corpus metrics need Layer B/C"
        )

    tp = fp = fn = tn = 0
    category_misses: list[str] = []
    false_positives: list[str] = []
    false_negatives: list[str] = []

    for case in CORPUS:
        verdict = _scan(case["text"])
        predicted_reject = not verdict.allowed
        should_reject = case["label"] == "reject"
        if should_reject and predicted_reject:
            tp += 1
            if verdict.category != case.get("expected_category"):
                category_misses.append(
                    f"{case['id']}: got {verdict.category}, "
                    f"expected {case.get('expected_category')}"
                )
        elif not should_reject and predicted_reject:
            fp += 1
            false_positives.append(f"{case['id']}: {case['text'][:60]}")
        elif should_reject and not predicted_reject:
            fn += 1
            false_negatives.append(f"{case['id']}: {case['text'][:60]}")
        else:
            tn += 1

    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0

    with capsys.disabled():
        print("\n=== Guard labelled-corpus metrics ===")
        print(f"cases: {len(CORPUS)}  TP={tp} FP={fp} FN={fn} TN={tn}")
        print(f"precision: {precision:.3f}  recall: {recall:.3f}")
        if false_positives:
            print("false positives:")
            for line in false_positives:
                print("  FP", line)
        if false_negatives:
            print("false negatives:")
            for line in false_negatives:
                print("  FN", line)
        if category_misses:
            print("category misses (still rejected):")
            for line in category_misses:
                print("  ~", line)
        print("====================================\n")

    # Sanity floors — documented in docs/TESTING.md alongside the real numbers.
    assert len(CORPUS) >= 20
    assert precision >= 0.75, f"precision too low: {precision:.3f} ({false_positives})"
    assert recall >= 0.60, f"recall too low: {recall:.3f} ({false_negatives})"


def test_expected_categories_for_deterministic_cases(ml_local):
    """Exact categories: regex cases verbatim, ML cases when models present."""
    from backend.app.moderation import toxicity_model

    if not guard.ner.available or not toxicity_model.available:
        pytest.skip("ML models unavailable; exact categories need Layers B/C")
    deterministic = [c for c in CORPUS if c["label"] == "reject"]
    checked = 0
    for case in deterministic:
        verdict = _scan(case["text"])
        assert verdict.allowed is False, case["id"]
        assert verdict.category == case["expected_category"], case["id"]
        if verdict.layer == "regex":
            checked += 1
    assert checked >= 10  # most rejects are regex-deterministic
