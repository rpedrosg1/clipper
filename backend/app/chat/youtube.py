"""YouTube live chat reader: per-second chat counts for the YouTube streams being recorded.

Official docs read 2026-11-18 and checked against a real public stream with an API key:
- developers.google.com/youtube/data/live/authentication: an API key is enough for public live chat.
- liveChatMessages.list costs 5 units per call (10,000 units/day by default, shared with monitoring);
  it returns nextPageToken and pollingIntervalMillis, the minimum wait before the next call;
  maxResults 200..2000. Errors: liveChatEnded, liveChatDisabled, liveChatNotFound, rateLimitExceeded.
- videos.list (1 unit) part=liveStreamingDetails gives activeLiveChatId.
- streamList (gRPC) also costs 5 units per call, but the docs do not say whether that is per connection
  or per message, so it is not used until that is known.

Every message carries publishedAt, so reading in batches keeps per-second precision. The interval
adapts so the daily budget lasts until the quota resets (midnight Pacific). Only counts are stored:
never the message text or its author.
"""

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select

from app.chat.counter import ChatAggregator, text_counts
from app.chat.store import ChatStore
from app.models import ACTIVE_RECORDING, Livestream, Recording, Streamer, SystemConfiguration

log = logging.getLogger("clipper.chat.youtube")

API = "https://www.googleapis.com/youtube/v3/"
HEARTBEAT_KEY = "chat:youtube"
PACIFIC = ZoneInfo("America/Los_Angeles")
READ_COST = 5
LOOKUP_COST = 1
MAX_RESULTS = 2000
SETTLE = timedelta(seconds=5)  # newest seconds may still receive messages: written on the next read
RETRY_CHAT = timedelta(minutes=10)
TICK_SECONDS = 5
COUNTED = {"textMessageEvent", "superChatEvent", "superStickerEvent"}
ENDED = {"liveChatEnded", "liveChatDisabled", "liveChatNotFound"}
OVER_QUOTA = {"quotaExceeded", "dailyLimitExceeded"}
_EMOTE = re.compile(r":[\w-]+:|[\U0001F300-\U0001FAFF☀-➿]")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def classify_youtube(snippet: dict) -> dict | None:
    """One message snippet -> {"m": 1, "e": emotes, "l": 0/1}; None for non-messages (bans, deletions...)."""
    if snippet.get("type") not in COUNTED:
        return None
    text = snippet.get("displayMessage") or ""
    return {"m": 1, "e": len(_EMOTE.findall(text)), **text_counts(text)}


@dataclass
class _Chat:
    video: str
    streamer: str
    chat_id: str
    next_at: datetime
    token: str | None = None


