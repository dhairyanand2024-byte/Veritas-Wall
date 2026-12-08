"""Pydantic request/response schemas.

Public response schemas deliberately exclude: blind_uid, credential ids,
public keys, embeddings, and exact content creation timestamps.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from .constants import DEPARTMENTS, ROLES, SORT_OPTIONS, TOPICS


# --------------------------------------------------------------------------- #
# Auth
# --------------------------------------------------------------------------- #
class RegisterOptionsRequest(BaseModel):
    role: Literal["student", "staff", "professor"]
    invite_code: str = Field(min_length=4, max_length=128)


class WebAuthnAttestationResponse(BaseModel):
    clientDataJSON: str = Field(min_length=8, max_length=4096)
    attestationObject: str = Field(min_length=8, max_length=16384)
    transports: list[str] | None = None


class CeremonyRef(BaseModel):
    """Reference to the single-use server-side ceremony record."""

    ceremony_id: str = Field(min_length=8, max_length=64)


class RegisterOptionsOut(BaseModel):
    ceremony_id: str
    publicKey: dict[str, Any]


class RegisterVerifyRequest(CeremonyRef):
    id: str = Field(min_length=1, max_length=512)
    rawId: str | None = Field(default=None, max_length=1024)
    type: str | None = None
    response: WebAuthnAttestationResponse
    clientExtensionResults: dict[str, Any] | None = None


class AuthenticationAssertionResponse(BaseModel):
    clientDataJSON: str = Field(min_length=8, max_length=4096)
    authenticatorData: str = Field(min_length=8, max_length=4096)
    signature: str = Field(min_length=8, max_length=8192)
    userHandle: str | None = None


class LoginVerifyRequest(CeremonyRef):
    id: str = Field(min_length=1, max_length=512)
    rawId: str | None = Field(default=None, max_length=1024)
    type: str | None = None
    response: AuthenticationAssertionResponse
    clientExtensionResults: dict[str, Any] | None = None


class SessionOut(BaseModel):
    authenticated: bool
    blind_uid_short: str | None = None


# --------------------------------------------------------------------------- #
# Posts
# --------------------------------------------------------------------------- #
class PostCreate(BaseModel):
    department: str
    topic: str
    title: str = Field(min_length=1, max_length=140)
    body: str = Field(min_length=1, max_length=6000)
    what_should_change: str | None = Field(default=None, max_length=2000)

    @field_validator("department")
    @classmethod
    def _dept_allowed(cls, v: str) -> str:
        if v not in DEPARTMENTS:
            raise ValueError("Unknown department")
        return v

    @field_validator("topic")
    @classmethod
    def _topic_allowed(cls, v: str) -> str:
        if v not in TOPICS:
            raise ValueError("Unknown topic")
        return v

    @field_validator("title", "body")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Must not be empty")
        return v

    @field_validator("what_should_change")
    @classmethod
    def _optional_not_blank(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        return v or None


class ReactionState(BaseModel):
    stars: int | None = None
    me_too: bool = False
    helpful: bool = False


class ReactionUpdate(BaseModel):
    """Partial update: only keys present in the payload are changed."""

    stars: int | None = Field(default=None, ge=1, le=5)
    me_too: StrictBool | None = None
    helpful: StrictBool | None = None

    model_config = ConfigDict(extra="forbid")

    @field_validator("stars", mode="before")
    @classmethod
    def _stars_range(cls, v: Any) -> Any:
        if v is None:
            return None
        if isinstance(v, bool) or not isinstance(v, int):
            raise ValueError("stars must be an integer between 1 and 5 or null")
        if not 1 <= v <= 5:
            raise ValueError("stars must be between 1 and 5")
        return v


class PostStats(BaseModel):
    avg_stars: float | None = None
    star_count: int = 0
    star_distribution: dict[str, int] = Field(default_factory=dict)
    me_too_count: int = 0
    helpful_count: int = 0


class PostListItem(BaseModel):
    id: str
    title: str
    excerpt: str
    department: str
    topic: str
    created_date: date
    avg_stars: float | None = None
    star_count: int = 0
    star_distribution: dict[str, int] = Field(default_factory=dict)
    me_too_count: int = 0
    helpful_count: int = 0
    is_mine: bool = False
    my_reaction: ReactionState | None = None


class FeedPage(BaseModel):
    items: list[PostListItem]
    page: int
    page_size: int
    total: int
    total_pages: int
    sort: str


class PostDetail(BaseModel):
    id: str
    title: str
    body: str
    what_should_change: str | None = None
    department: str
    topic: str
    created_date: date
    avg_stars: float | None = None
    star_count: int = 0
    star_distribution: dict[str, int] = Field(default_factory=dict)
    me_too_count: int = 0
    helpful_count: int = 0
    is_mine: bool = False
    my_reaction: ReactionState | None = None


class ReactionOut(BaseModel):
    post_id: str
    my_reaction: ReactionState
    avg_stars: float | None = None
    star_count: int = 0
    star_distribution: dict[str, int] = Field(default_factory=dict)
    me_too_count: int = 0
    helpful_count: int = 0


class RelatedItem(BaseModel):
    id: str
    title: str
    excerpt: str
    department: str
    topic: str
    created_date: date
    similarity: float | None = None


class RelatedOut(BaseModel):
    items: list[RelatedItem]


class DeleteOut(BaseModel):
    deleted: bool = True


class HealthOut(BaseModel):
    status: str
    version: str
    guard: dict[str, Any]
    embeddings: dict[str, Any]
