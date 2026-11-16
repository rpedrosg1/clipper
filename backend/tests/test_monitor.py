import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models import AuditLog, Livestream, Streamer
from app.platforms.base import (
    Capabilities,
    LiveStatus,
    PlatformUnavailable,
    RateLimited,
)
from app.platforms.unsupported import UnsupportedAdapter
from app.services.events import LocalEventBus
from app.services.monitor import Monitor

T0 = datetime(2026, 11, 16, 12, 0, tzinfo=timezone.utc)


class FakeAdapter:
    def __init__(self, platform="twitch"):
        self.platform = platform
        self.capabilities = Capabilities(monitoring=True, recording=False, chat=False)
        self.live: dict[str, LiveStatus] = {}
        self.error: Exception | None = None
        self.calls = 0

    async def fetch_status(self, refs):
        self.calls += 1
        if self.error:
            raise self.error
        return {r.id: self.live.get(r.username, LiveStatus(is_live=False)) for r in refs}


class FakeNotifier:
    enabled = True

    def __init__(self):
        self.started, self.ended = [], []
        self.fail_next = False

    async def stream_started(self, info):
        if self.fail_next:
            self.fail_next = False
            return False
        self.started.append(info)
        return True

    async def stream_ended(self, info):
        self.ended.append(info)
        return True


@pytest.fixture
def adapter():
    return FakeAdapter()


@pytest.fixture
def notifier():
    return FakeNotifier()


@pytest.fixture
def monitor(session_factory, adapter, notifier):
    return Monitor(
        session_factory,
        {"twitch": adapter},
        notifier,
        LocalEventBus(),
        offline_grace_ticks=2,
        dashboard_url="http://dash",
    )


@pytest.fixture
def streamer(session_factory):
    with session_factory() as s:
        st = Streamer(platform="twitch", username="alice", stream_url="https://twitch.tv/alice")
        s.add(st)
        s.commit()
        return st.id


def tick(monitor, minutes):
    asyncio.run(monitor.tick(now=T0 + timedelta(minutes=minutes)))


def livestreams(session_factory):
    with session_factory() as s:
        return list(s.scalars(select(Livestream).order_by(Livestream.started_at)))


def test_going_live_creates_one_livestream_and_one_notification(
    monitor, adapter, notifier, session_factory, streamer
):
    adapter.live["alice"] = LiveStatus(is_live=True, title="Ranked", stream_id="s1")
    tick(monitor, 0)
    tick(monitor, 1)
    tick(monitor, 2)

    lives = livestreams(session_factory)
    assert len(lives) == 1
    assert lives[0].title == "Ranked"
    assert lives[0].ended_at is None
    assert len(notifier.started) == 1
    assert notifier.started[0].streamer_name == "alice"
    with session_factory() as s:
        assert s.get(Streamer, streamer).is_live is True
        assert s.get(Streamer, streamer).last_live_at is not None


def test_stream_ends_only_after_grace_ticks(monitor, adapter, notifier, session_factory, streamer):
    adapter.live["alice"] = LiveStatus(is_live=True)
    tick(monitor, 0)
    adapter.live.clear()
    tick(monitor, 1)
    assert livestreams(session_factory)[0].ended_at is None
    tick(monitor, 2)

    live = livestreams(session_factory)[0]
    assert live.ended_at is not None
    assert len(notifier.ended) == 1
    assert notifier.ended[0].duration_seconds == 120
    with session_factory() as s:
        assert s.get(Streamer, streamer).is_live is False


def test_single_offline_blip_does_not_split_the_stream(
    monitor, adapter, notifier, session_factory, streamer
):
    adapter.live["alice"] = LiveStatus(is_live=True)
    tick(monitor, 0)
    adapter.live.clear()
    tick(monitor, 1)
    adapter.live["alice"] = LiveStatus(is_live=True)
    tick(monitor, 2)
    adapter.live.clear()
    tick(monitor, 3)  # streak restarted, still within grace

    assert len(livestreams(session_factory)) == 1
    assert livestreams(session_factory)[0].ended_at is None
    assert notifier.ended == []


def test_adapter_error_keeps_state_and_reports_health(
    monitor, adapter, notifier, session_factory, streamer
):
    adapter.live["alice"] = LiveStatus(is_live=True)
    tick(monitor, 0)
    adapter.error = PlatformUnavailable("boom")
    for m in (1, 2, 3, 4):
        tick(monitor, m)

    assert livestreams(session_factory)[0].ended_at is None
    assert notifier.ended == []
    assert monitor.health["twitch"]["status"] == "error"
    assert "boom" in monitor.health["twitch"]["last_error"]


def test_rate_limit_backs_off_until_retry_after(monitor, adapter, session_factory, streamer):
    adapter.error = RateLimited(retry_after=120)
    tick(monitor, 0)
    assert adapter.calls == 1
    tick(monitor, 1)  # within backoff
    assert adapter.calls == 1
    assert monitor.health["twitch"]["status"] == "rate_limited"
    adapter.error = None
    tick(monitor, 3)  # backoff elapsed
    assert adapter.calls == 2
    assert monitor.health["twitch"]["status"] == "ok"


def test_streamers_with_monitoring_disabled_are_not_polled(
    monitor, adapter, session_factory, streamer
):
    with session_factory() as s:
        s.get(Streamer, streamer).monitoring_enabled = False
        s.commit()
    tick(monitor, 0)
    assert adapter.calls == 0


def test_unsupported_platform_is_reported_not_faked(session_factory, notifier):
    with session_factory() as s:
        s.add(Streamer(platform="kick", username="bob", stream_url="https://kick.com/bob"))
        s.commit()
    m = Monitor(
        session_factory,
        {"kick": UnsupportedAdapter("kick", "not implemented yet")},
        notifier,
        LocalEventBus(),
        offline_grace_ticks=2,
        dashboard_url="http://dash",
    )
    tick(m, 0)
    assert m.health["kick"]["status"] == "unsupported"
    assert livestreams(session_factory) == []


def test_failed_notification_is_retried_without_duplicates(
    monitor, adapter, notifier, session_factory, streamer
):
    notifier.fail_next = True
    adapter.live["alice"] = LiveStatus(is_live=True)
    tick(monitor, 0)
    assert notifier.started == []
    tick(monitor, 1)
    tick(monitor, 2)
    assert len(notifier.started) == 1


def test_transitions_are_audited(monitor, adapter, session_factory, streamer):
    adapter.live["alice"] = LiveStatus(is_live=True)
    tick(monitor, 0)
    with session_factory() as s:
        actions = [a.action for a in s.scalars(select(AuditLog))]
    assert "stream.started" in actions
