import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from app.deps import audit, get_session
from app.models import (ACTIVE_RECORDING, Clip, ClipStatus, DetectedEvent, Livestream, PermissionStatus, Publication, PublicationStatus, Recording,
                        Streamer, SystemConfiguration, utcnow, video_lost)
from app.publishing.worker import HEARTBEAT_KEY as PUBLISHER_HEARTBEAT_KEY
from app.detection.worker import SKIPPED_KEY
from app.platforms.simulated import PLATFORM_KEY
from app.security import CurrentUser
from app.chat.worker import HEARTBEAT_KEY as CHAT_HEARTBEAT_KEY
from app.chat.youtube import HEARTBEAT_KEY as YOUTUBE_CHAT_HEARTBEAT_KEY
from app.clips.worker import HEARTBEAT_KEY as CLIPS_HEARTBEAT_KEY
from app.recording.manager import HEARTBEAT_KEY as RECORDER_HEARTBEAT_KEY
from app.recording.pause import load_pause
from app.platforms.twitch_user import TwitchUserTokenStore
from app.services.monitor import HEARTBEAT_KEY
from app.services.sse import sse_stream

router = APIRouter(prefix="/api", tags=["system"], dependencies=[CurrentUser])

CLIPS_ALIVE_SECONDS = 60
PUBLISHER_ALIVE_SECONDS = 60  # its heartbeat goes on during an upload


def _publications(session: Session, status: PublicationStatus) -> int:
    return session.scalar(select(func.count()).select_from(Publication).where(Publication.status == status.value))


def _publisher_running(session: Session) -> bool:
    hb = session.get(SystemConfiguration, PUBLISHER_HEARTBEAT_KEY)
    age = _age(hb.value if hb else None)
    return age is not None and age < PUBLISHER_ALIVE_SECONDS


@router.get("/overview")
def overview(session: Session = Depends(get_session)):
    tracked = session.scalar(select(func.count()).select_from(Streamer)) or 0
    monitored = session.scalar(
        select(func.count()).select_from(Streamer).where(Streamer.monitoring_enabled.is_(True))
    ) or 0
    now = utcnow()
    paused = load_pause(session)["paused"]
    rows = session.execute(
        select(Livestream, Streamer)
        .join(Streamer, Streamer.id == Livestream.streamer_id)
        .where(Livestream.ended_at.is_(None))
        .order_by(Livestream.started_at)
    ).all()
    live_now = [
        {
            "streamer_id": str(st.id),
            "username": st.display_name or st.username,
            "platform": st.platform,
            "title": live.title,
            "started_at": live.started_at.isoformat(),
            "stream_url": st.stream_url,
            "viewers": live.peak_viewers,
            "recording_status": live.recording.status if live.recording else None,
            "not_recording": None if live.recording and live.recording.status in ACTIVE_RECORDING
            else _why_not_recorded(st, paused),
        }
        for live, st in rows
    ]
    return {
        "tracked_streamers": tracked,
        "monitored_streamers": monitored,
        "live_streamers": len(live_now),
        "active_recordings": session.scalar(
            select(func.count()).select_from(Recording).where(Recording.status.in_(ACTIVE_RECORDING))
        ) or 0,
        "live_now": live_now,
        "pipeline": _pipeline(session, now),
        "recent_publications": _recent_publications(session),
        "server_time": now.isoformat(),
    }


def _why_not_recorded(st: Streamer, paused: bool) -> str | None:
    """Why a live stream has no recording, in the words the dashboard shows."""
    if st.permission_status != PermissionStatus.GRANTED.value:
        return "sem permissão"
    if not st.recording_enabled:
        return "gravação desligada"
    if paused:
        return "gravações em pausa"
    return None


def _count(session: Session, q) -> int:
    return session.scalar(select(func.count()).select_from(q.subquery())) or 0


def _pipeline(session: Session, now) -> dict:
    """Where the work is: moment -> clip -> approval -> YouTube. Each count links to its list in the dashboard."""
    sent_or_going = select(Publication.clip_id).where(Publication.status != PublicationStatus.FAILED.value)
    return {
        "moments_to_rate": _count(session, select(DetectedEvent.id).where(DetectedEvent.rating.is_(None), ~video_lost())),
        "clips_to_review": _count(session, select(Clip.id).where(Clip.status == ClipStatus.READY_FOR_REVIEW.value)),
        "approved_to_send": _count(session, select(Clip.id).where(Clip.status == ClipStatus.APPROVED.value,
                                                                  Clip.id.not_in(sent_or_going))),
        "sending": _count(session, select(Publication.id).where(
            Publication.status.in_([PublicationStatus.QUEUED.value, PublicationStatus.UPLOADING.value]),
            or_(Publication.scheduled_at.is_(None), Publication.scheduled_at <= now))),
        "scheduled": _count(session, select(Publication.id).where(
            Publication.status == PublicationStatus.QUEUED.value, Publication.scheduled_at > now)),
        "sent_7d": _count(session, select(Publication.id).where(
            Publication.status == PublicationStatus.PUBLISHED.value,
            Publication.published_at >= now - timedelta(days=7))),
        "failed": _publications(session, PublicationStatus.FAILED),
    }


