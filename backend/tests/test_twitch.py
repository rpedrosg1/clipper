"""Twitch adapter against a mocked Helix API (docs read 2026-11-16).

- App token: POST https://id.twitch.tv/oauth2/token, grant_type=client_credentials (no refresh token).
- GET https://api.twitch.tv/helix/streams with Authorization: Bearer + Client-Id,
  up to 100 repeated user_login / user_id params; only live users are returned.
- Rate limit: 429 + Ratelimit-Reset (unix epoch).
"""

import asyncio
import uuid
from datetime import datetime, timezone
from urllib.parse import parse_qs

import httpx
import pytest

from app.config import Settings
from app.platforms.base import PlatformError, PlatformUnavailable, RateLimited, StreamerRef
from app.platforms.twitch import TwitchAdapter

TOKEN_URL = "https://id.twitch.tv/oauth2/token"
STREAMS_URL = "https://api.twitch.tv/helix/streams"


def ref(login, user_id=None):
    return StreamerRef(uuid.uuid4(), "twitch", login, user_id)


def stream(login, user_id="1", **over):
    s = {
        "id": f"stream-{login}",
        "user_id": user_id,
        "user_login": login,
        "user_name": login.title(),
        "type": "live",
        "title": f"{login} live",
        "viewer_count": 42,
        "started_at": "2026-11-16T12:00:00Z",
    }
    s.update(over)
    return s


class FakeTwitch:
    def __init__(self, live=(), token_status=200, expires_in=3600):
        self.live = {s["user_login"]: s for s in live}
        self.token_status = token_status
        self.expires_in = expires_in
        self.token_calls = 0
        self.stream_calls: list[httpx.Request] = []
        self.next_streams: list[httpx.Response] = []  # scripted responses, consumed first
        self.issued = "tok-0"

    def handler(self, request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            self.token_calls += 1
            form = parse_qs(request.content.decode())
            assert form["grant_type"] == ["client_credentials"]
            assert form["client_id"] == ["cid"] and form["client_secret"] == ["secret"]
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"message": "invalid client"})
            self.issued = f"tok-{self.token_calls}"
            return httpx.Response(
                200, json={"access_token": self.issued, "expires_in": self.expires_in, "token_type": "bearer"}
            )
        assert str(request.url).startswith(STREAMS_URL)
        self.stream_calls.append(request)
        if self.next_streams:
            return self.next_streams.pop(0)
        assert request.headers["Client-Id"] == "cid"
        if request.headers["Authorization"] != f"Bearer {self.issued}":
            return httpx.Response(401, json={"message": "Invalid OAuth token"})
        logins = request.url.params.get_list("user_login")
        ids = request.url.params.get_list("user_id")
        data = [s for s in self.live.values() if s["user_login"] in logins or s["user_id"] in ids]
        return httpx.Response(200, json={"data": data, "pagination": {}})


def adapter_for(fake, now=lambda: datetime(2026, 11, 16, 12, tzinfo=timezone.utc)):
    client = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    return TwitchAdapter("cid", "secret", client=client, now=now)


def run(coro):
    return asyncio.run(coro)


def test_live_user_has_details_and_absent_user_is_offline():
    fake = FakeTwitch(live=[stream("alice")])
    a, b = ref("alice"), ref("bob")
    out = run(adapter_for(fake).fetch_status([a, b]))

    assert out[a.id].is_live is True
    assert out[a.id].title == "alice live"
    assert out[a.id].stream_id == "stream-alice"
    assert out[a.id].viewers == 42
    assert out[a.id].started_at == datetime(2026, 11, 16, 12, tzinfo=timezone.utc)
    assert out[b.id].is_live is False

    req = fake.stream_calls[0]
    assert req.url.params.get_list("user_login") == ["alice", "bob"]  # repeated, not comma-separated


def test_capabilities_are_honest():
    caps = TwitchAdapter("cid", "secret").capabilities
    assert caps.monitoring is True and caps.recording is True
    assert caps.chat is True  # read via EventSub once a Twitch account is connected (Integrations)


def test_token_is_reused_until_it_expires():
    clock = {"t": datetime(2026, 11, 16, 12, tzinfo=timezone.utc)}
    fake = FakeTwitch(expires_in=3600)
    adapter = adapter_for(fake, now=lambda: clock["t"])

    async def scenario():
        await adapter.fetch_status([ref("alice")])
        await adapter.fetch_status([ref("alice")])
        assert fake.token_calls == 1
        clock["t"] = clock["t"].replace(hour=13, minute=30)  # past expiry
        await adapter.fetch_status([ref("alice")])
        assert fake.token_calls == 2

    run(scenario())


