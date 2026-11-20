"""Detection worker. Run with: python -m app.detector

Separate from the monitor and the recorder: it only reads the rolling buffer and the database.
Run a single instance.
"""

import asyncio
import logging
import signal
from datetime import datetime, timezone

from app.chat.store import ChatStore
from app.config import get_settings
from app.db import make_engine, make_session_factory
from app.detection.scoring import DetectorConfig
from app.detection.worker import DetectionWorker
from app.recording.buffer import footage_seconds
from app.logging_setup import setup_logging
from app.services.events import make_bus
from app.services.notifier import DiscordNotifier

log = logging.getLogger("clipper.detector")


async def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level)
    worker = DetectionWorker(
        make_session_factory(make_engine(settings.database_url)),
        media_root=settings.media_dir,
        bus=make_bus(settings.redis_url),
        config=DetectorConfig(
            weights={
                "chat_rate": settings.detection_weight_chat,
                "audio_loudness": settings.detection_weight_audio,
                "reaction_rate": settings.detection_weight_emotes,
            },
            engagement_threshold=settings.detection_engagement_threshold,
            merge_gap_seconds=settings.detection_merge_gap_seconds,
            audio_lookback_seconds=settings.detection_audio_lookback_seconds,
            audio_low_db=settings.detection_audio_low_db,
            audio_high_db=settings.detection_audio_high_db,
        ),
        chat=ChatStore(f"{settings.media_dir}/chat"),
        chat_offset_seconds=settings.detection_chat_offset_seconds,
        chat_wait_seconds=settings.detection_chat_wait_seconds,
        footage_keep_days=settings.moments_keep_days,
        notifier=DiscordNotifier(settings.discord_webhook_url, moments_url=settings.discord_webhook_moments,
                                 alerts_url=settings.discord_webhook_alerts),
        dashboard_url=settings.dashboard_url,
        footage_max_bytes=int(settings.moments_max_total_gb * 1024**3),
        before_seconds=settings.detection_before_seconds,
        after_seconds=settings.detection_after_seconds,
        probe=lambda path: footage_seconds(path, settings.ffprobe_path),
        min_footage_seconds=settings.detection_min_footage_seconds,
    )

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    log.info("detector started", extra={"threshold": settings.detection_engagement_threshold})
    while not stop.is_set():
        try:
            await worker.tick(datetime.now(timezone.utc))
        except Exception:  # one bad tick must never kill the detector
            log.exception("detector tick failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.detection_interval_seconds)
        except asyncio.TimeoutError:
            pass
    log.info("detector stopped")


if __name__ == "__main__":
    asyncio.run(main())
