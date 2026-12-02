"""M8, part 1: connecting YouTube channels (OAuth 2.0 for web server apps) to publish to later.

Google is never called: a fake transport answers like the documented endpoints.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.models import IntegrationCredential
from app.platforms.youtube_oauth import SCOPES, YouTubeAccounts, YouTubeOAuth

NOW = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)
REDIRECT = "http://localhost:8080/api/integrations/youtube/callback"


class FakeGoogle:
    def __init__(self, channel=("UCabcdefghijklmnopqrstuv", "ClipRush Portugal", "@cliprushpt"), refresh=True):
        self.channel = channel
        self.give_refresh = refresh
        self.calls: list[httpx.Request] = []
        self.refresh_fails = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        url = str(request.url)
        if url.startswith("https://oauth2.googleapis.com/token"):
            form = parse_qs(request.content.decode())
            if form["grant_type"] == ["refresh_token"]:
                if self.refresh_fails:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                return httpx.Response(200, json={"access_token": "new-access", "expires_in": 3599})
            body = {"access_token": "access-1", "expires_in": 3599, "scope": " ".join(SCOPES), "token_type": "Bearer"}
            if self.give_refresh:
                body["refresh_token"] = "refresh-1"
            return httpx.Response(200, json=body)
        if url.startswith("https://oauth2.googleapis.com/revoke"):
            return httpx.Response(200)
        if url.startswith("https://www.googleapis.com/youtube/v3/channels"):
            if self.channel is None:
                return httpx.Response(200, json={"items": []})
            cid, title, handle = self.channel
            return httpx.Response(200, json={"items": [{"id": cid, "snippet": {"title": title, "customUrl": handle}}]})
        raise AssertionError(url)


def oauth(fake):
    return YouTubeOAuth("cid.apps.googleusercontent.com", "shh", REDIRECT,
                        client=httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)))


# ---------------------------------------------------------------- the authorization link
def test_the_link_asks_for_upload_offline_and_to_choose_the_account():
    q = parse_qs(urlparse(oauth(FakeGoogle()).auth_url("st4te")).query)
    assert urlparse(oauth(FakeGoogle()).auth_url("x")).netloc == "accounts.google.com"
    assert q["response_type"] == ["code"] and q["redirect_uri"] == [REDIRECT] and q["state"] == ["st4te"]
    assert q["access_type"] == ["offline"] and "consent" in q["prompt"][0] and "select_account" in q["prompt"][0]
    assert "https://www.googleapis.com/auth/youtube.upload" in q["scope"][0].split()


def test_code_is_exchanged_and_the_channel_identified():
    fake = FakeGoogle()
    tokens, channel = asyncio.run(oauth(fake).connect("the-code"))
    form = parse_qs(fake.calls[0].content.decode())
    assert form["grant_type"] == ["authorization_code"] and form["code"] == ["the-code"]
    assert form["redirect_uri"] == [REDIRECT]
    assert tokens["refresh_token"] == "refresh-1"
    assert channel == {"id": "UCabcdefghijklmnopqrstuv", "title": "ClipRush Portugal", "handle": "@cliprushpt"}
    channels = fake.calls[1]
    assert channels.url.params["mine"] == "true" and channels.headers["Authorization"] == "Bearer access-1"


def test_an_account_without_a_channel_is_refused():
    with pytest.raises(ValueError, match="canal"):
        asyncio.run(oauth(FakeGoogle(channel=None)).connect("c"))


# ---------------------------------------------------------------- storage: one row per channel, encrypted
def store(session_factory, settings, fake):
    from app.crypto import Vault

    return YouTubeAccounts(session_factory, Vault(settings.secret_key), oauth(fake), now=lambda: NOW)


def connect(accounts, fake):
    tokens, channel = asyncio.run(accounts.oauth.connect("c"))
    accounts.save(channel, tokens)


def test_each_channel_is_kept_apart_and_tokens_are_encrypted(session_factory, settings):
    fake = FakeGoogle()
    accounts = store(session_factory, settings, fake)
    connect(accounts, fake)
    fake.channel = ("UCzzzzzzzzzzzzzzzzzzzzzz", "ClipRush Global", "@cliprush-globall")
    connect(accounts, fake)
    listed = accounts.list()
    assert [a["title"] for a in listed] == ["ClipRush Global", "ClipRush Portugal"]
    assert listed[1]["language"] == "pt" and listed[0]["language"] == "en"  # guessed from the name, can be changed
    with session_factory() as s:
        rows = s.query(IntegrationCredential).all()
        assert all("refresh-1" not in r.secret_data for r in rows)


def test_connecting_again_keeps_the_refresh_token_when_google_sends_none(session_factory, settings):
    fake = FakeGoogle()
    accounts = store(session_factory, settings, fake)
    connect(accounts, fake)
    fake.give_refresh = False
    connect(accounts, fake)
    assert len(accounts.list()) == 1
    assert accounts.secret("UCabcdefghijklmnopqrstuv")["refresh_token"] == "refresh-1"


def test_a_first_connection_without_refresh_token_is_refused(session_factory, settings):
    fake = FakeGoogle(refresh=False)
    accounts = store(session_factory, settings, fake)
    with pytest.raises(ValueError, match="volta a ligar"):
        connect(accounts, fake)


def test_access_token_is_refreshed_near_expiry_and_a_dead_one_asks_to_reconnect(session_factory, settings):
    fake = FakeGoogle()
    accounts = store(session_factory, settings, fake)
    connect(accounts, fake)
    cid = "UCabcdefghijklmnopqrstuv"
    assert asyncio.run(accounts.access_token(cid)) == "access-1"
    accounts._now = lambda: NOW + timedelta(minutes=58)
    assert asyncio.run(accounts.access_token(cid)) == "new-access"
    accounts._now = lambda: NOW + timedelta(hours=3)
    fake.refresh_fails = True
    assert asyncio.run(accounts.access_token(cid)) is None
    assert accounts.list()[0]["needs_reconnect"] is True


# ---------------------------------------------------------------- API
@pytest.fixture
def yt_client(client, fake_google):
    app = client.app
    app.state.youtube_oauth = oauth(fake_google)
    return client


@pytest.fixture
def fake_google():
    return FakeGoogle()


def test_without_credentials_in_env_youtube_is_not_available(client):
    client.app.state.youtube_oauth = None
    r = client.get("/api/integrations/youtube").json()
    assert r["available"] is False and r["accounts"] == []
    assert client.post("/api/integrations/youtube/connect").status_code == 409


def test_connect_flow_through_the_api(yt_client):
    r = yt_client.get("/api/integrations/youtube").json()
    assert r["available"] is True and r["redirect_uri"] == REDIRECT
    url = yt_client.post("/api/integrations/youtube/connect").json()["url"]
    state = parse_qs(urlparse(url).query)["state"][0]
    back = yt_client.get(f"/api/integrations/youtube/callback?code=abc&state={state}", follow_redirects=False)
    assert back.status_code == 303 and back.headers["location"].endswith("/integracoes?youtube=ligado")
    [account] = yt_client.get("/api/integrations/youtube").json()["accounts"]
    assert account["handle"] == "@cliprushpt" and "refresh_token" not in str(account)
    # the state is used once
    again = yt_client.get(f"/api/integrations/youtube/callback?code=abc&state={state}", follow_redirects=False)
    assert "youtube=erro" in again.headers["location"]


def test_callback_with_a_wrong_state_or_a_refusal_connects_nothing(yt_client):
    yt_client.post("/api/integrations/youtube/connect")
    bad = yt_client.get("/api/integrations/youtube/callback?code=abc&state=forged", follow_redirects=False)
    assert "youtube=erro" in bad.headers["location"]
    refused = yt_client.get("/api/integrations/youtube/callback?error=access_denied&state=x", follow_redirects=False)
    assert "youtube=erro" in refused.headers["location"]
    assert yt_client.get("/api/integrations/youtube").json()["accounts"] == []


def test_language_can_be_changed_and_a_channel_disconnected(yt_client, fake_google):
    url = yt_client.post("/api/integrations/youtube/connect").json()["url"]
    state = parse_qs(urlparse(url).query)["state"][0]
    yt_client.get(f"/api/integrations/youtube/callback?code=abc&state={state}", follow_redirects=False)
    cid = "UCabcdefghijklmnopqrstuv"
    assert yt_client.patch(f"/api/integrations/youtube/{cid}", json={"language": "en"}).json()["language"] == "en"
    assert yt_client.patch(f"/api/integrations/youtube/{cid}", json={"language": "xx"}).status_code == 422
    assert yt_client.delete(f"/api/integrations/youtube/{cid}").status_code == 204
    assert any(str(c.url).startswith("https://oauth2.googleapis.com/revoke") for c in fake_google.calls)
    assert yt_client.get("/api/integrations/youtube").json()["accounts"] == []
