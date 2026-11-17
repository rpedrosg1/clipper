"""YouTube adapter against a mocked Data API v3.

Docs (2026-11-16) + empirical checks with a real key (2026-11-17):
- API key sent in the X-goog-api-key header (never in the URL, so never in logs).
- channels.list forHandle / id -> contentDetails.relatedPlaylists.uploads; unknown handle -> 200 without items.
- The uploads playlist does include live broadcasts, ordered by publish date.
- videos.list part=snippet,liveStreamingDetails: max 50 ids (51 -> 400); liveBroadcastContent live/upcoming/none.
- Every call costs 1 unit; default 10,000 units/day, reset at midnight Pacific Time.
"""

import asyncio
import uuid
from datetime import datetime, timezone

import httpx
import pytest

from app.platforms.base import PlatformError, PlatformUnavailable, RateLimited, StreamerRef
from app.platforms.youtube import YouTubeAdapter

API = "https://www.googleapis.com/youtube/v3/"
NOW = datetime(2026, 11, 17, 12, tzinfo=timezone.utc)


def ref(handle, channel_id=None):
    return StreamerRef(uuid.uuid4(), "youtube", handle, channel_id)


def video(vid, state="none", start=None, title=None, viewers=None, end=None):
    v = {"id": vid, "snippet": {"title": title or f"video {vid}", "liveBroadcastContent": state}}
    if start or end or viewers is not None:
        d = {}
        if start:
            d["actualStartTime"] = start
        if end:
            d["actualEndTime"] = end
        if viewers is not None:
            d["concurrentViewers"] = str(viewers)
        v["liveStreamingDetails"] = d
    return v


class FakeYouTube:
    def __init__(self):
        self.handles = {}  # handle -> channel id
        self.uploads = {}  # channel id -> [video ids], newest first
        self.videos = {}  # video id -> resource
        self.calls: list[httpx.Request] = []
        self.fail_next: list[httpx.Response] = []

    def channel(self, handle, cid, video_ids):
        self.handles[handle] = cid
        self.uploads[cid] = list(video_ids)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        assert request.headers["X-goog-api-key"] == "k"
        assert "key" not in request.url.params
        if self.fail_next:
            return self.fail_next.pop(0)
        method = request.url.path.rsplit("/", 1)[-1]
        p = request.url.params
        if method == "channels":
            if "forHandle" in p:
                cid = self.handles.get(p["forHandle"].lstrip("@"))
                ids = [cid] if cid else []
            else:
                ids = [i for i in p["id"].split(",") if i in self.uploads]
            items = [{"id": c, "contentDetails": {"relatedPlaylists": {"uploads": "UU" + c[2:]}}} for c in ids]
            return httpx.Response(200, json={"items": items} if items else {"pageInfo": {"totalResults": 0}})
        if method == "playlistItems":
            cid = "UC" + p["playlistId"][2:]
            ids = self.uploads[cid][: int(p["maxResults"])]
            return httpx.Response(200, json={"items": [{"contentDetails": {"videoId": i}} for i in ids]})
        if method == "videos":
            ids = p["id"].split(",")
            if len(ids) > 50:
                return httpx.Response(400, json={"error": {"message": "invalid filter", "errors": [{"reason": "badRequest"}]}})
            return httpx.Response(200, json={"items": [self.videos[i] for i in ids if i in self.videos]})
        raise AssertionError(f"unexpected call {request.url}")

    def count(self, method):
        return sum(1 for c in self.calls if c.url.path.endswith("/" + method))


def adapter(fake, now=lambda: NOW, **kw):
    client = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    kw.setdefault("poll_seconds", 0)
    return YouTubeAdapter("k", client=client, now=now, **kw)


def run(coro):
    return asyncio.run(coro)


