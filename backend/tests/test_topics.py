"""Topics (games/categories): find the most watched Twitch streams of a category, optionally follow them."""

import asyncio
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import select

from app.models import Streamer, Topic

NOW = datetime(2026, 11, 17, 18, 0, tzinfo=timezone.utc)


def run(coro):
    return asyncio.run(coro)


def stream(login, viewers, game="32982", lang="en"):
    return {"id": f"s-{login}", "user_id": f"u-{login}", "user_login": login, "user_name": login.title(),
            "game_id": game, "game_name": "Grand Theft Auto V", "type": "live", "title": f"{login} live",
            "viewer_count": viewers, "started_at": "2026-11-17T16:00:00Z", "language": lang}


# --------------------------------------------------------------- adapter
def twitch_with(handler):
    from app.platforms.twitch import TwitchAdapter

    def route(request):
        if request.url.host == "id.twitch.tv":
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        return handler(request)

    return TwitchAdapter("cid", "secret", client=httpx.AsyncClient(transport=httpx.MockTransport(route)))


def test_search_categories_uses_the_official_search_endpoint():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"data": [
            {"id": "32982", "name": "Grand Theft Auto V", "box_art_url": "https://x/{width}x{height}.jpg"}]})

    found = run(twitch_with(handler).search_categories("gta"))
    assert seen[0].url.path == "/helix/search/categories"
    assert seen[0].url.params["query"] == "gta"
    assert found == [{"id": "32982", "name": "Grand Theft Auto V", "box_art_url": "https://x/144x192.jpg"}]


def test_top_streams_asks_for_one_game_with_limit_and_language():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"data": [stream("a", 900), stream("b", 500)]})

    top = run(twitch_with(handler).top_streams("32982", first=2, language="pt"))
    p = seen[0].url.params
    assert seen[0].url.path == "/helix/streams"
    assert p["game_id"] == "32982" and p["first"] == "2" and p["language"] == "pt"
    assert [s["login"] for s in top] == ["a", "b"] and top[0]["viewers"] == 900


# ------------------------------------------------------------- discovery
class FakeTopics:
    from app.platforms.base import Capabilities

    capabilities = Capabilities(monitoring=True, recording=True, chat=True)

    def __init__(self):
        self.streams = {"32982": [stream("biggest", 50000), stream("second", 20000), stream("third", 9000)]}
        self.calls = []

    async def search_categories(self, query, first=10):
        return [{"id": "32982", "name": "Grand Theft Auto V", "box_art_url": "https://x/a.jpg"}]

    async def top_categories(self, first=12):
        return [{"id": "509658", "name": "Just Chatting", "box_art_url": "https://x/j.jpg"},
                {"id": "32982", "name": "Grand Theft Auto V", "box_art_url": "https://x/a.jpg"}][:first]

    async def top_streams(self, game_id, first=3, language=None):
        self.calls.append((game_id, first, language))
        from app.platforms.twitch import TwitchAdapter

        return [TwitchAdapter._top_entry(s) for s in self.streams.get(game_id, [])[:first]]


def _topic(session_factory, **kw):
    with session_factory() as s:
        t = Topic(platform="twitch", category_id="32982", name="Grand Theft Auto V", **kw)
        s.add(t)
        s.commit()
        return t.id


def test_discovery_keeps_the_current_top_of_each_topic(session_factory):
    from app.services.discovery import Discovery

    fake = FakeTopics()
    _topic(session_factory, top_n=2, language="pt")
    run(Discovery(session_factory, fake).tick(NOW))
    assert fake.calls == [("32982", 2, "pt")]
    with session_factory() as s:
        t = s.scalars(select(Topic)).one()
        assert [e["login"] for e in t.top] == ["biggest", "second"]
        assert t.checked_at is not None and t.error is None
        assert s.scalars(select(Streamer)).all() == []  # suggestions only


def test_auto_add_monitors_the_top_but_never_records_without_permission(session_factory):
    from app.services.discovery import Discovery

    _topic(session_factory, top_n=3, auto_add=True)
    run(Discovery(session_factory, FakeTopics()).tick(NOW))
    run(Discovery(session_factory, FakeTopics()).tick(NOW))  # idempotent
    with session_factory() as s:
        added = s.scalars(select(Streamer).order_by(Streamer.username)).all()
        assert [st.username for st in added] == ["biggest", "second", "third"]
        assert all(st.monitoring_enabled and not st.recording_enabled for st in added)
        assert all(st.permission_status == "UNKNOWN" for st in added)
        assert added[0].discovered_via == "Grand Theft Auto V"
        assert added[0].platform_user_id == "u-biggest"


