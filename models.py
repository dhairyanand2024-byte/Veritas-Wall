"""Database models.

Separation invariants:
- ``users`` holds credentials and Blind_UIDs (never exposed publicly).
- ``posts`` / ``reactions`` hold content keyed by Blind_UID (never returned).
- ``access_logs`` holds security events with NO link to users or content.
- ``webauthn_challenges`` holds short-lived ceremony state only.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Index,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .constants import ROLES


def utcnow() -> datetime:
    """Naive UTC timestamp (SQLite stores no timezone; all times are UTC)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class User(Base):
    """A registered community member identified by a WebAuthn credential."""

    __tablename__ = "users"

    credential_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    public_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    sign_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    blind_uid: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    __table_args__ = (Index("ix_users_blind_uid", "blind_uid"),)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<User role={self.role}>"  # never include credential/blind uid


class InviteCode(Base):
    """Single-use invite code. Only the SHA-256 hash is persisted."""

    __tablename__ = "invite_codes"

    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    __table_args__ = (
        Index("ix_invite_codes_role_used", "role", "used"),
    )

    def __post_init_guard(self):  # pragma: no cover
        assert self.role in ROLES


class Post(Base):
    """An anonymous post-mortem. Ownership is internal (Blind_UID) only."""

    __tablename__ = "posts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    blind_uid: Mapped[str] = mapped_column(String(64), nullable=False)
    department: Mapped[str] = mapped_column(String(40), nullable=False)
    topic: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(140), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    what_should_change: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_date: Mapped[date] = mapped_column(Date, nullable=False)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    __table_args__ = (
        Index("ix_posts_date_id", "created_date", "id"),
        Index("ix_posts_department", "department"),
        Index("ix_posts_topic", "topic"),
        Index("ix_posts_blind_uid", "blind_uid"),
        Index("ix_posts_dept_topic_date", "department", "topic", "created_date"),
    )


class Reaction(Base):
    """One row per (post, voter). Multiple signals, partial updates allowed."""

    __tablename__ = "reactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    post_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("posts.id", ondelete="CASCADE"),
        nullable=False,
    )
    blind_uid: Mapped[str] = mapped_column(String(64), nullable=False)
    stars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    me_too: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    helpful: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("post_id", "blind_uid", name="uq_reaction_post_voter"),
        Index("ix_reactions_post_id", "post_id"),
        Index("ix_reactions_blind_uid", "blind_uid"),
    )


class AccessLog(Base):
    """Security-only event log. Deliberately has NO foreign keys or user data."""

    __tablename__ = "access_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(20), nullable=False)
    ip: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)

    __table_args__ = (Index("ix_access_logs_created", "created_at"),)


class WebAuthnChallenge(Base):
    """Single-use, short-lived WebAuthn ceremony state.

    Stores only what is required to complete the ceremony: challenge bytes,
    ceremony type, expiry, and (for registration) the hash of the invite code
    that must be consumed atomically on success. No user identifiers.
    """

    __tablename__ = "webauthn_challenges"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    challenge: Mapped[str] = mapped_column(String(128), nullable=False)
    ceremony_type: Mapped[str] = mapped_column(String(16), nullable=False)
    # SHA-256 hash of the invite code presented at registration options time.
    invite_code_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Ephemeral WebAuthn user handle (random bytes, hex) for this ceremony only.
    ceremony_user_handle: Mapped[str | None] = mapped_column(String(64), nullable=True)
    used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    __table_args__ = (
        Index("ix_challenges_expires", "expires_at"),
        Index("ix_challenges_type", "ceremony_type"),
    )
