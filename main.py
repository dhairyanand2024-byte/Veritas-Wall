"""FastAPI application entrypoint.

Run from the repository root:
    uvicorn backend.app.main:app --reload

Security middleware applied to every request:
- request-size limits
- origin-checked CSRF protection for cookie-authenticated writes
- security headers
- exception handlers that never leak stack traces to clients
"""

from __future__ import annotations

import asyncio
import logging
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import auth as auth_module
from .config import ConfigError, get_settings
from .constants import DEPARTMENTS, ROLES, SORT_OPTIONS, TOPICS
from .db import get_sessionmaker, init_db
from .embeddings import status as embeddings_status
from .guard import guard
from .logging_security import ops_logger, purge_access_logs
from .posts import router as posts_router
from .reactions import router as reactions_router
from .security import origin_problem

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
    stream=sys.stdout,
)
# uvicorn's default access log records method/path/IP only (no headers, no
# bodies, no cookies) — keep it that way; never enable body logging.

logger = logging.getLogger("veritas")

VERSION = "1.0.0"

# Periodic maintenance cadence (seconds): purge access logs + stale challenges.
PURGE_INTERVAL_SECONDS = 6 * 60 * 60


def _maintenance_once() -> None:
    """Purge expired access logs and consumed/expired WebAuthn challenges."""
    db = get_sessionmaker()()
    try:
        purged = purge_access_logs(db)
        from .auth import purge_expired_challenges

        stale = purge_expired_challenges(db)
        if purged or stale:
            logger.info(
                "Maintenance: purged %d access-log rows (retention=%dd), "
                "%d challenge rows",
                purged,
                get_settings().access_log_retention_days,
                stale,
            )
    finally:
        db.close()


async def _maintenance_loop() -> None:
    while True:
        try:
            await asyncio.to_thread(_maintenance_once)
        except Exception:  # pragma: no cover - never kill the loop
            ops_logger.error("Maintenance purge failed", exc_info=True)
        await asyncio.sleep(PURGE_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()  # validates configuration; raises when unsafe
    init_db()
    _maintenance_once()
    task = asyncio.create_task(_maintenance_loop())
    logger.info(
        "Veritas Wall started (env=%s, rp_id=%s, ml_mode=%s)",
        settings.app_env,
        settings.rp_id,
        settings.ml_mode,
    )
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):  # pragma: no cover
            pass


app = FastAPI(
    title="Veritas Wall API",
    description=(
        "Anonymous post-mortems from a verified university community. "
        "Authentication security logs are kept separately from content."
    ),
    version=VERSION,
    lifespan=lifespan,
)

# Same-origin via the Vite proxy during development; CORS also allows direct
# backend access from the configured frontend origin (credentials included).
settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.allowed_origin],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type"],
)


# --------------------------------------------------------------------------- #
# Middleware: size limit + origin-checked CSRF + security headers
# --------------------------------------------------------------------------- #
@app.middleware("http")
async def request_guards(request: Request, call_next):
    settings = get_settings()

    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > settings.max_request_bytes:
                return JSONResponse(
                    status_code=413,
                    content={"detail": {"code": "payload_too_large", "message": "Request too large."}},
                )
        except ValueError:
            return JSONResponse(
                status_code=400,
                content={"detail": {"code": "bad_request", "message": "Invalid Content-Length."}},
            )

    problem = origin_problem(request)
    if problem:
        return JSONResponse(
            status_code=403,
            content={
                "detail": {
                    "code": "csrf_origin_rejected",
                    "message": "Request origin is not allowed.",
                }
            },
        )

    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self'",
    )
    return response


# --------------------------------------------------------------------------- #
# Exception handlers — never expose stack traces or internals
# --------------------------------------------------------------------------- #
from fastapi import HTTPException as _HTTPException  # noqa: E402


@app.exception_handler(_HTTPException)
async def http_exception_handler(request: Request, exc: _HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=exc.headers,
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    # Field-level messages only — no payload echo, no internals.
    messages = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err.get("loc", []) if p != "body")
        msg = err.get("msg", "Invalid value")
        messages.append(f"{loc}: {msg}" if loc else msg)
    return JSONResponse(
        status_code=422,
        content={
            "detail": {
                "code": "validation_error",
                "message": "; ".join(messages[:5]) or "Invalid request.",
            }
        },
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    # Full traceback goes to server logs only; clients get a generic message.
    logger.error("Unhandled error on %s %s", request.method, request.url.path, exc_info=True)
    return JSONResponse(
        status_code=500,
        content={
            "detail": {
                "code": "server_error",
                "message": "Something went wrong. Please try again.",
            }
        },
    )


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #
@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "version": VERSION,
        "guard": guard.status(),
        "embeddings": embeddings_status(),
    }


@app.get("/api/meta")
def meta() -> dict:
    """Static UI vocabulary (not user data)."""
    return {
        "departments": list(DEPARTMENTS),
        "topics": list(TOPICS),
        "sorts": list(SORT_OPTIONS),
        "roles": list(ROLES),
        "limits": {
            "title": get_settings().max_title_len,
            "body": get_settings().max_body_len,
            "what_should_change": get_settings().max_change_len,
            "page_size": get_settings().max_page_size,
        },
    }


app.include_router(auth_module.router)
app.include_router(auth_module.session_router)
app.include_router(posts_router)
app.include_router(reactions_router)


# Fail fast on unsafe configuration when imported as a module.
try:
    get_settings()
except ConfigError as exc:  # pragma: no cover - exercised via tests
    logger.critical("%s", exc)
    raise
# --------------------------------------------------------------------------- #
# Serve the built React app (single-container deployment)
# --------------------------------------------------------------------------- #
from pathlib import Path  # noqa: E402

from fastapi.staticfiles import StaticFiles  # noqa: E402
from starlette.exceptions import HTTPException as StarletteHTTPException  # noqa: E402


class SPAStaticFiles(StaticFiles):
    """Static files with a client-side-routing fallback (never for /api)."""

    async def get_response(self, path, scope):
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code == 404 and not path.startswith("api"):
                return await super().get_response("index.html", scope)
            raise


_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if _DIST.exists():
    app.mount("/", SPAStaticFiles(directory=_DIST, html=True), name="web")
