"""Detection worker: buffer segments -> audio signal -> moments -> DetectedEvent + footage."""

import asyncio
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.detection.audio import segment_loudness
from app.detection.scoring import DetectorConfig
from app.detection.worker import DetectionWorker
from app.models import DetectedEvent, Livestream, Recording, Streamer
from app.recording.buffer import segment_name
from app.services.events import LocalEventBus

T0 = datetime(2026, 11, 17, 20, tzinfo=timezone.utc)
SEG = 10


def write_segment(d: Path, start: datetime) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    p = d / segment_name(start)
    p.write_bytes(b"x")
    end = start + timedelta(seconds=SEG)
    os.utime(p, (end.timestamp(), end.timestamp()))
    return p


@pytest.fixture
def env(session_factory, tmp_path):
    with session_factory() as s:
        st = Streamer(platform="twitch", username="alice", stream_url="https://www.twitch.tv/alice",
                      permission_status="GRANTED", recording_enabled=True, is_live=True)
        s.add(st)
        s.flush()
        lv = Livestream(streamer_id=st.id, started_at=T0)
        s.add(lv)
        s.flush()
        buf = tmp_path / "buffer" / str(st.id)
        s.add(Recording(livestream_id=lv.id, streamer_id=st.id, status="RECORDING", quality="best",
                        segment_dir=str(buf), started_at=T0, restarts=0))
        s.commit()
        ids = SimpleNamespace(streamer=st.id, livestream=lv.id)

    loud_segments: set[str] = set()
    extracted = []
    measured = []

    def loudness(path: Path) -> list[float]:
        measured.append(path.name)
        if path.name in loud_segments:
            return [-30, -30, -8, -6, -8, -30, -30, -30, -30, -30]
        return [-30 + (i % 3) * 0.5 for i in range(SEG)]

    def extract(directory, start, end, out):
        if getattr(extract, "fail", False):
            raise RuntimeError("ffmpeg failed: boom")
        extracted.append((start, end))
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_bytes(b"mp4")
        return start, end

    def make(**over):
        kw = dict(media_root=tmp_path, bus=LocalEventBus(), loudness=loudness, extract=extract,
                  probe=lambda path: 55.0,
                  config=DetectorConfig(warmup_samples=30), before_seconds=40, after_seconds=15)
        kw.update(over)
        return DetectionWorker(session_factory, **kw)

    return SimpleNamespace(sf=session_factory, ids=ids, buf=tmp_path / "buffer" / str(ids.streamer),
                           loud=loud_segments, extracted=extracted, measured=measured, extract=extract,
                           make=make, root=tmp_path)


def run(coro):
    return asyncio.run(coro)


def events(sf):
    with sf() as s:
        return s.scalars(select(DetectedEvent)).all()


def test_loud_moment_becomes_a_detected_event_with_its_footage(env):
    for i in range(20):  # 200 s of footage, loud bit inside segment 12 (at +122..124 s)
        write_segment(env.buf, T0 + timedelta(seconds=SEG * i))
    env.loud.add(segment_name(T0 + timedelta(seconds=120)))
    w = env.make(startup_lookback_seconds=600)
    run(w.tick(T0 + timedelta(seconds=205)))

    evs = events(env.sf)
    assert len(evs) == 1
    e = evs[0]
    assert e.event_at == T0 + timedelta(seconds=124)  # end of the 3 s over which audio is averaged
    assert e.event_type == "audio_spike"
    assert e.platform == "twitch" and e.livestream_id == env.ids.livestream
    assert (e.window_start, e.window_end) == (T0 + timedelta(seconds=84), T0 + timedelta(seconds=139))
    assert e.status == "DETECTED"
    assert e.footage_path and Path(e.footage_path).exists()
    assert env.extracted == [(e.window_start, e.window_end)]
    assert "audio_loudness" in e.signals


def test_each_finished_segment_is_measured_once_and_the_live_one_is_skipped(env):
    for i in range(3):
        write_segment(env.buf, T0 + timedelta(seconds=SEG * i))
    w = env.make()

    async def scenario():
        await w.tick(T0 + timedelta(seconds=30))
        write_segment(env.buf, T0 + timedelta(seconds=30))
        await w.tick(T0 + timedelta(seconds=40))

    run(scenario())
    # segment 3 (newest) is still being written; 0..2 measured exactly once
    assert env.measured == [segment_name(T0 + timedelta(seconds=SEG * i)) for i in range(3)]


def test_old_footage_from_before_the_worker_started_is_ignored(env):
    for i in range(30):
        write_segment(env.buf, T0 + timedelta(seconds=SEG * i))
    run(env.make().tick(T0 + timedelta(seconds=300)))
    assert len(env.measured) <= 6  # only the recent minute


