"""Monitoring worker. Run with: python -m app.worker

Kept as its own process so monitoring is independent from the API (and, later,
from recording). It shares the database with the API and publishes events
through Redis when REDIS_URL is set.
"""

import asyncio
import logging
import signal
from datetime import datetime, timezone

from app.config import get_settings
from app.db import make_engine, make_session_factory
from app.logging_setup import setup_logging
from app.platforms.registry import build_adapters
from app.services.events import make_bus
from app.services.discovery import Discovery
from app.services.viewer_clips import ViewerClips
from app.services.monitor import Monitor
from app.services.notifier import DiscordNotifier

VIEWER_CLIPS_SECONDS = 120  # moments are asked once each, ten minutes after their peak

log = logging.getLogger("clipper.worker")


async def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level)
    session_factory = make_session_factory(make_engine(settings.database_url))
    adapters = build_adapters(session_factory, settings)
    monitor = Monitor(
        session_factory,
        adapters,
        DiscordNotifier(settings.discord_webhook_url),
        make_bus(settings.redis_url),
        offline_grace_ticks=settings.offline_grace_ticks,
        dashboard_url=settings.dashboard_url,
    )

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    # Topics (games/categories): only with a real Twitch integration.
    discovery = Discovery(session_factory, adapters["twitch"]) if hasattr(adapters["twitch"], "top_streams") else None
    next_discovery = 0.0
    viewer_clips = ViewerClips(session_factory, adapters["twitch"]) if hasattr(adapters["twitch"], "clips") else None
    next_viewer_clips = 0.0

    log.info("monitor started", extra={"interval": settings.monitor_interval_seconds,
                                       "topics": discovery is not None})
    while not stop.is_set():
        if viewer_clips and loop.time() >= next_viewer_clips:
            next_viewer_clips = loop.time() + VIEWER_CLIPS_SECONDS
            try:
                await viewer_clips.tick(datetime.now(timezone.utc))
            except Exception:  # never stops monitoring
                log.exception("viewer clips tick failed")
        if discovery and loop.time() >= next_discovery:
            next_discovery = loop.time() + settings.discovery_interval_seconds
            try:
                # before monitoring, so streamers added from a topic are checked in this same tick
                await discovery.tick()
            except Exception:
                log.exception("topics tick failed")
        try:
            await monitor.tick()
        except Exception:  # one bad tick must never kill the worker
            log.exception("monitor tick failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.monitor_interval_seconds)
        except asyncio.TimeoutError:
            pass
    log.info("monitor stopped")


if __name__ == "__main__":
    asyncio.run(main())
