"""Publisher. Run with: python -m app.publishing (a single instance). Sends only what the user queued."""

import asyncio
import logging
import signal

from app.config import get_settings
from app.crypto import Vault
from app.db import make_engine, make_session_factory
from app.logging_setup import setup_logging
from app.platforms.youtube_oauth import YouTubeAccounts, YouTubeOAuth
from app.platforms.tiktok_oauth import TikTokAccounts, TikTokOAuth
from app.publishing.tiktok import TikTokUploader
from app.publishing.worker import PublishWorker
from app.publishing.youtube import YouTubeUploader
from app.services.events import make_bus

log = logging.getLogger("clipper.publishing")
HEARTBEAT_SECONDS = 15


async def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level)
    session_factory = make_session_factory(make_engine(settings.database_url))
    oauth = None
    if settings.youtube_oauth_client_id and settings.youtube_oauth_client_secret:
        oauth = YouTubeOAuth(settings.youtube_oauth_client_id, settings.youtube_oauth_client_secret.get_secret_value(),
                             settings.dashboard_url.rstrip("/") + "/api/integrations/youtube/callback")
    else:
        log.warning("YOUTUBE_OAUTH_CLIENT_ID/SECRET missing: queued YouTube publications cannot be sent")
    vault = Vault(settings.secret_key)
    accounts = YouTubeAccounts(session_factory, vault, oauth)
    tiktok = None
    if settings.tiktok_client_key and settings.tiktok_client_secret:
        tiktok_oauth = TikTokOAuth(settings.tiktok_client_key, settings.tiktok_client_secret.get_secret_value(),
                                   settings.tiktok_redirect_uri)
        tiktok = (TikTokAccounts(session_factory, vault, tiktok_oauth), TikTokUploader())
    else:
        log.warning("TIKTOK_CLIENT_KEY/SECRET missing: queued TikTok drafts cannot be sent")
    worker = PublishWorker(session_factory, settings.media_dir, accounts, YouTubeUploader(),
                           bus=make_bus(settings.redis_url), tiktok=tiktok)
    worker.recover()

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    async def beat() -> None:  # also while an upload is going on
        while not stop.is_set():
            try:
                worker.heartbeat()
            except Exception:
                log.exception("publisher heartbeat failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=HEARTBEAT_SECONDS)
            except asyncio.TimeoutError:
                pass

    beating = asyncio.create_task(beat())
    log.info("publisher started")
    while not stop.is_set():
        try:
            busy = await worker.tick()
        except Exception:  # one bad tick must never kill the worker
            log.exception("publish tick failed")
            busy = False
        if not busy:
            try:
                await asyncio.wait_for(stop.wait(), timeout=settings.publish_poll_seconds)
            except asyncio.TimeoutError:
                pass
    await beating
    log.info("publisher stopped")


if __name__ == "__main__":
    asyncio.run(main())
