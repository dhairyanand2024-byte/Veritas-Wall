"""Invite-code tests: generation, hashing, single-use atomicity, script."""

from __future__ import annotations

import os
import stat
import re

from sqlalchemy import select

from backend.app.db import session_scope
from backend.app.invites import (
    create_invite_codes,
    find_valid_invite,
    generate_invite_code,
    hash_invite_code,
)
from backend.app.models import InviteCode
from backend.tests.conftest import client, make_invite  # noqa: F401


def test_generate_invite_code_format():
    code = generate_invite_code()
    # 4-4-4-4-4 grouping, 20 unambiguous characters.
    assert re.fullmatch(r"[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}", code)
    assert not re.search(r"[01IO]", code.replace("-", ""))  # ambiguous chars removed
    # Randomness sanity: many codes are unique.
    codes = {generate_invite_code() for _ in range(50)}
    assert len(codes) == 50


def test_only_hashes_are_persisted(client):
    code = create_invite_codes_and_back(client, role="student", count=3)
    with session_scope() as db:
        rows = db.execute(select(InviteCode)).scalars().all()
        assert len(rows) == 3
        for row in rows:
            allowed = {"code_hash", "role", "used", "created_at"}
            assert {c.key for c in row.__table__.columns} == allowed
            assert re.fullmatch(r"[0-9a-f]{64}", row.code_hash)
            # The plaintext must not appear anywhere in the persisted row.
            assert code not in repr(row)
            assert row.used is False


def create_invite_codes_and_back(client, role: str, count: int) -> str:
    """Create codes via the real helper; return the first plaintext code."""
    with session_scope() as db:
        codes = create_invite_codes(db, role, count)
    return codes[0]


def test_create_invite_codes_role_and_validation(client):
    with session_scope() as db:
        codes = create_invite_codes(db, "professor", 2)
    assert len(codes) == 2
    with session_scope() as db:
        for code in codes:
            invite = find_valid_invite(db, code)
            assert invite is not None
            assert invite.role == "professor"

    import pytest

    with session_scope() as db:
        with pytest.raises(ValueError):
            create_invite_codes(db, "dean", 1)
        with pytest.raises(ValueError):
            create_invite_codes(db, "student", 0)


def test_consume_invite_is_single_use(client):
    code = make_invite(role="staff")
    # Hashing is canonical: case and separators don't matter.
    canonical = code.replace("-", "")
    assert hash_invite_code(code) == hash_invite_code(code.lower())
    assert hash_invite_code(code) == hash_invite_code(code.replace("-", " "))
    assert hash_invite_code(code) == hash_invite_code(canonical)
    with session_scope() as db:
        from backend.app.invites import consume_invite

        assert consume_invite(db, code, "staff") is True
        # Second consume must fail (conditional UPDATE matches 0 rows).
        assert consume_invite(db, code, "staff") is False
        row = db.get(InviteCode, hash_invite_code(code))
        assert row.used is True


def test_normalize_invite_code_accepts_human_formatting():
    from backend.app.security import normalize_invite_code

    code = generate_invite_code()
    bare = code.replace("-", "")
    assert normalize_invite_code(code) == bare
    assert normalize_invite_code(code.lower()) == bare
    assert normalize_invite_code("  " + code.replace("-", " - ") + "  ") == bare
    assert normalize_invite_code(bare) == bare


def test_script_generates_codes_and_writes_private_file(client, tmp_path, capsys):
    import backend.scripts.make_invite_codes as script

    # Point the script at a temp directory so the repo stays clean.
    original_root = script.REPO_ROOT
    script.REPO_ROOT = tmp_path
    try:
        rc = script.main(["--roles", "student", "--count", "3", "--no-file"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "[student]" in out
        # Four dash-separated groups line appears 3 times.
        codes = re.findall(r"[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}", out)
        assert len(codes) == 3

        with session_scope() as db:
            rows = db.execute(select(InviteCode)).scalars().all()
            assert len(rows) == 3
            for row in rows:
                assert row.code_hash not in out  # only plaintext shown once

        # With file output: created with 0600 permissions.
        rc = script.main(["--roles", "staff", "--count", "2"])
        assert rc == 0
        files = list(tmp_path.glob("invite_codes_*.txt"))
        assert len(files) == 1
        mode = stat.S_IMODE(os.stat(files[0]).st_mode)
        assert mode == 0o600
        content = files[0].read_text()
        assert "role\tcode" in content  # header line
        assert "staff\t" in content  # role-tab-code rows
    finally:
        script.REPO_ROOT = original_root


def test_plaintext_codes_never_returned_by_public_endpoints(client):
    code = make_invite(role="student")
    # Public feed/meta/health must not contain any invite material.
    for path in ("/api/posts", "/api/meta", "/api/health", "/api/session"):
        body = client.get(path).text
        assert code not in body
        assert hash_invite_code(code) not in body
