"""Clips (Phase 5): made on request from good moments, reviewed here. Nothing is published from here."""

import re
import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session, object_session

from app.clips.facecam import chosen_box, detection_dict
from app.clips.render import RenderConfig, RenderError, background_preview, source_frame
from app.clips.templates import CAM_SIZES, DEFAULT_CAM_SIZE, DEFAULT_CORNER, DEFAULT_SPLIT, SPLIT_LIMITS, SUBTITLE_HEIGHTS
from app.clips.storage import remove_clip, stored_file
from app.clips.subtitles import repair_cue_times
from app.clips.suggestions import highlight_words
from app.deps import audit, get_session
from app.models import Clip, ClipStatus, DetectedEvent, PermissionStatus, Publication, Streamer, utcnow
from app.security import CurrentUser

router = APIRouter(prefix="/api", tags=["clips"], dependencies=[CurrentUser])

BLUR = {"ge": 4, "le": 40}
DIM = {"ge": 0, "le": 70}
CROP = {"ge": 0, "le": 1}
Template = Literal["classic", "fullscreen", "gameplay", "split"]
Corner = Literal["top-left", "top-right", "bottom-left", "bottom-right"]
CAM_SIZE = {"ge": CAM_SIZES[0], "le": CAM_SIZES[1]}
SPLIT_SHARE = {"ge": SPLIT_LIMITS[0], "le": SPLIT_LIMITS[1]}
SUBTITLE_Y = {"ge": SUBTITLE_HEIGHTS[0], "le": SUBTITLE_HEIGHTS[1]}
SubtitleStyle = Literal["classic", "bold", "yellow", "box"]
WordColor = Literal["yellow", "green", "red", "blue", "pink"]
REVIEWABLE = {ClipStatus.READY_FOR_REVIEW.value, ClipStatus.APPROVED.value, ClipStatus.REJECTED.value}


class WordStyle(BaseModel):
    word: int = Field(ge=0)
    color: Literal["yellow", "green", "red", "blue", "pink"] | None = None
    big: bool = False
    bold: bool = False


class CueBody(BaseModel):
    start: float = Field(ge=0)
    end: float
    text: str = Field(max_length=120)
    styles: list[WordStyle] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def _ends_after_it_starts(self):
        if self.end <= self.start:
            raise ValueError("A legenda tem de acabar depois de começar")
        return self


class CueOut(BaseModel):  # what is stored must always be readable: validation is only for what comes in
    start: float
    end: float
    text: str
    styles: list[WordStyle] = []


class ClipRequest(BaseModel):
    template: Template = "split"
    subtitles_enabled: bool = True
    auto_cut: bool = True
    crop_x: float = Field(default=0.5, **CROP)
    fill: float = Field(default=1.0, **CROP)
    cam_corner: Corner = DEFAULT_CORNER
    cam_size: float = Field(default=DEFAULT_CAM_SIZE, **CAM_SIZE)
    split: float = Field(default=DEFAULT_SPLIT, **SPLIT_SHARE)


class BoxBody(BaseModel):
    """A part of the original picture, relative to its size."""

    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    w: float = Field(ge=0.03, le=1)
    h: float = Field(ge=0.03, le=1)

    @model_validator(mode="after")
    def _inside(self):
        if self.x + self.w > 1.0001 or self.y + self.h > 1.0001:
            raise ValueError("O retângulo tem de ficar dentro da imagem")
        return self


class FacecamIn(BaseModel):
    box: BoxBody | None  # None: this clip has no facecam


class RenderIn(BaseModel):
    retranscribe: bool = False


class PublicationBrief(BaseModel):
    """Where a clip went: shown in the list so it is clear what was published, and where."""

    id: uuid.UUID
    platform: str
    account_id: str
    account_name: str | None
    title: str
    privacy: str
    status: str
    url: str | None
    published_at: datetime | None

    model_config = {"from_attributes": True}


