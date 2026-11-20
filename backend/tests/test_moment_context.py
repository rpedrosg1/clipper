"""Moments need more than chat noise, and they remember which game/category the stream was on."""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.detection.scoring import DetectorConfig, Moment, MomentDetector
from app.models import DetectedEvent, Livestream, Streamer, Topic
from app.platforms.base import LiveStatus
from tests.test_api import make
from tests.test_monitor import FakeAdapter, FakeNotifier

T0 = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)
GTA = "1867279146"


def run(coro):
    return asyncio.run(coro)


def warmed(threshold=0.5):
    d = MomentDetector(DetectorConfig(engagement_threshold=threshold))
    for i in range(120):
        d.add(T0 + timedelta(seconds=i), calm(i))
    return d


def calm(i):
    return {"audio_loudness": -30 + i % 2, "chat_rate": 1 + i % 2, "reaction_rate": i % 2}


def at(i):
    return T0 + timedelta(seconds=i)


# ----------------------------------------------------------- signal weights
def test_a_chat_spike_alone_is_not_a_moment():
    d = warmed()
    d.add(at(120), {**calm(120), "chat_rate": 40})
    assert d.flush() == []


def test_chat_and_reactions_together_are_a_moment():
    d = warmed()
    d.add(at(120), {**calm(120), "chat_rate": 40, "reaction_rate": 20})
    m = d.flush()[0]
    assert m.engagement == 0.6 and m.event_type == "combined"


def test_a_loud_moment_shortly_before_the_chat_reaction_counts():
    d = warmed()
    d.add(at(120), {**calm(120), "audio_loudness": -5})
    for i in range(121, 128):
        d.add(at(i), calm(i))
    d.add(at(128), {**calm(128), "chat_rate": 40})
    m = d.flush()[0]
    assert m.peak_at == at(128) and m.engagement == 0.75 and m.event_type == "combined"
    assert m.signals["audio_loudness"]["lag_seconds"] == 8


def test_audio_too_long_before_the_chat_reaction_does_not_count():
    d = warmed()
    d.add(at(120), {**calm(120), "audio_loudness": -5})
    for i in range(121, 145):
        d.add(at(i), calm(i))
    d.add(at(145), {**calm(145), "chat_rate": 40})
    assert d.flush() == []


# ---------------------------------------------------------- category capture
def test_twitch_status_carries_the_category():
    from app.platforms.twitch import TwitchAdapter

    s = TwitchAdapter._status({"id": "1", "game_id": GTA, "game_name": "Grand Theft Auto VI", "viewer_count": 3})
    assert (s.category_id, s.category_name) == (GTA, "Grand Theft Auto VI")
    empty = TwitchAdapter._status({"id": "1", "game_id": "", "game_name": ""})
    assert (empty.category_id, empty.category_name) == (None, None)


def test_monitor_follows_category_changes_during_the_stream(session_factory):
    from app.services.events import LocalEventBus
    from app.services.monitor import Monitor

    adapter = FakeAdapter()
    with session_factory() as s:
        s.add(Streamer(platform="twitch", username="alice", stream_url="u"))
        s.commit()
    m = Monitor(session_factory, {"twitch": adapter}, FakeNotifier(), LocalEventBus(), offline_grace_ticks=2,
                dashboard_url="d")
    adapter.live["alice"] = LiveStatus(is_live=True, category_id="1", category_name="Just Chatting")
    run(m.tick())
    adapter.live["alice"] = LiveStatus(is_live=True, category_id=GTA, category_name="Grand Theft Auto VI")
    run(m.tick())
    with session_factory() as s:
        assert s.scalars(select(Livestream)).one().category_name == "Grand Theft Auto VI"


def test_detected_moment_keeps_the_category_of_that_moment(session_factory, tmp_path):
    from app.detection.worker import DetectionWorker, _Track
    from app.services.events import LocalEventBus

    with session_factory() as s:
        st = Streamer(platform="twitch", username="monty", stream_url="u")
        s.add(st)
        s.flush()
        lv = Livestream(streamer_id=st.id, started_at=T0, category_id=GTA, category_name="Grand Theft Auto VI")
        s.add(lv)
        s.commit()
        sid, lid = st.id, lv.id
    def extract(directory, start, end, out):
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"mp4")
        return start, end

    w = DetectionWorker(session_factory, media_root=tmp_path, bus=LocalEventBus(), config=DetectorConfig(),
                        extract=extract, probe=lambda path: 55.0)
    track = _Track(detector=MomentDetector(DetectorConfig()), directory=tmp_path, streamer_id=sid, platform="twitch",
                   name="monty", since=T0)
    run(w._save(lid, track, Moment(T0, T0, T0, 0.6, 0.7, "combined", {})))
    with session_factory() as s:
        e = s.scalars(select(DetectedEvent)).one()
        assert (e.category_id, e.category_name) == (GTA, "Grand Theft Auto VI")


# ------------------------------------------------------------------- api
def _moment(session_factory, sid, category=None, name=None):
    with session_factory() as s:
        e = DetectedEvent(streamer_id=uuid.UUID(sid), platform="twitch", event_at=T0, window_start=T0, window_end=T0,
                          event_type="combined", signals={}, confidence=0.5, engagement=0.5, status="DETECTED",
                          category_id=category, category_name=name)
        s.add(e)
        s.commit()
        return str(e.id)


def test_moments_show_and_filter_by_category(client, session_factory):
    sid = make(client, username="monty").json()["id"]
    gta = _moment(session_factory, sid, GTA, "Grand Theft Auto VI")
    _moment(session_factory, sid, GTA, "Grand Theft Auto VI")
    _moment(session_factory, sid, "1", "Just Chatting")
    _moment(session_factory, sid)
    with session_factory() as s:
        s.add(Topic(platform="twitch", category_id=GTA, name="Grand Theft Auto VI"))
        st = s.get(Streamer, uuid.UUID(sid))
        st.discovered_via = "Grand Theft Auto VI"
        s.commit()

    assert client.get("/api/moments/categories").json() == [
        {"id": GTA, "name": "Grand Theft Auto VI", "count": 2, "followed": True},
        {"id": "1", "name": "Just Chatting", "count": 1, "followed": False},
    ]
    rows = client.get(f"/api/moments?category={GTA}").json()
    assert len(rows) == 2 and gta in [r["id"] for r in rows]
    assert rows[0]["category_name"] == "Grand Theft Auto VI" and rows[0]["topic_followed"] is True
    assert rows[0]["discovered_via"] == "Grand Theft Auto VI"
    rated = client.patch(f"/api/moments/{gta}", json={"rating": "good"}).json()
    assert rated["topic_followed"] is True
