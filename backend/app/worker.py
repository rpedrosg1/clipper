"""Monitoring worker. Run with: python -m app.worker

Kept as its own process so monitoring is independent from the API (and, later,
from recording). It shares the database with the API and publishes events
through Redis when REDIS_URL is set.
"""

import asyncio
import logging
import signal

from app.config import get_settings
from app.db import make_engine, make_session_factory
from app.logging_setup import setup_logging
from app.platforms.registry import build_adapters
from app.services.events import make_bus
from app.services.monitor import Monitor
from app.services.notifier import DiscordNotifier

log = logging.getLogger("clipper.worker")


async def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level)
    session_factory = make_session_factory(make_engine(settings.database_url))
    monitor = Monitor(
        session_factory,
        build_adapters(session_factory, settings),
        DiscordNotifier(settings.discord_webhook_url),
        make_bus(settings.redis_url),
        offline_grace_ticks=settings.offline_grace_ticks,
        dashboard_url=settings.dashboard_url,
    )

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    log.info("monitor started", extra={"interval": settings.monitor_interval_seconds})
    while not stop.is_set():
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