class ClipOut(BaseModel):
    id: uuid.UUID
    event_id: uuid.UUID
    streamer_id: uuid.UUID
    username: str
    platform: str
    stream_url: str
    livestream_id: uuid.UUID | None
    start_at: datetime
    end_at: datetime
    duration_seconds: float | None
    width: int | None
    height: int | None
    size_bytes: int | None
    has_video: bool
    engagement: float
    category_name: str | None
    status: str
    error: str | None
    subtitle_language: str | None
    subtitle_error: str | None
    transcript: str | None
    subtitles: list[CueOut] | None
    title: str | None
    caption: str | None
    hashtags: str | None
    background_blur: int
    background_dim: int
    template: str
    subtitles_enabled: bool
    crop_x: float
    fill: float
    cam_corner: str
    cam_size: float
    split: float
    subtitle_y: float | None
    title_y: float | None
    subtitle_style: str
    cut: list[float] | None  # chosen by hand (seconds of the moment video)
    cut_auto: list[float] | None  # found on complete sentences at the first transcription
    auto_cut: bool  # off: the whole moment is used unless a cut was chosen by hand
    source_seconds: float  # length of the moment video
    created_at: datetime
    rendered_at: datetime | None
    reviewed_at: datetime | None
    publications: list[PublicationBrief] = []


class ClipUpdate(BaseModel):
    status: Literal["READY_FOR_REVIEW", "APPROVED", "REJECTED"] | None = None
    title: str | None = Field(default=None, max_length=100)
    caption: str | None = Field(default=None, max_length=2200)
    hashtags: str | None = Field(default=None, max_length=500)
    subtitles: list[CueBody] | None = Field(default=None, max_length=500)
    background_blur: int | None = Field(default=None, **BLUR)
    background_dim: int | None = Field(default=None, **DIM)
    template: Template | None = None
    subtitles_enabled: bool | None = None
    crop_x: float | None = Field(default=None, **CROP)
    fill: float | None = Field(default=None, **CROP)
    cam_corner: Corner | None = None
    cam_size: float | None = Field(default=None, **CAM_SIZE)
    split: float | None = Field(default=None, **SPLIT_SHARE)
    subtitle_y: float | None = Field(default=None, **SUBTITLE_Y)  # sent as null: back to automatic
    title_y: float | None = Field(default=None, **SUBTITLE_Y)  # sent as null: back to automatic
    subtitle_style: SubtitleStyle | None = None
    cut: tuple[float, float] | None = None  # sent as null: back to the automatic cut
    auto_cut: bool | None = None


MIN_CUT_SECONDS = 5


def _source_seconds(e: DetectedEvent) -> float:
    return round((e.window_end - e.window_start).total_seconds(), 2)


def _cut_now(options: dict) -> list[float] | None:
    """The cut the clip is made with (as `chosen_cut` in the worker)."""
    return options.get("cut") or (options.get("cut_auto") if options.get("auto_cut", True) else None)


def _apply_cut(clip: Clip, e: DetectedEvent, fields: set[str], cut: tuple[float, float] | None,
               auto_cut: bool | None) -> None:
    """Save the cut and move the subtitles with the picture; those left outside the new cut go away."""
    options = dict(clip.template_options or {})
    before = (_cut_now(options) or [0.0])[0]
    if auto_cut is not None:
        options["auto_cut"] = auto_cut
    if "cut" in fields and cut is None:
        options.pop("cut", None)
    elif "cut" in fields:
        start, end = cut
        if start < 0 or end > _source_seconds(e) + 0.5 or end - start < MIN_CUT_SECONDS:
            raise HTTPException(422, f"O corte tem de ficar dentro do vídeo do momento e ter pelo menos "
                                     f"{MIN_CUT_SECONDS} s")
        options["cut"] = [round(start, 2), round(end, 2)]
    clip.template_options = options
    cut_now = _cut_now(options)
    after = cut_now[0] if cut_now else 0.0
    length = (cut_now[1] - cut_now[0]) if cut_now else _source_seconds(e)
    if clip.subtitle_cues and after != before:
        moved = []
        for c in clip.subtitle_cues:
            start, end = c["start"] + before - after, c["end"] + before - after
            if end <= 0 or start >= length:
                continue
            moved.append({**c, "start": round(max(0.0, start), 3), "end": round(min(length, end), 3)})
        clip.subtitle_cues = moved


