"""YouTube live chat: batched reads with an API key, exact message times, a daily unit budget."""

import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select

from app.chat.store import ChatStore
from app.chat.youtube import HEARTBEAT_KEY, YouTubeChatReader, classify_youtube
from app.models import Livestream, Recording, Streamer, SystemConfiguration

T0 = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)


def run(coro):
    return asyncio.run(coro)


def msg(at, text="ola", kind="textMessageEvent"):
    return {"snippet": {"type": kind, "publishedAt": at.isoformat(), "displayMessage": text}}


class FakeYouTube:
    def __init__(self):
        self.requests = []
        self.pages = []
        self.error = None

    def __call__(self, request):
        self.requests.append(request)
        if request.url.path.endswith("/videos"):
            return httpx.Response(200, json={"items": [
                {"id": "vid1", "liveStreamingDetails": {"activeLiveChatId": "chat1"}}]})
        if self.error:
            status, reason = self.error
            return httpx.Response(status, json={"error": {"errors": [{"reason": reason}], "message": reason}})
        items = self.pages.pop(0) if self.pages else []
        return httpx.Response(200, json={"items": items, "nextPageToken": f"tok{len(self.requests)}",
                                         "pollingIntervalMillis": 3000})

    def chat_calls(self):
        return [r for r in self.requests if r.url.path.endswith("/liveChat/messages")]


def recording(session_factory, platform="youtube", status="RECORDING"):
    with session_factory() as s:
        st = Streamer(platform=platform, username="luis", stream_url="u")
        s.add(st)
        s.flush()
        lv = Livestream(streamer_id=st.id, started_at=T0, platform_stream_id="vid1")
        s.add(lv)
        s.flush()
        s.add(Recording(livestream_id=lv.id, streamer_id=st.id, status=status, quality="best", segment_dir="/x",
                        started_at=T0, restarts=0))
        s.commit()
        return str(st.id)


def reader(session_factory, tmp_path, fake, **kw):
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    opts = {"daily_units": 4500, "min_poll_seconds": 30, "max_poll_seconds": 120, **kw}
    return YouTubeChatReader(session_factory, api_key="secret-key", http=http,
                             store=ChatStore(tmp_path / "chat"), keep_seconds=600, **opts)


def test_classify_counts_text_reactions_and_ignores_moderation_events():
    assert classify_youtube({"type": "textMessageEvent", "displayMessage": "ahahaha 😂 :yt-cat:"}) == {
        "m": 1, "e": 2, "l": 1, "c": 0, "s": 0}
    assert classify_youtube({"type": "superChatEvent", "displayMessage": "boa"}) == {"m": 1, "e": 0, "l": 0, "c": 0, "s": 0}
    assert classify_youtube({"type": "userBannedEvent", "displayMessage": "x"}) is None


def test_messages_are_counted_at_the_second_they_were_written(session_factory, tmp_path):
    sid = recording(session_factory)
    fake = FakeYouTube()
    r = reader(session_factory, tmp_path, fake, daily_units=10**6)
    run(r.tick(T0))  # starts watching at T0
    fake.pages = [[msg(T0 - timedelta(seconds=60), "antiga"), msg(T0 + timedelta(seconds=10)),
                   msg(T0 + timedelta(seconds=10), "kkkk"), msg(T0 + timedelta(seconds=20))]]
    run(r.tick(T0 + timedelta(seconds=30)))
    rows = ChatStore(tmp_path / "chat").read(sid, T0, T0 + timedelta(seconds=60))
    assert {k: rows[T0 + timedelta(seconds=10)][k] for k in "mel"} == {"m": 2, "e": 0, "l": 1}
    assert {k: rows[T0 + timedelta(seconds=11)][k] for k in "mel"} == {"m": 0, "e": 0, "l": 0}
    assert max(rows) == T0 + timedelta(seconds=24)  # the last seconds may still receive messages
    call = fake.chat_calls()[-1]
    assert call.url.params["part"] == "snippet" and "secret-key" not in str(call.url)
    assert call.headers["x-goog-api-key"] == "secret-key"


def test_late_messages_inside_the_settling_margin_are_not_lost(session_factory, tmp_path):
    sid = recording(session_factory)
    fake = FakeYouTube()
    r = reader(session_factory, tmp_path, fake, daily_units=10**6)
    run(r.tick(T0))
    run(r.tick(T0 + timedelta(seconds=30)))
    fake.pages = [[msg(T0 + timedelta(seconds=28))]]
    run(r.tick(T0 + timedelta(seconds=60)))
    rows = ChatStore(tmp_path / "chat").read(sid, T0, T0 + timedelta(seconds=60))
    assert rows[T0 + timedelta(seconds=28)]["m"] == 1