def loud_moment(env):
    for i in range(20):
        write_segment(env.buf, T0 + timedelta(seconds=SEG * i))
    env.loud.add(segment_name(T0 + timedelta(seconds=120)))


def skipped(sf):
    from app.detection.worker import SKIPPED_KEY
    from app.models import SystemConfiguration

    with sf() as s:
        row = s.get(SystemConfiguration, SKIPPED_KEY)
        return row.value["recent"] if row else []


def test_a_failed_footage_copy_is_not_kept_as_a_moment_but_is_reported(env):
    loud_moment(env)
    env.extract.fail = True
    run(env.make(startup_lookback_seconds=600).tick(T0 + timedelta(seconds=205)))
    assert events(env.sf) == []
    [miss] = skipped(env.sf)
    assert "boom" in miss["reason"] and miss["streamer"] == "alice"


def test_short_footage_is_thrown_away(env):
    loud_moment(env)
    run(env.make(startup_lookback_seconds=600, probe=lambda path: 10.0).tick(T0 + timedelta(seconds=205)))
    assert events(env.sf) == []
    assert list((env.root / "events").glob("*.mp4")) == []  # the short file is deleted too
    assert "10 s" in skipped(env.sf)[0]["reason"]


def test_minimum_footage_is_configurable(env):
    loud_moment(env)
    run(env.make(startup_lookback_seconds=600, probe=lambda path: 30.0, min_footage_seconds=25)
        .tick(T0 + timedelta(seconds=205)))
    assert len(events(env.sf)) == 1


def test_only_the_last_skipped_moments_are_kept(env):
    from app.detection.worker import SKIPPED_KEEP

    w = env.make(probe=lambda path: 0.0)
    for i in range(SKIPPED_KEEP + 5):
        w._remember_skip(env.ids.streamer, "alice", T0 + timedelta(minutes=i), "x")
    recent = skipped(env.sf)
    assert len(recent) == SKIPPED_KEEP and recent[-1]["at"] == (T0 + timedelta(minutes=SKIPPED_KEEP + 4)).isoformat()


def test_footage_seconds_of_an_empty_file_is_zero(tmp_path):
    from app.recording.buffer import footage_seconds

    f = tmp_path / "x.mp4"
    f.write_bytes(b"mp4")
    assert footage_seconds(f) == 0


def test_pending_moment_is_saved_when_the_stream_ends(env):
    for i in range(14):  # loud at +122 s, stream ends right after
        write_segment(env.buf, T0 + timedelta(seconds=SEG * i))
    env.loud.add(segment_name(T0 + timedelta(seconds=120)))
    w = env.make(startup_lookback_seconds=600)

    async def scenario():
        await w.tick(T0 + timedelta(seconds=135))
        assert events(env.sf) == []  # window still open
        with env.sf() as s:
            s.get(Livestream, env.ids.livestream).ended_at = T0 + timedelta(seconds=140)
            s.get(Recording, s.scalars(select(Recording.id)).one()).status = "STOPPED"
            s.commit()
        await w.tick(T0 + timedelta(seconds=150))

    run(scenario())
    assert len(events(env.sf)) == 1


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_segment_loudness_measures_each_second(tmp_path):
    p = tmp_path / "probe.ts"
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "sine=frequency=300:sample_rate=48000:duration=5",
         "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=25:duration=5",
         "-af", "volume='if(between(t,2,3),1,0.05)':eval=frame",
         "-c:v", "libx264", "-c:a", "aac", "-f", "mpegts", str(p)],
        check=True,
    )
    values = segment_loudness(p)
    assert 4 <= len(values) <= 6
    assert values[2] > values[0] + 15  # the loud second stands out
    assert all(-120 <= v <= 0 for v in values)


def _chat_rows(seconds, spike_at=(), base=4):
    from app.chat.store import ChatStore  # noqa: F401  (rows only)

    rows = []
    for i in seconds:
        hype = i in spike_at
        rows.append((T0 + timedelta(seconds=i), {"m": 40 if hype else base + (i % 3), "e": 25 if hype else 1,
                                                 "l": 20 if hype else 0}))
    return rows


def test_chat_and_audio_together_make_a_combined_moment(env):
    from app.chat.store import ChatStore

    store = ChatStore(env.root / "chat")
    store.write(str(env.ids.streamer), _chat_rows(range(0, 200), spike_at=range(121, 127)))
    for i in range(20):
        write_segment(env.buf, T0 + timedelta(seconds=SEG * i))
    env.loud.add(segment_name(T0 + timedelta(seconds=120)))
    run(env.make(startup_lookback_seconds=600, chat=store).tick(T0 + timedelta(seconds=205)))
    evs = events(env.sf)
    assert len(evs) == 1
    assert evs[0].event_type == "combined"
    assert {"chat_rate", "reaction_rate", "audio_loudness"} <= set(evs[0].signals)


