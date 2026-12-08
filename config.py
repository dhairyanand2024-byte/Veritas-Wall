"""Application configuration loaded from environment variables.

Validated at startup; refuses unsafe production settings.
"""

from __future__ import annotations

import os
import secrets as _secrets
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# Load .env from the repository root (works regardless of CWD).
_REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(_REPO_ROOT / ".env")

# Ensure HTTPS certificate verification works even on Python builds without
# configured system certs (macOS framework installs). Points the default SSL
# verify path at the certifi CA bundle only when no usable bundle is set —
# this does not weaken verification.
try:
    import ssl as _ssl

    if not os.environ.get("SSL_CERT_FILE"):
        _paths = _ssl.get_default_verify_paths()
        _existing = _paths.cafile or _paths.capath
        if not _existing or not os.path.exists(_existing):
            import certifi

            os.environ["SSL_CERT_FILE"] = certifi.where()
except Exception:  # pragma: no cover - best effort convenience only
    pass


class ConfigError(RuntimeError):
    """Raised when configuration is missing or unsafe."""


def _get_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _get_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:  # pragma: no cover - defensive
        raise ConfigError(f"{name} must be an integer") from exc


def _get_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:  # pragma: no cover - defensive
        raise ConfigError(f"{name} must be a number") from exc


_PLACEHOLDER_VALUES = {"", "changeme", "change-me", "secret", "placeholder", "replace-me"}


@dataclass
class Settings:
    """Runtime settings with validation."""

    pepper: str
    session_secret: str
    database_url: str
    rp_id: str
    rp_name: str
    allowed_origin: str
    session_ttl_minutes: int
    challenge_ttl_seconds: int
    access_log_retention_days: int
    cookie_secure: bool
    toxicity_threshold: float
    related_similarity_threshold: float
    ml_mode: str
    app_env: str
    webauthn_user_verification: str
    rate_limit_enabled: bool
    trusted_proxies: list[str] = field(default_factory=list)
    max_request_bytes: int = 1_048_576

    # Content limits (conservative)
    max_title_len: int = 140
    max_body_len: int = 6000
    max_change_len: int = 2000
    max_page_size: int = 50
    default_page_size: int = 10

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    def validate(self) -> None:
        """Raise ConfigError for missing or unsafe settings."""
        problems: list[str] = []

        for name, value in (("PEPPER", self.pepper), ("SESSION_SECRET", self.session_secret)):
            if value.strip().lower() in _PLACEHOLDER_VALUES:
                problems.append(f"{name} is missing or a placeholder value")
            elif len(value) < 32:
                problems.append(f"{name} must be at least 32 characters")

        if self.app_env not in {"development", "production"}:
            problems.append("APP_ENV must be 'development' or 'production'")

        if self.webauthn_user_verification not in {"preferred", "required"}:
            problems.append("WEBAUTHN_USER_VERIFICATION must be 'preferred' or 'required'")

        if not (0.0 < self.toxicity_threshold <= 1.0):
            problems.append("TOXICITY_THRESHOLD must be in (0, 1]")

        if not (0.0 < self.related_similarity_threshold <= 1.0):
            problems.append("RELATED_SIMILARITY_THRESHOLD must be in (0, 1]")

        if self.ml_mode not in {"local", "off"}:
            problems.append("ML_MODE must be 'local' or 'off'")

        if self.is_production:
            if not self.cookie_secure:
                problems.append("COOKIE_SECURE=true is required in production (HTTPS)")
            if not self.allowed_origin.startswith("https://"):
                problems.append("ALLOWED_ORIGIN must use https:// in production")
            if self.rp_id in {"localhost", "127.0.0.1"}:
                problems.append("RP_ID must be your real domain in production")
            if self.database_url.startswith("sqlite:///./"):
                problems.append(
                    "DATABASE_URL should be an absolute path or external DB in production"
                )

        if problems:
            raise ConfigError(
                "Invalid configuration: " + "; ".join(problems)
            )


def _build_settings() -> Settings:
    # Development-only fallback secrets are generated per-process so the app can
    # boot without a .env, but sessions will not survive restarts. Production
    # refuses to boot without explicit secrets (validated below).
    dev_pepper = _secrets.token_urlsafe(48)
    dev_session = _secrets.token_urlsafe(48)

    app_env = os.getenv("APP_ENV", "development").strip().lower()
    pepper = os.getenv("PEPPER", "").strip() or (dev_pepper if app_env != "production" else "")
    session_secret = (
        os.getenv("SESSION_SECRET", "").strip()
        or (dev_session if app_env != "production" else "")
    )

    settings = Settings(
        pepper=pepper,
        session_secret=session_secret,
        database_url=os.getenv("DATABASE_URL", "sqlite:///./veritas_wall.db").strip(),
        rp_id=os.getenv("RP_ID", "localhost").strip(),
        rp_name=os.getenv("RP_NAME", "Veritas Wall").strip(),
        allowed_origin=os.getenv("ALLOWED_ORIGIN", "http://localhost:5173").strip(),
        session_ttl_minutes=_get_int("SESSION_TTL_MINUTES", 60),
        challenge_ttl_seconds=_get_int("WEBAUTHN_CHALLENGE_TTL_SECONDS", 300),
        access_log_retention_days=_get_int("ACCESS_LOG_RETENTION_DAYS", 30),
        cookie_secure=_get_bool("COOKIE_SECURE", False),
        toxicity_threshold=_get_float("TOXICITY_THRESHOLD", 0.80),
        related_similarity_threshold=_get_float("RELATED_SIMILARITY_THRESHOLD", 0.35),
        ml_mode=os.getenv("ML_MODE", "local").strip().lower(),
        app_env=app_env,
        webauthn_user_verification=os.getenv(
            "WEBAUTHN_USER_VERIFICATION", "preferred"
        ).strip().lower(),
        rate_limit_enabled=_get_bool("RATE_LIMIT_ENABLED", True),
        trusted_proxies=[
            p.strip()
            for p in os.getenv("TRUSTED_PROXIES", "").split(",")
            if p.strip()
        ],
        max_request_bytes=_get_int("MAX_REQUEST_BYTES", 1_048_576),
    )
    return settings


_settings: Settings | None = None


def get_settings() -> Settings:
    """Return the process-wide settings object (built and validated once)."""
    global _settings
    if _settings is None:
        settings = _build_settings()
        settings.validate()
        _settings = settings
    return _settings


def reset_settings_for_tests() -> None:
    """Drop cached settings so tests can rebuild from a modified environment."""
    global _settings
    _settings = None
