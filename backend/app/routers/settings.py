"""Settings page: detection parameters editable without touching .env or restarting."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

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
