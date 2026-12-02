"""Twitch monitoring through the official Helix API.

Validated against the official docs on 2026-11-16:
- https://dev.twitch.tv/docs/authentication/getting-tokens-oauth/ (client credentials grant:
  POST https://id.twitch.tv/oauth2/token; no refresh token, request a new one when it expires)
- https://dev.twitch.tv/docs/api/reference/streams (GET /helix/streams: app access token works,
  up to 100 repeated user_login / user_id params, only users who are broadcasting are returned)
- https://dev.twitch.tv/docs/api/reference/streams, read again 2026-11-17: game_id (max 100), language and
  first (max 100) filters; "The list is in descending order by the number of viewers watching the stream."
- https://dev.twitch.tv/docs/api/reference/search (GET /helix/search/categories: query, first max 100;
  prefix/word match, case insensitive; app access token works)
- https://dev.twitch.tv/docs/api/reference/games (GET /helix/games/top: first max 100; "sorted by the number
  of viewers, with the most popular first"; no viewer count in the response)
- https://dev.twitch.tv/docs/api/guide/ (token-bucket rate limit, 429 + Ratelimit-Reset epoch;
  on 503 retry once)

The bucket size is not documented as a fixed number, so it is never hard-coded here.
"""

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Callable

import httpx

from app.platforms.base import (
    Capabilities,
    LiveStatus,
    PlatformError,
    PlatformUnavailable,
    RateLimited,
    StreamerRef,
)

log = logging.getLogger("clipper.twitch")

