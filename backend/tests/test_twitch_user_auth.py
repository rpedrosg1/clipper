"""Twitch user token (Device Code Flow) and encrypted credential storage.

Docs (2026-11-17): POST https://id.twitch.tv/oauth2/device (client_id, scopes); token exchange
POST /oauth2/token grant_type=urn:ietf:params:oauth:grant-type:device_code -> 400 "authorization_pending"
while waiting ("slow_down" seen empirically when polling too fast); refresh grant_type=refresh_token
(client_secret required for confidential clients; refresh token rotates); GET /oauth2/validate with
"Authorization: OAuth <token>" -> login, user_id, scopes, expires_in.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

import httpx
import pytest

from app.crypto import Vault
from app.platforms.twitch_user import (
    DeviceStart,
    PollResult,
    TwitchUserAuth,
    TwitchUserTokenStore,
)

NOW = datetime(2026, 11, 17, 12, tzinfo=timezone.utc)


def test_vault_round_trip_and_never_plaintext():
    v = Vault("x" * 40)
    blob = v.encrypt({"refresh_token": "r-secret"})
    assert "r-secret" not in blob
    assert v.decrypt(blob) == {"refresh_token": "r-secret"}
    with pytest.raises(ValueError):
        Vault("y" * 40).decrypt(blob)  # other SECRET_KEY cannot read it


class FakeId:
    def __init__(self):
        self.pending = 1  # polls answered "authorization_pending" before success
        self.refresh_ok = True
        self.calls = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        form = parse_qs(request.content.decode()) if request.content else {}
        self.calls.append((path, form))
        if path == "/oauth2/device":
            assert form["scopes"] == ["user:read:chat"]
            return httpx.Response(200, json={"device_code": "dc", "expires_in": 1800, "interval": 5,
                                             "user_code": "ABCD1234",
                                             "verification_uri": "https://www.twitch.tv/activate?device-code=ABCD1234"})
        if path == "/oauth2/token" and form["grant_type"] == ["urn:ietf:params:oauth:grant-type:device_code"]:
            if self.pending:
                self.pending -= 1
                return httpx.Response(400, json={"status": 400, "message": "authorization_pending"})
            return httpx.Response(200, json={"access_token": "at1", "refresh_token": "rt1", "expires_in": 14400,
                                             "scope": ["user:read:chat"], "token_type": "bearer"})
        if path == "/oauth2/token" and form["grant_type"] == ["refresh_token"]:
            assert form["client_secret"] == ["sec"]
            if not self.refresh_ok:
                return httpx.Response(400, json={"status": 400, "message": "Invalid refresh token"})
            return httpx.Response(200, json={"access_token": "at2", "refresh_token": "rt2", "expires_in": 14400,
                                             "scope": ["user:read:chat"], "token_type": "bearer"})
        if path == "/oauth2/validate":
            assert request.headers["Authorization"].startswith("OAuth ")
            return httpx.Response(200, json={"client_id": "cid", "login": "me", "user_id": "42",
                                             "scopes": ["user:read:chat"], "expires_in": 14000})
        raise AssertionError(path)


def auth_for(fake):
    return TwitchUserAuth("cid", "sec", client=httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)))


def run(coro):
    return asyncio.run(coro)


def test_device_flow_start_poll_until_connected():
    fake = FakeId()
    auth = auth_for(fake)

    async def scenario():
        start = await auth.start_device()
        assert isinstance(start, DeviceStart)
        assert start.user_code == "ABCD1234" and start.interval == 5
        first = await auth.poll_device("dc")
        assert first.status == "pending"
        second = await auth.poll_device("dc")
        assert second.status == "connected"
        assert second.tokens["refresh_token"] == "rt1"
        assert second.login == "me" and second.user_id == "42"

    run(scenario())


def test_slow_down_and_other_errors_are_reported():
    def handler(request):
        msg = handler.messages.pop(0)
        return httpx.Response(400, json={"status": 400, "message": msg})

    handler.messages = ["slow_down", "invalid device code"]
    auth = TwitchUserAuth("cid", "sec", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

    async def scenario():
        assert (await auth.poll_device("dc")).status == "slow_down"
        r = await auth.poll_device("dc")
        assert r.status == "failed" and "invalid device code" in r.error

    run(scenario())


def test_token_store_refreshes_before_expiry_and_saves_the_new_refresh_token(session_factory):
    fake = FakeId()
    vault = Vault("x" * 40)
    clock = {"t": NOW}
    store = TwitchUserTokenStore(session_factory, vault, auth_for(fake), now=lambda: clock["t"])

    async def scenario():
        store.save(PollResult("connected", tokens={"access_token": "at1", "refresh_token": "rt1", "expires_in": 14400},
                              login="me", user_id="42", scopes=["user:read:chat"]))
        assert store.status()["login"] == "me"
        assert await store.access_token() == "at1"
        clock["t"] = NOW + timedelta(hours=4)  # expired
        assert await store.access_token() == "at2"
        # the rotated refresh token was persisted (encrypted)
        assert store._load()["refresh_token"] == "rt2"

    run(scenario())
    from app.models import IntegrationCredential

    with session_factory() as s:
        row = s.query(IntegrationCredential).one()
        assert "rt2" not in row.secret_data and "at2" not in row.secret_data


def test_dead_refresh_token_means_reconnect_needed(session_factory):
    fake = FakeId()
    fake.refresh_ok = False
    store = TwitchUserTokenStore(session_factory, Vault("x" * 40), auth_for(fake), now=lambda: NOW + timedelta(hours=5))
    store.save(PollResult("connected", tokens={"access_token": "at1", "refresh_token": "rt1", "expires_in": 60},
                          login="me", user_id="42", scopes=["user:read:chat"]), now=NOW)

    async def scenario():
        assert await store.access_token() is None

    run(scenario())
    assert store.status()["needs_reconnect"] is True


def test_no_credential_means_not_connected(session_factory):
    store = TwitchUserTokenStore(session_factory, Vault("x" * 40), auth_for(FakeId()))
    assert store.status() == {"connected": False}
    assert asyncio.run(store.access_token()) is None