def _recent_publications(session: Session, limit: int = 6) -> list[dict]:
    rows = session.execute(
        select(Publication, Clip, Streamer).join(Clip, Publication.clip_id == Clip.id)
        .join(Streamer, Clip.streamer_id == Streamer.id)
        .order_by(Publication.created_at.desc()).limit(limit)).all()
    return [{"id": str(p.id), "clip_id": str(c.id), "platform": p.platform, "title": p.title, "account_name": p.account_name,
             "privacy": p.privacy, "status": p.status, "url": p.url, "username": st.display_name or st.username,
             "at": (p.published_at or p.created_at).isoformat()} for p, c, st in rows]


def _shown(settings, platform: str) -> bool:
    """The simulated platform is a development tool: hidden unless simulation is on."""
    return platform != "simulated" or settings.simulation_enabled


@router.get("/system/integrations")
def integrations(request: Request):
    adapters = request.app.state.adapters
    chat_connected = TwitchUserTokenStore(
        request.app.state.session_factory, request.app.state.vault, request.app.state.twitch_user_auth
    ).status().get("connected", False)
    return {
        "platforms": [
            {
                "platform": name,
                "monitoring": a.capabilities.monitoring,
                "recording": a.capabilities.recording,
                "chat": a.capabilities.chat,
                "note": a.capabilities.note,
                # only Twitch chat needs the user's own account connected
                "chat_connected": chat_connected if name == "twitch" and a.capabilities.chat else None,
            }
            for name, a in adapters.items()
            if _shown(request.app.state.settings, name)
        ],
        "discord": {"configured": request.app.state.notifier.enabled,
                    "channels": getattr(request.app.state.notifier, "channels", {})},
    }


@router.post("/system/discord/test")
async def discord_test(request: Request, session: Session = Depends(get_session), user: str = CurrentUser):
    notifier = request.app.state.notifier
    if not notifier.enabled:
        raise HTTPException(409, "DISCORD_WEBHOOK_URL não está configurado")
    channels = await notifier.test_channels(request.app.state.settings.dashboard_url)
    ok = all(channels.values())
    audit(session, user, "discord.test", details={"ok": ok, "channels": channels})
    session.commit()
    if not ok:
        failed = ", ".join(k for k, v in channels.items() if not v)
        raise HTTPException(502, f"O Discord rejeitou a mensagem ({failed}). Verifica o URL do webhook.")
    return {"ok": True, "channels": channels}


def _clips_waiting(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(Clip).where(
        Clip.status.in_((ClipStatus.DETECTED.value, ClipStatus.PROCESSING.value))))