TOKEN_URL = "https://id.twitch.tv/oauth2/token"
STREAMS_URL = "https://api.twitch.tv/helix/streams"
SEARCH_CATEGORIES_URL = "https://api.twitch.tv/helix/search/categories"
CLIPS_URL = "https://api.twitch.tv/helix/clips"
TOP_GAMES_URL = "https://api.twitch.tv/helix/games/top"
BOX_ART_SIZE = ("144", "192")
BATCH = 100  # documented maximum of user_login / user_id values per request
_LOGIN = re.compile(r"^[a-z0-9_]{1,25}$")
_USER_ID = re.compile(r"^[0-9]+$")
_TOKEN_MARGIN = timedelta(seconds=60)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TwitchAdapter:
    platform = "twitch"
    capabilities = Capabilities(
        monitoring=True,
        recording=True,
        chat=True,
        note="Monitorização pela API oficial (Helix); gravação via Streamlink; chat por EventSub "
        "(liga uma conta em Canais e contas › Chat da Twitch).",
    )

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        client: httpx.AsyncClient | None = None,
        now: Callable[[], datetime] = _utcnow,
    ):
        self._client_id = client_id
        self._client_secret = client_secret
        self._client = client
        self._now = now
        self._token: str | None = None
        self._token_expires: datetime | None = None

    def __repr__(self) -> str:  # never show the secret
        return f"TwitchAdapter(client_id={self._client_id!r})"

    # ------------------------------------------------------------------ http
    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=10)
        return self._client

    async def _request(self, method: str, url: str, **kw) -> httpx.Response:
        try:
            return await self._http().request(method, url, **kw)
        except httpx.HTTPError as exc:
            raise PlatformUnavailable(f"Twitch inacessível: {type(exc).__name__}") from exc

    def _rate_limited(self, resp: httpx.Response) -> RateLimited:
        retry_after = 60.0
        reset = resp.headers.get("Ratelimit-Reset")
        if reset and reset.isdigit():
            retry_after = max(1.0, int(reset) - self._now().timestamp())
        return RateLimited(retry_after=retry_after)

    # ----------------------------------------------------------------- token
    async def _get_token(self, force: bool = False) -> str:
        if not force and self._token and self._token_expires and self._now() < self._token_expires:
            return self._token
        resp = await self._request(
            "POST",
            TOKEN_URL,
            data={
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "grant_type": "client_credentials",
            },
        )
        if resp.status_code == 429:
            raise self._rate_limited(resp)
        if resp.status_code >= 500:
            raise PlatformUnavailable(f"Twitch (token) respondeu {resp.status_code}")
        if resp.status_code != 200:
            raise PlatformError(
                f"Credenciais da Twitch rejeitadas ({resp.status_code}): "
                "verifica TWITCH_CLIENT_ID e TWITCH_CLIENT_SECRET"
            )
        body = resp.json()
        self._token = body["access_token"]
        self._token_expires = self._now() + timedelta(seconds=int(body.get("expires_in", 0))) - _TOKEN_MARGIN
        log.info("twitch app token obtained", extra={"expires_in": body.get("expires_in")})
        return self._token

    # --------------------------------------------------------------- streams
    async def _get_streams(self, params: list[tuple[str, str]]) -> list[dict]:
        return await self._helix_get(STREAMS_URL, params)

    async def _helix_get(self, url: str, params: list[tuple[str, str]]) -> list[dict]:
        token = await self._get_token()
        renewed = retried_503 = False
        while True:
            resp = await self._request(
                "GET",
                url,
                params=params,
                headers={"Authorization": f"Bearer {token}", "Client-Id": self._client_id},
            )
            if resp.status_code == 200:
                return resp.json().get("data", [])
            if resp.status_code == 401 and not renewed:
                renewed = True
                token = await self._get_token(force=True)
                continue
            if resp.status_code == 503 and not retried_503:
                retried_503 = True
                continue
            if resp.status_code == 429:
                raise self._rate_limited(resp)
            if resp.status_code >= 500:
                raise PlatformUnavailable(f"Twitch respondeu {resp.status_code}")
            raise PlatformError(f"Twitch respondeu {resp.status_code}: {resp.text[:200]}")

    async def fetch_status(self, refs: list[StreamerRef]) -> dict:
        queries: list[tuple[str, str, StreamerRef]] = []
        for ref in refs:
            if ref.platform_user_id and _USER_ID.match(ref.platform_user_id):
                queries.append(("user_id", ref.platform_user_id, ref))
            elif _LOGIN.match(ref.username):
                queries.append(("user_login", ref.username, ref))
            else:
                # Not a valid Twitch login: never sent, state stays unknown.
                log.warning("invalid twitch login skipped", extra={"username": ref.username})

        out: dict = {}
        for i in range(0, len(queries), BATCH):
            chunk = queries[i : i + BATCH]
            data = await self._get_streams([(key, value) for key, value, _ in chunk])
            by_id = {s.get("user_id"): s for s in data}
            by_login = {(s.get("user_login") or "").lower(): s for s in data}
            for key, value, ref in chunk:
                s = by_id.get(value) if key == "user_id" else by_login.get(value)
                out[ref.id] = self._status(s) if s else LiveStatus(is_live=False)
        return out

    # ------------------------------------------------------------ categories
    @staticmethod
    def _categories(data: list[dict]) -> list[dict]:
        w, h = BOX_ART_SIZE
        return [
            {"id": c.get("id"), "name": c.get("name"),
             "box_art_url": (c.get("box_art_url") or "").replace("{width}", w).replace("{height}", h) or None}
            for c in data
            if c.get("id")
        ]

    async def top_categories(self, first: int = 12) -> list[dict]:
        """Most watched categories right now, most popular first (Twitch's order)."""
        return self._categories(await self._helix_get(TOP_GAMES_URL, [("first", str(max(1, min(first, 100))))]))

    async def clips(self, broadcaster_id: str, started_at: datetime, ended_at: datetime) -> list[dict]:
        """Clips of a channel in a time window (Get Clips, app token, max 100 per page): only when and how seen."""
        minute = "%Y-%m-%dT%H:%M:00Z"  # the API truncates to the minute
        params = [("broadcaster_id", broadcaster_id), ("first", "100"),
                  ("started_at", started_at.astimezone(timezone.utc).strftime(minute)),
                  ("ended_at", ended_at.astimezone(timezone.utc).strftime(minute))]
        out = []
        for c in await self._helix_get(CLIPS_URL, params):
            try:
                at = datetime.fromisoformat(c["created_at"].replace("Z", "+00:00"))
            except (KeyError, ValueError):
                continue
            out.append({"created_at": at, "views": int(c.get("view_count") or 0)})
        return out

    async def search_categories(self, query: str, first: int = 10) -> list[dict]:
        data = await self._helix_get(SEARCH_CATEGORIES_URL, [("query", query.strip()[:100]), ("first", str(first))])
        found = self._categories(data)
        # The docs do not state an order (in practice the exact name can come last): exact match first,
        # then names starting with the query; otherwise Twitch's order (sort is stable).
        q = query.strip().lower()
        return sorted(found, key=lambda c: (0 if (c["name"] or "").lower() == q
                                            else 1 if (c["name"] or "").lower().startswith(q) else 2))

    async def top_streams(self, game_id: str, first: int = 3, language: str | None = None) -> list[dict]:
        """Most watched live streams of one category (the API returns them by viewers, descending)."""
        params = [("game_id", game_id), ("first", str(max(1, min(first, 100)))), ("type", "live")]
        if language:
            params.append(("language", language))
        return [self._top_entry(s) for s in await self._get_streams(params)][:first]

    @staticmethod
    def _top_entry(s: dict) -> dict:
        return {
            "login": (s.get("user_login") or "").lower(),
            "name": s.get("user_name") or s.get("user_login"),
            "user_id": s.get("user_id"),
            "viewers": s.get("viewer_count") or 0,
            "title": (s.get("title") or "")[:200],
            "language": s.get("language"),
            "started_at": s.get("started_at"),
        }

    @staticmethod
    def _status(s: dict) -> LiveStatus:
        started = s.get("started_at")
        return LiveStatus(
            is_live=True,
            title=s.get("title") or None,
            stream_id=s.get("id"),
            started_at=datetime.fromisoformat(started.replace("Z", "+00:00")) if started else None,
            viewers=s.get("viewer_count"),
            category_id=s.get("game_id") or None,  # empty string when the channel has no category
            category_name=s.get("game_name") or None,
            user_id=s.get("user_id") or None,
        )
