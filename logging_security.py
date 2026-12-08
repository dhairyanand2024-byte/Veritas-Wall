"""Security event logging, IP handling and retention.

Invariants enforced here and tested in tests/test_log_retention.py and
tests/test_privacy.py:

- Only (event_type, ip, timestamp) is recorded — never Blind_UID, credential
  ids, invite codes, post content, challenges or cookies.
- The access_logs table has no foreign keys to any other table.
- Records older than ACCESS_LOG_RETENTION_DAYS (default 30) are purged at
  startup and periodically while the app runs.
- All timestamps are UTC.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from fastapi import Request
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import AccessLog

logger = logging.getLogger("veritas.security")

# Operational logger for ML/security failures — never receives user content.
ops_logger = logging.getLogger("veritas.ops")


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def get_client_ip(request: Request) -> str:
    """Client IP without trusting arbitrary forwarded headers.

    X-Forwarded-For is only honoured when the direct peer is an explicitly
    configured trusted proxy (TRUSTED_PROXIES env var).
    """
    settings = get_settings()
    direct = request.client.host if request.client else "unknown"
    if settings.trusted_proxies and direct in settings.trusted_proxies:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            first = forwarded.split(",")[0].strip()
            if first:
                return first[:64]
    return (direct or "unknown")[:64]


def record_event(db: Session, event_type: str, request: Request) -> None:
    """Append a security event. Contains no identifiers beyond the IP."""
    log = AccessLog(event_type=event_type, ip=get_client_ip(request), created_at=utcnow())
    db.add(log)
    try:
        db.commit()
    except Exception:  # pragma: no cover - logging must not break the request
        db.rollback()
        ops_logger.error("Failed to record access log event type=%s", event_type)


def purge_access_logs(db: Session, retention_days: int | None = None) -> int:
    """Delete access-log records older than the retention window (UTC)."""
    days = retention_days if retention_days is not None else get_settings().access_log_retention_days
    cutoff = utcnow() - timedelta(days=days)
    result = db.execute(delete(AccessLog).where(AccessLog.created_at < cutoff))
    db.commit()
    return int(result.rowcount or 0)


def count_access_logs(db: Session) -> int:
    return int(db.execute(select(func.count(AccessLog.id))).scalar_one())
