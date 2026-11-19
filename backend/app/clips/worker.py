"""Renders queued clips one at a time. Only reads moment videos and writes to media/clips."""

import asyncio
import logging
import shutil
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from app.clips.render import ClipJob, RenderResult
from app.clips.storage import clips_dir, stored_file
from app.clips.subtitles import repair_cue_times
from app.models import Clip, ClipStatus, DetectedEvent, Streamer, SystemConfiguration, utcnow

log = logging.getLogger("clipper.clips")

HEARTBEAT_KEY = "clips:heartbeat"
HEARTBEAT_SECONDS = 15  # also while rendering, which takes longer than the "alive" limit


class ClipWorker:
    def __init__(self, session_factory, media_root, render: Callable[[Path, Path, ClipJob], RenderResult], bus=None,
                 notifier=None, dashboard_url: str = ""):
        self._sf = session_factory
        self._media = Path(media_root)
        self._render = render
        self._bus = bus
        self._notifier = notifier
        self._dashboard_url = dashboard_url.rstrip("/")

    def recover(self) -> None:
        """After a restart: whatever was being rendered goes back to the queue, half-written files go away."""
        for part in clips_dir(self._media).glob("*.part.mp4"):
            part.unlink(missing_ok=True)
        for folder in clips_dir(self._media).glob("*.text"):
            shutil.rmtree(folder, ignore_errors=True)
        with self._sf() as s:
            for clip in s.scalars(select(Clip).where(Clip.status == ClipStatus.PROCESSING.value)):
                clip.status = ClipStatus.DETECTED.value
            s.commit()

    def _heartbeat(self, now: datetime) -> None:
        with self._sf() as s:
            row = s.get(SystemConfiguration, HEARTBEAT_KEY)
            value = {"last_tick_at": now.isoformat()}
            if row is None:
                s.add(SystemConfiguration(key=HEARTBEAT_KEY, value=value))
            else:
                row.value = value
            s.commit()

    async def _announce(self, clip_id, status: str) -> None:
        if self._bus is None:
            return
        try:
            await self._bus.publish("clip.updated", {"id": str(clip_id), "status": status})
        except Exception:  # the dashboard also refreshes by itself
            log.warning("clip event not sent", extra={"clip": str(clip_id)})

    def _claim(self) -> tuple | None:
        with self._sf() as s:
            clip = s.scalars(
                select(Clip).where(Clip.status == ClipStatus.DETECTED.value).order_by(Clip.created_at, Clip.id).limit(1)
            ).first()
            if clip is None:
                return None
            clip.status = ClipStatus.PROCESSING.value
            clip.error = None
            event = s.get(DetectedEvent, clip.event_id)
            source = stored_file(self._media, event.footage_path if event else None)
            cues = repair_cue_times(clip.subtitle_cues) if clip.subtitle_cues is not None else None
            job = ClipJob(title=clip.title, cues=cues, language=clip.subtitle_language,
                          background_blur=clip.background_blur, background_dim=clip.background_dim,
                          streamer=s.get(Streamer, clip.streamer_id).username,
                          category=event.category_name if event else None,
                          peak_seconds=(event.event_at - clip.start_at).total_seconds() if event else 0,
                          template=clip.template, show_subtitles=clip.subtitles_enabled,
                          crop_x=(clip.template_options or {}).get("crop_x", 0.5),
                          fill=(clip.template_options or {}).get("fill", 1.0))
            s.commit()
            return clip.id, source, job

    async def _render_alive(self, source: Path, out: Path, job: ClipJob) -> RenderResult:
        task = asyncio.create_task(asyncio.to_thread(self._render, source, out, job))
        while True:
            done, _ = await asyncio.wait({task}, timeout=HEARTBEAT_SECONDS)
            if done:
                return task.result()
            self._heartbeat(utcnow())

    async def _notify(self, details: dict) -> None:
        if self._notifier is None:
            return
        try:
            await self._notifier.clip_ready(**details, link=f"{self._dashboard_url}/clips")
        except Exception:  # the clip is fine either way
            log.warning("clip notification failed", extra={"streamer": details["streamer_name"]})

    def _finish(self, clip_id, now: datetime, out: Path, result: RenderResult) -> dict | None:
        with self._sf() as s:
            clip = s.get(Clip, clip_id)
            if clip is None:  # deleted meanwhile (e.g. with its streamer)
                out.unlink(missing_ok=True)
                return None
            clip.status = ClipStatus.READY_FOR_REVIEW.value
            clip.video_path = str(out)
            clip.duration_seconds = result.duration_seconds
            clip.width, clip.height = result.width, result.height
            clip.size_bytes = result.size_bytes
            clip.subtitle_language = result.language
            clip.subtitle_cues = result.cues
            clip.subtitle_error = result.subtitle_error
            clip.title = clip.title or result.title  # what the user wrote always stays
            clip.hashtags = clip.hashtags or result.hashtags
            clip.rendered_at = now
            clip.reviewed_at = None
            s.commit()
            st = s.get(Streamer, clip.streamer_id)
            event = s.get(DetectedEvent, clip.event_id)
            return {"streamer_name": st.display_name or st.username, "platform": clip.platform,
                    "engagement": clip.engagement, "duration_seconds": result.duration_seconds,
                    "category": event.category_name}

    def _fail(self, clip_id, message: str) -> None:
        log.error("clip failed", extra={"clip": str(clip_id), "error": message})
        with self._sf() as s:
            clip = s.get(Clip, clip_id)
            if clip is not None:
                clip.status = ClipStatus.FAILED.value
                clip.error = message[:500]
                s.commit()

    async def tick(self, now: datetime | None = None) -> bool:
        """Render the oldest queued clip. Returns whether there was one."""
        now = now or utcnow()
        self._heartbeat(now)
        claimed = self._claim()
        if claimed is None:
            return False
        clip_id, source, job = claimed
        await self._announce(clip_id, ClipStatus.PROCESSING.value)
        if source is None:
            self._fail(clip_id, "O vídeo do momento já não existe (apagado pela política de retenção)")
            await self._announce(clip_id, ClipStatus.FAILED.value)
            return True
        out = clips_dir(self._media) / f"{clip_id}.mp4"
        try:
            result = await self._render_alive(source, out, job)
        except Exception as exc:  # one bad clip must not stop the queue
            self._fail(clip_id, f"{type(exc).__name__}: {exc}")
            await self._announce(clip_id, ClipStatus.FAILED.value)
            return True
        details = self._finish(clip_id, now, out, result)
        if details is not None:
            log.info("clip ready", extra={"clip": str(clip_id), "bytes": result.size_bytes})
            await self._announce(clip_id, ClipStatus.READY_FOR_REVIEW.value)
            await self._notify(details)
        return True