def test_loud_noise_with_a_quiet_chat_is_not_a_moment(env):
    from app.chat.store import ChatStore

    store = ChatStore(env.root / "chat")
    store.write(str(env.ids.streamer), _chat_rows(range(0, 200)))  # chat connected, nothing happens
    for i in range(20):
        write_segment(env.buf, T0 + timedelta(seconds=SEG * i))
    env.loud.add(segment_name(T0 + timedelta(seconds=120)))
    run(env.make(startup_lookback_seconds=600, chat=store).tick(T0 + timedelta(seconds=205)))
    assert events(env.sf) == []


def test_chat_offset_shifts_which_chat_second_belongs_to_the_video(env):
    from app.chat.store import ChatStore

    store = ChatStore(env.root / "chat")
    # chat reacts 5 s after the loud video moment (+122..124 s)
    store.write(str(env.ids.streamer), _chat_rows(range(0, 200), spike_at=range(126, 132)))
    for i in range(20):
        write_segment(env.buf, T0 + timedelta(seconds=SEG * i))
    env.loud.add(segment_name(T0 + timedelta(seconds=120)))
    run(env.make(startup_lookback_seconds=600, chat=store, chat_offset_seconds=5).tick(T0 + timedelta(seconds=205)))
    evs = events(env.sf)
    assert len(evs) == 1 and evs[0].event_type == "combined"


def _stored_event(env, minutes_ago, size, now, rating=None):
    import uuid as _uuid

    path = env.root / "events" / f"{_uuid.uuid4()}.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"v" * size)
    at = now - timedelta(minutes=minutes_ago)
    with env.sf() as s:
        e = DetectedEvent(streamer_id=env.ids.streamer, platform="twitch", event_at=at, window_start=at,
                          window_end=at, event_type="audio_spike", signals={}, confidence=0.5, engagement=0.5,
                          status="DETECTED", footage_path=str(path), rating=rating)
        s.add(e)
        s.commit()
        return e.id, path


def test_footage_retention_by_age_then_by_total_size(env):
    now = T0 + timedelta(days=10)
    old_id, old = _stored_event(env, minutes_ago=8 * 24 * 60, size=100, now=now)  # older than 7 days
    a_id, a = _stored_event(env, minutes_ago=300, size=400, now=now, rating="bad")  # rated: kept without video
    b_id, b = _stored_event(env, minutes_ago=200, size=400, now=now)
    c_id, c = _stored_event(env, minutes_ago=100, size=400, now=now)
    w = env.make(footage_keep_days=7, footage_max_bytes=900)
    run(w.prune_footage(now))
    assert not old.exists() and not a.exists()  # too old; then oldest until <= 900 bytes
    assert b.exists() and c.exists()
    with env.sf() as s:
        gone = s.get(DetectedEvent, a_id)
        assert gone.footage_path is None and "retenção" in gone.error
        assert s.get(DetectedEvent, c_id).footage_path == str(c)


def test_good_moments_keep_their_video_past_the_age_limit_and_go_last_when_space_runs_out(env):
    """A 👍 moment is waiting to become a clip: its video must not vanish after a week."""
    now = T0 + timedelta(days=30)
    good_id, good = _stored_event(env, minutes_ago=20 * 24 * 60, size=400, now=now, rating="good")
    _, bad_old = _stored_event(env, minutes_ago=8 * 24 * 60, size=100, now=now, rating="bad")
    _, unrated = _stored_event(env, minutes_ago=300, size=400, now=now)
    _, recent_good = _stored_event(env, minutes_ago=100, size=400, now=now, rating="good")
    w = env.make(footage_keep_days=7, footage_max_bytes=900)
    run(w.prune_footage(now))
    assert good.exists() and recent_good.exists()  # older than 7 days, but rated good
    assert not bad_old.exists() and not unrated.exists()  # the others go first to make room
    w = env.make(footage_keep_days=7, footage_max_bytes=500)
    run(w.prune_footage(now))
    assert not good.exists() and recent_good.exists()  # still over the cap: then the oldest good one


