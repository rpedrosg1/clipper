"""Clip worker. Run with: python -m app.clips (a single instance)."""

import asyncio
import logging
import os
import shutil
import signal

from app.clips.facecam import FacecamService
from app.clips.render import RenderConfig, make_clip
from app.clips.subtitles import WhisperTranscriber
from app.clips.worker import ClipWorker
from app.config import get_settings
from app.db import make_engine, make_session_factory
from app.logging_setup import setup_logging
from app.services.events import make_bus
from app.services.notifier import DiscordNotifier

log = logging.getLogger("clipper.clips")


async def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level)
    os.nice(10)  # recording and detection come first; ffmpeg inherits this
    for tool in (settings.ffmpeg_path, settings.ffprobe_path):
        if not shutil.which(tool):
            log.error("required tool not found", extra={"tool": tool})
    config = RenderConfig(crf=settings.clip_crf, preset=settings.clip_preset, threads=settings.clip_threads,
                          audio_bitrate=settings.clip_audio_bitrate, background_blur=settings.clip_background_blur,
                          background_dim=settings.clip_background_dim, game_aliases=settings.clip_game_aliases,
                          ffmpeg=settings.ffmpeg_path,
                          ffprobe=settings.ffprobe_path)
    transcribe = None
    if settings.clip_subtitles_enabled:
        transcribe = WhisperTranscriber(settings.clip_whisper_model, threads=settings.clip_threads,
                                        download_root=f"{settings.media_dir}/models/whisper",
                                        ffmpeg=settings.ffmpeg_path)
    facecam = FacecamService(settings.facecam_model_path)
    if not facecam.available:
        log.warning("facecam model not available: Gameplay Focus clips without a chosen box get no window")
    worker = ClipWorker(make_session_factory(make_engine(settings.database_url)), media_root=settings.media_dir,
                        render=lambda source, out, job: make_clip(source, out, config, transcribe, job), bus=make_bus(settings.redis_url),
                        notifier=DiscordNotifier(settings.discord_webhook_url, clips_url=settings.discord_webhook_clips),
                        dashboard_url=settings.dashboard_url, detect=facecam.detect if facecam.available else None)
    worker.recover()

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    log.info("clip worker started", extra={"preset": settings.clip_preset, "crf": settings.clip_crf})
    while not stop.is_set():
        try:
            busy = await worker.tick()
        except Exception:  # one bad tick must never kill the worker
            log.exception("clip tick failed")
            busy = False
        if not busy:
            try:
                await asyncio.wait_for(stop.wait(), timeout=settings.clips_poll_seconds)
            except asyncio.TimeoutError:
                pass
    log.info("clip worker stopped")


if __name__ == "__main__":
    asyncio.run(main())
