"""Posts API: feed, detail, create, delete, related lessons.

Privacy invariants enforced here:
- Responses never contain blind_uid, credential ids, public keys, embeddings
  or exact creation timestamps (date only).
- Ownership (is_mine) is computed server-side from the verified session.
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import get_settings
from .constants import (
    DEPARTMENTS,
    EXCERPT_LEN,
    MIN_STARS_FOR_ATTENTION,
    RELATED_TOP_K,
    SORT_OPTIONS,
    TOPICS,
)
from .db import get_db
from .embeddings import embed_text, rank_related
from .guard import guard, guard_rejection_http_exception
from .models import Post, Reaction, User
from .rate_limits import client_identity, limiter
from .schemas import (
    DeleteOut,
    FeedPage,
    PostCreate,
    PostDetail,
    PostListItem,
    ReactionState,
    RelatedItem,
    RelatedOut,
)
from .sessions import get_current_user

router = APIRouter(prefix="/api/posts", tags=["posts"])

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_text(value: str) -> str:
    """Plain-text hygiene: NFC-normalize, drop control chars, tidy whitespace."""
    import unicodedata

    value = unicodedata.normalize("NFC", value)
    value = _CONTROL_CHARS.sub("", value)
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = re.sub(r"\n{4,}", "\n\n\n", value)
    return value.strip()


# --------------------------------------------------------------------------- #
# Statistics helpers (shared with the reactions router)
# --------------------------------------------------------------------------- #
def compute_stats(db: Session, post_ids: list[str]) -> dict[str, dict]:
    """Aggregate reaction statistics for a set of posts in one query."""
    stats: dict[str, dict] = {
        pid: {
            "avg_stars": None,
            "star_count": 0,
            "star_distribution": {str(i): 0 for i in range(1, 6)},
            "me_too_count": 0,
            "helpful_count": 0,
        }
        for pid in post_ids
    }
    if not post_ids:
        return stats

    star_counts = [
        func.count(case((Reaction.stars == i, 1), else_=None)).label(f"s{i}")
        for i in range(1, 6)
    ]
    stmt = (
        select(
            Reaction.post_id,
            func.count(Reaction.id).label("rows"),
            func.count(case((Reaction.stars.isnot(None), 1))).label("star_count"),
            func.avg(Reaction.stars).label("avg_stars"),
            func.count(case((Reaction.me_too.is_(True), 1))).label("me_too_count"),
            func.count(case((Reaction.helpful.is_(True), 1))).label("helpful_count"),
            *star_counts,
        )
        .where(Reaction.post_id.in_(post_ids))
        .group_by(Reaction.post_id)
    )
    for row in db.execute(stmt).all():
        pid = row.post_id
        entry = stats.setdefault(
            pid,
            {
                "avg_stars": None,
                "star_count": 0,
                "star_distribution": {str(i): 0 for i in range(1, 6)},
                "me_too_count": 0,
                "helpful_count": 0,
            },
        )
        star_count = int(row.star_count or 0)
        entry["star_count"] = star_count
        entry["avg_stars"] = round(float(row.avg_stars), 2) if star_count else None
        entry["me_too_count"] = int(row.me_too_count or 0)
        entry["helpful_count"] = int(row.helpful_count or 0)
        if star_count:
            entry["star_distribution"] = {
                str(i): int(getattr(row, f"s{i}") or 0) for i in range(1, 6)
            }
    return stats


def my_reactions(db: Session, post_ids: list[str], blind_uid: str | None) -> dict[str, Reaction]:
    if not blind_uid or not post_ids:
        return {}
    rows = (
        db.execute(
            select(Reaction).where(
                Reaction.post_id.in_(post_ids), Reaction.blind_uid == blind_uid
            )
        )
        .scalars()
        .all()
    )
    return {r.post_id: r for r in rows}


def _reaction_state(row: Reaction | None) -> ReactionState | None:
    if row is None:
        return None
    return ReactionState(stars=row.stars, me_too=bool(row.me_too), helpful=bool(row.helpful))


def excerpt_of(body: str, limit: int = EXCERPT_LEN) -> str:
    text = " ".join(body.split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _item(
    post: Post,
    stats: dict,
    mine: bool,
    my_reaction: ReactionState | None,
) -> PostListItem:
    return PostListItem(
        id=post.id,
        title=post.title,
        excerpt=excerpt_of(post.body),
        department=post.department,
        topic=post.topic,
        created_date=post.created_date,
        avg_stars=stats["avg_stars"],
        star_count=stats["star_count"],
        star_distribution=stats["star_distribution"],
        me_too_count=stats["me_too_count"],
        helpful_count=stats["helpful_count"],
        is_mine=mine,
        my_reaction=my_reaction,
    )


def _get_post_or_404(db: Session, post_id: str) -> Post:
    post = db.get(Post, post_id)
    if post is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Post not found."})
    return post


# --------------------------------------------------------------------------- #
# Feed
# --------------------------------------------------------------------------- #
def _order_by_sort(sort: str):
    """Deterministic ordering for every sort option.

    Every option ends with (created_date DESC, id DESC) so pagination is stable
    and exact creation times are never needed or exposed.
    """
    tiebreak = (Post.created_date.desc(), Post.id.desc())

    if sort == "newest":
        return tiebreak

    if sort == "attention":
        star_cnt = (
            select(func.count(Reaction.id))
            .where(Reaction.post_id == Post.id, Reaction.stars.isnot(None))
            .scalar_subquery()
        )
        star_avg = (
            select(func.avg(Reaction.stars))
            .where(Reaction.post_id == Post.id)
            .scalar_subquery()
        )
        eligible = case((star_cnt >= MIN_STARS_FOR_ATTENTION, 0), else_=1)
        return (
            eligible.asc(),
            star_avg.desc(),
            star_cnt.desc(),
            *tiebreak,
        )

    if sort == "metoo":
        me_too_cnt = (
            select(func.count(Reaction.id))
            .where(Reaction.post_id == Post.id, Reaction.me_too.is_(True))
            .scalar_subquery()
        )
        return (me_too_cnt.desc(), *tiebreak)

    if sort == "helpful":
        helpful_cnt = (
            select(func.count(Reaction.id))
            .where(Reaction.post_id == Post.id, Reaction.helpful.is_(True))
            .scalar_subquery()
        )
        return (helpful_cnt.desc(), *tiebreak)

    raise HTTPException(
        status_code=422,
        detail={"code": "invalid_sort", "message": "Unknown sort option."},
    )


@router.get("", response_model=FeedPage)
def list_posts(
    request: Request,
    dept: str | None = Query(default=None),
    topic: str | None = Query(default=None),
    sort: str = Query(default="newest"),
    page: int = Query(default=1, ge=1, le=10_000),
    page_size: int | None = Query(default=None, ge=1),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    if sort not in SORT_OPTIONS:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_sort", "message": "Unknown sort option."},
        )
    if dept is not None and dept not in DEPARTMENTS:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_department", "message": "Unknown department."},
        )
    if topic is not None and topic not in TOPICS:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_topic", "message": "Unknown topic."},
        )
    page_size = page_size or settings.default_page_size
    page_size = min(page_size, settings.max_page_size)

    filters = []
    if dept:
        filters.append(Post.department == dept)
    if topic:
        filters.append(Post.topic == topic)

    total = int(
        db.execute(select(func.count(Post.id)).where(*filters)).scalar_one()
    )
    total_pages = max(1, -(-total // page_size)) if total else 0

    stmt = (
        select(Post)
        .where(*filters)
        .order_by(*_order_by_sort(sort))
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    posts = list(db.execute(stmt).scalars().all())

    user = get_current_user(request, db)
    blind_uid = user.blind_uid if user else None
    ids = [p.id for p in posts]
    stats = compute_stats(db, ids)
    reactions = my_reactions(db, ids, blind_uid)

    items = [
        _item(
            post,
            stats.get(post.id, {}),
            mine=bool(user and post.blind_uid == user.blind_uid),
            my_reaction=_reaction_state(reactions.get(post.id)),
        )
        for post in posts
    ]
    return FeedPage(
        items=items,
        page=page,
        page_size=page_size,
        total=total,
        total_pages=total_pages,
        sort=sort,
    )


# --------------------------------------------------------------------------- #
# Detail
# --------------------------------------------------------------------------- #
@router.get("/{post_id}", response_model=PostDetail)
def get_post(post_id: str, request: Request, db: Session = Depends(get_db)):
    if len(post_id) > 36:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Post not found."})
    post = _get_post_or_404(db, post_id)

    user = get_current_user(request, db)
    stats = compute_stats(db, [post.id]).get(post.id, {})
    reaction = my_reactions(db, [post.id], user.blind_uid if user else None).get(post.id)

    return PostDetail(
        id=post.id,
        title=post.title,
        body=post.body,
        what_should_change=post.what_should_change,
        department=post.department,
        topic=post.topic,
        created_date=post.created_date,
        avg_stars=stats.get("avg_stars"),
        star_count=stats.get("star_count", 0),
        star_distribution=stats.get("star_distribution", {}),
        me_too_count=stats.get("me_too_count", 0),
        helpful_count=stats.get("helpful_count", 0),
        is_mine=bool(user and post.blind_uid == user.blind_uid),
        my_reaction=_reaction_state(reaction),
    )


# --------------------------------------------------------------------------- #
# Create
# --------------------------------------------------------------------------- #
@router.post("", response_model=PostDetail, status_code=201)
def create_post(
    payload: PostCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    settings = get_settings()
    user = get_current_user(request, db)
    if user is None:
        raise HTTPException(
            status_code=401,
            detail={"code": "unauthenticated", "message": "Sign in with your passkey to post."},
        )

    limiter.check(
        f"post_create:{client_identity(request)}",
        *_bucket("post_create"),
    )
    limiter.check(f"post_create:uid:{user.blind_uid}", *_bucket("post_create"))

    title = clean_text(payload.title)
    body = clean_text(payload.body)
    change = clean_text(payload.what_should_change) if payload.what_should_change else None

    if not title or not body:
        raise HTTPException(
            status_code=422,
            detail={"code": "validation_error", "message": "Title and body are required."},
        )

    # ML-assisted privacy / harassment screening (regex layer always runs).
    verdict = guard.scan(title, body, change)
    if not verdict.allowed:
        raise guard_rejection_http_exception(verdict)

    embedding_blob = embed_text(title, body, change)

    post = Post(
        id=str(uuid.uuid4()),
        blind_uid=user.blind_uid,
        department=payload.department,
        topic=payload.topic,
        title=title,
        body=body,
        what_should_change=change,
        created_date=datetime.now(timezone.utc).date(),
        embedding=embedding_blob,
    )
    db.add(post)
    try:
        db.commit()
    except IntegrityError:  # pragma: no cover - defensive
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail={"code": "conflict", "message": "Could not save the post."},
        )
    db.refresh(post)

    stats = compute_stats(db, [post.id]).get(post.id, {})
    return PostDetail(
        id=post.id,
        title=post.title,
        body=post.body,
        what_should_change=post.what_should_change,
        department=post.department,
        topic=post.topic,
        created_date=post.created_date,
        avg_stars=stats.get("avg_stars"),
        star_count=stats.get("star_count", 0),
        star_distribution=stats.get("star_distribution", {}),
        me_too_count=0,
        helpful_count=0,
        is_mine=True,
        my_reaction=None,
    )


def _bucket(name: str):
    from .rate_limits import BUCKETS

    return BUCKETS[name]


# --------------------------------------------------------------------------- #
# Delete
# --------------------------------------------------------------------------- #
@router.delete("/{post_id}", response_model=DeleteOut)
def delete_post(post_id: str, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if user is None:
        raise HTTPException(
            status_code=401,
            detail={"code": "unauthenticated", "message": "Sign in with your passkey."},
        )
    if len(post_id) > 36:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Post not found."})
    post = db.get(Post, post_id)
    if post is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Post not found."})
    # Ownership comes from the verified session only — never from the request.
    if post.blind_uid != user.blind_uid:
        raise HTTPException(
            status_code=403,
            detail={"code": "forbidden", "message": "You can only delete your own posts."},
        )
    db.delete(post)  # reactions cascade via FK
    db.commit()
    return DeleteOut(deleted=True)


# --------------------------------------------------------------------------- #
# Related lessons
# --------------------------------------------------------------------------- #
@router.get("/{post_id}/related", response_model=RelatedOut)
def related_posts(post_id: str, db: Session = Depends(get_db)):
    settings = get_settings()
    if len(post_id) > 36:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Post not found."})
    post = db.get(Post, post_id)
    if post is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Post not found."})

    if post.embedding is None:
        return RelatedOut(items=[])

    rows = db.execute(
        select(Post.id, Post.embedding).where(
            Post.id != post.id, Post.embedding.is_not(None)
        )
    ).all()
    ranked = rank_related(
        post.embedding,
        [(rid, blob) for rid, blob in rows],
        threshold=settings.related_similarity_threshold,
        top_k=RELATED_TOP_K,
    )
    if not ranked:
        return RelatedOut(items=[])

    ranked_ids = [rid for rid, _ in ranked]
    score_by_id = dict(ranked)
    posts = {
        p.id: p
        for p in db.execute(select(Post).where(Post.id.in_(ranked_ids))).scalars()
    }
    items: list[RelatedItem] = []
    for rid in ranked_ids:
        p = posts.get(rid)
        if p is None:  # pragma: no cover - deleted between queries
            continue
        items.append(
            RelatedItem(
                id=p.id,
                title=p.title,
                excerpt=excerpt_of(p.body),
                department=p.department,
                topic=p.topic,
                created_date=p.created_date,
                similarity=round(score_by_id[rid], 4),
            )
        )
    return RelatedOut(items=items)
