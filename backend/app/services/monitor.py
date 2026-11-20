import logging
import uuid
from collections import defaultdict
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, Livestream, Streamer, SystemConfiguration, utcnow
from app.platforms.base import (
    LiveStatus,
    PlatformError,
    RateLimited,
    StreamerRef,
)
from app.services.notifier import NotificationInfo
from app.services.streams import end_stream

log = logging.getLogger("clipper.monitor")

HEARTBEAT_KEY = "monitor:heartbeat"
NOTIFY_WINDOW = timedelta(minutes=15)


class Monitor:
    """Polls platform adapters and turns status changes into livestream records.

    Design rules:
    - A failing platform never marks anybody offline: unknown is not offline.
    - A stream only ends after `offline_grace_ticks` consecutive offline readings.
    - State is committed before any notification; notifications are retried until
      acknowledged (flags on the livestream row), so they are never duplicated.
    """

    def __init__(self, session_factory, adapters, notifier, bus, *, offline_grace_ticks, dashboard_url):
        self._sf = session_factory
        self._adapters = adapters
        self._notifier = notifier
        self._bus = bus
        self._grace = max(1, offline_grace_ticks)
        self._dashboard_url = dashboard_url
        self._streak: dict[uuid.UUID, int] = defaultdict(int)
        self._backoff_until: dict[str, datetime] = {}
        self.health: dict[str, dict] = {}

    # ------------------------------------------------------------------ tick
    async def tick(self, now: datetime | None = None) -> None:
        now = now or utcnow()
        with self._sf() as s:
            streamers = list(s.scalars(select(Streamer).where(Streamer.monitoring_enabled.is_(True))))
            by_platform: dict[str, list[Streamer]] = defaultdict(list)
            for st in streamers:
                by_platform[st.platform].append(st)

            for platform, adapter in self._adapters.items():
                group = by_platform.get(platform, [])
                await self._poll_platform(s, platform, adapter, group, now)
            s.commit()

        await self._flush_notifications(now)
        self._write_heartbeat(now)
        await self._bus.publish("monitor.tick", {"at": now.isoformat(), "platforms": self.health})

    # ------------------------------------------------------------- polling
    def _set_health(self, platform: str, status: str, now: datetime, count: int, error: str | None = None):
        prev = self.health.get(platform, {})
        self.health[platform] = {
            "status": status,
            "streamers": count,
            "last_check_at": now.isoformat(),
            "last_ok_at": now.isoformat() if status == "ok" else prev.get("last_ok_at"),
            "last_error": error if error else (None if status == "ok" else prev.get("last_error")),
        }

    async def _poll_platform(self, s: Session, platform: str, adapter, group, now: datetime) -> None:
        if not adapter.capabilities.monitoring:
            self._set_health(platform, "unsupported", now, len(group), adapter.capabilities.note)
            return
        if not group:
            self._set_health(platform, "idle", now, 0)
            return
        until = self._backoff_until.get(platform)
        if until and now < until:
            self.health[platform]["status"] = "rate_limited"
            return

        refs = [StreamerRef(st.id, st.platform, st.username, st.platform_user_id) for st in group]
        try:
            statuses = await adapter.fetch_status(refs)
        except RateLimited as exc:
            self._backoff_until[platform] = now + timedelta(seconds=exc.retry_after)
            self._set_health(platform, "rate_limited", now, len(group), str(exc))
            log.warning("platform rate limited", extra={"platform": platform, "retry_after": exc.retry_after})
            return
        except PlatformError as exc:
            self._set_health(platform, "error", now, len(group), str(exc))
            log.warning("platform unavailable", extra={"platform": platform, "error": str(exc)})
            return
        except Exception as exc:  # a bug in one adapter must not stop the others
            self._set_health(platform, "error", now, len(group), f"{type(exc).__name__}: {exc}")
            log.exception("adapter crashed", extra={"platform": platform})
            return

        self._backoff_until.pop(platform, None)
        self._set_health(platform, "ok", now, len(group))
        for st in group:
            status = statuses.get(st.id)
            if status is None:
                continue  # unknown, keep state
            await self._apply(s, st, status, now)

    # ---------------------------------------------------------- transitions
    def _open_livestream(self, s: Session, streamer_id: uuid.UUID) -> Livestream | None:
        return s.scalars(
            select(Livestream).where(Livestream.streamer_id == streamer_id, Livestream.ended_at.is_(None))
        ).first()

    async def _apply(self, s: Session, st: Streamer, status: LiveStatus, now: datetime) -> None:
        if status.user_id and not st.platform_user_id:
            st.platform_user_id = status.user_id  # needed later, e.g. for the clips viewers make
        if status.is_live:
            self._streak[st.id] = 0
            st.last_live_at = now
            live = self._open_livestream(s, st.id)
            if live is None:
                live = Livestream(
                    streamer_id=st.id,
                    platform_stream_id=status.stream_id,
                    title=(status.title or None),
                    peak_viewers=status.viewers,
                    current_viewers=status.viewers,
                    category_id=status.category_id,
                    category_name=status.category_name,
                    started_at=status.started_at or now,
                )
                s.add(live)
                st.is_live = True
                s.add(
                    AuditLog(
                        actor="monitor",
                        action="stream.started",
                        entity_type="streamer",
                        entity_id=str(st.id),
                        details={"username": st.username, "platform": st.platform, "title": status.title},
                    )
                )
                s.flush()
                await self._bus.publish(
                    "stream.started",
                    {"streamer_id": str(st.id), "username": st.username, "platform": st.platform,
                     "title": status.title, "livestream_id": str(live.id)},
                )
                log.info("stream started", extra={"streamer": st.username, "platform": st.platform})
            else:
                st.is_live = True
                live.category_id, live.category_name = status.category_id, status.category_name
                if status.title and status.title != live.title:
                    live.title = status.title
                if status.viewers is not None:
                    live.peak_viewers = max(live.peak_viewers or 0, status.viewers)
                    live.current_viewers = status.viewers
            return

        if not st.is_live:
            return
        self._streak[st.id] += 1
        if self._streak[st.id] < self._grace:
            return
        end_stream(s, st, now, "offline")
        self._streak.pop(st.id, None)
        await self._bus.publish(
            "stream.ended", {"streamer_id": str(st.id), "username": st.username, "platform": st.platform}
        )
        log.info("stream ended", extra={"streamer": st.username, "platform": st.platform})

    # -------------------------------------------------------- notifications
    async def _flush_notifications(self, now: datetime) -> None:
        if not self._notifier.enabled:
            return
        cutoff = now - NOTIFY_WINDOW
        with self._sf() as s:
            pending_start = s.scalars(
                select(Livestream).where(Livestream.start_notified.is_(False), Livestream.started_at > cutoff)
            ).all()
            for live in pending_start:
                if await self._notifier.stream_started(self._info(live)):
                    live.start_notified = True
            pending_end = s.scalars(
                select(Livestream).where(
                    Livestream.end_notified.is_(False),
                    Livestream.start_notified.is_(True),
                    Livestream.ended_at.is_not(None),
                    Livestream.ended_at > cutoff,
                )
            ).all()
            for live in pending_end:
                if await self._notifier.stream_ended(self._info(live)):
                    live.end_notified = True
            s.commit()

    def _info(self, live: Livestream) -> NotificationInfo:
        st = live.streamer
        duration = int((live.ended_at - live.started_at).total_seconds()) if live.ended_at else None
        return NotificationInfo(
            streamer_name=st.display_name or st.username,
            platform=st.platform,
            title=live.title,
            stream_url=st.stream_url,
            dashboard_url=self._dashboard_url,
            started_at=live.started_at,
            duration_seconds=duration,
        )

    # ------------------------------------------------------------ heartbeat
    def _write_heartbeat(self, now: datetime) -> None:
        value = {"last_tick_at": now.isoformat(), "platforms": self.health}
        with self._sf() as s:
            row = s.get(SystemConfiguration, HEARTBEAT_KEY)
            if row is None:
                s.add(SystemConfiguration(key=HEARTBEAT_KEY, value=value))
            else:
                row.value = value
            s.commit()
