"""Publishing approved clips (M8): queued only when the user asks; the publisher service sends them.

Public videos are refused here: publishing publicly needs real authorization from each streamer (not the GRANTED
marked for private tests), which the app does not record yet.
"""

import uuid
from datetime import datetime, time as dt_time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.deps import audit, get_session
from app.models import Clip, ClipStatus, DetectedEvent, PermissionStatus, Publication, PublicationStatus, Streamer
from app.platforms.tiktok_oauth import TikTokAccounts
from app.platforms.youtube_oauth import YouTubeAccounts
from app.publishing.schedule import spaced_times
from app.publishing.youtube import DESCRIPTION_MAX_BYTES, TAGS_MAX, TITLE_MAX, tag_length
from app.security import CurrentUser

router = APIRouter(prefix="/api", tags=["publications"], dependencies=[CurrentUser])

PUBLISHABLE = {ClipStatus.APPROVED.value, ClipStatus.PUBLISHED.value}
SHORT_MAX_SECONDS = 180  # YouTube Help (answer 12779649): a Short is up to 3 minutes, square or vertical


def _no_angle_brackets(value: str) -> str:
    if "<" in value or ">" in value:
        raise ValueError("O YouTube não aceita < nem >")
    return value


class PublicationIn(BaseModel):
    platform: Literal["youtube", "tiktok"] = "youtube"
    account_id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    description: str = ""
    tags: list[str] = Field(default_factory=list, max_length=60)
    # "public" waits for real authorization from the streamers; TikTok drafts get their visibility in the TikTok app
    privacy: Literal["private", "unlisted"] | None = None
    scheduled_at: datetime | None = None  # agenda: not sent before this (None = as soon as possible)

    @field_validator("scheduled_at")
    @classmethod
    def _future(cls, v: datetime | None) -> datetime | None:
        return _check_future(v)

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        v = _no_angle_brackets(v.strip())
        if not v:
            raise ValueError("O título não pode ficar vazio")
        return v

    @field_validator("description")
    @classmethod
    def _description(cls, v: str) -> str:
        if len(v.encode()) > DESCRIPTION_MAX_BYTES:
            raise ValueError(f"A descrição passa de {DESCRIPTION_MAX_BYTES} bytes")
        return _no_angle_brackets(v)

    @field_validator("tags")
    @classmethod
    def _tags(cls, v: list[str]) -> list[str]:
        tags = [_no_angle_brackets(t.strip().lstrip("#")) for t in v if t.strip().lstrip("#")]
        if tag_length(tags) > TAGS_MAX:
            raise ValueError(f"As etiquetas passam de {TAGS_MAX} caracteres (contando como o YouTube)")
        return tags


def _check_future(v: datetime | None) -> datetime | None:
    if v is None:
        return None
    if v.tzinfo is None:
        raise ValueError("A hora tem de indicar o fuso horário")
    now = datetime.now(timezone.utc)
    if v < now - timedelta(minutes=1):
        raise ValueError("Essa hora já passou")
    if v > now + timedelta(days=366):
        raise ValueError("No máximo um ano à frente")
    return v


class PublicationOut(BaseModel):
    id: uuid.UUID
    clip_id: uuid.UUID
    platform: str
    account_id: str
    account_name: str | None
    title: str
    description: str
    tags: list[str]
    language: str | None
    privacy: str
    status: str
    attempts: int
    next_attempt_at: datetime | None
    scheduled_at: datetime | None
    url: str | None
    error: str | None
    created_at: datetime
    published_at: datetime | None

    model_config = {"from_attributes": True}


def _clip(session: Session, clip_id: uuid.UUID) -> Clip:
    clip = session.get(Clip, clip_id)
    if clip is None:
        raise HTTPException(404, "Clip não encontrado")
    return clip


def _publication(session: Session, pid: uuid.UUID) -> Publication:
    p = session.get(Publication, pid)
    if p is None:
        raise HTTPException(404, "Publicação não encontrada")
    return p


class PublicationRow(PublicationOut):
    """A publication with the clip it came from, for the list of everything sent."""

    username: str
    category_name: str | None
    clip_title: str | None


@router.get("/publications", response_model=list[PublicationRow])
def all_publications(status: PublicationStatus | None = None, account_id: str | None = None,
                     limit: int = Query(200, ge=1, le=500), session: Session = Depends(get_session)):
    q = (select(Publication, Clip, Streamer, DetectedEvent)
         .join(Clip, Publication.clip_id == Clip.id)
         .join(Streamer, Clip.streamer_id == Streamer.id)
         .join(DetectedEvent, Clip.event_id == DetectedEvent.id))
    if status:
        q = q.where(Publication.status == status.value)
    if account_id:
        q = q.where(Publication.account_id == account_id)
    q = q.order_by(Publication.created_at.desc(), Publication.id).limit(limit)
    return [PublicationRow(**PublicationOut.model_validate(p).model_dump(), username=st.display_name or st.username,
                           category_name=e.category_name, clip_title=c.title)
            for p, c, st, e in session.execute(q).all()]


