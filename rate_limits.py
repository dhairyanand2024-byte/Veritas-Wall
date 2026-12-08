"""In-process sliding-window rate limiting for abuse-sensitive endpoints.

Equivalent to slowapi's default in-memory storage: simple, dependency-free and
deterministic to test. Limits are per process — with multiple workers each
process keeps its own counters (documented limitation, acceptable locally).
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

from .config import get_settings

# (limit, window_seconds) per named bucket — conservative defaults.
BUCKETS: dict[str, tuple[int, int]] = {
    "register_options": (10, 300),      # 10 registration attempts / 5 min per IP
    "register_verify": (10, 300),
    "login_options": (30, 300),
    "login_verify": (30, 300),
    "logout": (60, 300),
    "post_create": (15, 600),           # 15 posts / 10 min per identity
    "reaction": (240, 600),
}


class SlidingWindowLimiter:
    """Thread-safe sliding-window counter keyed by (bucket, identity)."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, limit: int, window: int, now: float | None = None) -> None:
        """Record a hit; raise HTTPException 429 when the limit is exceeded."""
        if not get_settings().rate_limit_enabled:
            return
        now = time.time() if now is None else now
        with self._lock:
            q = self._hits[key]
            while q and q[0] <= now - window:
                q.popleft()
            if len(q) >= limit:
                retry_after = max(1, int(window - (now - q[0])))
                raise HTTPException(
                    status_code=429,
                    detail={
                        "code": "rate_limited",
                        "message": "Too many attempts. Please wait and try again.",
                        "retry_after": retry_after,
                    },
                    headers={"Retry-After": str(retry_after)},
                )
            q.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = SlidingWindowLimiter()


def client_identity(request: Request) -> str:
    """Rate-limit identity: direct client IP (forwarded headers not trusted)."""
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def rate_limit(bucket: str):
    """FastAPI dependency factory for a named bucket."""
    limit, window = BUCKETS[bucket]

    def _dependency(request: Request) -> None:
        limiter.check(f"{bucket}:{client_identity(request)}", limit, window)

    return _dependency