@router.get("/system/health")
async def health(request: Request, session: Session = Depends(get_session)):
    settings = request.app.state.settings
    try:
        session.execute(text("SELECT 1"))
        database = {"ok": True}
    except Exception as exc:
        database = {"ok": False, "error": type(exc).__name__}

    bus = request.app.state.bus
    redis = {"configured": hasattr(bus, "ping"), "ok": None}
    if redis["configured"]:
        redis["ok"] = await bus.ping()

    heartbeat = session.get(SystemConfiguration, HEARTBEAT_KEY)
    monitor = {"running": False, "last_tick_at": None, "interval_seconds": settings.monitor_interval_seconds,
               "platforms": {}}
    if heartbeat:
        last = datetime.fromisoformat(heartbeat.value["last_tick_at"])
        age = (datetime.now(timezone.utc) - last).total_seconds()
        monitor.update(
            running=age < settings.monitor_interval_seconds * 3,
            last_tick_at=heartbeat.value["last_tick_at"],
            seconds_since_tick=int(age),
            platforms={name: p for name, p in (heartbeat.value.get("platforms") or {}).items()
                       if _shown(settings, name)},
        )

    recorder = {"running": False, "last_tick_at": None, "active": 0, "buffer_bytes": 0,
                "buffer_limit_bytes": int(settings.recording_max_total_gb * 1024**3),
                "buffer_seconds": settings.recording_buffer_seconds}
    rec_hb = session.get(SystemConfiguration, RECORDER_HEARTBEAT_KEY)
    if rec_hb:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(rec_hb.value["last_tick_at"])).total_seconds()
        recorder.update(rec_hb.value)
        recorder["running"] = age < max(30, settings.recorder_interval_seconds * 6)

    chat = {"running": False, "connected": False, "account": None, "channels": 0, "last_error": None}
    chat_hb = session.get(SystemConfiguration, CHAT_HEARTBEAT_KEY)
    if chat_hb:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(chat_hb.value["last_tick_at"])).total_seconds()
        chat.update(chat_hb.value)
        chat["running"] = age < 60

    chat_youtube = {"available": request.app.state.adapters["youtube"].capabilities.chat, "running": False,
                    "channels": 0, "units_used": 0, "daily_units": settings.youtube_chat_daily_quota,
                    "poll_seconds": None, "paused": False, "last_error": None}
    yt_hb = session.get(SystemConfiguration, YOUTUBE_CHAT_HEARTBEAT_KEY)
    if yt_hb:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(yt_hb.value["last_tick_at"])).total_seconds()
        chat_youtube.update({k: v for k, v in yt_hb.value.items() if k in chat_youtube})
        chat_youtube["running"] = age < 60

    clips_hb = session.get(SystemConfiguration, CLIPS_HEARTBEAT_KEY)
    clips_age = _age(clips_hb.value if clips_hb else None)
    clips = {
        "running": clips_age is not None and clips_age < CLIPS_ALIVE_SECONDS,
        "queued": _clips_waiting(session),
        "ready": session.scalar(select(func.count()).select_from(Clip).where(
            Clip.status == ClipStatus.READY_FOR_REVIEW.value)),
        "bytes": session.scalar(select(func.coalesce(func.sum(Clip.size_bytes), 0))),
        "limit_bytes": int(settings.clips_max_total_gb * 1024**3),
    }

    media = Path(settings.media_dir)
    media.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(media)
    disk = {
        "path": str(media),
        "total_bytes": usage.total,
        "free_bytes": usage.free,
        "used_percent": round(100 * (usage.total - usage.free) / usage.total, 1),
    }
    sim_mode = None
    if settings.simulation_enabled:
        row = session.get(SystemConfiguration, PLATFORM_KEY)
        sim_mode = (row.value if row else {}).get("mode", "ok")
    publisher = {"running": _publisher_running(session), "queued": _publications(session, PublicationStatus.QUEUED),
                 "failed": _publications(session, PublicationStatus.FAILED)}
    return {"database": database, "redis": redis, "monitor": monitor, "recorder": recorder, "chat": chat,
            "chat_youtube": chat_youtube, "clips": clips, "publisher": publisher, "disk": disk, "api": request.app.state.api_errors.summary(),
            "simulation_enabled": settings.simulation_enabled, "simulation_mode": sim_mode}


