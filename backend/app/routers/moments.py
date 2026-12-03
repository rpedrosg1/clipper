"""Detected moments (Phase 4): list them and play the footage copied out of the buffer."""

import uuid
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.deps import audit, get_session
from app.models import Clip, DetectedEvent, Streamer, Topic, utcnow, video_lost
from app.security import CurrentUser

router = APIRouter(prefix="/api", tags=["moments"], dependencies=[CurrentUser])


class MomentOut(BaseModel):
    id: uuid.UUID
    streamer_id: uuid.UUID
    username: str
    platform: str
    livestream_id: uuid.UUID | None
    event_at: datetime
    window_start: datetime
    window_end: datetime
    event_type: str
    signals: dict
    confidence: float
    engagement: float
    status: str
    error: str | None
    has_footage: bool
    rating: str | None
    rating_note: str | None
    rating_reason: str | None
    category_id: str | None
    category_name: str | None
    topic_followed: bool  # the category is one of the followed topics
    discovered_via: str | None  # topic that brought this streamer in
    clip_id: uuid.UUID | None
    clip_status: str | None


RATING_REASONS = [  # why a moment was bad: tells which signal misled the detector
    {"id": "nothing", "label": "Não aconteceu nada"},
    {"id": "just_talk", "label": "Só conversa"},
    {"id": "noise", "label": "Barulho sem piada"},  # music, alerts, game sounds
    {"id": "bad_cut", "label": "Bom, mas mal cortado"},
    {"id": "repeated", "label": "Repetido"},
    {"id": "other", "label": "Outro"},
]
Reason = Literal["nothing", "just_talk", "noise", "bad_cut", "repeated", "other"]


class RatingIn(BaseModel):
    rating: Literal["good", "bad"] | None
    note: str | None = Field(default=None, max_length=300)
    reason: Reason | None = None  # only kept with a bad rating


def _followed(session: Session) -> set[str]:
    return set(session.scalars(select(Topic.category_id)))


def _clips(session: Session, event_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[uuid.UUID, str]]:
    rows = session.execute(select(Clip.event_id, Clip.id, Clip.status).where(Clip.event_id.in_(event_ids)))
    return {event_id: (clip_id, status) for event_id, clip_id, status in rows}


def _out(e: DetectedEvent, st: Streamer, followed: set[str], clips: dict) -> MomentOut:
    clip_id, clip_status = clips.get(e.id, (None, None))
    return MomentOut(
        id=e.id, streamer_id=e.streamer_id, username=st.display_name or st.username, platform=e.platform,
        livestream_id=e.livestream_id, event_at=e.event_at, window_start=e.window_start,
        window_end=e.window_end, event_type=e.event_type, signals=e.signals, confidence=e.confidence,
        engagement=e.engagement, status=e.status, error=e.error, has_footage=bool(e.footage_path),
        rating=e.rating, rating_note=e.rating_note, rating_reason=e.rating_reason, category_id=e.category_id, category_name=e.category_name,
        topic_followed=e.category_id in followed, discovered_via=st.discovered_via,
        clip_id=clip_id, clip_status=clip_status,
    )


@router.get("/moments", response_model=list[MomentOut])
def list_moments(
    streamer_id: uuid.UUID | None = None,
    livestream_id: uuid.UUID | None = None,
    platform: str | None = None,
    sort: Literal["recent", "engagement"] = "recent",
    rating: Literal["good", "bad", "unrated"] | None = None,
    category: str | None = Query(None, max_length=64),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    session: Session = Depends(get_session),
):
    q = select(DetectedEvent, Streamer).join(Streamer, DetectedEvent.streamer_id == Streamer.id)
    if streamer_id:
        q = q.where(DetectedEvent.streamer_id == streamer_id)
    if livestream_id:
        q = q.where(DetectedEvent.livestream_id == livestream_id)
    if platform:
        q = q.where(DetectedEvent.platform == platform)
    if category:
        q = q.where(DetectedEvent.category_id == category)
    if rating == "unrated":
        q = q.where(DetectedEvent.rating.is_(None), ~video_lost())
    elif rating:
        q = q.where(DetectedEvent.rating == rating)
    order = DetectedEvent.engagement.desc() if sort == "engagement" else DetectedEvent.event_at.desc()
    q = q.order_by(order, DetectedEvent.event_at.desc()).limit(limit).offset(offset)
    followed = _followed(session)
    rows = session.execute(q).all()
    clips = _clips(session, [e.id for e, _ in rows])
    return [_out(e, st, followed, clips) for e, st in rows]