def test_unrated_moments_whose_video_was_pruned_are_removed_but_rated_ones_stay(env):
    """No video and no rating: nothing left to see, rate or learn from. Rated ones feed the calibration."""
    from app.models import AuditLog

    now = T0 + timedelta(days=30)
    unrated_id, _ = _stored_event(env, minutes_ago=8 * 24 * 60, size=10, now=now)
    bad_id, _ = _stored_event(env, minutes_ago=8 * 24 * 60, size=10, now=now, rating="bad")
    fresh_id, _ = _stored_event(env, minutes_ago=60, size=10, now=now)  # still has its video
    w = env.make(footage_keep_days=7)
    run(w.prune_footage(now))
    with env.sf() as s:
        assert s.get(DetectedEvent, unrated_id) is None
        assert s.get(DetectedEvent, bad_id).footage_path is None  # kept, without video
        assert s.get(DetectedEvent, fresh_id) is not None
        [entry] = s.query(AuditLog).filter_by(action="moment.delete").all()
        assert entry.details["count"] == 1


def test_detector_waits_for_chat_that_arrives_in_batches(env):
    from app.chat.store import ChatStore

    store = ChatStore(env.root / "chat")
    store.write(str(env.ids.streamer), _chat_rows(range(0, 5)))  # chat is being read, but only up to 5 s
    for i in range(4):
        write_segment(env.buf, T0 + timedelta(seconds=SEG * i))
    worker = env.make(startup_lookback_seconds=600, chat=store, chat_wait_seconds=150)
    run(worker.tick(T0 + timedelta(seconds=45)))
    assert env.measured == []  # first segment ends at 10 s: its chat is not there yet

    store.write(str(env.ids.streamer), _chat_rows(range(5, 20)))
    run(worker.tick(T0 + timedelta(seconds=50)))
    assert len(env.measured) == 2  # 0-10 s and 10-20 s are covered now


def test_detector_stops_waiting_for_chat_after_the_limit(env):
    from app.chat.store import ChatStore

    store = ChatStore(env.root / "chat")
    store.write(str(env.ids.streamer), _chat_rows(range(0, 5)))
    for i in range(3):
        write_segment(env.buf, T0 + timedelta(seconds=SEG * i))
    run(env.make(startup_lookback_seconds=600, chat=store, chat_wait_seconds=30).tick(T0 + timedelta(seconds=45)))
    assert env.measured  # the video is analysed anyway, with the signals it has


def test_footage_already_analysed_is_not_analysed_again_after_a_pause(env):
    for i in range(6):
        write_segment(env.buf, T0 + timedelta(seconds=SEG * i))
    w = env.make(startup_lookback_seconds=600)

    def set_status(status):
        with env.sf() as s:
            s.scalars(select(Recording)).one().status = status
            s.commit()

    async def scenario():
        await w.tick(T0 + timedelta(seconds=60))
        set_status("STOPPED")  # paused
        await w.tick(T0 + timedelta(seconds=70))
        set_status("RECORDING")  # resumed: the buffer still has the old segments
        write_segment(env.buf, T0 + timedelta(seconds=SEG * 6))
        write_segment(env.buf, T0 + timedelta(seconds=SEG * 7))
        await w.tick(T0 + timedelta(seconds=80))

    run(scenario())
    assert len(env.measured) == len(set(env.measured))


def test_a_moment_keeps_who_reacted_and_clip_requests_around_its_peak(env):
    from app.chat.store import ChatStore

    store = ChatStore(env.root / "chat")
    rows = _chat_rows(range(0, 200), spike_at=range(121, 127))
    rows = [(t, {**r, "u": 30 if r["m"] == 40 else 3, "c": 2 if r["m"] == 40 else 0, "r": 1, "s": 0}) for t, r in rows]
    store.write(str(env.ids.streamer), rows)
    for i in range(20):
        write_segment(env.buf, T0 + timedelta(seconds=SEG * i))
    env.loud.add(segment_name(T0 + timedelta(seconds=120)))
    run(env.make(startup_lookback_seconds=600, chat=store).tick(T0 + timedelta(seconds=205)))
    extra = events(env.sf)[0].signals["chat_extra"]
    assert extra["people"] == 30 and extra["clip_requests"] == 12  # recorded, not scored


def test_recent_skipped_moments_show_up_as_a_warning(client, session_factory):
    from app.detection.worker import SKIPPED_KEY
    from app.models import SystemConfiguration

    now = datetime.now(timezone.utc)
    with session_factory() as s:
        s.add(SystemConfiguration(key=SKIPPED_KEY, value={"recent": [
            {"at": (now - timedelta(days=3)).isoformat(), "streamer": "old", "reason": "x"},
            {"at": (now - timedelta(hours=1)).isoformat(), "streamer": "bob", "reason": "x"},
            {"at": now.isoformat(), "streamer": "ana", "reason": "x"},
        ]}))
        s.commit()
    [alert] = [a for a in client.get("/api/system/alerts").json() if a["kind"] == "moments_skipped"]
    assert alert["level"] == "warning" and "2 momentos" in alert["message"]
    assert "ana" in alert["message"] and "bob" in alert["message"] and "old" not in alert["message"]
