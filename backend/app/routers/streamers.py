import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.clips.storage import remove_streamer_clips
from app.recording.pause import load_pause, save_pause
from app.routers.clips import FacecamIn
from app.deps import audit, get_session
from app.models import (
    AuditLog,
    Clip,
    DetectedEvent,
    Livestream,
    PermissionStatus,
    Publication,
    Recording,
    Streamer,
    SystemConfiguration,
    utcnow,
)
from app.platforms.simulated import PLATFORM_KEY, sim_key
from app.schemas import (
    AuditOut,
    LivestreamOut,
    SimLive,
    SimMode,
    StreamerCreate,
    StreamerOut,
    StreamerUpdate,
)
from app.security import CurrentUser
from app.services.streams import end_stream

router = APIRouter(prefix="/api", tags=["streamers"], dependencies=[CurrentUser])

URL_TEMPLATES = {
    "twitch": "https://twitch.tv/{u}",
    "youtube": "https://www.youtube.com/@{u}",
    "kick": "https://kick.com/{u}",
}


def stream_url(platform: str, username: str, dashboard_url: str) -> str:
    if platform == "simulated":
        return f"{dashboard_url.rstrip('/')}/simulated/{username}"
    return URL_TEMPLATES[platform].format(u=username)


def to_out(request: Request, st: Streamer) -> StreamerOut:
    out = StreamerOut.model_validate(st)
    adapter = request.app.state.adapters.get(st.platform)
    out.monitoring_supported = bool(adapter and adapter.capabilities.monitoring)
    return out


def get_or_404(session: Session, streamer_id: uuid.UUID) -> Streamer:
    st = session.get(Streamer, streamer_id)
    if st is None:
        raise HTTPException(404, "Streamer não encontrado")
    return st


@router.get("/streamers", response_model=list[StreamerOut])
def list_streamers(
    request: Request,
    platform: str | None = None,
    live: bool | None = None,
    session: Session = Depends(get_session),
):
    q = select(Streamer).order_by(Streamer.is_live.desc(), Streamer.username)
    if platform:
        q = q.where(Streamer.platform == platform)
    if live is not None:
        q = q.where(Streamer.is_live.is_(live))
    streamers = session.scalars(q).all()

    # open livestream per streamer: viewers now + recording state
    open_rows = session.execute(
        select(Livestream.streamer_id, Livestream.current_viewers, Livestream.peak_viewers, Recording.status)
        .outerjoin(Recording, Recording.livestream_id == Livestream.id)
        .where(Livestream.ended_at.is_(None))
    ).all()
    live_info = {sid: (cur if cur is not None else peak, rec) for sid, cur, peak, rec in open_rows}
    counts: dict = {}
    for sid, rating, n in session.execute(
        select(DetectedEvent.streamer_id, DetectedEvent.rating, func.count()).group_by(
            DetectedEvent.streamer_id, DetectedEvent.rating)
    ).all():
        c = counts.setdefault(sid, {"total": 0, "good": 0, "bad": 0})
        c["total"] += n
        if rating in ("good", "bad"):
            c[rating] += n

    out = []
    for st in streamers:
        o = to_out(request, st)
        o.current_viewers, o.recording_status = live_info.get(st.id, (None, None))
        o.moments = counts.get(st.id, {"total": 0, "good": 0, "bad": 0})
        out.append(o)
    return out


@router.post("/streamers", response_model=StreamerOut, status_code=201)
def create_streamer(
    body: StreamerCreate, request: Request, session: Session = Depends(get_session), user: str = CurrentUser
):
    if body.platform == "simulated" and not request.app.state.settings.simulation_enabled:
        raise HTTPException(422, "A plataforma simulada só está disponível com SIMULATION_ENABLED=true")
    st = Streamer(
        platform=body.platform,
        username=body.username,
        display_name=body.display_name,
        platform_user_id=body.platform_user_id,
        stream_url=stream_url(body.platform, body.username, request.app.state.settings.dashboard_url),
    )
    session.add(st)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "Este streamer já existe nessa plataforma")
    audit(session, user, "streamer.created", "streamer", st.id,
          {"platform": st.platform, "username": st.username})
    session.commit()
    return to_out(request, st)