def test_rejected_token_is_renewed_once():
    fake = FakeTwitch(live=[stream("alice")])
    adapter = adapter_for(fake)

    async def scenario():
        await adapter.fetch_status([ref("alice")])
        fake.issued = "revoked-elsewhere"  # Twitch no longer accepts our cached token
        out = await adapter.fetch_status([ref("alice")])
        assert fake.token_calls == 2
        assert next(iter(out.values())).is_live is True

    run(scenario())


def test_rate_limit_uses_ratelimit_reset_header():
    now = datetime(2026, 11, 16, 12, tzinfo=timezone.utc)
    fake = FakeTwitch()
    reset = int(now.timestamp()) + 25
    fake.next_streams = [httpx.Response(429, headers={"Ratelimit-Reset": str(reset)}, json={})]
    with pytest.raises(RateLimited) as exc:
        run(adapter_for(fake, now=lambda: now).fetch_status([ref("alice")]))
    assert exc.value.retry_after == pytest.approx(25, abs=1)


def test_server_error_means_unknown_not_offline():
    fake = FakeTwitch()
    fake.next_streams = [httpx.Response(503), httpx.Response(503)]
    with pytest.raises(PlatformUnavailable):
        run(adapter_for(fake).fetch_status([ref("alice")]))


def test_network_error_means_unknown_not_offline():
    def boom(request):
        raise httpx.ConnectError("no route")

    adapter = TwitchAdapter("cid", "secret", client=httpx.AsyncClient(transport=httpx.MockTransport(boom)))
    with pytest.raises(PlatformUnavailable):
        run(adapter.fetch_status([ref("alice")]))


def test_bad_credentials_are_a_clear_error():
    fake = FakeTwitch(token_status=400)
    with pytest.raises(PlatformError) as exc:
        run(adapter_for(fake).fetch_status([ref("alice")]))
    assert not isinstance(exc.value, PlatformUnavailable)
    assert "TWITCH_CLIENT_ID" in str(exc.value)
    assert "secret" not in str(exc.value)


def test_more_than_100_streamers_are_split_in_batches():
    fake = FakeTwitch(live=[stream("user150", user_id="150")])
    refs = [ref(f"user{i}") for i in range(150)]
    out = run(adapter_for(fake).fetch_status(refs))
    assert [len(r.url.params.get_list("user_login")) for r in fake.stream_calls] == [100, 50]
    assert len(out) == 150
    assert sum(s.is_live for s in out.values()) == 0  # user150 is not tracked
    assert out[refs[149].id].is_live is False


def test_known_user_id_is_used_and_matched():
    fake = FakeTwitch(live=[stream("newname", user_id="777")])
    r = ref("oldname", user_id="777")  # streamer renamed on Twitch
    out = run(adapter_for(fake).fetch_status([r]))
    assert fake.stream_calls[0].url.params.get_list("user_id") == ["777"]
    assert out[r.id].is_live is True


def test_names_twitch_cannot_have_are_left_unknown_and_not_sent():
    fake = FakeTwitch()
    good, bad = ref("alice"), ref("a.b-c")
    out = run(adapter_for(fake).fetch_status([good, bad]))
    assert bad.id not in out  # unknown, never "offline"
    assert fake.stream_calls[0].url.params.get_list("user_login") == ["alice"]


def test_registry_uses_twitch_only_with_credentials(settings):
    from app.platforms.registry import build_adapters
    from app.platforms.unsupported import UnsupportedAdapter

    without = build_adapters(None, settings)
    assert isinstance(without["twitch"], UnsupportedAdapter)
    assert "TWITCH_CLIENT_ID" in without["twitch"].capabilities.note

    with_creds = Settings(**{**settings.model_dump(), "twitch_client_id": "cid", "twitch_client_secret": "secret"})
    assert isinstance(build_adapters(None, with_creds)["twitch"], TwitchAdapter)


def test_client_secret_is_not_exposed_in_settings_repr(settings):
    s = Settings(**{**settings.model_dump(), "twitch_client_secret": "super-secret-value"})
    assert "super-secret-value" not in repr(s)
    assert s.twitch_client_secret.get_secret_value() == "super-secret-value"