@router.get("/events")
async def events(request: Request):
    return StreamingResponse(
        sse_stream(request.app.state.bus, request.is_disconnected),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _age(value: dict | None) -> float | None:
    if not value or not value.get("last_tick_at"):
        return None
    return (datetime.now(timezone.utc) - datetime.fromisoformat(value["last_tick_at"])).total_seconds()


@router.get("/system/alerts")
def alerts(request: Request, session: Session = Depends(get_session)):
    """What needs the user's attention right now, for the banner at the top of every page."""
    settings = request.app.state.settings
    out = []

    def add(kind, level, message, link):
        out.append({"kind": kind, "level": level, "message": message, "link": link})

    monitor = session.get(SystemConfiguration, HEARTBEAT_KEY)
    age = _age(monitor.value if monitor else None)
    if age is None or age > settings.monitor_interval_seconds * 3:
        add("monitor_stopped", "error", "O monitor não está a correr: deixas de saber quem entra em direto.", "/saude")
    elif monitor:
        for name, p in (monitor.value.get("platforms") or {}).items():
            if p.get("status") == "error" and _shown(settings, name):
                add("platform_error", "warning", f"{name}: {p.get('last_error') or 'erro na verificação'}", "/saude")

    skipped = session.get(SystemConfiguration, SKIPPED_KEY)
    day_ago = datetime.now(timezone.utc) - timedelta(hours=24)
    recent = [x for x in ((skipped.value or {}).get("recent", []) if skipped else [])
              if datetime.fromisoformat(x["at"]) >= day_ago]
    if recent:
        names = ", ".join(dict.fromkeys(x["streamer"] for x in recent))
        n = len(recent)
        add("moments_skipped", "warning",
            f"{n} {'momento descartado' if n == 1 else 'momentos descartados'} nas últimas 24 h por falta de vídeo "
            f"(gravação falhou ou cortou): {names}.", "/saude")

    pause = load_pause(session)
    if pause["paused"]:
        add("recording_paused", "warning", "As gravações estão em pausa: não estão a ser criados momentos novos.",
            "/streamers")

    live_now = session.scalar(select(func.count()).select_from(Streamer).where(Streamer.is_live.is_(True))) or 0
    recordable_live = session.scalar(select(func.count()).select_from(Streamer).where(
        Streamer.is_live.is_(True), Streamer.recording_enabled.is_(True),
        Streamer.permission_status == PermissionStatus.GRANTED.value)) or 0
    if live_now and not recordable_live and not pause["paused"]:
        add("nothing_recording", "warning",
            f"{live_now} em direto e nenhum com «Gravar» ligado: não estão a ser criados momentos novos.", "/streamers")

    wants_recording = session.scalar(
        select(func.count()).select_from(Streamer).where(Streamer.recording_enabled.is_(True))
    )
    recorder = session.get(SystemConfiguration, RECORDER_HEARTBEAT_KEY)
    rage = _age(recorder.value if recorder else None)
    if wants_recording and (rage is None or rage > max(30, settings.recorder_interval_seconds * 6)):
        add("recorder_stopped", "error", "O gravador não está a correr: os diretos não estão a ser gravados.", "/saude")
    if recorder and recorder.value.get("buffer_limit_bytes"):
        used = recorder.value.get("buffer_bytes", 0) / recorder.value["buffer_limit_bytes"]
        if used > 0.9:
            add("buffer_full", "warning", f"O buffer de gravação está a {round(used * 100)}% do limite.", "/saude")

    for rec, st in session.execute(
        select(Recording, Streamer).join(Streamer, Recording.streamer_id == Streamer.id)
        .where(Recording.status == "FAILED")
    ).all():
        add("recording_failed", "error",
            f"A gravação de {st.display_name or st.username} falhou: {rec.error or 'sem imagens novas'}", "/diretos")

    status = TwitchUserTokenStore(request.app.state.session_factory, request.app.state.vault,
                                  request.app.state.twitch_user_auth).status()
    if status.get("needs_reconnect"):
        add("chat_reconnect", "warning", "A autorização do chat da Twitch expirou: volta a ligar.", "/integracoes")
    elif status.get("connected"):
        chat = session.get(SystemConfiguration, CHAT_HEARTBEAT_KEY)
        twitch_recording = session.scalar(
            select(func.count()).select_from(Recording).join(Streamer, Recording.streamer_id == Streamer.id)
            .where(Streamer.platform == "twitch", Recording.status.in_(ACTIVE_RECORDING))
        )
        cage = _age(chat.value if chat else None)
        if twitch_recording and (cage is None or cage > 60):
            add("chat_stopped", "warning", "O leitor de chat não está a correr: a deteção só usa o áudio.", "/saude")

    if request.app.state.adapters["youtube"].capabilities.chat:
        yt = session.get(SystemConfiguration, YOUTUBE_CHAT_HEARTBEAT_KEY)
        youtube_recording = session.scalar(
            select(func.count()).select_from(Recording).join(Streamer, Recording.streamer_id == Streamer.id)
            .where(Streamer.platform == "youtube", Recording.status.in_(ACTIVE_RECORDING))
        )
        yage = _age(yt.value if yt else None)
        if youtube_recording and (yage is None or yage > 60):
            add("chat_stopped", "warning", "O leitor de chat do YouTube não está a correr: a deteção só usa o áudio.",
                "/saude")
        elif youtube_recording and yt.value.get("paused"):
            add("youtube_chat_paused", "warning", yt.value.get("last_error") or "Chat do YouTube em pausa.", "/saude")

    api = request.app.state.api_errors.summary()
    if not api["ok"]:
        last = api["last"]
        add("api_errors", "error", f"A API teve {api['errors']} erro(s) interno(s) nos últimos "
            f"{api['window_minutes']} min (último: {last['method']} {last['path']}).", "/saude")

    if _clips_waiting(session):
        clips = session.get(SystemConfiguration, CLIPS_HEARTBEAT_KEY)
        age = _age(clips.value if clips else None)
        if age is None or age > CLIPS_ALIVE_SECONDS:
            add("clips_stopped", "error", "O gerador de clips não está a correr: há clips à espera.", "/saude")

    if _publications(session, PublicationStatus.QUEUED) and not _publisher_running(session):
        add("publisher_stopped", "error", "O serviço de publicação não está a correr: há envios à espera.", "/clips")

    media = Path(settings.media_dir)
    media.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(media)
    used_percent = 100 * (usage.total - usage.free) / usage.total
    if used_percent > 90:
        add("disk_full", "warning", f"Disco a {round(used_percent)}%: gravações e momentos podem falhar.", "/saude")
    return out
