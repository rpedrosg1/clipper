"""YouTube channels connected to publish clips (M8): OAuth 2.0 for web server applications.

Validated against the official docs on 2026-11-24 (developers.google.com/identity/protocols/oauth2/web-server,
youtube/v3/docs/videos/insert, channels/list):
- Authorization: https://accounts.google.com/o/oauth2/v2/auth with client_id, redirect_uri (exact match with the
  registered one), response_type=code, scope (space separated), access_type=offline (refresh token), state (CSRF),
  prompt (none | consent | select_account). The refresh token only comes on the first authorization, so
  prompt=consent asks again; select_account lets the user pick the account (and, we expect, the Brand Account
  channel; to be confirmed with the real account).
- Token: POST https://oauth2.googleapis.com/token (authorization_code / refresh_token); revoke:
  POST https://oauth2.googleapis.com/revoke with `token`.
- videos.insert accepts youtube.upload. channels.list with mine=true does not list its scopes, so youtube.readonly
  is asked too (read only) to learn which channel was authorized.
Tokens are kept encrypted (app.crypto.Vault), one row per channel in integration_credentials.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Callable
from urllib.parse import urlencode

import httpx
from sqlalchemy import select

from app.crypto import Vault
from app.models import IntegrationCredential
from app.platforms.base import PlatformError, PlatformUnavailable

log = logging.getLogger("clipper.youtube_oauth")

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
SCOPES = ("https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly")
PREFIX = "youtube:"
LANGUAGES = ("pt", "en")
REFRESH_MARGIN = timedelta(minutes=5)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def guess_language(title: str) -> str:
    words = title.lower().replace("-", " ").split()
    return "pt" if "portugal" in words or "pt" in words else "en"


class YouTubeOAuth:
    def __init__(self, client_id: str, client_secret: str, redirect_uri: str, client: httpx.AsyncClient | None = None):
        self._id = client_id
        self._secret = client_secret
        self.redirect_uri = redirect_uri
        self._client = client or httpx.AsyncClient(timeout=30)

    def auth_url(self, state: str) -> str:
        return AUTH_URL + "?" + urlencode({
            "client_id": self._id, "redirect_uri": self.redirect_uri, "response_type": "code",
            "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "select_account consent", "state": state,
        })

    async def _token(self, data: dict) -> httpx.Response:
        try:
            return await self._client.post(TOKEN_URL, data={"client_id": self._id, "client_secret": self._secret, **data})
        except httpx.HTTPError as exc:
            raise PlatformUnavailable(f"Google inacessível: {type(exc).__name__}") from exc

    async def connect(self, code: str) -> tuple[dict, dict]:
        """Exchange the code and find out which channel it is for."""
        r = await self._token({"code": code, "grant_type": "authorization_code", "redirect_uri": self.redirect_uri})
        if r.status_code != 200:
            raise PlatformError(f"A Google recusou a autorização ({r.status_code}): {r.text[:200]}")
        tokens = r.json()
        return tokens, await self.channel(tokens["access_token"])

    async def channel(self, access_token: str) -> dict:
        try:
            r = await self._client.get(CHANNELS_URL, params={"part": "snippet", "mine": "true"},
                                       headers={"Authorization": f"Bearer {access_token}"})
        except httpx.HTTPError as exc:
            raise PlatformUnavailable(f"YouTube inacessível: {type(exc).__name__}") from exc
        if r.status_code != 200:
            raise PlatformError(f"O YouTube não disse qual é o canal ({r.status_code}): {r.text[:200]}")
        items = r.json().get("items") or []
        if not items:
            raise ValueError("Esta conta Google não tem canal do YouTube: escolhe o canal ao ligar")
        item = items[0]
        return {"id": item["id"], "title": item["snippet"].get("title") or item["id"],
                "handle": item["snippet"].get("customUrl")}

    async def refresh(self, refresh_token: str) -> dict:
        r = await self._token({"grant_type": "refresh_token", "refresh_token": refresh_token})
        if r.status_code == 200:
            return r.json()
        if r.status_code >= 500:
            raise PlatformUnavailable(f"Google (renovação) respondeu {r.status_code}")
        raise PlatformError(f"Renovação recusada ({r.status_code}); é preciso voltar a ligar o canal")

    async def revoke(self, token: str) -> None:
        try:
            await self._client.post(REVOKE_URL, data={"token": token})
        except httpx.HTTPError:  # the local copy goes away anyway
            log.warning("youtube token revoke failed")


class YouTubeAccounts:
    """Connected channels: encrypted tokens, refreshed when close to expiry. Subclassed for TikTok accounts."""

    prefix = PREFIX

    def __init__(self, session_factory, vault: Vault, oauth: YouTubeOAuth | None, now: Callable[[], datetime] = _utcnow):
        self._sf = session_factory
        self._vault = vault
        self.oauth = oauth
        self._now = now

    @classmethod
    def _row(cls, s, channel_id: str) -> IntegrationCredential | None:
        return s.scalars(select(IntegrationCredential).where(IntegrationCredential.provider == cls.prefix + channel_id)).first()

    def save(self, channel: dict, tokens: dict) -> None:
        now = self._now()
        with self._sf() as s:
            row = self._row(s, channel["id"])
            refresh = tokens.get("refresh_token") or (self._vault.decrypt(row.secret_data)["refresh_token"] if row else None)
            if not refresh:
                raise ValueError("A Google não enviou autorização duradoura: tira o acesso da app na conta Google e "
                                 "volta a ligar o canal")
            if row is None:
                row = IntegrationCredential(provider=self.prefix + channel["id"], language=guess_language(channel["title"]))
            row.account_id = channel["id"]
            row.account_login = (channel.get("handle") or "")[:32] or None
            row.account_name = channel["title"][:100]
            row.scopes = (tokens.get("scope") or "").replace(",", " ").split()  # Google: spaces, TikTok: commas
            row.secret_data = self._vault.encrypt({"access_token": tokens["access_token"], "refresh_token": refresh})
            row.access_expires_at = now + timedelta(seconds=int(tokens.get("expires_in", 0)))
            row.needs_reconnect = False
            s.add(row)
            s.commit()

    def list(self) -> list[dict]:
        with self._sf() as s:
            rows = s.scalars(select(IntegrationCredential).where(IntegrationCredential.provider.like(self.prefix + "%"))).all()
            out = [{"channel_id": r.account_id, "title": r.account_name or r.account_id, "handle": r.account_login,
                    "language": r.language or "en", "needs_reconnect": r.needs_reconnect, "connected_at": r.created_at}
                   for r in rows]
        return sorted(out, key=lambda a: a["title"].lower())

    def secret(self, channel_id: str) -> dict | None:
        with self._sf() as s:
            row = self._row(s, channel_id)
            return self._vault.decrypt(row.secret_data) if row else None

    def set_language(self, channel_id: str, language: str) -> bool:
        with self._sf() as s:
            row = self._row(s, channel_id)
            if row is None:
                return False
            row.language = language
            s.commit()
            return True

    def delete(self, channel_id: str) -> dict | None:
        """Forget the channel; returns its tokens so they can be revoked."""
        with self._sf() as s:
            row = self._row(s, channel_id)
            if row is None:
                return None
            secret = self._vault.decrypt(row.secret_data)
            s.delete(row)
            s.commit()
            return secret

    async def access_token(self, channel_id: str) -> str | None:
        """A valid access token; None when the channel is not connected or must be connected again."""
        with self._sf() as s:
            row = self._row(s, channel_id)
            if row is None or row.needs_reconnect:
                return None
            secret = self._vault.decrypt(row.secret_data)
            expires = row.access_expires_at
        now = self._now()
        if expires and now < expires - REFRESH_MARGIN:
            return secret["access_token"]
        try:
            tokens = await self.oauth.refresh(secret["refresh_token"])
        except PlatformError as exc:
            if isinstance(exc, PlatformUnavailable):
                raise
            log.error("youtube token refresh failed", extra={"channel": channel_id, "error": str(exc)})
            with self._sf() as s:
                self._row(s, channel_id).needs_reconnect = True
                s.commit()
            return None
        with self._sf() as s:
            row = self._row(s, channel_id)
            row.secret_data = self._vault.encrypt({"access_token": tokens["access_token"],
                                                   "refresh_token": tokens.get("refresh_token", secret["refresh_token"])})
            row.access_expires_at = now + timedelta(seconds=int(tokens.get("expires_in", 0)))
            s.commit()
        return tokens["access_token"]