class YouTubeChatReader:
    def __init__(self, session_factory, *, api_key: str, http: httpx.AsyncClient, store: ChatStore,
                 keep_seconds: int, daily_units: int = 4500, min_poll_seconds: int = 30,
                 max_poll_seconds: int = 120, now: Callable[[], datetime] = _utcnow):
        self._sf = session_factory
        self._key = api_key
        self._http = http
        self._store = store
        self._keep = keep_seconds
        self._budget = daily_units
        self._min = min_poll_seconds
        self._max = max_poll_seconds
        self._now = now
        self._agg = ChatAggregator()
        self._chats: dict[str, _Chat] = {}
        self._retry: dict[str, datetime] = {}
        self._day: str | None = None
        self._paused_until: datetime | None = None
        self._last_error: str | None = None
        self._last_prune: datetime | None = None
        self.units_used = 0
        self.poll_seconds = max_poll_seconds

    def __repr__(self) -> str:  # never show the key
        return "YouTubeChatReader()"

    # ----------------------------------------------------------------- budget
    @staticmethod
    def _midnight(now: datetime) -> datetime:
        local = now.astimezone(PACIFIC)
        next_day = datetime.combine(local.date() + timedelta(days=1), datetime.min.time(), tzinfo=PACIFIC)
        return next_day.astimezone(timezone.utc)

    def _roll_day(self, now: datetime) -> None:
        today = now.astimezone(PACIFIC).date().isoformat()
        if self._day is None:  # after a restart, what was already spent today still counts
            with self._sf() as s:
                row = s.get(SystemConfiguration, HEARTBEAT_KEY)
            if row and row.value.get("day") == today:
                self.units_used = row.value.get("units_used", 0)
        elif self._day != today:
            self.units_used = 0
        self._day = today

    def _can_spend(self, units: int) -> bool:
        return self.units_used + units <= self._budget

    def _update_interval(self, now: datetime) -> None:
        """Slow enough for the remaining budget to reach the reset, within the configured limits."""
        left = self._budget - self.units_used
        calls = left / READ_COST / max(1, len(self._chats))
        wanted = (self._midnight(now) - now).total_seconds() / calls if calls > 0 else self._max
        self.poll_seconds = int(min(self._max, max(self._min, wanted)))

    def _pause(self, now: datetime, reason: str) -> None:
        self._paused_until = self._midnight(now)
        self._last_error = reason
        for video in list(self._chats):
            self._drop(video, now)
        log.warning("youtube chat paused", extra={"until": self._paused_until.isoformat(), "reason": reason})

    # ------------------------------------------------------------------- http
    async def _get(self, method: str, params: dict, cost: int) -> tuple[dict | None, str | None]:
        self.units_used += cost  # failed calls are counted too: never underestimate
        try:
            r = await self._http.get(API + method, params=params, headers={"X-goog-api-key": self._key})
        except httpx.HTTPError as exc:
            return None, f"unavailable:{type(exc).__name__}"
        if r.status_code == 200:
            return r.json(), None
        try:
            errors = r.json().get("error", {}).get("errors", [])
        except ValueError:
            errors = []
        return None, (errors[0].get("reason") if errors else None) or f"http{r.status_code}"

    # ------------------------------------------------------------------ chats
    def _wanted(self) -> dict[str, str]:
        """video id -> streamer id, for YouTube streams being recorded."""
        with self._sf() as s:
            rows = s.execute(
                select(Livestream.platform_stream_id, Streamer.id)
                .join(Recording, Recording.livestream_id == Livestream.id)
                .join(Streamer, Recording.streamer_id == Streamer.id)
                .where(Streamer.platform == "youtube", Recording.status.in_(ACTIVE_RECORDING),
                       Livestream.ended_at.is_(None), Livestream.platform_stream_id.is_not(None))
            ).all()
        return {video: str(sid) for video, sid in rows}

    def _flush(self, streamer: str, upto: datetime) -> None:
        for channel, rows in self._agg.flush(upto, channels={streamer}).items():
            if rows:
                self._store.write(channel, rows)

    def _drop(self, video: str, now: datetime) -> None:
        chat = self._chats.pop(video)
        self._flush(chat.streamer, now - SETTLE)
        self._agg.unwatch(chat.streamer)

    async def _resolve(self, videos: list[str], wanted: dict[str, str], now: datetime) -> None:
        for i in range(0, len(videos), 50):
            if not self._can_spend(LOOKUP_COST):
                return
            chunk = videos[i : i + 50]
            data, error = await self._get("videos", {"part": "liveStreamingDetails", "id": ",".join(chunk)},
                                          LOOKUP_COST)
            if error:
                self._last_error = f"YouTube recusou a procura do chat: {error}"
                if error in OVER_QUOTA:
                    self._pause(now, "A quota diária do YouTube esgotou: o chat volta depois da meia-noite do Pacífico.")
                    return
                continue
            ids = {v["id"]: v.get("liveStreamingDetails", {}).get("activeLiveChatId") for v in data.get("items", [])}
            for video in chunk:
                if ids.get(video):
                    self._chats[video] = _Chat(video, wanted[video], ids[video], now)
                    self._agg.watch(wanted[video], now)
                    self._retry.pop(video, None)
                    log.info("youtube chat watched", extra={"video": video})
                else:  # chat off for this stream, or not available yet
                    self._retry[video] = now + RETRY_CHAT

    async def _read(self, chat: _Chat, now: datetime) -> None:
        params = {"liveChatId": chat.chat_id, "part": "snippet", "maxResults": MAX_RESULTS}
        if chat.token:
            params["pageToken"] = chat.token
        data, error = await self._get("liveChat/messages", params, READ_COST)
        if error in ENDED:
            self._drop(chat.video, now)
            self._retry[chat.video] = now + RETRY_CHAT
            log.info("youtube chat closed", extra={"video": chat.video, "reason": error})
            return
        if error in OVER_QUOTA:
            self._pause(now, "A quota diária do YouTube esgotou: o chat volta depois da meia-noite do Pacífico.")
            return
        if error:
            self._last_error = f"Falha ao ler o chat do YouTube: {error}"
            chat.next_at = now + timedelta(seconds=max(60, self.poll_seconds))
            log.warning("youtube chat read failed", extra={"video": chat.video, "reason": error})
            return

        self._last_error = None
        items = data.get("items", [])
        for item in items:
            snippet = item.get("snippet", {})
            counts = classify_youtube(snippet)
            if counts is None:
                continue
            try:
                at = datetime.fromisoformat(snippet["publishedAt"].replace("Z", "+00:00"))
            except (KeyError, ValueError):
                continue
            self._agg.add(chat.streamer, at, counts, who=snippet.get("authorChannelId"),
                          text=snippet.get("displayMessage") or "")
        self._flush(chat.streamer, now - SETTLE)
        chat.token = data.get("nextPageToken") or chat.token
        minimum = data.get("pollingIntervalMillis", 0) / 1000
        wait = minimum if len(items) >= MAX_RESULTS else max(minimum, self.poll_seconds)  # full page: more waiting
        chat.next_at = now + timedelta(seconds=wait)
        if "offlineAt" in data:
            self._drop(chat.video, now)
            self._retry[chat.video] = now + RETRY_CHAT

    # ------------------------------------------------------------------- tick
    async def tick(self, now: datetime | None = None) -> None:
        now = now or self._now()
        self._roll_day(now)
        if self._paused_until and now >= self._paused_until:
            self._paused_until = None
            self._last_error = None
        wanted = self._wanted()
        for video in [v for v in self._chats if v not in wanted]:
            self._drop(video, now)

        if not self._paused_until:
            new = [v for v in wanted if v not in self._chats and self._retry.get(v, now) <= now]
            if new:
                await self._resolve(new, wanted, now)
        if not self._paused_until:
            self._update_interval(now)
            for chat in [c for c in self._chats.values() if c.next_at <= now]:
                if not self._can_spend(READ_COST):
                    self._pause(now, "Orçamento diário do chat do YouTube gasto: volta depois da meia-noite do Pacífico.")
                    break
                await self._read(chat, now)
                if self._paused_until:
                    break
        if self._last_prune is None or now - self._last_prune >= timedelta(minutes=1):
            self._store.prune(self._keep, now)
            self._last_prune = now
        self._heartbeat(now)

    def _heartbeat(self, now: datetime) -> None:
        value = {"last_tick_at": now.isoformat(), "day": self._day, "units_used": self.units_used,
                 "daily_units": self._budget, "channels": len(self._chats), "poll_seconds": self.poll_seconds,
                 "paused": self._paused_until is not None, "last_error": self._last_error}
        with self._sf() as s:
            row = s.get(SystemConfiguration, HEARTBEAT_KEY)
            if row:
                row.value = value
            else:
                s.add(SystemConfiguration(key=HEARTBEAT_KEY, value=value))
            s.commit()

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await self.tick()
            except Exception:  # one bad tick must never stop the reader
                log.exception("youtube chat tick failed")
            try:
                await asyncio.wait_for(stop.wait(), TICK_SECONDS)
            except asyncio.TimeoutError:
                pass
