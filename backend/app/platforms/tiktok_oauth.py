"""TikTok accounts connected to send clips as drafts (M9): Login Kit for Web, OAuth v2.

Validated against the official docs on 2026-12-02 (developers.tiktok.com: login-kit-web, oauth-get-a-user-access-token,
oauth-refresh-a-user-access-token, oauth-revoke-a-user-access-token, tiktok-api-v2-get-user-info):
- Authorize: https://www.tiktok.com/v2/auth/authorize/ with client_key, response_type=code, scope (comma separated),
  redirect_uri (absolute https, exact match, no parameters), state. No PKCE for Web.
- Token: POST https://open.tiktokapis.com/v2/oauth/token/ (form): client_key, client_secret, code, grant_type,
  redirect_uri. Access token 2 h, refresh token 180 days; **every refresh replaces the refresh token**. Errors come as
  {"error", "error_description", "log_id"} (HTTP status not documented: an `error` field, or no access_token, fails).
- Revoke: POST https://open.tiktokapis.com/v2/oauth/revoke/ (form) with client_key, client_secret, token.
- User: GET https://open.tiktokapis.com/v2/user/info/?fields=... (user.info.basic: open_id, display_name, avatar_url);
  success when error.code == "ok".
Tokens are kept encrypted, one row per account (provider "tiktok:<open_id>"), like the YouTube channels.
"""

import logging
from urllib.parse import urlencode

import httpx

from app.platforms.base import PlatformError, PlatformUnavailable
from app.platforms.youtube_oauth import YouTubeAccounts

log = logging.getLogger("clipper.tiktok_oauth")

AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
REVOKE_URL = "https://open.tiktokapis.com/v2/oauth/revoke/"
USER_URL = "https://open.tiktokapis.com/v2/user/info/"
SCOPES = ("user.info.basic", "video.upload")
PREFIX = "tiktok:"


class TikTokOAuth:
    def __init__(self, client_key: str, client_secret: str, redirect_uri: str, client: httpx.AsyncClient | None = None):
        self._key = client_key
        self._secret = client_secret
        self.redirect_uri = redirect_uri
        self._client = client or httpx.AsyncClient(timeout=30)

    def auth_url(self, state: str) -> str:
        return AUTH_URL + "?" + urlencode({"client_key": self._key, "response_type": "code", "scope": ",".join(SCOPES),
                                           "redirect_uri": self.redirect_uri, "state": state})

    async def _post(self, url: str, data: dict) -> httpx.Response:
        try:
            return await self._client.post(url, data={"client_key": self._key, "client_secret": self._secret, **data},
                                           headers={"Content-Type": "application/x-www-form-urlencoded"})
        except httpx.HTTPError as exc:
            raise PlatformUnavailable(f"TikTok inacessível: {type(exc).__name__}") from exc

    @staticmethod
    def _tokens(r: httpx.Response, what: str) -> dict:
        if r.status_code >= 500:
            raise PlatformUnavailable(f"TikTok ({what}) respondeu {r.status_code}")
        try:
            body = r.json()
        except ValueError:
            body = {}
        if body.get("error") or not body.get("access_token"):
            raise PlatformError(f"O TikTok recusou a {what}: {body.get('error_description') or body.get('error') or r.status_code}")
        return body

    async def connect(self, code: str) -> tuple[dict, dict]:
        r = await self._post(TOKEN_URL, {"code": code, "grant_type": "authorization_code", "redirect_uri": self.redirect_uri})
        tokens = self._tokens(r, "autorização")
        return tokens, await self.account(tokens["access_token"], tokens.get("open_id"))

    async def account(self, access_token: str, open_id: str | None = None) -> dict:
        try:
            r = await self._client.get(USER_URL, params={"fields": "open_id,display_name"},
                                       headers={"Authorization": f"Bearer {access_token}"})
        except httpx.HTTPError as exc:
            raise PlatformUnavailable(f"TikTok inacessível: {type(exc).__name__}") from exc
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        user = (body.get("data") or {}).get("user") or {}
        if r.status_code != 200 or (body.get("error") or {}).get("code") != "ok" or not (user.get("open_id") or open_id):
            raise PlatformError(f"O TikTok não disse qual é a conta ({r.status_code})")
        oid = user.get("open_id") or open_id
        return {"id": oid, "title": user.get("display_name") or "Conta TikTok", "handle": None}

    async def refresh(self, refresh_token: str) -> dict:
        r = await self._post(TOKEN_URL, {"grant_type": "refresh_token", "refresh_token": refresh_token})
        return self._tokens(r, "renovação (volta a ligar a conta)")

    async def revoke(self, token: str) -> None:
        try:
            await self._post(REVOKE_URL, {"token": token})
        except PlatformError:  # the local copy goes away anyway
            log.warning("tiktok token revoke failed")


class TikTokAccounts(YouTubeAccounts):
    """Connected TikTok accounts; same storage and refresh as the YouTube channels."""

    prefix = PREFIX