@router.get("/moments/rating-reasons")
def rating_reasons():
    return RATING_REASONS


@router.get("/moments/categories")
def moment_categories(session: Session = Depends(get_session)):
    """Games/categories that have moments, for the filter (most moments first)."""
    followed = _followed(session)
    rows = session.execute(
        select(DetectedEvent.category_id, func.max(DetectedEvent.category_name), func.count())
        .where(DetectedEvent.category_id.is_not(None))
        .group_by(DetectedEvent.category_id)
        .order_by(func.count().desc(), func.max(DetectedEvent.category_name))
    ).all()
    return [{"id": cid, "name": name, "count": n, "followed": cid in followed} for cid, name, n in rows]


@router.get("/moments/summary")
def moments_summary(session: Session = Depends(get_session)):
    """How detection is doing according to the user's ratings (for calibration)."""
    def avg(rating):
        v = session.scalar(select(func.avg(DetectedEvent.engagement)).where(DetectedEvent.rating == rating))
        return round(float(v), 3) if v is not None else None

    counts = dict(session.execute(select(DetectedEvent.rating, func.count()).group_by(DetectedEvent.rating)).all())
    total = sum(counts.values())
    no_video = session.scalar(select(func.count()).select_from(DetectedEvent).where(
        DetectedEvent.rating.is_(None), video_lost())) or 0
    return {
        "total": total, "good": counts.get("good", 0), "bad": counts.get("bad", 0),
        "unrated": counts.get(None, 0) - no_video, "unrated_no_video": no_video,
        # 👍 that can still become a clip: the video is there and there is no clip yet (a failed one can be retried)
        "good_to_clip": session.scalar(select(func.count()).select_from(DetectedEvent).where(
            DetectedEvent.rating == "good", DetectedEvent.footage_path.is_not(None),
            DetectedEvent.id.not_in(select(Clip.event_id).where(Clip.status != "FAILED")))) or 0,
        "avg_engagement_good": avg("good"), "avg_engagement_bad": avg("bad"),
    }


@router.patch("/moments/{moment_id}", response_model=MomentOut)
def rate_moment(moment_id: uuid.UUID, body: RatingIn, session: Session = Depends(get_session),
                user: str = CurrentUser):
    e = session.get(DetectedEvent, moment_id)
    if e is None:
        raise HTTPException(404, "Momento não encontrado")
    e.rating = body.rating
    e.rating_note = body.note if body.rating else None
    e.rating_reason = body.reason if body.rating == "bad" else None
    e.rated_at = utcnow() if body.rating else None
    audit(session, user, "moment.rated", "detected_event", e.id,
          {"rating": body.rating, "reason": e.rating_reason, "engagement": e.engagement, "type": e.event_type})
    session.commit()
    return _out(e, session.get(Streamer, e.streamer_id), _followed(session), _clips(session, [e.id]))


@router.get("/moments/{moment_id}/footage")
def moment_footage(moment_id: uuid.UUID, request: Request, session: Session = Depends(get_session)):
    e = session.get(DetectedEvent, moment_id)
    if e is None or not e.footage_path:
        raise HTTPException(404, "Sem vídeo para este momento")
    media = Path(request.app.state.settings.media_dir).resolve()
    path = Path(e.footage_path).resolve()
    # Only ever serve files from the media folder, whatever the database says.
    if not path.is_relative_to(media) or not path.is_file():
        raise HTTPException(404, "Sem vídeo para este momento")
    return FileResponse(path, media_type="video/mp4", filename=f"momento-{moment_id}.mp4")