def _clean_cues(cues: list[CueBody], duration: float | None) -> list[dict]:
    """In time order and inside the clip; a subtitle ends when the next one starts. Emptied lines go away."""
    kept = sorted((c for c in cues if c.text.strip()), key=lambda c: c.start)
    out: list[dict] = []
    for i, cue in enumerate(kept):
        if duration is not None and cue.start >= duration:
            raise HTTPException(422, f"A legenda «{cue.text.strip()}» começa depois do fim do clip")
        following = kept[i + 1].start if i + 1 < len(kept) else None
        if following == cue.start:
            raise HTTPException(422, f"Há duas legendas a começar ao mesmo tempo ({cue.start:g} s)")
        limits = [cue.end] + [v for v in (following, duration) if v is not None]
        item = {"start": cue.start, "end": min(limits), "text": cue.text.strip()}
        styles = [s.model_dump() for s in cue.styles if s.word < len(item["text"].split())]
        out.append({**item, "styles": styles} if styles else item)
    return out


def _publications(session: Session, clip_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[Publication]]:
    out: dict[uuid.UUID, list[Publication]] = {}
    if clip_ids:
        rows = session.scalars(select(Publication).where(Publication.clip_id.in_(clip_ids))
                               .order_by(Publication.created_at))
        for p in rows:
            out.setdefault(p.clip_id, []).append(p)
    return out


def _out(c: Clip, st: Streamer, e: DetectedEvent, pubs: list[Publication] | None = None) -> ClipOut:
    if pubs is None:
        session = object_session(c)
        pubs = _publications(session, [c.id]).get(c.id, []) if session is not None and c.id else []
    return ClipOut(publications=[PublicationBrief.model_validate(p) for p in pubs],
        id=c.id, event_id=c.event_id, streamer_id=c.streamer_id, username=st.display_name or st.username,
        platform=c.platform, stream_url=st.stream_url, livestream_id=c.livestream_id, start_at=c.start_at,
        end_at=c.end_at, duration_seconds=c.duration_seconds, width=c.width, height=c.height,
        size_bytes=c.size_bytes, has_video=bool(c.video_path), engagement=c.engagement,
        category_name=e.category_name, status=c.status, error=c.error, subtitle_language=c.subtitle_language,
        subtitle_error=c.subtitle_error,
        transcript=" ".join(cue["text"] for cue in c.subtitle_cues) if c.subtitle_cues else None,
        subtitles=repair_cue_times(c.subtitle_cues) if c.subtitle_cues is not None else None,
        title=c.title, caption=c.caption, hashtags=c.hashtags, background_blur=c.background_blur,
        background_dim=c.background_dim, template=c.template, subtitles_enabled=c.subtitles_enabled,
        crop_x=(c.template_options or {}).get("crop_x", 0.5),
        fill=(c.template_options or {}).get("fill", 1.0),
        cam_corner=(c.template_options or {}).get("cam_corner", DEFAULT_CORNER),
        cam_size=(c.template_options or {}).get("cam_size", DEFAULT_CAM_SIZE),
        split=(c.template_options or {}).get("split", DEFAULT_SPLIT),
        subtitle_y=(c.template_options or {}).get("subtitle_y"),
        title_y=(c.template_options or {}).get("title_y"),
        auto_cut=(c.template_options or {}).get("auto_cut", True),
        subtitle_style=(c.template_options or {}).get("subtitle_style", "classic"),
        cut=(c.template_options or {}).get("cut"), cut_auto=(c.template_options or {}).get("cut_auto"),
        source_seconds=_source_seconds(e), created_at=c.created_at,
        rendered_at=c.rendered_at, reviewed_at=c.reviewed_at,
    )


