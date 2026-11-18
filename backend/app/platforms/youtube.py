"""YouTube monitoring through the official YouTube Data API v3 (API key, public data only).

Validated against the official docs (2026-11-16) and empirically with a real key (2026-11-17):
- https://developers.google.com/youtube/v3/determine_quota_cost: channels.list, playlistItems.list and
  videos.list cost 1 unit; default 10,000 units/day, reset at midnight Pacific Time. search.list has its
  own bucket of 100 calls/day, so it is never used for polling.
- channels.list (forHandle=@handle, or id=a,b,c) -> contentDetails.relatedPlaylists.uploads.
  An unknown handle returns 200 without `items`.
- The uploads playlist includes live broadcasts, ordered by publish date (checked with a 24/7 channel).
- videos.list part=snippet,liveStreamingDetails, at most 50 ids (51 -> 400):
  snippet.liveBroadcastContent is live/upcoming/none; liveStreamingDetails.actualStartTime,
  actualEndTime, concurrentViewers.
- The key goes in the X-goog-api-key header, so it never appears in URLs or logs.

Strategy per poll: 1 unit per channel for its recent uploads, plus 1 unit per 50 videos that may
still be or become live. Videos already finished (liveBroadcastContent "none") are never checked again.
Polls run at most every `poll_seconds`; in between the adapter returns {} (state unknown, unchanged).
"""

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

import httpx

from app.platforms.base import (
    Capabilities,
    LiveStatus,
    PlatformError,
    PlatformUnavailable,
    RateLimited,
    StreamerRef,
)

log = logging.getLogger("clipper.youtube")

API = "https://www.googleapis.com/youtube/v3/"
PACIFIC = ZoneInfo("America/Los_Angeles")
BATCH = 50
MISSING_RETRY = timedelta(hours=6)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