def test_a_failing_topic_records_the_error_and_does_not_stop_the_others(session_factory):
    from app.services.discovery import Discovery

    class Broken(FakeTopics):
        async def top_streams(self, game_id, first=3, language=None):
            if game_id == "1":
                raise RuntimeError("boom")
            return await super().top_streams(game_id, first, language)

    with session_factory() as s:
        s.add(Topic(platform="twitch", category_id="1", name="Broken"))
        s.commit()
    _topic(session_factory)
    run(Discovery(session_factory, Broken()).tick(NOW))
    with session_factory() as s:
        by_name = {t.name: t for t in s.scalars(select(Topic))}
        assert by_name["Broken"].error
        assert len(by_name["Grand Theft Auto V"].top) == 3


# ------------------------------------------------------------------- api
@pytest.fixture
def topics_client(client, app):
    app.state.adapters["twitch"] = FakeTopics()
    return client


def test_search_requires_a_real_twitch_integration(client):
    assert client.get("/api/topics/search?q=gta").status_code == 409


def test_follow_a_topic_and_see_its_top_right_away(topics_client):
    c = topics_client
    assert c.get("/api/topics/search?q=gta").json()[0]["id"] == "32982"
    r = c.post("/api/topics", json={"category_id": "32982", "name": "Grand Theft Auto V", "top_n": 3})
    assert r.status_code == 201, r.text
    t = r.json()
    assert [e["login"] for e in t["top"]] == ["biggest", "second", "third"]
    assert t["top"][0]["streamer"] is None  # not tracked yet
    assert c.post("/api/topics", json={"category_id": "32982", "name": "x"}).status_code == 409


def test_follow_a_top_streamer_with_explicit_recording_permission(topics_client):
    c = topics_client
    tid = c.post("/api/topics", json={"category_id": "32982", "name": "Grand Theft Auto V"}).json()["id"]
    r = c.post(f"/api/topics/{tid}/follow", json={"login": "biggest", "record": True})
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["permission_status"] == "GRANTED" and st["recording_enabled"] is True
    assert st["discovered_via"] == "Grand Theft Auto V"
    top = c.get("/api/topics").json()[0]["top"]
    assert top[0]["streamer"]["recording_enabled"] is True

    r = c.post(f"/api/topics/{tid}/follow", json={"login": "second", "record": False})
    assert r.json()["permission_status"] == "UNKNOWN" and r.json()["recording_enabled"] is False
    assert c.post(f"/api/topics/{tid}/follow", json={"login": "nobody"}).status_code == 404


def test_update_and_delete_a_topic(topics_client):
    c = topics_client
    tid = c.post("/api/topics", json={"category_id": "32982", "name": "Grand Theft Auto V"}).json()["id"]
    r = c.patch(f"/api/topics/{tid}", json={"top_n": 5, "language": "pt", "auto_add": True})
    assert r.status_code == 200 and r.json()["top_n"] == 5 and r.json()["auto_add"] is True
    assert c.patch(f"/api/topics/{tid}", json={"top_n": 50}).status_code == 422
    assert c.delete(f"/api/topics/{tid}").status_code == 204
    assert c.get("/api/topics").json() == []


def test_search_puts_the_exact_name_first():
    def handler(request):
        return httpx.Response(200, json={"data": [
            {"id": "1", "name": "Grand Theft Auto III", "box_art_url": ""},
            {"id": "2", "name": "Grand Theft Auto VI", "box_art_url": ""},
        ]})

    found = run(twitch_with(handler).search_categories("grand theft auto vi"))
    assert [c["id"] for c in found] == ["2", "1"]


def test_top_categories_uses_get_top_games_and_keeps_twitch_order():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"data": [
            {"id": "509658", "name": "Just Chatting", "box_art_url": "https://x/{width}x{height}.jpg", "igdb_id": ""},
            {"id": "32982", "name": "Grand Theft Auto V", "box_art_url": "", "igdb_id": "1020"},
        ]})

    found = run(twitch_with(handler).top_categories(first=2))
    assert seen[0].url.path == "/helix/games/top" and seen[0].url.params["first"] == "2"
    assert found == [{"id": "509658", "name": "Just Chatting", "box_art_url": "https://x/144x192.jpg"},
                     {"id": "32982", "name": "Grand Theft Auto V", "box_art_url": None}]


def test_popular_categories_endpoint(topics_client):
    assert [c["name"] for c in topics_client.get("/api/topics/popular").json()] == [
        "Just Chatting", "Grand Theft Auto V"]


def test_popular_requires_a_real_twitch_integration(client):
    assert client.get("/api/topics/popular").status_code == 409


@pytest.mark.parametrize("path", ["/api/topics/search?q=gta", "/api/topics/popular"])
def test_twitch_refusals_become_clear_errors(client, app, path):
    from app.platforms.base import PlatformUnavailable, RateLimited

    class Refusing(FakeTopics):
        error = RateLimited(30)

        async def search_categories(self, query, first=10):
            raise self.error

        async def top_categories(self, first=12):
            raise self.error

    fake = Refusing()
    app.state.adapters["twitch"] = fake
    r = client.get(path)
    assert r.status_code == 429 and r.headers["retry-after"] == "30"
    fake.error = PlatformUnavailable("down")
    assert client.get(path).status_code == 502
