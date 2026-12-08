"""Shared constants: allowlists, limits and enumerations."""

from __future__ import annotations

# Roles are registration eligibility gates only and are never shown publicly.
ROLES: tuple[str, ...] = ("student", "staff", "professor")

DEPARTMENTS: tuple[str, ...] = (
    "computer_science",
    "mathematics",
    "physics",
    "engineering",
    "biology",
    "chemistry",
    "business",
    "economics",
    "psychology",
    "law",
    "medicine",
    "arts_humanities",
    "education",
    "administration",
    "other",
)

TOPICS: tuple[str, ...] = (
    "broken_process",
    "course_design",
    "research_setback",
    "administrative_mistake",
    "career",
    "campus_life",
    "lesson_learned",
    "improvement_idea",
)

SORT_OPTIONS: tuple[str, ...] = ("newest", "attention", "metoo", "helpful")

# Minimum number of star votes before a post is eligible for the
# "attention" (average rating) sort. Posts below the minimum sort after.
MIN_STARS_FOR_ATTENTION: int = 3

# Public excerpt length (characters).
EXCERPT_LEN: int = 240

# Related lessons
RELATED_TOP_K: int = 3

# Access-log event types
LOG_REGISTER = "register"
LOG_LOGIN = "login"
LOG_LOGOUT = "logout"
LOG_FAILED_LOGIN = "failed_login"
LOG_EVENT_TYPES: tuple[str, ...] = (LOG_REGISTER, LOG_LOGIN, LOG_LOGOUT, LOG_FAILED_LOGIN)

# WebAuthn ceremony types stored on the challenge table
CEREMONY_REGISTER = "register"
CEREMONY_LOGIN = "login"

# Embedding dimensionality of sentence-transformers/all-MiniLM-L6-v2.
EMBEDDING_DIM: int = 384
EMBEDDING_MODEL_NAME: str = "sentence-transformers/all-MiniLM-L6-v2"
SPACY_MODEL_NAME: str = "en_core_web_sm"
