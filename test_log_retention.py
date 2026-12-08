"""Security access-log tests: event capture, separation, 30-day retention."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import inspect, select

from backend.app.db import session_scope
from backend.app.logging_security import (
    count_access_logs,
    purge_access_logs,
    utcnow,
)
from backend.app.models import AccessLog
from backend.tests.conftest import client, create_post, register_user  # noqa: F401
from backend.tests.virtual_authenticator import VirtualAuthenticator  # noqa: E402
from backend.tests.conftest import login_user  # noqa: F402


def _days_ago(days: float) -> datetime:
    return utcnow() - timedelta(days=days)


def _insert(event_type: str, created_at: datetime, ip: str = "203.0.113.7") -> None:
    with session_scope() as db:
        db.add(AccessLog(event_type=event_type, ip=ip, created_at=created_at))


def test_purge_removes_rows_older_than_thirty_days(client):
    _insert("login", _days_ago(31))
    _insert("login", _days_ago(45))
    _insert("login", _days_ago(29))
    _insert("register", _days_ago(1))

    with session_scope() as db:
        removed = purge_access_logs(db)

    assert removed == 2
    with session_scope() as db:
        remaining = [r.created_at for r in db.execute(select(AccessLog)).scalars()]
        assert len(remaining) == 2
        assert all(r > _days_ago(30) for r in remaining)


def test_purge_respects_configured_retention(client, set_env):
    set_env(ACCESS_LOG_RETENTION_DAYS=7)
    _insert("login", _days_ago(8))
    _insert("login", _days_ago(6))

    with session_scope() as db:
        removed = purge_access_logs(db)  # reads configured 7 days

    assert removed == 1
    with session_scope() as db:
        assert count_access_logs(db) == 1


def test_startup_maintenance_purges_old_rows(client):
    """The lifespan maintenance pass purges on application start."""
    from backend.app.main import _maintenance_once

    _insert("failed_login", _days_ago(90))
    _insert("logout", _days_ago(31))
    _insert("login", _days_ago(2))

    _maintenance_once()

    with session_scope() as db:
        assert count_access_logs(db) == 1


def test_purge_script_cli(client, capsys):
    _insert("login", _days_ago(60))
    _insert("login", _days_ago(1))

    from backend.scripts.purge_access_logs import main

    rc = main([])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Purged 1 access-log row(s); 1 remain." in out


def test_auth_flows_record_expected_event_types(client):
    auth, _ = register_user(client)          # register
    client.post("/api/logout")               # logout
    login_user(client, auth)                 # login

    stranger = VirtualAuthenticator(credential_id=b"\x55" * 16)
    opts = client.post("/api/auth/login/options").json()
    assertion = stranger.assertion_for_options(opts["publicKey"])
    assertion["ceremony_id"] = opts["ceremony_id"]
    client.post("/api/auth/login/verify", json=assertion)  # failed_login

    with session_scope() as db:
        events = sorted(r.event_type for r in db.execute(select(AccessLog)).scalars())
    assert events == ["failed_login", "login", "logout", "register"]


def test_log_rows_contain_only_event_ip_and_utc_time(client):
    register_user(client)
    with session_scope() as db:
        rows = db.execute(select(AccessLog)).scalars().all()
        assert rows
        for row in rows:
            assert {c.key for c in row.__table__.columns} == {
                "id",
                "event_type",
                "ip",
                "created_at",
            }
            assert row.event_type in {"register", "login", "logout", "failed_login"}
            # UTC naive timestamp close to now (no local-time drift).
            assert row.created_at.tzinfo is None
            drift = abs((utcnow() - row.created_at).total_seconds())
            assert drift < 300
            assert row.ip


def test_access_logs_never_record_content_or_identifiers(client):
    register_user(client)
    post = create_post(client)
    blind_uid = None
    with session_scope() as db:
        from backend.app.models import User

        blind_uid = db.execute(select(User.blind_uid)).scalar_one()
        rows = db.execute(select(AccessLog)).scalars().all()
        for row in rows:
            serialized = f"{row.event_type}|{row.ip}|{row.created_at}"
            assert blind_uid not in serialized
            assert post["id"] not in serialized
            assert post["title"] not in serialized


def test_separated_tables_have_no_cross_foreign_keys(client):
    """access_logs must not connect to any table (schema-level check)."""
    from backend.app.db import get_engine

    inspector = inspect(get_engine())
    for table in ("access_logs",):
        assert inspector.get_foreign_keys(table) == []
    # And every other table's FKs never point at access_logs.
    for table in inspector.get_table_names():
        for fk in inspector.get_foreign_keys(table):
            assert fk["referred_table"] != "access_logs"


def test_utc_helper_matches_system_utc():
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    assert abs((utcnow() - now).total_seconds()) < 5