class YouTubeAdapter:
    platform = "youtube"
    capabilities = Capabilities(
        monitoring=True,
        recording=True,
        chat=True,
        note="Monitorização pela YouTube Data API v3 (quota diária limitada: verificação a cada poucos minutos); "
        "gravação via Streamlink; chat lido em lotes com a mesma chave, sem contas a ligar.",
    )

    def __init__(
        self,
        api_key: str,
        client: httpx.AsyncClient | None = None,
        now: Callable[[], datetime] = _utcnow,
        poll_seconds: int = 300,
        daily_quota: int = 9000,
        recent_uploads: int = 10,
    ):
        self._key = api_key
        self._client = client
        self._now = now
        self._poll = timedelta(seconds=poll_seconds)
        self._daily_quota = daily_quota
        self._recent = recent_uploads

        self._last_poll: datetime | None = None
        self._quota_day = None
        self._used = 0
        self._uploads: dict[str, str] = {}  # channel key (handle or channel id) -> uploads playlist id
        self._missing: dict[str, datetime] = {}  # channel key -> when to look it up again
        self._done: set[str] = set()  # videos that are not and will not be live
        self._watch: dict[str, set[str]] = {}  # uploads playlist -> live/upcoming videos to keep checking
        self._current: dict[str, str] = {}  # uploads playlist -> live video being reported

    def __repr__(self) -> str:  # never show the key
        return "YouTubeAdapter()"

    # ------------------------------------------------------------------ quota
    def _roll_quota_day(self) -> None:
        today = self._now().astimezone(PACIFIC).date()
        if today != self._quota_day:
            self._quota_day, self._used = today, 0

    def _seconds_to_pacific_midnight(self) -> float:
        now_pt = self._now().astimezone(PACIFIC)
        midnight = datetime.combine(now_pt.date() + timedelta(days=1), datetime.min.time(), tzinfo=PACIFIC)
        return max(60.0, (midnight - now_pt).total_seconds())

    # ------------------------------------------------------------------- http
    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=15)
        return self._client

    async def _get(self, method: str, params: dict) -> dict:
        self._used += 1  # every request costs at least 1 unit, even failed ones
        try:
            resp = await self._http().get(API + method, params=params, headers={"X-goog-api-key": self._key})
        except httpx.HTTPError as exc:
            raise PlatformUnavailable(f"YouTube inacessível: {type(exc).__name__}") from exc
        if resp.status_code == 200:
            return resp.json()
        if resp.status_code >= 500:
            raise PlatformUnavailable(f"YouTube respondeu {resp.status_code}")
        try:
            err = resp.json().get("error", {})
        except ValueError:
            err = {}
        reasons = {e.get("reason") for e in err.get("errors", [])}
        message = (err.get("message") or "")[:200]
        if reasons & {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"}:
            raise RateLimited(retry_after=self._seconds_to_pacific_midnight())
        if "API key" in message or reasons & {"keyInvalid", "accessNotConfigured", "forbidden"}:
            raise PlatformError(
                f"YouTube rejeitou a chave ({resp.status_code}): verifica YOUTUBE_API_KEY e se a "
                f"YouTube Data API v3 está ativa no projeto. Detalhe: {message}"
            )
        raise PlatformError(f"YouTube respondeu {resp.status_code}: {message}")

    # -------------------------------------------------------------- channels
    @staticmethod
    def _channel_key(ref: StreamerRef) -> str:
        if ref.platform_user_id and ref.platform_user_id.startswith("UC"):
            return ref.platform_user_id
        return "@" + ref.username

    async def _resolve(self, keys: list[str]) -> None:
        now = self._now()
        todo = [k for k in keys if k not in self._uploads and self._missing.get(k, now) <= now]
        ids = [k for k in todo if not k.startswith("@")]
        for i in range(0, len(ids), BATCH):
            chunk = ids[i : i + BATCH]
            data = await self._get("channels", {"part": "contentDetails", "id": ",".join(chunk)})
            found = {c["id"]: c["contentDetails"]["relatedPlaylists"]["uploads"] for c in data.get("items", [])}
            for cid in chunk:
                self._store(cid, found.get(cid), now)
        for handle in (k for k in todo if k.startswith("@")):
            data = await self._get("channels", {"part": "contentDetails", "forHandle": handle})
            items = data.get("items", [])
            self._store(handle, items[0]["contentDetails"]["relatedPlaylists"]["uploads"] if items else None, now)

    def _store(self, key: str, uploads: str | None, now: datetime) -> None:
        if uploads:
            self._uploads[key] = uploads
            self._missing.pop(key, None)
        else:
            log.warning("youtube channel not found", extra={"channel": key})
            self._missing[key] = now + MISSING_RETRY

    # ----------------------------------------------------------------- poll
    async def fetch_status(self, refs: list[StreamerRef]) -> dict:
        now = self._now()
        if self._last_poll and now - self._last_poll < self._poll:
            return {}
        self._roll_quota_day()

        keys = {ref.id: self._channel_key(ref) for ref in refs}
        unresolved = sum(1 for k in set(keys.values()) if k not in self._uploads)
        playlists = len(set(keys.values()))
        estimate = unresolved + playlists + max(1, math.ceil(sum(len(w) for w in self._watch.values()) / BATCH))
        if self._used + estimate > self._daily_quota:
            log.warning("youtube daily quota budget reached", extra={"used": self._used, "budget": self._daily_quota})
            raise RateLimited(retry_after=self._seconds_to_pacific_midnight())

        await self._resolve(sorted(set(keys.values())))

        recent: dict[str, list[str]] = {}
        for playlist in sorted({self._uploads[k] for k in keys.values() if k in self._uploads}):
            data = await self._get(
                "playlistItems", {"part": "contentDetails", "playlistId": playlist, "maxResults": self._recent}
            )
            recent[playlist] = [i["contentDetails"]["videoId"] for i in data.get("items", [])]

        to_check: list[str] = []
        owner: dict[str, str] = {}
        for playlist, ids in recent.items():
            for vid in [*ids, *self._watch.get(playlist, set())]:
                if vid not in self._done and vid not in owner:
                    owner[vid] = playlist
                    to_check.append(vid)

        found: dict[str, dict] = {}
        for i in range(0, len(to_check), BATCH):
            chunk = to_check[i : i + BATCH]
            data = await self._get("videos", {"part": "snippet,liveStreamingDetails", "id": ",".join(chunk)})
            found.update({v["id"]: v for v in data.get("items", [])})

        lives: dict[str, list[dict]] = {p: [] for p in recent}
        for vid, playlist in owner.items():
            v = found.get(vid)
            state = v["snippet"].get("liveBroadcastContent") if v else None
            if state in ("live", "upcoming"):
                self._watch.setdefault(playlist, set()).add(vid)
                if state == "live":
                    lives[playlist].append(v)
            else:  # finished, a normal upload, or gone (deleted/private)
                self._done.add(vid)
                self._watch.get(playlist, set()).discard(vid)

        self._last_poll = now
        out = {}
        for ref in refs:
            playlist = self._uploads.get(keys[ref.id])
            if playlist is None or playlist not in recent:
                continue  # unknown channel: state unknown
            out[ref.id] = self._status(playlist, lives[playlist])
        return out

    def _status(self, playlist: str, lives: list[dict]) -> LiveStatus:
        if not lives:
            self._current.pop(playlist, None)
            return LiveStatus(is_live=False)
        by_id = {v["id"]: v for v in lives}
        current = self._current.get(playlist)
        if current not in by_id:  # keep reporting the same broadcast while it lasts
            current = max(lives, key=lambda v: v.get("liveStreamingDetails", {}).get("actualStartTime", ""))["id"]
            self._current[playlist] = current
        v = by_id[current]
        details = v.get("liveStreamingDetails", {})
        viewers = details.get("concurrentViewers")
        return LiveStatus(
            is_live=True,
            title=v["snippet"].get("title") or None,
            stream_id=v["id"],
            started_at=_parse_time(details.get("actualStartTime")),
            viewers=int(viewers) if viewers is not None else None,
        )