def test_live_channel_is_detected_with_details_and_others_are_offline():
    fake = FakeYouTube()
    fake.channel("alice", "UCalice", ["v2", "v1"])
    fake.channel("bob", "UCbob", ["b1"])
    fake.videos.update(
        v2=video("v2", "live", start="2026-11-17T11:00:00Z", title="Alice live", viewers=321),
        v1=video("v1"),
        b1=video("b1"),
    )
    a, b = ref("alice"), ref("bob")
    out = run(adapter(fake).fetch_status([a, b]))
    assert out[a.id].is_live is True
    assert out[a.id].stream_id == "v2"
    assert out[a.id].title == "Alice live"
    assert out[a.id].viewers == 321
    assert out[a.id].started_at == datetime(2026, 11, 17, 11, tzinfo=timezone.utc)
    assert out[b.id].is_live is False


def test_capabilities_are_honest():
    caps = YouTubeAdapter("k").capabilities
    assert caps.monitoring is True and caps.recording is True and caps.chat is False


def test_unknown_handle_stays_unknown_and_is_not_looked_up_every_poll():
    fake = FakeYouTube()
    ghost = ref("ghost")
    yt = adapter(fake)

    async def scenario():
        assert ghost.id not in await yt.fetch_status([ghost])
        assert ghost.id not in await yt.fetch_status([ghost])

    run(scenario())
    assert fake.count("channels") == 1


def test_known_channel_ids_are_resolved_in_one_batch():
    fake = FakeYouTube()
    for i in range(3):
        fake.channel(f"c{i}", f"UCc{i}", [])
    refs = [ref(f"c{i}", channel_id=f"UCc{i}") for i in range(3)]
    out = run(adapter(fake).fetch_status(refs))
    assert fake.count("channels") == 1
    assert all(out[r.id].is_live is False for r in refs)


def test_finished_videos_are_not_checked_again_but_upcoming_ones_are():
    fake = FakeYouTube()
    fake.channel("alice", "UCalice", ["up", "old"])
    fake.videos.update(up=video("up", "upcoming"), old=video("old"))
    r = ref("alice")
    yt = adapter(fake)

    async def scenario():
        await yt.fetch_status([r])
        fake.videos["up"] = video("up", "live", start="2026-11-17T12:00:00Z")
        out = await yt.fetch_status([r])
        assert out[r.id].is_live is True

    run(scenario())
    second_videos_call = [c for c in fake.calls if c.url.path.endswith("/videos")][1]
    assert second_videos_call.url.params["id"] == "up"


def test_a_live_stream_is_followed_even_after_it_leaves_the_recent_uploads():
    fake = FakeYouTube()
    fake.channel("alice", "UCalice", ["live1"])
    fake.videos["live1"] = video("live1", "live", start="2026-11-17T10:00:00Z")
    r = ref("alice")
    yt = adapter(fake, recent_uploads=2)

    async def scenario():
        assert (await yt.fetch_status([r]))[r.id].is_live
        fake.uploads["UCalice"] = ["n2", "n1", "live1"]  # two new uploads push it out
        fake.videos.update(n1=video("n1"), n2=video("n2"))
        assert (await yt.fetch_status([r]))[r.id].stream_id == "live1"
        fake.videos["live1"] = video("live1", "none", start="2026-11-17T10:00:00Z", end="2026-11-17T12:30:00Z")
        assert (await yt.fetch_status([r]))[r.id].is_live is False

    run(scenario())


def test_channel_with_several_lives_keeps_reporting_the_same_one():
    fake = FakeYouTube()
    fake.channel("radio", "UCradio", ["a", "b"])
    fake.videos.update(
        a=video("a", "live", start="2026-11-17T09:00:00Z"),
        b=video("b", "live", start="2026-11-17T11:00:00Z"),
    )
    r = ref("radio")
    yt = adapter(fake)

    async def scenario():
        first = (await yt.fetch_status([r]))[r.id].stream_id
        assert first == "b"  # most recently started
        fake.videos["c"] = video("c", "live", start="2026-11-17T11:30:00Z")
        fake.uploads["UCradio"].insert(0, "c")
        assert (await yt.fetch_status([r]))[r.id].stream_id == "b"  # stable while b is live

    run(scenario())


