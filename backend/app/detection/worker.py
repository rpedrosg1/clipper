"""Detection worker (Phase 4): reads finished buffer segments, measures signals, finds moments.

Per recorded livestream: every finished segment is measured once (the newest one is skipped
while it is still being written), one sample per second is fed to that stream's MomentDetector,
and each moment becomes a DetectedEvent. The clip window (before/after the peak) is copied out
of the rolling buffer right away into <media>/events/<id>.mp4, so buffer pruning cannot lose it.

Signals: audio loudness, and when the chat reader has data for that second (python -m app.chat):
messages per second and reactions (emotes + laughs) per second, both smoothed over 3 seconds.
`chat_offset_seconds` maps a video second to the chat second that reacts to it.
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from sqlalchemy import delete, select

from app.chat.counter import chat_extra
from app.chat.store import ChatStore
from app.detection.audio import segment_loudness
from app.detection.scoring import DetectorConfig, Moment, MomentDetector, window_for
from app.models import (
    ACTIVE_RECORDING,
    AuditLog,
    Clip,
    DetectedEvent,
    EventStatus,
    Livestream,
    Recording,
    Streamer,
    SystemConfiguration,
)
from app.recording.buffer import extract_window, footage_seconds, list_segments
from app.settings_store import load_detection

log = logging.getLogger("clipper.detector")
PRUNED = "Vídeo apagado pela política de retenção"

SKIPPED_KEY = "detection:skipped"  # moments thrown away for lack of video, shown as a warning
SKIPPED_KEEP = 50


class ShortFootage(Exception):
    pass


@dataclass
class _Track:
    detector: MomentDetector
    directory: Path
    streamer_id: uuid.UUID
    platform: str
    name: str
    since: datetime  # ignore footage older than this
    last_start: datetime | None = None
    pending: list[Moment] = field(default_factory=list)


class DetectionWorker:
    def __init__(
        self,
        session_factory,
        *,
        media_root: Path,
        bus,
        config: DetectorConfig,
        loudness: Callable[[Path], list[float]] = segment_loudness,
        extract: Callable = extract_window,
        probe: Callable[[Path], float] = footage_seconds,
        min_footage_seconds: int = 40,
        before_seconds: int = 40,
        after_seconds: int = 15,
        startup_lookback_seconds: int = 60,
        chat: ChatStore | None = None,
        chat_offset_seconds: int = 0,
        chat_wait_seconds: int = 150,
        footage_keep_days: int = 7,
        footage_max_bytes: int = 10 * 1024**3,
        notifier=None,
        dashboard_url: str = "",
    ):
        self._sf = session_factory
        self._events_dir = Path(media_root) / "events"
        self._bus = bus
        self._config = config
        self._loudness = loudness
        self._extract = extract
        self._probe = probe
        self._min_footage = min_footage_seconds
        self._before = before_seconds
        self._after = after_seconds
        self._analysed: dict = {}  # livestream -> start of the last analysed segment, kept across pauses
        self._lookback = timedelta(seconds=startup_lookback_seconds)
        self._tracks: dict[uuid.UUID, _Track] = {}
        self._chat = chat
        self._chat_offset = timedelta(seconds=chat_offset_seconds)
        self._chat_wait = timedelta(seconds=chat_wait_seconds)
        self._tick_at: datetime | None = None
        self._footage_keep = timedelta(days=footage_keep_days)
        self._footage_max = footage_max_bytes
        self._last_prune: datetime | None = None
        self._notifier = notifier
        self._dashboard_url = dashboard_url.rstrip("/")

    @property
    def config(self) -> DetectorConfig:
        return self._config

    @property
    def chat_offset_seconds(self) -> int:
        return int(self._chat_offset.total_seconds())

    def _apply_saved_settings(self, s) -> None:
        saved = load_detection(s)
        if saved is None:
            return
        cfg = replace(self._config, engagement_threshold=saved.engagement_threshold,
                      weights=saved.weights.model_dump())
        if cfg != self._config:
            log.info("detection settings applied", extra={"threshold": cfg.engagement_threshold,
                                                          "weights": cfg.weights})
            self._config = cfg
            for track in self._tracks.values():
                track.detector.cfg = cfg  # baselines are kept; only scoring changes
        self._chat_offset = timedelta(seconds=saved.chat_offset_seconds)

    def _chat_ready(self, track: _Track, seg_end: datetime) -> bool:
        """False while the chat of this segment is expected soon (YouTube chat is read in batches)."""
        if self._chat is None or self._tick_at is None or self._tick_at - seg_end >= self._chat_wait:
            return True
        latest = self._chat.latest(str(track.streamer_id))
        if latest is None or self._tick_at - latest > timedelta(minutes=5):
            return True  # this channel's chat is not being read: do not hold the video back
        return latest >= seg_end + self._chat_offset - timedelta(seconds=1)

    async def tick(self, now: datetime) -> None:
        self._tick_at = now
        with self._sf() as s:
            self._apply_saved_settings(s)
            rows = s.execute(
                select(Recording, Livestream, Streamer)
                .join(Livestream, Recording.livestream_id == Livestream.id)
                .join(Streamer, Recording.streamer_id == Streamer.id)
                .where(Recording.status.in_(ACTIVE_RECORDING) | Recording.livestream_id.in_(list(self._tracks)))
            ).all()
            info = {
                rec.livestream_id: (rec, lv, st, rec.status in ACTIVE_RECORDING and lv.ended_at is None)
                for rec, lv, st in rows
            }

        for lid, (rec, lv, st, active) in info.items():
            track = self._tracks.get(lid)
            if track is None:
                track = _Track(
                    detector=MomentDetector(self._config),
                    directory=Path(rec.segment_dir),
                    streamer_id=st.id,
                    platform=st.platform,
                    name=st.display_name or st.username,
                    since=max(rec.started_at, now - self._lookback),
                    last_start=self._analysed.get(lid),  # e.g. resumed after a pause
                )
                self._tracks[lid] = track
            moments = await self._process(track, active)
            if track.last_start:
                self._analysed[lid] = track.last_start
            if not active:
                moments += track.detector.flush()
                del self._tracks[lid]
            for m in moments:
                await self._save(lid, track, m)

        for lid in [lid for lid in self._tracks if lid not in info]:  # recording/livestream deleted
            del self._tracks[lid]

        if self._last_prune is None or now - self._last_prune >= timedelta(minutes=1):
            await self.prune_footage(now)
            self._last_prune = now

    async def prune_footage(self, now: datetime) -> None:
        """Retention for moment videos: drop those older than the limit, then the oldest while over the cap.

        Moments rated 👍 are waiting to become clips: the age limit does not apply to them, and when space runs out
        they go last. The DetectedEvent stays (with the reason); only the video file goes.
        """
        with self._sf() as s:
            rows = s.scalars(
                select(DetectedEvent).where(DetectedEvent.footage_path.is_not(None)).order_by(DetectedEvent.event_at)
            ).all()
            rows = sorted(rows, key=lambda e: e.rating == "good")  # stable: oldest first within each group
            sizes = {e.id: (Path(e.footage_path).stat().st_size if Path(e.footage_path).is_file() else 0) for e in rows}
            total = sum(sizes.values())
            for e in rows:
                too_old = e.rating != "good" and e.event_at < now - self._footage_keep
                if not too_old and total <= self._footage_max:
                    continue
                Path(e.footage_path).unlink(missing_ok=True)
                total -= sizes[e.id]
                reason = "mais antigo que o limite" if too_old else "limite de espaço atingido"
                e.footage_path = None
                e.error = f"{PRUNED} ({reason})"
                log.info("moment footage pruned", extra={"event": str(e.id), "reason": reason})
            s.commit()
        self._drop_unrated_without_video()

    def _drop_unrated_without_video(self) -> None:
        """Unrated moments whose video the retention removed: nothing left to see, rate or learn from.

        Rated ones stay (they feed the calibration), and so does any moment with a clip.
        """
        with self._sf() as s:
            ids = s.scalars(select(DetectedEvent.id).where(
                DetectedEvent.rating.is_(None), DetectedEvent.footage_path.is_(None),
                DetectedEvent.error.like(PRUNED + "%"),
                DetectedEvent.id.not_in(select(Clip.event_id)))).all()
            if not ids:
                return
            s.execute(delete(DetectedEvent).where(DetectedEvent.id.in_(ids)))
            s.add(AuditLog(actor="detector", action="moment.delete", entity_type="moment",
                           details={"reason": "sem vídeo e sem avaliação", "count": len(ids)}))
            s.commit()
        log.info("unrated moments without video removed", extra={"count": len(ids)})

    async def _process(self, track: _Track, active: bool) -> list[Moment]:
        segs = list_segments(track.directory)
        if active and segs:
            segs = segs[:-1]  # still being written
        moments: list[Moment] = []
        for i, seg in enumerate(segs):
            if seg.start < track.since or (track.last_start and seg.start <= track.last_start):
                continue
            seg_end = segs[i + 1].start if i + 1 < len(segs) else seg.start + timedelta(seconds=10)
            if active and not self._chat_ready(track, seg_end):
                break  # resumes here on a later tick
            try:
                values = await asyncio.to_thread(self._loudness, seg.path)
            except Exception:  # one unreadable segment must not stop detection
                log.exception("audio measurement failed", extra={"segment": seg.path.name})
                values = []
            chat = self._chat_window(track, seg.start, len(values))
            for i, v in enumerate(values):
                at = seg.start + timedelta(seconds=i)
                moments += track.detector.add(at, {"audio_loudness": v, **self._chat_signals(chat, at)})
            track.last_start = seg.start
        return moments

    def _chat_window(self, track: _Track, start: datetime, seconds: int) -> dict:
        if self._chat is None or seconds == 0:
            return {}
        first = start + self._chat_offset - timedelta(seconds=1)
        return self._chat.read(str(track.streamer_id), first, first + timedelta(seconds=seconds + 2))

    def _chat_signals(self, chat: dict, at: datetime) -> dict:
        center = at + self._chat_offset
        if center not in chat:
            return {}  # no chat data for this second: the signal is left out, not zero
        near = [chat[t] for t in (center - timedelta(seconds=1), center, center + timedelta(seconds=1)) if t in chat]
        return {
            "chat_rate": sum(r.get("m", 0) for r in near) / len(near),
            "reaction_rate": sum(r.get("e", 0) + r.get("l", 0) for r in near) / len(near),
        }

    def _remember_skip(self, streamer_id: uuid.UUID, name: str, at: datetime, reason: str) -> None:
        with self._sf() as s:
            row = s.get(SystemConfiguration, SKIPPED_KEY)
            recent = list(row.value.get("recent", [])) if row else []
            recent.append({"at": at.isoformat(), "streamer": name, "streamer_id": str(streamer_id), "reason": reason})
            value = {"recent": recent[-SKIPPED_KEEP:]}
            if row is None:
                s.add(SystemConfiguration(key=SKIPPED_KEY, value=value))
            else:
                row.value = value
            s.commit()

    async def _save(self, livestream_id: uuid.UUID, track: _Track, m: Moment) -> None:
        start, end = window_for(m, self._before, self._after)
        signals = dict(m.signals)
        if self._chat is not None:  # recorded for M6 to judge, not part of the score
            center = m.peak_at + self._chat_offset
            rows = self._chat.read(str(track.streamer_id), center - timedelta(seconds=15), center + timedelta(seconds=16))
            extra = chat_extra(rows, center)
            if extra:
                signals["chat_extra"] = extra
        event = DetectedEvent(
            id=uuid.uuid4(),
            streamer_id=track.streamer_id,
            livestream_id=livestream_id,
            platform=track.platform,
            event_at=m.peak_at,
            window_start=start,
            window_end=end,
            event_type=m.event_type,
            signals=signals,
            confidence=m.confidence,
            engagement=m.engagement,
            status=EventStatus.DETECTED.value,
        )
        out = self._events_dir / f"{event.id}.mp4"
        try:
            await asyncio.to_thread(self._extract, track.directory, start, end, out)
            seconds = await asyncio.to_thread(self._probe, out)
            if seconds < self._min_footage:
                raise ShortFootage(f"só {seconds:.0f} s de vídeo (mínimo {self._min_footage} s)")
            event.footage_path = str(out)
        except Exception as exc:  # a moment without its video is useless: report it, keep nothing
            out.unlink(missing_ok=True)
            reason = f"{type(exc).__name__}: {exc}"[:300]
            log.error("moment dropped: no usable footage", extra={
                "streamer": str(track.streamer_id), "at": m.peak_at.isoformat(), "error": reason})
            self._remember_skip(track.streamer_id, track.name, m.peak_at, reason)
            return
        with self._sf() as s:
            live = s.get(Livestream, livestream_id)
            if live is not None:  # what the stream was showing when this moment was found
                event.category_id, event.category_name = live.category_id, live.category_name
            s.add(event)
            s.commit()
        log.info("moment detected", extra={
            "event": str(event.id), "streamer": str(track.streamer_id), "type": m.event_type,
            "engagement": m.engagement, "confidence": m.confidence, "at": m.peak_at.isoformat(),
        })
        if self._notifier is not None:
            try:
                await self._notifier.moment_detected(
                    streamer_name=track.name, platform=track.platform, event_type=m.event_type,
                    engagement=m.engagement, link=f"{self._dashboard_url}/momentos")
            except Exception:  # a notification must never stop detection
                log.exception("moment notification failed")
        await self._bus.publish("event.detected", {
            "id": str(event.id), "streamer_id": str(track.streamer_id), "event_at": m.peak_at.isoformat(),
            "engagement": m.engagement, "status": event.status,
        })
