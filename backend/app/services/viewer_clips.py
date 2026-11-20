"""Clips made by viewers around each Twitch moment (M7), as one more sign that something happened.

Viewers clip what they just watched, so clips created from a little before the moment until a few minutes after
it point at the same thing. Asked once, when the moment is old enough for those clips to exist.
Official API (docs read 2026-11-19): GET /helix/clips with broadcaster_id, started_at and ended_at (app token).
Not documented: whether the window filters on created_at, so the clips are also checked by their created_at.
"""

import logging
from datetime import datetime, timedelta

from sqlalchemy import select

from app.models import DetectedEvent, Streamer

log = logging.getLogger("clipper.viewer_clips")

WAIT = timedelta(minutes=10)  # viewers need a moment to clip it
GIVE_UP = timedelta(days=14)  # clips stay on Twitch: rated moments of the last days can be measured too
AFTER_PEAK = timedelta(minutes=3)  # clips created up to this long after the peak count
BATCH = 20  # moments per tick


class ViewerClips:
    def __init__(self, session_factory, adapter):
        self._sf = session_factory
        self._adapter = adapter

    def _pending(self, now: datetime) -> list[tuple]:
        with self._sf() as s:
            rows = s.execute(
                select(DetectedEvent.id, DetectedEvent.window_start, DetectedEvent.event_at, DetectedEvent.signals,
                       Streamer.platform_user_id)
                .join(Streamer, Streamer.id == DetectedEvent.streamer_id)
                .where(DetectedEvent.platform == "twitch", Streamer.platform_user_id.is_not(None),
                       DetectedEvent.event_at <= now - WAIT, DetectedEvent.event_at >= now - GIVE_UP)
                .order_by(DetectedEvent.event_at)
            ).all()
        return [r for r in rows if "viewer_clips" not in (r.signals or {})][:BATCH]

    async def tick(self, now: datetime) -> None:
        for moment_id, start, peak, _, broadcaster in self._pending(now):
            try:
                clips = await self._adapter.clips(broadcaster, start - timedelta(minutes=1), peak + AFTER_PEAK + timedelta(minutes=1))
            except Exception as exc:  # asked again on a later tick
                log.warning("viewer clips not read", extra={"moment": str(moment_id), "error": str(exc)[:200]})
                return
            near = [c for c in clips if start <= c["created_at"] <= peak + AFTER_PEAK]
            with self._sf() as s:
                e = s.get(DetectedEvent, moment_id)
                if e is None:
                    continue
                e.signals = {**(e.signals or {}), "viewer_clips": {
                    "count": len(near), "views": sum(c["views"] for c in near), "checked_at": now.isoformat()}}
                s.commit()