@router.get("/clips/{clip_id}/publications", response_model=list[PublicationOut])
def list_publications(clip_id: uuid.UUID, session: Session = Depends(get_session)):
    _clip(session, clip_id)
    return session.scalars(select(Publication).where(Publication.clip_id == clip_id)
                           .order_by(Publication.created_at)).all()


def _destination(request: Request, platform: str, account_id: str) -> dict:
    tiktok = platform == "tiktok"
    store = TikTokAccounts if tiktok else YouTubeAccounts
    accounts = store(request.app.state.session_factory, request.app.state.vault,
                     request.app.state.tiktok_oauth if tiktok else request.app.state.youtube_oauth)
    account = next((a for a in accounts.list() if a["channel_id"] == account_id), None)
    if account is None:
        raise HTTPException(409, "Esta conta do TikTok não está ligada" if tiktok else "Este canal do YouTube não está ligado")
    if account["needs_reconnect"]:
        raise HTTPException(409, "Este canal precisa de voltar a ser ligado em Canais e contas")
    return account


def _check_clip(session: Session, clip: Clip, platform: str, account_id: str) -> Streamer:
    """Why a clip cannot go to this account, as an HTTP error; the streamer when it can."""
    if clip.status not in PUBLISHABLE:
        raise HTTPException(409, "Só se publicam clips aprovados")
    if not clip.video_path:
        raise HTTPException(409, "Este clip não tem vídeo")
    if (clip.width and clip.height and clip.width > clip.height) or (clip.duration_seconds or 0) > SHORT_MAX_SECONDS:
        raise HTTPException(409, "Este clip não seria um Short (tem de ser vertical e ter até 3 minutos): gera-o de novo")
    st = session.get(Streamer, clip.streamer_id)
    if st.permission_status != PermissionStatus.GRANTED.value:
        raise HTTPException(403, "Este streamer não tem permissão registada")
    taken = session.scalars(select(Publication).where(
        Publication.clip_id == clip.id, Publication.platform == platform, Publication.account_id == account_id,
        Publication.status != PublicationStatus.FAILED.value)).first()
    if taken is not None:
        raise HTTPException(409, "Este clip já foi enviado (ou está na fila) para esta conta")
    return st


def _suggested(session: Session, clip: Clip, st: Streamer, language: str) -> tuple[str | None, str, list[str]]:
    """Title, description and tags the editor would suggest: the clip's texts plus a credit to the streamer."""
    e = session.get(DetectedEvent, clip.event_id)
    name = st.display_name or st.username
    title = clip.title or session.scalar(select(Publication.title).where(Publication.clip_id == clip.id)
                                         .order_by(Publication.created_at.desc()).limit(1))
    credit = f"{'Clip de' if language == 'pt' else 'Clip from'} {name}: {st.stream_url}"
    description = "\n\n".join(x for x in ((clip.caption or "").strip(), (clip.hashtags or "").strip(), credit) if x)
    tags, seen = [], set()
    for t in [*(clip.hashtags or "").replace(",", " ").split(), name, (e.category_name if e else None) or ""]:
        t = t.strip().lstrip("#")
        if t and t.lower() not in seen:
            seen.add(t.lower())
            tags.append(t)
    while tags and tag_length(tags) > TAGS_MAX:
        tags.pop()
    return title, description, tags


def _queue(session: Session, clip: Clip, st: Streamer, account: dict, platform: str, user: str, *, title: str,
           description: str, tags: list[str], privacy: str | None, scheduled_at: datetime | None) -> Publication:
    p = Publication(clip_id=clip.id, platform=platform, account_id=account["channel_id"], account_name=account["title"],
                    title=title, description=description, tags=tags, language=account["language"],
                    privacy="draft" if platform == "tiktok" else privacy, status=PublicationStatus.QUEUED.value,
                    requested_by=user, scheduled_at=scheduled_at)
    session.add(p)
    session.flush()
    return p


@router.post("/clips/{clip_id}/publications", response_model=PublicationOut, status_code=201)
def publish(clip_id: uuid.UUID, body: PublicationIn, request: Request, session: Session = Depends(get_session),
            user: str = CurrentUser):
    clip = _clip(session, clip_id)
    st = _check_clip(session, clip, body.platform, body.account_id)
    if body.platform != "tiktok" and body.privacy is None:
        raise HTTPException(422, "Escolhe a visibilidade no YouTube")
    account = _destination(request, body.platform, body.account_id)
    p = _queue(session, clip, st, account, body.platform, user, title=body.title, description=body.description,
               tags=body.tags, privacy=body.privacy, scheduled_at=body.scheduled_at)
    audit(session, user, "publication.requested", "publication", p.id,
          {"clip": str(clip.id), "account": account["title"], "privacy": body.privacy, "streamer": st.username,
           "scheduled_at": body.scheduled_at.isoformat() if body.scheduled_at else None})
    session.commit()
    return p


