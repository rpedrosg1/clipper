"""Detected moments (Phase 4): list them and play the footage copied out of the buffer."""

import uuid
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.deps import get_session
from app.models import DetectedEvent, Streamer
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


@router.get("/moments", response_model=list[MomentOut])
def list_moments(
    streamer_id: uuid.UUID | None = None,
    platform: str | None = None,
    sort: Literal["recent", "engagement"] = "recent",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    session: Session = Depends(get_session),
):
    q = select(DetectedEvent, Streamer).join(Streamer, DetectedEvent.streamer_id == Streamer.id)
    if streamer_id:
        q = q.where(DetectedEvent.streamer_id == streamer_id)
    if platform:
        q = q.where(DetectedEvent.platform == platform)
    order = DetectedEvent.engagement.desc() if sort == "engagement" else DetectedEvent.event_at.desc()
    q = q.order_by(order, DetectedEvent.event_at.desc()).limit(limit).offset(offset)
    return [
        MomentOut(
            id=e.id, streamer_id=e.streamer_id, username=st.display_name or st.username, platform=e.platform,
            livestream_id=e.livestream_id, event_at=e.event_at, window_start=e.window_start,
            window_end=e.window_end, event_type=e.event_type, signals=e.signals, confidence=e.confidence,
            engagement=e.engagement, status=e.status, error=e.error, has_footage=bool(e.footage_path),
        )
        for e, st in session.execute(q).all()
    ]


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
