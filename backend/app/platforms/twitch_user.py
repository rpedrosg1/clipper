"""Twitch *user* access token, needed to read chat (EventSub over WebSocket only accepts user tokens).

Validated against the official docs on 2026-11-17 and probed with the real app:
- Device Code Flow: POST https://id.twitch.tv/oauth2/device (client_id, scopes) -> user_code +
  verification_uri; the user confirms at twitch.tv/activate; POST /oauth2/token with
  grant_type=urn:ietf:params:oauth:grant-type:device_code answers 400 "authorization_pending"
  until then, and 400 "slow_down" when polled too fast (seen empirically).
- Refresh: grant_type=refresh_token; client_secret is required for confidential clients; the refresh
  token may rotate, so the new one is always stored. A failed refresh -> the user must reconnect.
- Validate: GET /oauth2/validate with "Authorization: OAuth <token>" -> login, user_id, scopes.
Tokens are stored encrypted (app.crypto.Vault) in integration_credentials.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

import httpx
from sqlalchemy import select

from app.crypto import Vault
from app.models import IntegrationCredential
from app.platforms.base import PlatformError, PlatformUnavailable

log = logging.getLogger("clipper.twitch_user")

ID = "https://id.twitch.tv/oauth2/"
SCOPES = "user:read:chat"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
PROVIDER = "twitch_user"
REFRESH_MARGIN = timedelta(minutes=5)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class DeviceStart:
    device_code: str
    user_code: str
    verification_uri: str
    interval: int
    expires_in: int


@dataclass
class PollResult:
    status: str  # pending | slow_down | connected | failed
    tokens: dict | None = None
    login: str | None = None
    user_id: str | None = None
    scopes: list = field(default_factory=list)
    error: str | None = None


class TwitchUserAuth:
    def __init__(self, client_id: str, client_secret: str, client: httpx.AsyncClient | None = None):
        self._id = client_id
        self._secret = client_secret
        self._client = client or httpx.AsyncClient(timeout=15)

    async def _post(self, path: str, data: dict) -> httpx.Response:
        try:
            return await self._client.post(ID + path, data=data)
        except httpx.HTTPError as exc:
            raise PlatformUnavailable(f"Twitch inacessível: {type(exc).__name__}") from exc

    async def start_device(self) -> DeviceStart:
        r = await self._post("device", {"client_id": self._id, "scopes": SCOPES})
        if r.status_code != 200:
            raise PlatformError(f"Twitch recusou iniciar a autorização ({r.status_code}): {r.text[:200]}")
        d = r.json()
        return DeviceStart(d["device_code"], d["user_code"], d["verification_uri"],
                           int(d.get("interval", 5)), int(d.get("expires_in", 1800)))

    async def poll_device(self, device_code: str) -> PollResult:
        r = await self._post("token", {
            "client_id": self._id, "client_secret": self._secret, "scopes": SCOPES,
            "device_code": device_code, "grant_type": DEVICE_GRANT,
        })
        if r.status_code == 200:
            tokens = r.json()
            who = await self.validate(tokens["access_token"])
            return PollResult("connected", tokens=tokens, login=who.get("login"), user_id=who.get("user_id"),
                              scopes=who.get("scopes") or tokens.get("scope") or [])
        message = ""
        try:
            message = r.json().get("message", "")
        except ValueError:
            pass
        if message == "authorization_pending":
            return PollResult("pending")
        if message == "slow_down":
            return PollResult("slow_down")
        return PollResult("failed", error=f"{r.status_code}: {message or r.text[:200]}")

    async def refresh(self, refresh_token: str) -> dict:
        r = await self._post("token", {
            "client_id": self._id, "client_secret": self._secret,
            "grant_type": "refresh_token", "refresh_token": refresh_token,
        })
        if r.status_code == 200:
            return r.json()
        if r.status_code >= 500:
            raise PlatformUnavailable(f"Twitch (refresh) respondeu {r.status_code}")
        raise PlatformError(f"Renovação recusada ({r.status_code}); é preciso voltar a ligar o chat da Twitch")

    async def validate(self, access_token: str) -> dict:
        try:
            r = await self._client.get(ID + "validate", headers={"Authorization": f"OAuth {access_token}"})
        except httpx.HTTPError as exc:
            raise PlatformUnavailable(f"Twitch inacessível: {type(exc).__name__}") from exc
        if r.status_code != 200:
            raise PlatformError(f"Token rejeitado pela Twitch ({r.status_code})")
        return r.json()


class TwitchUserTokenStore:
    """Encrypted persistence + automatic refresh of the Twitch user token."""

    def __init__(self, session_factory, vault: Vault, auth: TwitchUserAuth, now: Callable[[], datetime] = _utcnow):
        self._sf = session_factory
        self._vault = vault
        self._auth = auth
        self._now = now

    def _row(self, s) -> IntegrationCredential | None:
        return s.scalars(select(IntegrationCredential).where(IntegrationCredential.provider == PROVIDER)).first()

    def _load(self) -> dict | None:
        with self._sf() as s:
            row = self._row(s)
            return self._vault.decrypt(row.secret_data) if row else None

    def save(self, result: PollResult, now: datetime | None = None) -> None:
        now = now or self._now()
        tokens = result.tokens or {}
        with self._sf() as s:
            row = self._row(s) or IntegrationCredential(provider=PROVIDER)
            row.account_login = result.login
            row.account_id = result.user_id
            row.scopes = list(result.scopes or [])
            row.secret_data = self._vault.encrypt(
                {"access_token": tokens["access_token"], "refresh_token": tokens["refresh_token"]}
            )
            row.access_expires_at = now + timedelta(seconds=int(tokens.get("expires_in", 0)))
            row.needs_reconnect = False
            s.add(row)
            s.commit()

    def delete(self) -> None:
        with self._sf() as s:
            row = self._row(s)
            if row:
                s.delete(row)
                s.commit()

    def status(self) -> dict:
        with self._sf() as s:
            row = self._row(s)
            if row is None:
                return {"connected": False}
            return {"connected": not row.needs_reconnect, "login": row.account_login, "user_id": row.account_id,
                    "scopes": row.scopes, "needs_reconnect": row.needs_reconnect}

    async def access_token(self) -> str | None:
        """A valid access token, refreshed when close to expiry; None if not connected or revoked."""
        with self._sf() as s:
            row = self._row(s)
            if row is None or row.needs_reconnect:
                return None
            secret = self._vault.decrypt(row.secret_data)
            expires = row.access_expires_at
        now = self._now()
        if expires and now < expires - REFRESH_MARGIN:
            return secret["access_token"]
        try:
            tokens = await self._auth.refresh(secret["refresh_token"])
        except PlatformUnavailable:
            raise
        except PlatformError as exc:
            log.error("twitch user token refresh failed", extra={"error": str(exc)})
            with self._sf() as s:
                row = self._row(s)
                row.needs_reconnect = True
                s.commit()
            return None
        with self._sf() as s:
            row = self._row(s)
            row.secret_data = self._vault.encrypt(
                {"access_token": tokens["access_token"], "refresh_token": tokens.get("refresh_token", secret["refresh_token"])}
            )
            row.access_expires_at = now + timedelta(seconds=int(tokens.get("expires_in", 0)))
            s.commit()
        log.info("twitch user token refreshed")
        return tokens["access_token"]
