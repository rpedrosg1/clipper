"""Recording worker. Run with: python -m app.recorder

Separate from the monitor (python -m app.worker): it records the livestreams the monitor opened,
for streamers with permission GRANTED and recording enabled. Run a single instance.
"""

import asyncio
import logging
import shutil
import signal
from datetime import datetime, timezone

from app.config import get_settings
from app.db import make_engine, make_session_factory
from app.logging_setup import setup_logging
from app.platforms.registry import build_adapters
from app.recording.manager import RecordingManager
from app.recording.process import start_recording_process
from app.services.events import make_bus
from app.services.notifier import DiscordNotifier

log = logging.getLogger("clipper.recorder")


async def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level)
    for tool in (settings.ffmpeg_path, settings.streamlink_path):
        if not shutil.which(tool):
            log.error("required tool not found", extra={"tool": tool})
    session_factory = make_session_factory(make_engine(settings.database_url))
    manager = RecordingManager(
        session_factory,
        adapters=build_adapters(session_factory, settings),
        notifier=DiscordNotifier(settings.discord_webhook_url, alerts_url=settings.discord_webhook_alerts),
        bus=make_bus(settings.redis_url),
        media_root=settings.media_dir,
        start_process=start_recording_process,
        buffer_seconds=settings.recording_buffer_seconds,
        max_total_bytes=int(settings.recording_max_total_gb * 1024**3),
        segment_seconds=settings.recording_segment_seconds,
        quality=settings.recording_quality,
        stall_seconds=settings.recording_stall_seconds,
        fail_after_seconds=settings.recording_fail_after_seconds,
        dashboard_url=settings.dashboard_url,
        streamlink=settings.streamlink_path,
        ffmpeg=settings.ffmpeg_path,
    )

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    log.info("recorder started", extra={"buffer_seconds": settings.recording_buffer_seconds,
                                        "max_total_gb": settings.recording_max_total_gb})
    while not stop.is_set():
        try:
            await manager.tick(datetime.now(timezone.utc))
        except Exception:  # one bad tick must never kill the recorder
            log.exception("recorder tick failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.recorder_interval_seconds)
        except asyncio.TimeoutError:
            pass
    await manager.shutdown(datetime.now(timezone.utc))
    log.info("recorder stopped")


if __name__ == "__main__":
    asyncio.run(main())