def test_uses_the_page_token_and_waits_for_the_interval(session_factory, tmp_path):
    recording(session_factory)
    fake = FakeYouTube()
    r = reader(session_factory, tmp_path, fake, daily_units=10**6)
    run(r.tick(T0))
    first = len(fake.chat_calls())
    run(r.tick(T0 + timedelta(seconds=5)))
    assert len(fake.chat_calls()) == first
    run(r.tick(T0 + timedelta(seconds=31)))
    assert len(fake.chat_calls()) == first + 1
    assert fake.chat_calls()[-1].url.params["pageToken"].startswith("tok")


def test_interval_stretches_so_the_budget_lasts_until_the_quota_resets(session_factory, tmp_path):
    recording(session_factory)
    fake = FakeYouTube()
    r = reader(session_factory, tmp_path, fake, daily_units=1000)
    run(r.tick(T0))
    assert r.poll_seconds == 120  # 1000 units cannot pay for one read every 30 s until midnight Pacific


def test_budget_exhausted_stops_reading_and_is_reported(session_factory, tmp_path):
    recording(session_factory)
    fake = FakeYouTube()
    r = reader(session_factory, tmp_path, fake, daily_units=6)  # videos.list (1) + one read (5)
    run(r.tick(T0))
    assert len(fake.chat_calls()) == 1
    run(r.tick(T0 + timedelta(seconds=200)))
    assert len(fake.chat_calls()) == 1
    with session_factory() as s:
        hb = s.get(SystemConfiguration, HEARTBEAT_KEY).value
    assert hb["units_used"] == 6 and hb["paused"] is True and hb["last_error"]


def test_usage_survives_a_restart_and_resets_on_the_next_pacific_day(session_factory, tmp_path):
    recording(session_factory)
    r = reader(session_factory, tmp_path, FakeYouTube())
    run(r.tick(T0))
    again = reader(session_factory, tmp_path, FakeYouTube())
    run(again.tick(T0 + timedelta(seconds=1)))
    assert again.units_used == 12  # 6 + 6
    tomorrow = reader(session_factory, tmp_path, FakeYouTube())
    run(tomorrow.tick(T0 + timedelta(days=1)))
    assert tomorrow.units_used == 6


def test_ended_chat_is_not_polled_again(session_factory, tmp_path):
    recording(session_factory)
    fake = FakeYouTube()
    r = reader(session_factory, tmp_path, fake, daily_units=10**6)
    fake.error = (403, "liveChatEnded")
    run(r.tick(T0))
    calls = len(fake.chat_calls())
    run(r.tick(T0 + timedelta(seconds=200)))
    assert len(fake.chat_calls()) == calls


def test_quota_exceeded_pauses_until_the_quota_resets(session_factory, tmp_path):
    recording(session_factory)
    fake = FakeYouTube()
    r = reader(session_factory, tmp_path, fake, daily_units=10**6)
    fake.error = (403, "quotaExceeded")
    run(r.tick(T0))
    calls = len(fake.requests)
    run(r.tick(T0 + timedelta(hours=1)))
    assert len(fake.requests) == calls


def test_only_youtube_streams_being_recorded_are_read(session_factory, tmp_path):
    recording(session_factory, platform="twitch")
    fake = FakeYouTube()
    run(reader(session_factory, tmp_path, fake).tick(T0))
    assert fake.requests == []


def test_store_reports_the_latest_second_written(tmp_path):
    store = ChatStore(tmp_path)
    assert store.latest("c") is None
    store.write("c", [(T0, {"m": 1}), (T0 + timedelta(seconds=90), {"m": 0})])
    assert store.latest("c") == T0 + timedelta(seconds=90)


def test_no_message_text_or_author_is_stored(session_factory, tmp_path):
    sid = recording(session_factory)
    fake = FakeYouTube()
    r = reader(session_factory, tmp_path, fake, daily_units=10**6)
    run(r.tick(T0))
    fake.pages = [[msg(T0 + timedelta(seconds=1), "segredo do chat")]]
    run(r.tick(T0 + timedelta(seconds=30)))
    stored = "".join(p.read_text() for p in (tmp_path / "chat" / sid).glob("*"))
    assert stored and "segredo" not in stored and all(set(json.loads(l)) == {"t", "m", "e", "l", "c", "s", "u", "r"} for l in stored.splitlines())
    with session_factory() as s:
        assert s.scalars(select(Streamer)).one().username == "luis"