@router.get("/streamers/{streamer_id}", response_model=StreamerOut)
def get_streamer(streamer_id: uuid.UUID, request: Request, session: Session = Depends(get_session)):
    return to_out(request, get_or_404(session, streamer_id))


@router.patch("/streamers/{streamer_id}", response_model=StreamerOut)
def update_streamer(
    streamer_id: uuid.UUID,
    body: StreamerUpdate,
    request: Request,
    session: Session = Depends(get_session),
    user: str = CurrentUser,
):
    st = get_or_404(session, streamer_id)
    changes = body.model_dump(exclude_unset=True)

    permission = changes.get("permission_status", st.permission_status)
    recording = changes.get("recording_enabled", st.recording_enabled)
    if changes.get("recording_enabled") and permission != PermissionStatus.GRANTED.value:
        raise HTTPException(
            422, "Só é possível gravar streamers com permissão concedida (permission_status = GRANTED)"
        )
    if permission != PermissionStatus.GRANTED.value:
        recording = False
    changes["recording_enabled"] = recording
    changes["permission_status"] = permission

    before = {k: getattr(st, k) for k in changes}
    for key, value in changes.items():
        setattr(st, key, value)

    if changes.get("monitoring_enabled") is False and st.is_live:
        end_stream(session, st, utcnow(), "monitoring_disabled", actor=user)

    diff = {k: {"from": before[k], "to": v} for k, v in changes.items() if before[k] != v}
    if diff:
        audit(session, user, "streamer.updated", "streamer", st.id, diff)
    session.commit()
    return to_out(request, st)


@router.delete("/streamers/{streamer_id}", status_code=204)
def delete_streamer(
    streamer_id: uuid.UUID, request: Request, session: Session = Depends(get_session), user: str = CurrentUser
):
    st = get_or_404(session, streamer_id)
    sent = session.scalar(select(func.count()).select_from(Publication).join(Clip, Publication.clip_id == Clip.id).where(
        Clip.streamer_id == st.id, Publication.status != "FAILED"))
    if sent:
        raise HTTPException(409, "Este streamer tem clips publicados: removê-lo apagava-os do Clipper e perdia-se o "
                                 "registo. Desliga a monitorização em vez de o remover.")
    audit(session, user, "streamer.deleted", "streamer", st.id,
          {"platform": st.platform, "username": st.username})
    remove_streamer_clips(session, request.app.state.settings.media_dir, st.id)
    session.delete(st)
    session.commit()


# ------------------------------------------------------------- livestreams
def _livestream_out(live: Livestream, now: datetime) -> LivestreamOut:
    end = live.ended_at or now
    return LivestreamOut(
        id=live.id,
        streamer_id=live.streamer_id,
        username=live.streamer.username,
        platform=live.streamer.platform,
        title=live.title,
        peak_viewers=live.peak_viewers,
        started_at=live.started_at,
        ended_at=live.ended_at,
        ended_reason=live.ended_reason,
        duration_seconds=max(0, int((end - live.started_at).total_seconds())),
        recording_status=live.recording.status if live.recording else None,
        recording_error=live.recording.error if live.recording else None,
    )


@router.get("/livestreams", response_model=list[LivestreamOut])
def list_livestreams(
    active: bool | None = None,
    streamer_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    session: Session = Depends(get_session),
):
    q = select(Livestream).order_by(Livestream.started_at.desc()).limit(limit).offset(offset)
    if active is True:
        q = q.where(Livestream.ended_at.is_(None))
    elif active is False:
        q = q.where(Livestream.ended_at.is_not(None))
    if streamer_id:
        q = q.where(Livestream.streamer_id == streamer_id)
    now = utcnow()
    lives = session.scalars(q).all()
    per_live = dict(session.execute(
        select(DetectedEvent.livestream_id, func.count())
        .where(DetectedEvent.livestream_id.in_([lv.id for lv in lives]))
        .group_by(DetectedEvent.livestream_id)
    ).all()) if lives else {}
    out = []
    for live in lives:
        o = _livestream_out(live, now)
        o.moments = per_live.get(live.id, 0)
        out.append(o)
    return out


