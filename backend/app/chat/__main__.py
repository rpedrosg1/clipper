"""Chat reader. Run with: python -m app.chat (single instance)."""

import asyncio
import logging
import signal

import httpx

from app.chat.store import ChatStore
from app.chat.worker import ChatWorker
from app.chat.youtube import YouTubeChatReader
from app.config import get_settings
from app.crypto import Vault
from app.db import make_engine, make_session_factory
from app.logging_setup import setup_logging
from app.platforms.twitch_user import TwitchUserAuth, TwitchUserTokenStore

log = logging.getLogger("clipper.chat")


async def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level)
    if not (settings.twitch_client_id and settings.twitch_client_secret):
        log.error("TWITCH_CLIENT_ID/TWITCH_CLIENT_SECRET not set: chat reader idle")
    sf = make_session_factory(make_engine(settings.database_url))
    http = httpx.AsyncClient(timeout=15)
    secret = settings.twitch_client_secret.get_secret_value() if settings.twitch_client_secret else ""
    tokens = TwitchUserTokenStore(sf, Vault(settings.secret_key),
                                  TwitchUserAuth(settings.twitch_client_id or "", secret, client=http))
    worker = ChatWorker(sf, tokens=tokens, client_id=settings.twitch_client_id or "", http=http,
                        store=ChatStore(f"{settings.media_dir}/chat"),
                        keep_seconds=max(600, settings.recording_buffer_seconds * 2))
    keep = max(600, settings.recording_buffer_seconds * 2)
    tasks = [worker.run]
    if settings.youtube_api_key:
        tasks.append(YouTubeChatReader(
            sf, api_key=settings.youtube_api_key.get_secret_value(), http=http,
            store=ChatStore(f"{settings.media_dir}/chat"), keep_seconds=keep,
            daily_units=settings.youtube_chat_daily_quota, min_poll_seconds=settings.youtube_chat_min_poll_seconds,
            max_poll_seconds=settings.youtube_chat_max_poll_seconds).run)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    log.info("chat reader started")
    try:
        await asyncio.gather(*(run(stop) for run in tasks))
    finally:
        await http.aclose()
    log.info("chat reader stopped")


if __name__ == "__main__":
    asyncio.run(main())
