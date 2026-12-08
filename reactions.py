"""Reaction API: stars (1-5), Me too, Helpful — one row per user per post.

- Partial updates only touch provided signals (other signals preserved).
- Atomic upsert (INSERT ... ON CONFLICT DO UPDATE) prevents duplicate rows
  under concurrency.
- Voter identities (Blind_UIDs) are never returned.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from .db import get_db
from .models import Post, Reaction, User
from .posts import _reaction_state, compute_stats, my_reactions
from .rate_limits import BUCKETS, client_identity, limiter
from .schemas import ReactionOut, ReactionUpdate
from .sessions import get_current_user

router = APIRouter(prefix="/api/posts", tags=["reactions"])

_BOOL_FIELDS = ("me_too", "helpful")


def _require_auth(request: Request, db: Session) -> User:
    user = get_current_user(request, db)
    if user is None:
        raise HTTPException(
            status_code=401,
            detail={"code": "unauthenticated", "message": "Sign in with your passkey to react."},
        )
    return user


@router.put("/{post_id}/reaction", response_model=ReactionOut)
def put_reaction(
    post_id: str,
    payload: ReactionUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = _require_auth(request, db)

    limit, window = BUCKETS["reaction"]
    limiter.check(f"reaction:{client_identity(request)}", limit, window)
    limiter.check(f"reaction:uid:{user.blind_uid}", limit, window)

    if len(post_id) > 36:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Post not found."})
    post = db.get(Post, post_id)
    if post is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Post not found."})

    provided = set(payload.model_fields_set)
    if not provided:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "empty_reaction",
                "message": "Provide at least one of stars, me_too or helpful.",
            },
        )

    update_values: dict = {}
    if "stars" in provided:
        update_values["stars"] = payload.stars  # int 1-5 or explicit null (clear)
    for field in _BOOL_FIELDS:
        if field in provided:
            value = getattr(payload, field)
            if value is None:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "code": "validation_error",
                        "message": f"{field} must be true or false.",
                    },
                )
            update_values[field] = value

    values = {
        "post_id": post_id,
        "blind_uid": user.blind_uid,
        "stars": None,
        "me_too": False,
        "helpful": False,
        **update_values,
    }

    stmt = (
        sqlite_insert(Reaction)
        .values(**values)
        .on_conflict_do_update(
            index_elements=["post_id", "blind_uid"],
            set_={**update_values, "updated_at": Reaction.updated_at},
        )
    )
    try:
        db.execute(stmt)
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail={"code": "conflict", "message": "Could not save your reaction."},
        )

    row = db.execute(
        select(Reaction).where(
            Reaction.post_id == post_id, Reaction.blind_uid == user.blind_uid
        )
    ).scalar_one()

    stats = compute_stats(db, [post_id]).get(post_id, {})
    return ReactionOut(
        post_id=post_id,
        my_reaction=_reaction_state(row),
        avg_stars=stats.get("avg_stars"),
        star_count=stats.get("star_count", 0),
        star_distribution=stats.get("star_distribution", {}),
        me_too_count=stats.get("me_too_count", 0),
        helpful_count=stats.get("helpful_count", 0),
    )


@router.get("/{post_id}/my-reaction", response_model=ReactionOut)
def get_my_reaction(post_id: str, request: Request, db: Session = Depends(get_db)):
    user = _require_auth(request, db)
    if len(post_id) > 36:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Post not found."})
    if db.get(Post, post_id) is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Post not found."})
    row = my_reactions(db, [post_id], user.blind_uid).get(post_id)
    stats = compute_stats(db, [post_id]).get(post_id, {})
    return ReactionOut(
        post_id=post_id,
        my_reaction=_reaction_state(row)
        or ReactionState_default(),
        avg_stars=stats.get("avg_stars"),
        star_count=stats.get("star_count", 0),
        star_distribution=stats.get("star_distribution", {}),
        me_too_count=stats.get("me_too_count", 0),
        helpful_count=stats.get("helpful_count", 0),
    )


def ReactionState_default():
    from .schemas import ReactionState

    return ReactionState(stars=None, me_too=False, helpful=False)
