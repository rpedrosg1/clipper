"""Publishing approved clips (M8): queued only when the user asks; the publisher service sends them.

Public videos are refused here: publishing publicly needs real authorization from each streamer (not the GRANTED
marked for private tests), which the app does not record yet.
"""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.deps import audit, get_session
from app.models import Clip, ClipStatus, DetectedEvent, PermissionStatus, Publication, PublicationStatus, Streamer
from app.platforms.tiktok_oauth import TikTokAccounts
from app.platforms.youtube_oauth import YouTubeAccounts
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


@router.post("/clips/{clip_id}/publications", response_model=PublicationOut, status_code=201)
def publish(clip_id: uuid.UUID, body: PublicationIn, request: Request, session: Session = Depends(get_session),
            user: str = CurrentUser):
    clip = _clip(session, clip_id)
    if clip.status not in PUBLISHABLE:
        raise HTTPException(409, "Só se publicam clips aprovados")
    if not clip.video_path:
        raise HTTPException(409, "Este clip não tem vídeo")
    if (clip.width and clip.height and clip.width > clip.height) or (clip.duration_seconds or 0) > SHORT_MAX_SECONDS:
        raise HTTPException(409, "Este clip não seria um Short (tem de ser vertical e ter até 3 minutos): gera-o de novo")
    st = session.get(Streamer, clip.streamer_id)
    if st.permission_status != PermissionStatus.GRANTED.value:
        raise HTTPException(403, "Este streamer não tem permissão registada")
    tiktok = body.platform == "tiktok"
    if not tiktok and body.privacy is None:
        raise HTTPException(422, "Escolhe a visibilidade no YouTube")
    store = TikTokAccounts if tiktok else YouTubeAccounts
    accounts = store(request.app.state.session_factory, request.app.state.vault,
                     request.app.state.tiktok_oauth if tiktok else request.app.state.youtube_oauth)
    account = next((a for a in accounts.list() if a["channel_id"] == body.account_id), None)
    if account is None:
        raise HTTPException(409, "Esta conta do TikTok não está ligada" if tiktok else "Este canal do YouTube não está ligado")
    if account["needs_reconnect"]:
        raise HTTPException(409, "Este canal precisa de voltar a ser ligado em Canais e contas")
    taken = session.scalars(select(Publication).where(
        Publication.clip_id == clip.id, Publication.platform == body.platform, Publication.account_id == body.account_id,
        Publication.status != PublicationStatus.FAILED.value)).first()
    if taken is not None:
        raise HTTPException(409, "Este clip já foi enviado (ou está na fila) para esta conta")
    p = Publication(clip_id=clip.id, platform=body.platform, account_id=body.account_id, account_name=account["title"],
                    title=body.title, description=body.description, tags=body.tags, language=account["language"],
                    privacy="draft" if tiktok else body.privacy, status=PublicationStatus.QUEUED.value,
                    requested_by=user)
    session.add(p)
    session.flush()
    audit(session, user, "publication.requested", "publication", p.id,
          {"clip": str(clip.id), "account": account["title"], "privacy": body.privacy, "streamer": st.username})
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
