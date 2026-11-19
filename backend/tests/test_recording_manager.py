"""Recording manager rules, with a fake process (no video involved)."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models import Livestream, Recording, Streamer, SystemConfiguration
from app.platforms.base import Capabilities
from app.recording.buffer import segment_name
from app.recording.manager import HEARTBEAT_KEY, RecordingManager
from app.services.events import LocalEventBus

T0 = datetime(2026, 11, 16, 12, tzinfo=timezone.utc)
REC = SimpleNamespace(capabilities=Capabilities(monitoring=True, recording=True, chat=False))
NO_REC = SimpleNamespace(capabilities=Capabilities(monitoring=True, recording=False, chat=False))


class FakeHandle:
    def __init__(self, source, segmenter, directory):
        self.source, self.segmenter, self.directory = source, segmenter, directory
        self.running = True
        self.stopped = False
        self.last_error = None

    async def stop(self):
        self.running = False
        self.stopped = True

    def crash(self, error="stream lost"):
        self.running = False
        self.last_error = error


class FakeNotifier:
    def __init__(self):
        self.sent = []

    async def recording_started(self, **kw):
        self.sent.append(("started", kw))
        return True

    async def recording_failed(self, **kw):
        self.sent.append(("failed", kw))
        return True


@pytest.fixture
def env(session_factory, tmp_path):
    handles: list[FakeHandle] = []

    async def start_process(source, segmenter, directory):
        h = FakeHandle(source, segmenter, directory)
        handles.append(h)
        return h

    notifier = FakeNotifier()

    def make(**over):
        kw = dict(
            adapters={"twitch": REC, "simulated": REC, "kick": NO_REC},
            notifier=notifier,
            bus=LocalEventBus(),
            media_root=tmp_path,
            start_process=start_process,
            buffer_seconds=300,
            max_total_bytes=10**9,
            segment_seconds=10,
            quality="best",
            stall_seconds=10**6,
            fail_after_seconds=300,
            dashboard_url="http://dash",
        )
        kw.update(over)
        return RecordingManager(session_factory, **kw)

    return SimpleNamespace(sf=session_factory, handles=handles, notifier=notifier, make=make, root=tmp_path)


def add_streamer(sf, username="alice", platform="twitch", permission="GRANTED", recording=True, live=True):
    with sf() as s:
        st = Streamer(
            platform=platform, username=username, stream_url=f"https://www.twitch.tv/{username}",
            permission_status=permission, recording_enabled=recording, is_live=live,
        )
        s.add(st)
        s.flush()
        lv = Livestream(streamer_id=st.id, started_at=T0) if live else None
        if lv:
            s.add(lv)
        s.commit()
        return st.id, (lv.id if lv else None)


def end_livestream(sf, livestream_id, at):
    with sf() as s:
        s.get(Livestream, livestream_id).ended_at = at
        s.commit()


def recording_row(sf, livestream_id) -> Recording:
    with sf() as s:
        return s.scalars(select(Recording).where(Recording.livestream_id == livestream_id)).one()


def write_segment(directory, start):
    directory.mkdir(parents=True, exist_ok=True)
    p = directory / segment_name(start)
    p.write_bytes(b"x" * 100)
    end = start + timedelta(seconds=10)
    os.utime(p, (end.timestamp(), end.timestamp()))


def run(coro):
    return asyncio.run(coro)


def test_records_only_granted_enabled_live_streamers_on_capable_platforms(env):
    _, ok = add_streamer(env.sf, "ok")
    add_streamer(env.sf, "unknown", permission="UNKNOWN", recording=False)
    add_streamer(env.sf, "offline", live=False)
    add_streamer(env.sf, "kicker", platform="kick")

    run(env.make().tick(T0))

    assert len(env.handles) == 1
    assert "https://www.twitch.tv/ok" in env.handles[0].source
    row = recording_row(env.sf, ok)
    assert row.status == "RECORDING" and row.started_at == T0


def test_same_livestream_is_never_recorded_twice(env):
    _, lv = add_streamer(env.sf)
    m = env.make()

    async def scenario():
        await m.tick(T0)
        await m.tick(T0 + timedelta(seconds=5))

    run(scenario())
    assert len(env.handles) == 1
    with env.sf() as s:
        assert len(s.scalars(select(Recording)).all()) == 1
    assert [kind for kind, _ in env.notifier.sent] == ["started"]


def test_recording_stops_when_the_stream_ends(env):
    _, lv = add_streamer(env.sf)
    m = env.make()

    async def scenario():
        await m.tick(T0)
        end_livestream(env.sf, lv, T0 + timedelta(minutes=5))
        await m.tick(T0 + timedelta(minutes=5))

    run(scenario())
    assert env.handles[0].stopped
    row = recording_row(env.sf, lv)
    assert row.status == "STOPPED" and row.stop_reason == "stream_ended"
    assert row.ended_at == T0 + timedelta(minutes=5)


def test_recording_stops_when_permission_is_withdrawn(env):
    sid, lv = add_streamer(env.sf)
    m = env.make()

    async def scenario():
        await m.tick(T0)
        with env.sf() as s:
            st = s.get(Streamer, sid)
            st.permission_status, st.recording_enabled = "DENIED", False
            s.commit()
        await m.tick(T0 + timedelta(seconds=5))

    run(scenario())
    assert env.handles[0].stopped
    assert recording_row(env.sf, lv).stop_reason == "recording_disabled"


def test_lost_connection_reconnects_with_backoff(env):
    _, lv = add_streamer(env.sf)
    m = env.make()

    async def scenario():
        await m.tick(T0)
        env.handles[0].crash()
        await m.tick(T0 + timedelta(seconds=1))
        assert recording_row(env.sf, lv).status == "RECONNECTING"
        await m.tick(T0 + timedelta(seconds=2))  # still inside the backoff
        assert len(env.handles) == 1
        await m.tick(T0 + timedelta(seconds=7))
        assert len(env.handles) == 2

    run(scenario())
    row = recording_row(env.sf, lv)
    assert row.status == "RECORDING" and row.restarts == 1


def test_no_footage_for_too_long_is_a_reported_failure_and_recovers(env):
    sid, lv = add_streamer(env.sf)
    m = env.make(fail_after_seconds=120)
    seg_dir = env.root / "buffer" / str(sid)

    async def scenario():
        t = T0
        await m.tick(t)
        for _ in range(12):  # keeps crashing for > 120 s
            t += timedelta(seconds=15)
            env.handles[-1].crash("No playable streams found")
            await m.tick(t)
            await m.tick(t + timedelta(seconds=61))
            t += timedelta(seconds=61)
        assert recording_row(env.sf, lv).status == "FAILED"
        failed = [kw for kind, kw in env.notifier.sent if kind == "failed"]
        assert len(failed) == 1  # reported once, not on every retry
        assert "No playable streams" in failed[0]["error"]
        # footage starts flowing again
        write_segment(seg_dir, t)
        await m.tick(t + timedelta(seconds=10))

    run(scenario())
    assert recording_row(env.sf, lv).status == "RECORDING"


def test_stream_ending_while_reconnecting_is_not_a_failure(env):
    _, lv = add_streamer(env.sf)
    m = env.make(fail_after_seconds=120)

    async def scenario():
        await m.tick(T0)
        env.handles[0].crash()  # streamlink exits a bit before the monitor ends the stream
        await m.tick(T0 + timedelta(seconds=30))
        end_livestream(env.sf, lv, T0 + timedelta(seconds=100))
        await m.tick(T0 + timedelta(seconds=100))

    run(scenario())
    row = recording_row(env.sf, lv)
    assert row.status == "STOPPED" and row.stop_reason == "stream_ended"
    assert not [k for k, _ in env.notifier.sent if k == "failed"]


def test_stalled_process_is_restarted(env):
    sid, lv = add_streamer(env.sf)
    m = env.make(stall_seconds=60)
    seg_dir = env.root / "buffer" / str(sid)

    async def scenario():
        await m.tick(T0)
        write_segment(seg_dir, T0)
        await m.tick(T0 + timedelta(seconds=30))
        assert not env.handles[0].stopped
        await m.tick(T0 + timedelta(seconds=90))  # last footage ended at T0+10s
        assert env.handles[0].stopped

    run(scenario())
    assert recording_row(env.sf, lv).status == "RECONNECTING"


def test_shutdown_stops_everything_and_next_worker_resumes(env):
    _, lv = add_streamer(env.sf)
    m = env.make()

    async def scenario():
        await m.tick(T0)
        await m.shutdown(T0 + timedelta(seconds=5))
        assert env.handles[0].stopped
        assert recording_row(env.sf, lv).stop_reason == "shutdown"
        await env.make().tick(T0 + timedelta(seconds=10))

    run(scenario())
    row = recording_row(env.sf, lv)
    assert row.status == "RECORDING" and row.restarts == 1 and row.ended_at is None
    assert [k for k, _ in env.notifier.sent] == ["started"]


def test_heartbeat_reports_active_recordings_and_buffer_usage(env):
    sid, _ = add_streamer(env.sf)
    write_segment(env.root / "buffer" / str(sid), T0)
    run(env.make().tick(T0 + timedelta(seconds=10)))
    with env.sf() as s:
        hb = s.get(SystemConfiguration, HEARTBEAT_KEY).value
    assert hb["active"] == 1
    assert hb["buffer_bytes"] == 100
    assert hb["buffer_limit_bytes"] == 10**9


def test_youtube_recording_uses_the_broadcast_id_from_the_monitor(env):
    with env.sf() as s:
        st = Streamer(platform="youtube", username="yt", stream_url="https://www.youtube.com/@yt",
                      permission_status="GRANTED", recording_enabled=True, is_live=True)
        s.add(st)
        s.flush()
        s.add(Livestream(streamer_id=st.id, started_at=T0, platform_stream_id="vid42"))
        s.commit()
    run(env.make(adapters={"youtube": REC}).tick(T0))
    assert "https://www.youtube.com/watch?v=vid42" in env.handles[0].source


# ------------------------------------------------- M11: pause every recording, then resume what was there
def set_paused(sf, paused):
    from app.recording.pause import save_pause

    with sf() as s:
        save_pause(s, paused, T0)
        s.commit()


def test_pausing_stops_every_recording_without_calling_it_a_failure(env):
    sid, lv = add_streamer(env.sf)
    m = env.make()

    async def scenario():
        await m.tick(T0)
        set_paused(env.sf, True)
        await m.tick(T0 + timedelta(seconds=5))
        await m.tick(T0 + timedelta(seconds=600))  # long after: still nothing, and no failure

    run(scenario())
    rec = recording_row(env.sf, lv)
    assert env.handles[0].stopped and len(env.handles) == 1
    assert (rec.status, rec.stop_reason) == ("STOPPED", "paused")
    assert [kind for kind, _ in env.notifier.sent] == ["started"]
    with env.sf() as s:
        st = s.get(Streamer, sid)
        assert st.recording_enabled and st.permission_status == "GRANTED"  # the choices are untouched


def test_resuming_records_again_what_was_recorded_before(env):
    _, live = add_streamer(env.sf)
    _, other = add_streamer(env.sf, username="bob", recording=False)
    m = env.make()

    async def scenario():
        await m.tick(T0)
        set_paused(env.sf, True)
        await m.tick(T0 + timedelta(seconds=5))
        set_paused(env.sf, False)
        await m.tick(T0 + timedelta(seconds=10))

    run(scenario())
    rec = recording_row(env.sf, live)
    assert len(env.handles) == 2 and not env.handles[1].stopped  # the same stream, recording again
    assert (rec.status, rec.stop_reason, rec.ended_at) == ("RECORDING", None, None)
    assert [kind for kind, _ in env.notifier.sent] == ["started"]  # resuming is not a new recording
    with env.sf() as s:
        assert s.scalars(select(Recording).where(Recording.livestream_id == other)).first() is None


def test_nothing_starts_while_paused(env):
    set_paused(env.sf, True)
    add_streamer(env.sf)
    run(env.make().tick(T0))
    assert env.handles == []
