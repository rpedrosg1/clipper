"""Richer signals (M7): who reacts, repeated lines, "clip!" requests, hype, and clips made by viewers.

Never kept: message text or who wrote it. They live in memory for a few seconds to count, then go.
"""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import httpx

from app.chat.counter import ChatAggregator, chat_extra, classify
from app.detection.evaluate import evaluate
from app.models import DetectedEvent, Streamer
from app.platforms.twitch import TwitchAdapter
from app.services.viewer_clips import ViewerClips

T0 = datetime(2026, 11, 19, 12, 0, tzinfo=timezone.utc)


def msg(text, who="u1"):
    return {"chatter_user_id": who, "message": {"text": text, "fragments": [{"type": "text", "text": text}]}}


# ---------------------------------------------------------------- what each message says
def test_clip_requests_are_counted_in_several_languages():
    for text in ("CLIP IT", "clip!", "clipa isso", "alguém clipe", "clipem isto", "clip that"):
        assert classify(msg(text))["c"] == 1, text
    for text in ("clipboard", "eclipse", "ok"):
        assert classify(msg(text))["c"] == 0, text


def test_hype_and_shock_are_counted():
    for text in ("OMG", "wtf", "no way", "POG", "Pog", "holy", "😱", "nooo", "caralho", "INSANE"):
        assert classify(msg(text))["s"] == 1, text
    assert classify(msg("bom dia"))["s"] == 0


def test_the_counts_never_carry_text_or_authors():
    counts = classify(msg("CLIP IT omg", who="12345"))
    assert set(counts) == {"m", "e", "l", "c", "s"}


# ---------------------------------------------------------------- people and repeated lines (in memory only)
def feed(agg, items):
    for sec, who, text in items:
        event = msg(text, who)
        agg.add("ch", T0 + timedelta(seconds=sec), classify(event), who=event["chatter_user_id"], text=text)


def test_different_people_in_the_last_ten_seconds():
    agg = ChatAggregator()
    agg.watch("ch", T0)
    feed(agg, [(0, "a", "x"), (0, "a", "y"), (1, "b", "z"), (5, "c", "w"), (12, "d", "v")])
    rows = dict(agg.flush(T0 + timedelta(seconds=13))["ch"])
    assert rows[T0]["u"] == 1
    assert rows[T0 + timedelta(seconds=5)]["u"] == 3
    assert rows[T0 + timedelta(seconds=12)]["u"] == 2  # a and b are more than 10 s old; c and d count


def test_the_same_line_from_different_people_counts_as_repeated():
    agg = ChatAggregator()
    agg.watch("ch", T0)
    feed(agg, [(0, "a", "LMAO"), (1, "b", "lmao"), (2, "c", "LMAO!!"), (2, "a", "LMAO"), (20, "d", "lmao")])
    rows = dict(agg.flush(T0 + timedelta(seconds=21))["ch"])
    assert rows[T0]["r"] == 0
    assert rows[T0 + timedelta(seconds=1)]["r"] == 1
    assert rows[T0 + timedelta(seconds=2)]["r"] == 1  # "a" repeating itself does not count
    assert rows[T0 + timedelta(seconds=20)]["r"] == 0  # too long after


def test_silent_seconds_have_all_counts():
    agg = ChatAggregator()
    agg.watch("ch", T0)
    rows = agg.flush(T0 + timedelta(seconds=2))["ch"]
    assert rows[0][1] == {"m": 0, "e": 0, "l": 0, "c": 0, "s": 0, "u": 0, "r": 0}


def test_summary_around_the_peak():
    rows = {T0 + timedelta(seconds=i): {"m": 2, "u": i, "r": 1, "c": 1 if i == 3 else 0, "s": 2} for i in range(-30, 31)}
    extra = chat_extra(rows, T0, before=15, after=15)
    assert extra == {"people": 15, "repeated": 31, "clip_requests": 1, "hype": 62}
    assert chat_extra({}, T0) is None  # no chat data: nothing to say


# ---------------------------------------------------------------- clips made by viewers (Twitch Get Clips)
CLIPS_URL = "https://api.twitch.tv/helix/clips"


class FakeClips:
    def __init__(self, clips):
        self.clips = clips
        self.calls: list[httpx.Request] = []

    def handler(self, request):
        if str(request.url).startswith("https://id.twitch.tv"):
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        assert str(request.url).startswith(CLIPS_URL)
        self.calls.append(request)
        return httpx.Response(200, json={"data": self.clips, "pagination": {}})


def clip(at, views=10):
    return {"id": str(uuid.uuid4()), "created_at": at.strftime("%Y-%m-%dT%H:%M:%SZ"), "view_count": views,
            "duration": 30.0, "creator_id": "x", "creator_name": "x"}


def test_adapter_asks_for_the_clips_of_a_channel_in_a_time_window():
    fake = FakeClips([clip(T0)])
    adapter = TwitchAdapter("cid", "secret", client=httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)))
    out = asyncio.run(adapter.clips("123", T0 - timedelta(minutes=2), T0 + timedelta(minutes=10)))
    q = fake.calls[0].url.params
    assert q["broadcaster_id"] == "123" and q["first"] == "100"
    assert q["started_at"] == "2026-11-19T11:58:00Z" and q["ended_at"] == "2026-11-19T12:10:00Z"
    assert out == [{"created_at": T0, "views": 10}]  # nothing else is kept


