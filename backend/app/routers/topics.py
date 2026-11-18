"""Topics page: follow games/categories and see (or follow) their most watched live streams."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.deps import audit, get_session
from app.models import PermissionStatus, Streamer, Topic
from app.platforms.base import PlatformError, RateLimited
from app.routers.streamers import to_out
from app.schemas import StreamerOut
from app.security import CurrentUser
from app.services.discovery import add_streamer_from_entry, refresh_topic

router = APIRouter(prefix="/api/topics", tags=["topics"], dependencies=[CurrentUser])

LANG = r"^[a-z]{2}$|^other$"


class TopicCreate(BaseModel):
    category_id: str = Field(min_length=1, max_length=64, pattern=r"^[0-9]+$")
    name: str = Field(min_length=1, max_length=200)
    box_art_url: str | None = Field(default=None, max_length=400)
    top_n: int = Field(default=3, ge=1, le=10)
    language: str | None = Field(default=None, pattern=LANG)
    auto_add: bool = False


class TopicUpdate(BaseModel):
    top_n: int | None = Field(default=None, ge=1, le=10)
    language: str | None = Field(default=None, pattern=LANG)
    auto_add: bool | None = None
    enabled: bool | None = None


class Follow(BaseModel):
    login: str = Field(min_length=1, max_length=64)
    record: bool = False


class TopicOut(BaseModel):
    id: uuid.UUID
    platform: str
    category_id: str
    name: str
    box_art_url: str | None
    top_n: int
    language: str | None
    auto_add: bool
    enabled: bool
    top: list[dict]
    checked_at: datetime | None
    error: str | None


def _adapter(request: Request):
    adapter = request.app.state.adapters.get("twitch")
    if not hasattr(adapter, "top_streams"):
        raise HTTPException(409, "Configura TWITCH_CLIENT_ID e TWITCH_CLIENT_SECRET no .env para usar os temas")
    return adapter


def _get(session: Session, topic_id: uuid.UUID) -> Topic:
    t = session.get(Topic, topic_id)
    if t is None:
        raise HTTPException(404, "Tema não encontrado")
    return t


def _out(session: Session, topics: list[Topic]) -> list[TopicOut]:
    logins = {e["login"] for t in topics for e in (t.top or [])}
    tracked = {
        st.username: st
        for st in session.scalars(select(Streamer).where(Streamer.platform == "twitch", Streamer.username.in_(logins)))
    } if logins else {}
    out = []
    for t in topics:
        o = TopicOut.model_validate(t, from_attributes=True)
        o.top = []
        for e in t.top or []:
            st = tracked.get(e["login"])
            o.top.append({**e, "streamer": None if st is None else {
                "id": str(st.id), "monitoring_enabled": st.monitoring_enabled,
                "recording_enabled": st.recording_enabled, "permission_status": st.permission_status,
            }})
        out.append(o)
    return out


async def _from_twitch(call):
    """Twitch refusing or failing is reported as such, never as an internal error."""
    try:
        return await call
    except RateLimited as exc:
        raise HTTPException(429, "A Twitch pediu para abrandar. Tenta daqui a pouco.",
                            headers={"Retry-After": str(int(exc.retry_after))})
    except PlatformError as exc:
        raise HTTPException(502, "A Twitch não respondeu. Tenta daqui a pouco.") from exc


@router.get("/search")
async def search(request: Request, q: str = Query(min_length=1, max_length=100)):
    return await _from_twitch(_adapter(request).search_categories(q, first=8))


@router.get("/popular")
async def popular(request: Request):
    return await _from_twitch(_adapter(request).top_categories(first=12))


@router.get("", response_model=list[TopicOut])
def list_topics(session: Session = Depends(get_session)):
    return _out(session, list(session.scalars(select(Topic).order_by(Topic.created_at))))


@router.post("", response_model=TopicOut, status_code=201)
async def create_topic(body: TopicCreate, request: Request, session: Session = Depends(get_session),
                       user: str = CurrentUser):
    adapter = _adapter(request)
    t = Topic(platform="twitch", **body.model_dump())
    session.add(t)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "Já segues este tema")
    audit(session, user, "topic.created", "topic", t.id, {"name": t.name})
    await refresh_topic(session, t, adapter)
    session.commit()
    return _out(session, [t])[0]


@router.patch("/{topic_id}", response_model=TopicOut)
async def update_topic(topic_id: uuid.UUID, body: TopicUpdate, request: Request,
                       session: Session = Depends(get_session), user: str = CurrentUser):
    t = _get(session, topic_id)
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(t, k, v)
    audit(session, user, "topic.updated", "topic", t.id, {"name": t.name, **changes})
    if t.enabled and {"top_n", "language", "auto_add", "enabled"} & changes.keys():
        await refresh_topic(session, t, _adapter(request))
    session.commit()
    return _out(session, [t])[0]


@router.post("/{topic_id}/refresh", response_model=TopicOut)
async def refresh(topic_id: uuid.UUID, request: Request, session: Session = Depends(get_session)):
    t = _get(session, topic_id)
    await refresh_topic(session, t, _adapter(request))
    session.commit()
    return _out(session, [t])[0]


@router.delete("/{topic_id}", status_code=204)
def delete_topic(topic_id: uuid.UUID, session: Session = Depends(get_session), user: str = CurrentUser):
    t = _get(session, topic_id)
    audit(session, user, "topic.deleted", "topic", t.id, {"name": t.name})
    session.delete(t)
    session.commit()


@router.post("/{topic_id}/follow", response_model=StreamerOut)
def follow(topic_id: uuid.UUID, body: Follow, request: Request, session: Session = Depends(get_session),
           user: str = CurrentUser):
    """Monitor one of the topic's top streamers; record=True also records the user's confirmation of
    permission (GRANTED) and turns recording on."""
    t = _get(session, topic_id)
    entry = next((e for e in t.top or [] if e["login"] == body.login.lower()), None)
    if entry is None:
        raise HTTPException(404, "Este streamer já não está no top deste tema")
    st = add_streamer_from_entry(session, t, entry)
    st.monitoring_enabled = True
    if body.record:
        st.permission_status = PermissionStatus.GRANTED.value
        st.recording_enabled = True
    audit(session, user, "topic.followed", "streamer", st.id,
          {"topic": t.name, "username": st.username, "record": body.record})
    session.commit()
    return to_out(request, st)