def _one(session: Session, clip_id: uuid.UUID) -> tuple[Clip, Streamer, DetectedEvent]:
    row = session.execute(_query().where(Clip.id == clip_id)).first()
    if row is None:
        raise HTTPException(404, "Clip não encontrado")
    return row


def _query():
    return (select(Clip, Streamer, DetectedEvent)
            .join(Streamer, Clip.streamer_id == Streamer.id)
            .join(DetectedEvent, Clip.event_id == DetectedEvent.id))


@router.post("/moments/{moment_id}/clip", response_model=ClipOut, status_code=201)
def request_clip(moment_id: uuid.UUID, request: Request, response: Response, body: ClipRequest | None = None,
                 session: Session = Depends(get_session), user: str = CurrentUser):
    e = session.get(DetectedEvent, moment_id)
    if e is None:
        raise HTTPException(404, "Momento não encontrado")
    st = session.get(Streamer, e.streamer_id)
    if st.permission_status != PermissionStatus.GRANTED.value:
        raise HTTPException(403, "Este streamer não tem permissão registada para clips")
    existing = session.scalars(select(Clip).where(Clip.event_id == e.id)).first()
    if existing is not None and existing.status != ClipStatus.FAILED.value:
        response.status_code = 200
        return _out(existing, st, e)
    if e.rating != "good":
        raise HTTPException(409, "Só se geram clips de momentos avaliados como bons")
    if not e.footage_path:
        raise HTTPException(409, "Este momento já não tem vídeo")
    settings = request.app.state.settings
    used = session.scalar(select(func.coalesce(func.sum(Clip.size_bytes), 0)))
    if used >= settings.clips_max_total_gb * 1024**3:
        raise HTTPException(409, "Limite de espaço dos clips atingido: apaga alguns primeiro")
    if existing is not None:  # a failed attempt: try again
        existing.status, existing.error = ClipStatus.DETECTED.value, None
        response.status_code = 200
        clip = existing
    else:
        clip = Clip(event_id=e.id, streamer_id=e.streamer_id, livestream_id=e.livestream_id, platform=e.platform,
                    start_at=e.window_start, end_at=e.window_end, engagement=e.engagement,
                    background_blur=settings.clip_background_blur, background_dim=settings.clip_background_dim)
        session.add(clip)
        session.flush()
    if body is not None or existing is None:
        chosen = body or ClipRequest()
        clip.template, clip.subtitles_enabled = chosen.template, chosen.subtitles_enabled
        clip.template_options = {"crop_x": chosen.crop_x, "fill": chosen.fill, "auto_cut": chosen.auto_cut}
        if chosen.template == "gameplay":
            clip.template_options |= {"cam_corner": chosen.cam_corner, "cam_size": chosen.cam_size}
        if chosen.template == "split":
            clip.template_options |= {"split": chosen.split}
    audit(session, user, "clip.requested", "clip", clip.id,
          {"moment": str(e.id), "streamer": st.username, "template": clip.template})
    session.commit()
    return _out(clip, st, e)


@router.get("/clips", response_model=list[ClipOut])
def list_clips(
    streamer_id: uuid.UUID | None = None,
    platform: str | None = None,
    status: ClipStatus | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    sort: Literal["recent", "engagement"] = "recent",
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    session: Session = Depends(get_session),
):
    q = _query()
    if streamer_id:
        q = q.where(Clip.streamer_id == streamer_id)
    if platform:
        q = q.where(Clip.platform == platform)
    if status:
        q = q.where(Clip.status == status.value)
    if date_from:
        q = q.where(Clip.start_at >= date_from)
    if date_to:
        q = q.where(Clip.start_at <= date_to)
    order = Clip.engagement.desc() if sort == "engagement" else Clip.start_at.desc()
    q = q.order_by(order, Clip.start_at.desc()).limit(limit).offset(offset)
    rows = session.execute(q).all()
    pubs = _publications(session, [row[0].id for row in rows])
    return [_out(*row, pubs=pubs.get(row[0].id, [])) for row in rows]


