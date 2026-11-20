"""Chat reader (python -m app.chat): Twitch chat of the channels being recorded -> per-second counts.

Uses the user token connected in the dashboard (Integrations > Twitch chat). Subscribes to
channel.chat.message (version 1) over EventSub WebSocket with condition
{broadcaster_user_id: <channel>, user_id: <the connected account>} (docs 2026-11-17), only for Twitch
streamers whose livestream is being recorded (those are the ones the detector analyses).
Counts go to ChatStore, one line per second per channel; the detector reads them.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Callable

import httpx
from sqlalchemy import select

from app.chat.counter import ChatAggregator, classify
from app.chat.eventsub import EventSubClient
from app.chat.store import ChatStore
from app.models import ACTIVE_RECORDING, Recording, Streamer, SystemConfiguration

log = logging.getLogger("clipper.chat")

HELIX = "https://api.twitch.tv/helix/"
HEARTBEAT_KEY = "chat:heartbeat"
RECONCILE_EVERY = 10


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ChatWorker:
    def __init__(self, session_factory, *, tokens, client_id: str, http: httpx.AsyncClient, store: ChatStore,
                 keep_seconds: int, now: Callable[[], datetime] = _utcnow, eventsub: EventSubClient | None = None):
        self._sf = session_factory
        self._tokens = tokens
        self._client_id = client_id
        self._http = http
        self._store = store
        self._keep = keep_seconds
        self._now = now
        self._eventsub = eventsub or EventSubClient()
        self._agg = ChatAggregator()
        self._ids: dict[str, str] = {}  # login -> broadcaster id
        self._subs: dict[str, str] = {}  # broadcaster id -> subscription id
        self._streamer_of: dict[str, str] = {}  # broadcaster id -> streamer id
        self._session_id: str | None = None
        self._last_error: str | None = None
        self._total_cost: int | None = None

    # ---------------------------------------------------------------- helpers
    def _wanted(self) -> dict[str, str]:
        """login -> streamer id, for Twitch streamers being recorded."""
        with self._sf() as s:
            rows = s.execute(
                select(Streamer.username, Streamer.id)
                .join(Recording, Recording.streamer_id == Streamer.id)
                .where(Streamer.platform == "twitch", Recording.status.in_(ACTIVE_RECORDING))
            ).all()
        return {login: str(sid) for login, sid in rows}

    async def _helix(self, method: str, path: str, token: str, **kw) -> httpx.Response:
        headers = {"Authorization": f"Bearer {token}", "Client-Id": self._client_id}
        return await self._http.request(method, HELIX + path, headers=headers, **kw)

    async def _resolve(self, logins: list[str], token: str) -> None:
        todo = [l for l in logins if l not in self._ids]
        for i in range(0, len(todo), 100):
            r = await self._helix("GET", "users", token, params=[("login", l) for l in todo[i : i + 100]])
            if r.status_code == 200:
                self._ids.update({u["login"].lower(): u["id"] for u in r.json().get("data", [])})
            else:
                log.warning("twitch get users failed", extra={"status": r.status_code})

    # ------------------------------------------------------------ subscribing
    async def reconcile(self, session_id: str) -> None:
        self._session_id = session_id
        token = await self._tokens.access_token()
        if token is None:
            return
        me = self._tokens.status().get("user_id")
        wanted_logins = self._wanted()
        await self._resolve(sorted(wanted_logins), token)
        wanted = {self._ids[l]: sid for l, sid in wanted_logins.items() if l in self._ids}

        for bid, streamer_id in wanted.items():
            if bid in self._subs:
                continue
            r = await self._helix("POST", "eventsub/subscriptions", token, json={
                "type": "channel.chat.message", "version": "1",
                "condition": {"broadcaster_user_id": bid, "user_id": me},
                "transport": {"method": "websocket", "session_id": session_id},
            })
            if r.status_code in (200, 202):
                body = r.json()
                self._subs[bid] = body["data"][0]["id"]
                self._total_cost = body.get("total_cost")
                self._streamer_of[bid] = streamer_id
                self._agg.watch(streamer_id, self._now())
                self._last_error = None
                log.info("chat subscribed", extra={"broadcaster": bid, "cost": body["data"][0].get("cost"),
                                                   "total_cost": body.get("total_cost")})
            else:
                self._last_error = f"Twitch recusou a subscrição do chat ({r.status_code}): {r.text[:200]}"
                log.warning("chat subscription failed", extra={"broadcaster": bid, "status": r.status_code,
                                                               "body": r.text[:200]})

        for bid in [b for b in self._subs if b not in wanted]:
            r = await self._helix("DELETE", "eventsub/subscriptions", token, params={"id": self._subs[bid]})
            if r.status_code not in (204, 404):
                log.warning("chat unsubscribe failed", extra={"status": r.status_code})
            del self._subs[bid]
            streamer_id = self._streamer_of.pop(bid, None)
            if streamer_id:
                self.flush(self._now())
                self._agg.unwatch(streamer_id)
            log.info("chat unsubscribed", extra={"broadcaster": bid})

    def session_lost(self) -> None:
        """The WebSocket died: its subscriptions are gone, and so is chat coverage until resubscribed."""
        self.flush(self._now())
        for streamer_id in self._streamer_of.values():
            self._agg.unwatch(streamer_id)
        self._subs.clear()
        self._streamer_of.clear()
        self._session_id = None

    async def on_event(self, sub_type: str, event: dict) -> None:
        if sub_type != "channel.chat.message":
            return
        streamer_id = self._streamer_of.get(event.get("broadcaster_user_id"))
        if streamer_id:
            text = (event.get("message") or {}).get("text") or ""
            self._agg.add(streamer_id, self._now(), classify(event), who=event.get("chatter_user_id"), text=text)

    def flush(self, now: datetime) -> None:
        for channel, rows in self._agg.flush(now).items():
            if rows:
                self._store.write(channel, rows)

    def heartbeat(self, now: datetime) -> None:
        status = self._tokens.status()
        value = {"last_tick_at": now.isoformat(), "connected": bool(self._session_id),
                 "account": status.get("login") if status.get("connected") else None,
                 "channels": len(self._subs), "total_cost": self._total_cost, "last_error": self._last_error}
        with self._sf() as s:
            row = s.get(SystemConfiguration, HEARTBEAT_KEY)
            if row:
                row.value = value
            else:
                s.add(SystemConfiguration(key=HEARTBEAT_KEY, value=value))
            s.commit()

    # -------------------------------------------------------------------- run
    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            ready = self._tokens.status().get("connected") and self._wanted()
            if not ready:
                self.heartbeat(self._now())
                await self._sleep(stop, RECONCILE_EVERY)
                continue
            inner = asyncio.Event()
            ticker = asyncio.create_task(self._ticker(stop, inner))

            async def on_welcome(session_id: str) -> None:
                await self.reconcile(session_id)

            async def on_reconnected(session_id: str) -> None:
                self._session_id = session_id

            try:
                await self._eventsub.run(on_welcome, self.on_event, inner, on_reconnected=on_reconnected,
                                         on_lost=self.session_lost)
            finally:
                inner.set()
                await ticker
                self.session_lost()

    async def _ticker(self, stop: asyncio.Event, inner: asyncio.Event) -> None:
        n = 0
        while not inner.is_set():
            now = self._now()
            self.flush(now)
            if n % RECONCILE_EVERY == 0:
                self._store.prune(self._keep, now)
                self.heartbeat(now)
                if stop.is_set() or not self._tokens.status().get("connected") or not self._wanted():
                    inner.set()  # nothing to read: close the WebSocket (Twitch drops idle sessions anyway)
                    break
                if self._session_id:
                    try:
                        await self.reconcile(self._session_id)
                    except Exception:
                        log.exception("chat reconcile failed")
            n += 1
            await self._sleep(stop, 1)
            if stop.is_set():
                inner.set()

    @staticmethod
    async def _sleep(stop: asyncio.Event, seconds: float) -> None:
        try:
            await asyncio.wait_for(stop.wait(), seconds)
        except asyncio.TimeoutError:
            pass
