"""Settings page: detection parameters editable without touching .env or restarting."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.detection.evaluate import evaluate
from app.detection.scoring import DetectorConfig
from app.models import DetectedEvent

from app.deps import audit, get_session
from app.security import CurrentUser
from app.settings_store import DetectionSettings, detection_defaults, load_detection, save_detection

router = APIRouter(prefix="/api/settings", tags=["settings"], dependencies=[CurrentUser])


@router.get("/detection")
def get_detection(request: Request, session: Session = Depends(get_session)):
    current = load_detection(session, request.app.state.settings)
    return {**current.model_dump(), "defaults": detection_defaults(request.app.state.settings).model_dump()}


@router.put("/detection")
def put_detection(body: DetectionSettings, request: Request, session: Session = Depends(get_session),
                  user: str = CurrentUser):
    before = load_detection(session, request.app.state.settings).model_dump()
    save_detection(session, body)
    audit(session, user, "settings.detection", details={"from": before, "to": body.model_dump()})
    session.commit()
    return {**body.model_dump(), "defaults": detection_defaults(request.app.state.settings).model_dump()}


def _scoring(settings) -> DetectorConfig:
    return DetectorConfig(audio_low_db=settings.detection_audio_low_db, audio_high_db=settings.detection_audio_high_db)


@router.post("/detection/evaluate")
def evaluate_detection(body: DetectionSettings, request: Request, session: Session = Depends(get_session)):
    """What these settings would do to the moments already rated, next to the saved ones. Saves nothing."""
    rows = [{"rating": r, "reason": why, "signals": sig} for r, why, sig in session.execute(
        select(DetectedEvent.rating, DetectedEvent.rating_reason, DetectedEvent.signals)
        .where(DetectedEvent.rating.is_not(None))).all()]
    cfg = _scoring(request.app.state.settings)
    current = load_detection(session, request.app.state.settings)
    return {
        "rated": len(rows),
        "proposed": evaluate(rows, body.weights.model_dump(), body.engagement_threshold, cfg),
        "current": evaluate(rows, current.weights.model_dump(), current.engagement_threshold, cfg),
    }
