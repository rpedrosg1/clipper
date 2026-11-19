"""Decides what is being recorded, and keeps it that way.

Runs in its own worker (python -m app.recorder), independent from the monitor: it only reads
which livestreams are open. A livestream is recorded when its streamer has permission GRANTED,
recording enabled, and the platform adapter declares recording support.

Rules:
- one Recording row per livestream (unique) and one process per livestream: never recorded twice;
- a process that exits or stalls is restarted with backoff (5 s doubling, max 60 s);
- no new footage for `fail_after_seconds` -> FAILED, reported once (Discord + audit), retries go on;
  footage flowing again -> RECORDING;
- livestream ended, permission withdrawn or recording disabled -> process stopped, row STOPPED;
- all recordings paused (M11) -> every process stopped, rows STOPPED "paused"; resuming reuses the same rows.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    ACTIVE_RECORDING,
    AuditLog,
    Livestream,
    PermissionStatus,
    Recording,
    RecordingStatus,
    Streamer,
    SystemConfiguration,
)
from app.recording.buffer import buffer_usage, list_segments, prune
from app.recording.pause import load_pause
from app.recording.process import segmenter_argv, source_argv

log = logging.getLogger("clipper.recorder")

HEARTBEAT_KEY = "recorder:heartbeat"
ACTOR = "recorder"
MAX_BACKOFF = 60


@dataclass
class _Active:
    handle: object
    started_at: datetime
    streamer_id: uuid.UUID


class RecordingManager:
    def __init__(
        self,
        session_factory,
        *,
        adapters: dict,
        notifier,
        bus,
        media_root: Path,
        start_process: Callable[[list[str], list[str], Path], Awaitable[object]],
        buffer_seconds: int,
        max_total_bytes: int,
        segment_seconds: int,
        quality: str,
        stall_seconds: int,
        fail_after_seconds: int,
        dashboard_url: str,
        streamlink: str = "streamlink",
        ffmpeg: str = "ffmpeg",
    ):
        self._paused = False
        self._sf = session_factory
        self._adapters = adapters
        self._notifier = notifier
        self._bus = bus
        self._root = Path(media_root) / "buffer"
        self._start_process = start_process
        self._buffer_seconds = buffer_seconds
        self._max_total_bytes = max_total_bytes
        self._segment_seconds = segment_seconds
        self._quality = quality
        self._stall = timedelta(seconds=stall_seconds)
        self._fail_after = timedelta(seconds=fail_after_seconds)
        self._dashboard_url = dashboard_url
        self._streamlink = streamlink
        self._ffmpeg = ffmpeg

        self._active: dict[uuid.UUID, _Active] = {}
        self._retry_at: dict[uuid.UUID, datetime] = {}
        self._fails: dict[uuid.UUID, int] = {}
        self._progress: dict[uuid.UUID, datetime] = {}  # last time new footage was seen
        self._outbox: list[tuple[str, dict]] = []

    # --------------------------------------------------------------- helpers
    def segment_dir(self, streamer_id: uuid.UUID) -> Path:
        return self._root / str(streamer_id)

    def _newest_footage(self, streamer_id: uuid.UUID) -> datetime | None:
        segs = list_segments(self.segment_dir(streamer_id))
        return segs[-1].end if segs else None

    @staticmethod
    def _row(s: Session, livestream_id: uuid.UUID) -> Recording | None:
        return s.scalars(select(Recording).where(Recording.livestream_id == livestream_id)).first()

    @staticmethod
    def _audit(s: Session, action: str, rec: Recording, details: dict | None = None) -> None:
        s.add(AuditLog(actor=ACTOR, action=action, entity_type="recording", entity_id=str(rec.id), details=details))

    def _wanted(self, s: Session) -> dict[uuid.UUID, tuple[Livestream, Streamer]]:
        rows = s.execute(
            select(Livestream, Streamer).join(Streamer, Livestream.streamer_id == Streamer.id)
            .where(Livestream.ended_at.is_(None))
        ).all()
        wanted = {}
        for lv, st in rows:
            adapter = self._adapters.get(st.platform)
            if (
                st.recording_enabled
                and st.permission_status == PermissionStatus.GRANTED.value
                and adapter is not None
                and adapter.capabilities.recording
            ):
                wanted[lv.id] = (lv, st)
        return wanted

    def _forget(self, livestream_id: uuid.UUID) -> None:
        for d in (self._retry_at, self._fails, self._progress):
            d.pop(livestream_id, None)

    # ------------------------------------------------------------------ tick
    async def tick(self, now: datetime) -> None:
        with self._sf() as s:
            self._paused = load_pause(s)["paused"]
            wanted = {} if self._paused else self._wanted(s)
            await self._stop_unwanted(s, wanted, now)
            await self._check_active(s, wanted, now)
            self._check_waiting(s, wanted, now)
            await self._start_missing(s, wanted, now)
            s.commit()

        recording = {str(act.streamer_id) for act in self._active.values()}
        prune(self._root, self._buffer_seconds, self._max_total_bytes, now, recording=recording)
        usage = buffer_usage(self._root)
        with self._sf() as s:
            value = {
                "last_tick_at": now.isoformat(),
                "active": len(self._active),
                "buffer_bytes": usage,
                "buffer_limit_bytes": self._max_total_bytes,
                "buffer_seconds": self._buffer_seconds,
                "paused": self._paused,
            }
            row = s.get(SystemConfiguration, HEARTBEAT_KEY)
            if row:
                row.value = value
            else:
                s.add(SystemConfiguration(key=HEARTBEAT_KEY, value=value))
            s.commit()
        await self._bus.publish("recorder.tick", value)
        await self._flush()

    async def _stop_unwanted(self, s: Session, wanted: dict, now: datetime) -> None:
        open_rows = s.scalars(select(Recording).where(Recording.status.in_(ACTIVE_RECORDING))).all()
        for rec in open_rows:
            if rec.livestream_id in wanted:
                continue
            lv = s.get(Livestream, rec.livestream_id)
            if lv is None or lv.ended_at is not None:
                reason = "stream_ended"
            else:
                reason = "paused" if self._paused else "recording_disabled"
            act = self._active.pop(rec.livestream_id, None)
            if act:
                await act.handle.stop()
            rec.status = RecordingStatus.STOPPED.value
            rec.stop_reason = reason
            rec.ended_at = now
            self._forget(rec.livestream_id)
            self._audit(s, "recording.stopped", rec, {"reason": reason})
            log.info("recording stopped", extra={"livestream": str(rec.livestream_id), "reason": reason})
        # processes whose livestream (and row) were deleted
        for lid in [lid for lid in self._active if lid not in wanted]:
            await self._active.pop(lid).handle.stop()
            self._forget(lid)

    async def _check_active(self, s: Session, wanted: dict, now: datetime) -> None:
        for lid, act in list(self._active.items()):
            rec = self._row(s, lid)
            if rec is None:
                continue
            newest = self._newest_footage(act.streamer_id)
            if newest and newest > self._progress.get(lid, rec.started_at):
                self._progress[lid] = newest
                rec.last_segment_at = newest
                if rec.status != RecordingStatus.RECORDING.value:
                    log.info("recording recovered", extra={"livestream": str(lid)})
                    rec.status, rec.error = RecordingStatus.RECORDING.value, None

            error = None
            if act.handle.running:
                last = max(act.started_at, newest) if newest else act.started_at
                if now - last <= self._stall:
                    continue
                error = f"Sem imagens novas há {int((now - last).total_seconds())} s; a reiniciar"
                await act.handle.stop()
            self._on_exit(s, rec, act, error or act.handle.last_error, now)

    def _on_exit(self, s: Session, rec: Recording, act: _Active, error: str | None, now: datetime) -> None:
        lid = rec.livestream_id
        del self._active[lid]
        progressed = self._progress.get(lid, rec.started_at) > act.started_at
        self._fails[lid] = 1 if progressed else self._fails.get(lid, 0) + 1
        backoff = min(MAX_BACKOFF, 5 * 2 ** (self._fails[lid] - 1))
        self._retry_at[lid] = now + timedelta(seconds=backoff)
        rec.error = (error or "O processo de gravação terminou")[:500]
        log.warning("recording interrupted", extra={"livestream": str(lid), "error": rec.error, "retry_in": backoff})
        self._mark_failed_or_reconnecting(s, rec, now)

    def _mark_failed_or_reconnecting(self, s: Session, rec: Recording, now: datetime) -> None:
        if rec.status == RecordingStatus.FAILED.value:
            return
        last = self._progress.get(rec.livestream_id, rec.started_at)
        if now - last > self._fail_after:
            rec.status = RecordingStatus.FAILED.value
            self._audit(s, "recording.failed", rec, {"error": rec.error})
            log.error("recording failed", extra={"livestream": str(rec.livestream_id), "error": rec.error})
            st = s.get(Streamer, rec.streamer_id)
            self._outbox.append(("recording_failed", {
                "streamer_name": st.display_name or st.username, "platform": st.platform,
                "error": rec.error, "dashboard_url": self._dashboard_url,
            }))
        else:
            rec.status = RecordingStatus.RECONNECTING.value

    def _check_waiting(self, s: Session, wanted: dict, now: datetime) -> None:
        for lid in wanted:
            if lid in self._active:
                continue
            rec = self._row(s, lid)
            if rec is not None and rec.status == RecordingStatus.RECONNECTING.value:
                self._mark_failed_or_reconnecting(s, rec, now)

    async def _start_missing(self, s: Session, wanted: dict, now: datetime) -> None:
        for lid, (lv, st) in wanted.items():
            if lid in self._active:
                continue
            retry = self._retry_at.get(lid)
            if retry and now < retry:
                continue
            directory = self.segment_dir(st.id)
            rec = self._row(s, lid)
            new = rec is None
            if new:
                rec = Recording(
                    livestream_id=lid, streamer_id=st.id, status=RecordingStatus.RECORDING.value,
                    quality=self._quality, segment_dir=str(directory), started_at=now, restarts=0,
                )
                s.add(rec)
                s.flush()
            else:
                rec.restarts += 1
                if rec.status == RecordingStatus.STOPPED.value:  # resumed after a worker restart
                    rec.ended_at, rec.stop_reason = None, None
                if rec.status != RecordingStatus.FAILED.value:
                    rec.status = RecordingStatus.RECORDING.value
            self._progress.setdefault(lid, now)
            try:
                handle = await self._start_process(
                    source_argv(st.platform, st.stream_url, self._quality, self._streamlink, self._ffmpeg,
                                stream_id=lv.platform_stream_id),
                    segmenter_argv(directory, self._segment_seconds, self._ffmpeg),
                    directory,
                )
            except Exception as exc:  # e.g. binary missing: report, retry later
                self._fails[lid] = self._fails.get(lid, 0) + 1
                self._retry_at[lid] = now + timedelta(seconds=MAX_BACKOFF)
                rec.error = f"Não foi possível iniciar a gravação: {type(exc).__name__}: {exc}"[:500]
                log.exception("recording start failed", extra={"livestream": str(lid)})
                if rec.status != RecordingStatus.FAILED.value:
                    rec.status = RecordingStatus.RECONNECTING.value
                self._mark_failed_or_reconnecting(s, rec, now)
                continue
            self._active[lid] = _Active(handle, now, st.id)
            if new:
                self._audit(s, "recording.started", rec, {"quality": self._quality})
                log.info("recording started", extra={"streamer": st.username, "platform": st.platform})
                self._outbox.append(("recording_started", {
                    "streamer_name": st.display_name or st.username, "platform": st.platform,
                    "quality": self._quality, "dashboard_url": self._dashboard_url,
                }))

    async def _flush(self) -> None:
        outbox, self._outbox = self._outbox, []
        for kind, kw in outbox:
            try:
                await getattr(self._notifier, kind)(**kw)
            except Exception:  # notifications must never stop recording
                log.exception("recording notification failed", extra={"kind": kind})

    # -------------------------------------------------------------- shutdown
    async def shutdown(self, now: datetime) -> None:
        with self._sf() as s:
            for lid, act in list(self._active.items()):
                await act.handle.stop()
                rec = self._row(s, lid)
                if rec is not None:
                    rec.status, rec.stop_reason, rec.ended_at = RecordingStatus.STOPPED.value, "shutdown", now
            s.commit()
        self._active.clear()