@router.get("/clips/{clip_id}", response_model=ClipOut)
def get_clip(clip_id: uuid.UUID, session: Session = Depends(get_session)):
    return _out(*_one(session, clip_id))


@router.patch("/clips/{clip_id}", response_model=ClipOut)
def update_clip(clip_id: uuid.UUID, body: ClipUpdate, session: Session = Depends(get_session),
                user: str = CurrentUser):
    clip, st, e = _one(session, clip_id)
    for field in body.model_fields_set & {"title", "caption", "hashtags"}:
        setattr(clip, field, (getattr(body, field) or "").strip() or None)
    if body.background_blur is not None:
        clip.background_blur = body.background_blur
    if body.background_dim is not None:
        clip.background_dim = body.background_dim
    if body.template is not None:
        clip.template = body.template
    if body.subtitles_enabled is not None:
        clip.subtitles_enabled = body.subtitles_enabled
    for height in ("subtitle_y", "title_y"):  # null: back to the automatic place
        if height in body.model_fields_set:
            options = {k: v for k, v in (clip.template_options or {}).items() if k != height}
            value = getattr(body, height)
            clip.template_options = options if value is None else {**options, height: value}
    for option in ("crop_x", "fill", "cam_corner", "cam_size", "split", "subtitle_style"):
        if getattr(body, option) is not None:
            clip.template_options = {**(clip.template_options or {}), option: getattr(body, option)}
    if body.subtitles is not None:
        clip.subtitle_cues = _clean_cues(body.subtitles, clip.duration_seconds)
        clip.subtitle_error = None
    if body.model_fields_set & {"cut", "auto_cut"}:  # after the subtitles: those are in the time of the clip as it was
        _apply_cut(clip, e, body.model_fields_set, body.cut, body.auto_cut)
    if body.status is not None:
        if clip.status not in REVIEWABLE:
            raise HTTPException(409, "O clip ainda não está pronto para rever")
        if body.status == ClipStatus.APPROVED.value and st.permission_status != PermissionStatus.GRANTED.value:
            raise HTTPException(403, "Este streamer não tem permissão registada para clips")
        clip.status = body.status
        clip.reviewed_at = None if body.status == ClipStatus.READY_FOR_REVIEW.value else utcnow()
        audit(session, user, "clip.reviewed", "clip", clip.id, {"status": body.status, "streamer": st.username})
    session.commit()
    return _out(clip, st, e)


@router.post("/clips/{clip_id}/render", response_model=ClipOut)
def render_again(clip_id: uuid.UUID, body: RenderIn | None = None, session: Session = Depends(get_session),
                 user: str = CurrentUser):
    """Back to the queue, with the current title and subtitles. The old video stays until the new one is ready."""
    clip, st, e = _one(session, clip_id)
    if clip.status not in REVIEWABLE | {ClipStatus.FAILED.value}:
        raise HTTPException(409, "O clip já está na fila")
    if not e.footage_path:
        raise HTTPException(409, "O vídeo deste momento já não existe")
    clip.status, clip.error, clip.reviewed_at = ClipStatus.DETECTED.value, None, None
    if body is not None and body.retranscribe:
        clip.subtitle_cues, clip.subtitle_language, clip.subtitle_error = None, None, None
    audit(session, user, "clip.requested", "clip", clip.id, {"moment": str(e.id), "streamer": st.username, "again": True})
    session.commit()
    return _out(clip, st, e)


@router.delete("/clips/{clip_id}", status_code=204)
def delete_clip(clip_id: uuid.UUID, request: Request, session: Session = Depends(get_session),
                user: str = CurrentUser):
    clip, st, _ = _one(session, clip_id)
    if clip.status == ClipStatus.PROCESSING.value:
        raise HTTPException(409, "O clip está a ser gerado: tenta daqui a pouco")
    if session.scalars(select(Publication).where(Publication.clip_id == clip.id,
                                                 Publication.status != "FAILED")).first() is not None:
        raise HTTPException(409, "Este clip foi enviado para o YouTube: apagá-lo aqui não o tira de lá, e perdia-se o registo")
    audit(session, user, "clip.deleted", "clip", clip.id, {"streamer": st.username})
    remove_clip(session, request.app.state.settings.media_dir, clip)
    session.commit()