class ScheduleIn(BaseModel):
    """Several approved clips to one account, spaced out from `start_at`, only within the allowed hours."""

    clip_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)
    platform: Literal["youtube", "tiktok"] = "youtube"
    account_id: str = Field(min_length=1, max_length=128)
    privacy: Literal["private", "unlisted"] | None = None
    start_at: datetime
    interval_minutes: int = Field(30, ge=5, le=7 * 24 * 60)
    window_start: dt_time | None = None
    window_end: dt_time | None = None
    timezone: str = "Europe/Lisbon"

    @field_validator("start_at")
    @classmethod
    def _start(cls, v: datetime) -> datetime:
        return _check_future(v)

    @field_validator("timezone")
    @classmethod
    def _zone(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("Fuso horário desconhecido") from exc
        return v


@router.post("/publications/schedule", response_model=list[PublicationOut], status_code=201)
def schedule(body: ScheduleIn, request: Request, session: Session = Depends(get_session), user: str = CurrentUser):
    if body.platform != "tiktok" and body.privacy is None:
        raise HTTPException(422, "Escolhe a visibilidade no YouTube")
    window = None
    if body.window_start or body.window_end:
        if not (body.window_start and body.window_end and body.window_start < body.window_end):
            raise HTTPException(422, "O horário permitido tem de ter início antes do fim")
        window = (body.window_start, body.window_end)
    account = _destination(request, body.platform, body.account_id)
    clips = []
    for cid in dict.fromkeys(body.clip_ids):  # all or nothing: check every clip before creating anything
        clip = _clip(session, cid)
        st = _check_clip(session, clip, body.platform, body.account_id)
        title, description, tags = _suggested(session, clip, st, account["language"])
        if not title:
            raise HTTPException(409, f"Um clip de {st.display_name or st.username} não tem título: escreve-o no editor")
        clips.append((clip, st, title, description, tags))
    zone = ZoneInfo(body.timezone)
    times = spaced_times(body.start_at.astimezone(zone), len(clips), timedelta(minutes=body.interval_minutes), window)
    out = [_queue(session, clip, st, account, body.platform, user, title=title[:TITLE_MAX], description=description,
                  tags=tags, privacy=body.privacy, scheduled_at=at.astimezone(timezone.utc))
           for (clip, st, title, description, tags), at in zip(clips, times)]
    audit(session, user, "publication.scheduled", None, None,
          {"account": account["title"], "count": len(out), "first": times[0].isoformat(), "last": times[-1].isoformat(),
           "interval_minutes": body.interval_minutes})
    session.commit()
    return out


class RescheduleIn(BaseModel):
    scheduled_at: datetime | None  # None: send as soon as possible

    @field_validator("scheduled_at")
    @classmethod
    def _future(cls, v: datetime | None) -> datetime | None:
        return _check_future(v)


@router.patch("/publications/{publication_id}", response_model=PublicationOut)
def reschedule(publication_id: uuid.UUID, body: RescheduleIn, session: Session = Depends(get_session),
               user: str = CurrentUser):
    p = _publication(session, publication_id)
    if p.status != PublicationStatus.QUEUED.value or p.external_id:
        raise HTTPException(409, "Só se muda a hora de um envio que ainda não começou")
    p.scheduled_at = body.scheduled_at
    audit(session, user, "publication.rescheduled", "publication", p.id,
          {"account": p.account_name, "scheduled_at": body.scheduled_at.isoformat() if body.scheduled_at else None})
    session.commit()
    return p


@router.post("/publications/{publication_id}/retry", response_model=PublicationOut)
def retry(publication_id: uuid.UUID, session: Session = Depends(get_session), user: str = CurrentUser):
    p = _publication(session, publication_id)
    if p.status != PublicationStatus.FAILED.value:
        raise HTTPException(409, "Só se repete um envio que falhou")
    p.status, p.error, p.attempts, p.next_attempt_at = PublicationStatus.QUEUED.value, None, 0, None
    audit(session, user, "publication.retried", "publication", p.id, {"account": p.account_name})
    session.commit()
    return p


@router.delete("/publications/{publication_id}", status_code=204)
def remove(publication_id: uuid.UUID, session: Session = Depends(get_session), user: str = CurrentUser):
    p = _publication(session, publication_id)
    if p.status not in (PublicationStatus.QUEUED.value, PublicationStatus.FAILED.value):
        raise HTTPException(409, "Já foi (ou está a ir) para a plataforma: apaga-o lá")
    audit(session, user, "publication.cancelled", "publication", p.id, {"account": p.account_name})
    session.delete(p)
    session.commit()
    return Response(status_code=204)
