"""Chat reader. Run with: python -m app.chat (single instance)."""

import asyncio
import logging
import signal

import httpx

from app.chat.store import ChatStore
from app.chat.worker import ChatWorker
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
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    log.info("chat reader started")
    try:
        await worker.run(stop)
    finally:
        await http.aclose()
    log.info("chat reader stopped")


if __name__ == "__main__":
    asyncio.run(main())