def _preview(request: Request, event: DetectedEvent, template: str, crop_x: float, blur: int, dim: int,
             at: float, fill: float = 1.0) -> Response:
    settings = request.app.state.settings
    source = stored_file(settings.media_dir, event.footage_path)
    if source is None:
        raise HTTPException(404, "O vídeo deste momento já não existe")
    try:
        image = background_preview(source, at, RenderConfig(ffmpeg=settings.ffmpeg_path), blur, dim, template, crop_x,
                                   fill)
    except RenderError as exc:
        raise HTTPException(503, "Não foi possível gerar a pré-visualização") from exc
    return Response(image, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/moments/{moment_id}/preview")
def preview_moment(moment_id: uuid.UUID, request: Request, template: Template = "classic",
                   crop_x: float = Query(0.5, **CROP), fill: float = Query(1.0, **CROP),
                   at: float | None = Query(None, ge=0, le=3600), session: Session = Depends(get_session)):
    """How a clip of this moment would look. Changes nothing."""
    e = session.get(DetectedEvent, moment_id)
    if e is None:
        raise HTTPException(404, "Momento não encontrado")
    settings = request.app.state.settings
    peak = (e.event_at - e.window_start).total_seconds()
    return _preview(request, e, template, crop_x, settings.clip_background_blur, settings.clip_background_dim,
                    peak if at is None else at, fill)


@router.get("/clips/{clip_id}/background-preview")
def preview_background(clip_id: uuid.UUID, request: Request, blur: int = Query(12, **BLUR), dim: int = Query(8, **DIM),
                       at: float = Query(20, ge=0, le=3600), template: Template = "classic",
                       crop_x: float = Query(0.5, **CROP), fill: float = Query(1.0, **CROP),
                       session: Session = Depends(get_session)):
    """How the clip looks with these choices, in a fraction of a second. Changes nothing."""
    _, _, e = _one(session, clip_id)
    return _preview(request, e, template, crop_x, blur, dim, at, fill)


def _facecam_view(request: Request, session: Session, clip: Clip | None, st: Streamer, e: DetectedEvent,
                  detect_again: bool = False) -> dict:
    """Which facecam box this clip uses: set in the clip, the streamer's default, or found automatically.

    Without a clip (a moment not clipped yet), a detection is not kept anywhere.
    """
    options = dict(clip.template_options or {}) if clip is not None else {}
    auto = options.get("facecam_auto")
    detection = {k: auto[k] for k in ("kind", "found", "total")} if auto else None
    view = {"streamer_default": st.facecam_box, "detection": detection}
    if not detect_again:
        box, source = chosen_box(options, st.facecam_box)
        if source != "unknown":
            return {**view, "box": box, "source": source}
    service = request.app.state.facecam
    footage = stored_file(request.app.state.settings.media_dir, e.footage_path)
    if not service.available or footage is None:
        return {**view, "box": None, "source": "unavailable"}
    auto = detection_dict(service.detect(footage))
    if clip is not None:
        options["facecam_auto"] = auto
        clip.template_options = options
        session.commit()
    view["detection"] = {k: auto[k] for k in ("kind", "found", "total")}
    return {**view, "box": auto["box"], "source": "auto"}


@router.get("/moments/{moment_id}/facecam")
def moment_facecam(moment_id: uuid.UUID, request: Request, session: Session = Depends(get_session)):
    """The facecam box a clip of this moment would start with. Changes nothing."""
    e = session.get(DetectedEvent, moment_id)
    if e is None:
        raise HTTPException(404, "Momento não encontrado")
    clip = session.scalars(select(Clip).where(Clip.event_id == e.id)).first()
    return _facecam_view(request, session, clip, session.get(Streamer, e.streamer_id), e)


@router.get("/clips/{clip_id}/facecam")
def clip_facecam(clip_id: uuid.UUID, request: Request, session: Session = Depends(get_session)):
    clip, st, e = _one(session, clip_id)
    return _facecam_view(request, session, clip, st, e)


@router.post("/clips/{clip_id}/facecam/detect")
def detect_clip_facecam(clip_id: uuid.UUID, request: Request, session: Session = Depends(get_session)):
    """Look for the facecam again and use what is found in this clip."""
    clip, st, e = _one(session, clip_id)
    clip.template_options = {k: v for k, v in (clip.template_options or {}).items()
                             if k not in ("facecam", "facecam_source")}
    return _facecam_view(request, session, clip, st, e, detect_again=True)


@router.put("/clips/{clip_id}/facecam")
def set_clip_facecam(clip_id: uuid.UUID, body: FacecamIn, request: Request, session: Session = Depends(get_session),
                     user: str = CurrentUser):
    clip, st, e = _one(session, clip_id)
    options = dict(clip.template_options or {})
    options["facecam"] = body.box.model_dump() if body.box else None
    options["facecam_source"] = "clip" if body.box else "none"
    clip.template_options = options
    audit(session, user, "clip.facecam_set", "clip", clip.id, {"none": body.box is None})
    session.commit()
    return _facecam_view(request, session, clip, st, e)


@router.delete("/clips/{clip_id}/facecam")
def reset_clip_facecam(clip_id: uuid.UUID, request: Request, session: Session = Depends(get_session)):
    """Back to the streamer's default or the automatic detection."""
    clip, st, e = _one(session, clip_id)
    clip.template_options = {k: v for k, v in (clip.template_options or {}).items()
                             if k not in ("facecam", "facecam_source")}
    session.commit()
    return _facecam_view(request, session, clip, st, e)


@router.get("/clips/{clip_id}/source-frame")
def clip_source_frame(clip_id: uuid.UUID, request: Request, at: float = Query(20, ge=0, le=3600),
                      session: Session = Depends(get_session)):
    """A frame of the original video of the moment, before any format is applied."""
    _, _, e = _one(session, clip_id)
    settings = request.app.state.settings
    footage = stored_file(settings.media_dir, e.footage_path)
    if footage is None:
        raise HTTPException(404, "O vídeo deste momento já não existe")
    try:
        image = source_frame(footage, at, RenderConfig(ffmpeg=settings.ffmpeg_path))
    except RenderError as exc:
        raise HTTPException(503, "Não foi possível ler o vídeo") from exc
    return Response(image, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


class HighlightCue(BaseModel):
    text: str = Field(max_length=500)
    styles: list[WordStyle] = Field(default_factory=list, max_length=100)


class HighlightRequest(BaseModel):
    cues: list[HighlightCue] = Field(max_length=500)
    color: WordColor = "yellow"


@router.post("/clips/highlight-words")
def suggest_highlights(body: HighlightRequest):
    """Which words to highlight in these subtitles (the editor's draft). Saves nothing."""
    cues = [{"text": c.text, "styles": [s.model_dump(exclude_none=True) for s in c.styles]} for c in body.cues]
    return {"styles": highlight_words(cues, body.color)}


@router.get("/clips/{clip_id}/video")
def clip_video(clip_id: uuid.UUID, request: Request, session: Session = Depends(get_session)):
    clip, st, _ = _one(session, clip_id)
    path = stored_file(request.app.state.settings.media_dir, clip.video_path)
    if path is None:
        raise HTTPException(404, "Sem vídeo para este clip")
    name = re.sub(r"[^A-Za-z0-9_-]", "", st.username) or "clip"
    return FileResponse(path, media_type="video/mp4",
                        filename=f"clip-{name}-{clip.start_at:%Y%m%d-%H%M%S}.mp4")