@router.get("/streamers/{streamer_id}/livestreams", response_model=list[LivestreamOut])
def streamer_livestreams(streamer_id: uuid.UUID, session: Session = Depends(get_session)):
    get_or_404(session, streamer_id)
    return list_livestreams(active=None, streamer_id=streamer_id, limit=50, offset=0, session=session)


# ---------------------------------------------------------------- audit
class PauseIn(BaseModel):
    paused: bool


@router.put("/streamers/{streamer_id}/facecam")
def set_streamer_facecam(streamer_id: uuid.UUID, body: FacecamIn, session: Session = Depends(get_session),
                         user: str = CurrentUser):
    """Default facecam box for this streamer's next clips (None: no default)."""
    st = get_or_404(session, streamer_id)
    st.facecam_box = body.box.model_dump() if body.box else None
    audit(session, user, "streamer.facecam_set", "streamer", st.id, {"username": st.username})
    session.commit()
    return {"facecam_box": st.facecam_box}


@router.get("/recording/pause")
def recording_pause(session: Session = Depends(get_session)):
    return load_pause(session)


@router.put("/recording/pause")
def set_recording_pause(body: PauseIn, session: Session = Depends(get_session), user: str = CurrentUser):
    """Stops or resumes every recording at once; each streamer's own settings stay as they are."""
    value = save_pause(session, body.paused, utcnow())
    audit(session, user, "recording.paused" if body.paused else "recording.resumed")
    session.commit()
    return value


@router.get("/audit", response_model=list[AuditOut])
def list_audit(limit: int = Query(30, ge=1, le=200), session: Session = Depends(get_session)):
    return list(session.scalars(select(AuditLog).order_by(AuditLog.at.desc()).limit(limit)))


# ------------------------------------------------------------ simulation
def _require_simulation(request: Request) -> None:
    if not request.app.state.settings.simulation_enabled:
        raise HTTPException(404, "Simulação desativada (SIMULATION_ENABLED=false)")


def _put_config(session: Session, key: str, value: dict) -> None:
    row = session.get(SystemConfiguration, key)
    if row is None:
        session.add(SystemConfiguration(key=key, value=value))
    else:
        row.value = value


@router.post("/simulation/{streamer_id}/live")
def simulate_live(
    streamer_id: uuid.UUID,
    body: SimLive,
    request: Request,
    session: Session = Depends(get_session),
    user: str = CurrentUser,
):
    _require_simulation(request)
    st = get_or_404(session, streamer_id)
    if st.platform != "simulated":
        raise HTTPException(400, "A simulação só se aplica a streamers da plataforma 'simulated'")
    value = {"live": body.live}
    if body.live:
        value.update(
            title=body.title or "Direto simulado",
            viewers=body.viewers,
            stream_id=str(uuid.uuid4()),
            started_at=utcnow().isoformat(),
        )
    _put_config(session, sim_key(st.id), value)
    audit(session, user, "simulation.set", "streamer", st.id, {"live": body.live})
    session.commit()
    return {"ok": True, "live": body.live}


@router.post("/simulation/platform-mode")
def simulate_platform_mode(
    body: SimMode, request: Request, session: Session = Depends(get_session), user: str = CurrentUser
):
    _require_simulation(request)
    _put_config(session, PLATFORM_KEY, {"mode": body.mode})
    audit(session, user, "simulation.platform_mode", details={"mode": body.mode})
    session.commit()
    return {"ok": True, "mode": body.mode}
