"""Twitch EventSub over WebSocket (https://dev.twitch.tv/docs/eventsub/handling-websocket-events/, 2026-11-17).

- Connect to wss://eventsub.wss.twitch.tv/ws; the first message is session_welcome with
  payload.session.id (used to create subscriptions within 10 s) and keepalive_timeout_seconds.
- No event or keepalive within that window -> the connection is dead: reconnect and resubscribe.
- session_reconnect: connect to payload.session.reconnect_url as is, wait for its welcome, then close
  the old socket; subscriptions carry over (no resubscribe).
- There is no replay: messages lost while disconnected are gone.
"""

import asyncio
import json
import logging
from typing import Awaitable, Callable

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

log = logging.getLogger("clipper.eventsub")

WS_URL = "wss://eventsub.wss.twitch.tv/ws"
WELCOME_TIMEOUT = 10


class _Silence(Exception):
    pass


class EventSubClient:
    def __init__(self, url: str = WS_URL, keepalive_grace: float = 10, retry_delays=(1, 5, 15, 60)):
        self._url = url
        self._grace = keepalive_grace
        self._delays = retry_delays

    async def run(
        self,
        on_welcome: Callable[[str], Awaitable[None]],
        on_event: Callable[[str, dict], Awaitable[None]],
        stop: asyncio.Event,
        on_reconnected: Callable[[str], Awaitable[None]] | None = None,
        on_lost: Callable[[], None] | None = None,
    ) -> None:
        attempt = 0
        while not stop.is_set():
            try:
                await self._session(on_welcome, on_event, stop, on_reconnected)
                attempt = 0
            except (WebSocketException, OSError, asyncio.TimeoutError, _Silence, ValueError, KeyError) as exc:
                log.warning("eventsub connection lost", extra={"error": f"{type(exc).__name__}: {exc}"})
                if on_lost:
                    on_lost()
            if stop.is_set():
                return
            delay = self._delays[min(attempt, len(self._delays) - 1)]
            attempt += 1
            try:
                await asyncio.wait_for(stop.wait(), delay)
            except asyncio.TimeoutError:
                pass

    @staticmethod
    async def _welcome(ws) -> tuple[str, float]:
        data = json.loads(await asyncio.wait_for(ws.recv(), WELCOME_TIMEOUT))
        if data["metadata"]["message_type"] != "session_welcome":
            raise ValueError(f"expected session_welcome, got {data['metadata']['message_type']}")
        session = data["payload"]["session"]
        return session["id"], float(session.get("keepalive_timeout_seconds") or 10)

    async def _session(self, on_welcome, on_event, stop, on_reconnected) -> None:
        ws = await connect(self._url)
        try:
            session_id, keepalive = await self._welcome(ws)
            log.info("eventsub connected", extra={"keepalive": keepalive})
            await on_welcome(session_id)
            while True:
                raw = await self._recv(ws, stop, keepalive + self._grace)
                if raw is None:
                    return  # stop requested
                data = json.loads(raw)
                kind = data["metadata"]["message_type"]
                payload = data.get("payload") or {}
                if kind == "notification":
                    await on_event(payload["subscription"]["type"], payload["event"])
                elif kind == "session_reconnect":
                    new = await connect(payload["session"]["reconnect_url"])
                    try:
                        session_id, keepalive = await self._welcome(new)
                    except BaseException:
                        await new.close()
                        raise
                    await ws.close()
                    ws = new
                    log.info("eventsub reconnected")
                    if on_reconnected:
                        await on_reconnected(session_id)
                elif kind == "revocation":
                    log.warning("eventsub subscription revoked", extra={
                        "status": payload.get("subscription", {}).get("status"),
                        "condition": payload.get("subscription", {}).get("condition"),
                    })
                # session_keepalive: nothing to do, receiving it is the point
        finally:
            await ws.close()

    @staticmethod
    async def _recv(ws, stop: asyncio.Event, timeout: float) -> str | None:
        recv = asyncio.ensure_future(ws.recv())
        stopper = asyncio.ensure_future(stop.wait())
        try:
            done, _ = await asyncio.wait({recv, stopper}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (recv, stopper):
                if not task.done():
                    task.cancel()
        if stopper in done:
            return None
        if recv not in done:
            raise _Silence(f"no message for {timeout:.0f} s")
        return recv.result()