def test_more_than_50_videos_are_split_in_batches():
    fake = FakeYouTube()
    refs = []
    for i in range(6):
        ids = [f"v{i}_{j}" for j in range(10)]
        fake.channel(f"c{i}", f"UCc{i}", ids)
        fake.videos.update({v: video(v) for v in ids})
        refs.append(ref(f"c{i}", channel_id=f"UCc{i}"))
    run(adapter(fake, recent_uploads=10).fetch_status(refs))
    sizes = [len(c.url.params["id"].split(",")) for c in fake.calls if c.url.path.endswith("/videos")]
    assert sizes == [50, 10]


def test_polls_no_more_often_than_configured():
    fake = FakeYouTube()
    fake.channel("alice", "UCalice", [])
    clock = {"t": NOW}
    yt = adapter(fake, now=lambda: clock["t"], poll_seconds=300)
    r = ref("alice")

    async def scenario():
        assert r.id in await yt.fetch_status([r])
        clock["t"] = NOW.replace(minute=2)
        assert await yt.fetch_status([r]) == {}  # not due: unknown, no API call
        clock["t"] = NOW.replace(minute=5)
        assert r.id in await yt.fetch_status([r])

    run(scenario())
    assert fake.count("playlistItems") == 2


def test_daily_quota_budget_pauses_until_midnight_pacific():
    fake = FakeYouTube()
    fake.channel("alice", "UCalice", [])
    yt = adapter(fake, daily_quota=3)  # 1 channels + 1 playlistItems per poll
    r = ref("alice")

    async def scenario():
        await yt.fetch_status([r])  # uses 2 units
        with pytest.raises(RateLimited) as exc:
            await yt.fetch_status([r])
        return exc.value

    err = run(scenario())
    # 12:00 UTC = 04:00 PST -> midnight PT is 20 hours away
    assert err.retry_after == pytest.approx(20 * 3600, abs=60)


def test_quota_exceeded_from_google_is_a_rate_limit():
    fake = FakeYouTube()
    fake.fail_next = [httpx.Response(403, json={"error": {"message": "quota", "errors": [{"reason": "quotaExceeded"}]}})]
    with pytest.raises(RateLimited):
        run(adapter(fake).fetch_status([ref("alice")]))


def test_invalid_key_is_a_clear_error_without_the_key():
    fake = FakeYouTube()
    fake.fail_next = [httpx.Response(400, json={"error": {"message": "API key not valid. Please pass a valid API key.",
                                                          "errors": [{"reason": "badRequest"}]}})]
    with pytest.raises(PlatformError) as exc:
        run(adapter(fake).fetch_status([ref("alice")]))
    assert not isinstance(exc.value, (PlatformUnavailable, RateLimited))
    assert "YOUTUBE_API_KEY" in str(exc.value)


def test_server_and_network_errors_mean_unknown():
    fake = FakeYouTube()
    fake.fail_next = [httpx.Response(503)]
    with pytest.raises(PlatformUnavailable):
        run(adapter(fake).fetch_status([ref("alice")]))

    def boom(request):
        raise httpx.ConnectError("down")

    yt = YouTubeAdapter("k", client=httpx.AsyncClient(transport=httpx.MockTransport(boom)), poll_seconds=0)
    with pytest.raises(PlatformUnavailable):
        run(yt.fetch_status([ref("alice")]))


def test_registry_uses_youtube_only_with_a_key(settings):
    from app.config import Settings
    from app.platforms.registry import build_adapters
    from app.platforms.unsupported import UnsupportedAdapter

    assert isinstance(build_adapters(None, settings)["youtube"], UnsupportedAdapter)
    s = Settings(**{**settings.model_dump(), "youtube_api_key": "k"})
    assert isinstance(build_adapters(None, s)["youtube"], YouTubeAdapter)
    assert "k" != repr(s.youtube_api_key)