class FakeAdapter:
    def __init__(self, clips):
        self.clips_by_channel = clips
        self.asked = []

    async def clips(self, broadcaster_id, started_at, ended_at):
        self.asked.append((broadcaster_id, started_at, ended_at))
        return self.clips_by_channel.get(broadcaster_id, [])


def moment(session_factory, at, user_id="123", platform="twitch", signals=None, rating=None):
    with session_factory() as s:
        st = Streamer(platform=platform, username=f"s{uuid.uuid4().hex[:6]}", stream_url="https://twitch.tv/x",
                      platform_user_id=user_id)
        s.add(st)
        s.flush()
        e = DetectedEvent(streamer_id=st.id, platform=platform, event_at=at, window_start=at - timedelta(seconds=40),
                          window_end=at + timedelta(seconds=15), event_type="combined",
                          signals=signals or {"chat_rate": {"z": 5, "score": 0.75}}, confidence=0.6,
                          engagement=0.6, rating=rating)
        s.add(e)
        s.commit()
        return e.id


def test_viewer_clips_are_counted_once_the_moment_is_ten_minutes_old(session_factory):
    now = T0 + timedelta(minutes=11)
    mid = moment(session_factory, T0)
    young = moment(session_factory, now - timedelta(minutes=3), user_id="999")
    adapter = FakeAdapter({"123": [{"created_at": T0 + timedelta(seconds=40), "views": 7},
                                   {"created_at": T0 + timedelta(minutes=2), "views": 3},
                                   {"created_at": T0 - timedelta(minutes=5), "views": 50},  # before the moment
                                   {"created_at": T0 + timedelta(minutes=8), "views": 1}]})  # much later
    asyncio.run(ViewerClips(session_factory, adapter).tick(now))
    with session_factory() as s:
        found = s.get(DetectedEvent, mid).signals["viewer_clips"]
        assert (found["count"], found["views"]) == (2, 10)
        assert "viewer_clips" not in s.get(DetectedEvent, young).signals  # asked later
    asyncio.run(ViewerClips(session_factory, adapter).tick(now + timedelta(minutes=1)))
    assert len(adapter.asked) == 1  # once per moment


def test_moments_without_a_twitch_id_or_from_other_platforms_are_skipped(session_factory):
    moment(session_factory, T0, user_id=None)
    moment(session_factory, T0, platform="youtube")
    adapter = FakeAdapter({})
    asyncio.run(ViewerClips(session_factory, adapter).tick(T0 + timedelta(minutes=11)))
    assert adapter.asked == []


def test_a_failed_request_is_tried_again_later(session_factory):
    mid = moment(session_factory, T0)

    class Broken(FakeAdapter):
        async def clips(self, *a):
            raise RuntimeError("down")

    asyncio.run(ViewerClips(session_factory, Broken({})).tick(T0 + timedelta(minutes=11)))
    with session_factory() as s:
        assert "viewer_clips" not in s.get(DetectedEvent, mid).signals


def test_old_moments_are_not_looked_up(session_factory):
    moment(session_factory, T0)
    adapter = FakeAdapter({})
    asyncio.run(ViewerClips(session_factory, adapter).tick(T0 + timedelta(days=20)))
    assert adapter.asked == []


# ---------------------------------------------------------------- monitoring learns the Twitch id
def test_monitoring_keeps_the_twitch_id_it_receives():
    from app.platforms.base import LiveStatus
    from app.platforms.twitch import TwitchAdapter as A

    status = A._status({"id": "s1", "user_id": "777", "type": "live", "started_at": "2026-11-19T12:00:00Z"})
    assert isinstance(status, LiveStatus) and status.user_id == "777"


# ---------------------------------------------------------------- M6 shows whether they tell good from bad
def test_evaluation_says_how_often_good_and_bad_moments_had_each_new_signal():
    w = {"chat_rate": 1, "audio_loudness": 0, "reaction_rate": 0}
    rows = [
        {"rating": "good", "reason": None, "signals": {"chat_rate": {"z": 6}, "viewer_clips": {"count": 2},
                                                     "chat_extra": {"clip_requests": 3, "people": 40}}},
        {"rating": "bad", "reason": None, "signals": {"chat_rate": {"z": 6}, "viewer_clips": {"count": 0},
                                                    "chat_extra": {"clip_requests": 0, "people": 10}}},
        {"rating": "bad", "reason": None, "signals": {"chat_rate": {"z": 6}}},  # older: not measured
    ]
    extras = evaluate(rows, w, 0.5)["extras"]
    assert extras["viewer_clips"] == {"good": {"measured": 1, "with": 1}, "bad": {"measured": 1, "with": 0}}
    assert extras["clip_requests"] == {"good": {"measured": 1, "with": 1}, "bad": {"measured": 1, "with": 0}}
