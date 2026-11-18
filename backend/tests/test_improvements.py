"""Dashboard improvements: current viewers, streamer stats, moments per livestream, detection settings,
system alerts and per-channel Discord notifications."""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from app.models import DetectedEvent, Livestream, Recording, Streamer, SystemConfiguration
from app.platforms.base import LiveStatus
from tests.test_api import make
from tests.test_monitor import FakeAdapter, FakeNotifier  # noqa: F401  (fixtures below)

NOW = datetime.now(timezone.utc)


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------- viewers now
def test_monitor_keeps_current_viewers_and_peak(session_factory):
    from app.services.events import LocalEventBus
    from app.services.monitor import Monitor

    adapter = FakeAdapter()
    with session_factory() as s:
        s.add(Streamer(platform="twitch", username="alice", stream_url="u"))
        s.commit()
    m = Monitor(session_factory, {"twitch": adapter}, FakeNotifier(), LocalEventBus(), offline_grace_ticks=2,
                dashboard_url="d")
    adapter.live["alice"] = LiveStatus(is_live=True, viewers=500)
    run(m.tick())
    adapter.live["alice"] = LiveStatus(is_live=True, viewers=320)
    run(m.tick())
    with session_factory() as s:
        lv = s.scalars(select(Livestream)).one()
        assert lv.current_viewers == 320 and lv.peak_viewers == 500


# ------------------------------------------------------- streamer statistics
def _live_streamer(session_factory, sid, viewers=1234, recording="RECORDING"):
    with session_factory() as s:
        lv = Livestream(streamer_id=uuid.UUID(sid), started_at=NOW, current_viewers=viewers, peak_viewers=viewers)
        s.add(lv)
        st = s.get(Streamer, uuid.UUID(sid))
        st.is_live = True
        s.flush()
        s.add(Recording(livestream_id=lv.id, streamer_id=lv.streamer_id, status=recording, quality="best",
                        segment_dir="/tmp/x", started_at=NOW, restarts=0))
        s.commit()
        return lv.id


def _moment(session_factory, sid, livestream_id=None, rating=None):
    with session_factory() as s:
        e = DetectedEvent(streamer_id=uuid.UUID(sid), livestream_id=livestream_id, platform="twitch", event_at=NOW,
                          window_start=NOW, window_end=NOW, event_type="chat_spike", signals={}, confidence=0.5,
                          engagement=0.5, status="DETECTED", rating=rating)
        s.add(e)
        s.commit()
        return str(e.id)


def test_streamers_show_viewers_recording_and_moment_stats(client, session_factory):
    sid = make(client, username="bob").json()["id"]
    lid = _live_streamer(session_factory, sid)
    _moment(session_factory, sid, lid, rating="good")
    _moment(session_factory, sid, lid, rating="bad")
    _moment(session_factory, sid, lid)
    st = next(s for s in client.get("/api/streamers").json() if s["id"] == sid)
    assert st["current_viewers"] == 1234
    assert st["recording_status"] == "RECORDING"
    assert st["moments"] == {"total": 3, "good": 1, "bad": 1}


# ------------------------------------------------------ moments per livestream
def test_livestreams_count_moments_and_moments_filter_by_livestream(client, session_factory):
    sid = make(client, username="carol").json()["id"]
    lid = _live_streamer(session_factory, sid)
    mine = _moment(session_factory, sid, lid)
    _moment(session_factory, sid, None)
    assert client.get("/api/livestreams").json()[0]["moments"] == 1
    assert [m["id"] for m in client.get(f"/api/moments?livestream_id={lid}").json()] == [mine]


# ------------------------------------------------------------ detection settings
def test_detection_settings_default_from_env_then_editable(client, settings):
    d = client.get("/api/settings/detection").json()
    assert d["engagement_threshold"] == settings.detection_engagement_threshold
    assert d["weights"] == {"chat_rate": 0.35, "audio_loudness": 0.4, "reaction_rate": 0.25}
    new = {"engagement_threshold": 0.35, "chat_offset_seconds": 3,
           "weights": {"chat_rate": 0.6, "audio_loudness": 0.2, "reaction_rate": 0.2}}
    r = client.put("/api/settings/detection", json=new)
    assert r.status_code == 200 and r.json()["engagement_threshold"] == 0.35
    assert client.get("/api/settings/detection").json()["chat_offset_seconds"] == 3
    assert any(a["action"] == "settings.detection" for a in client.get("/api/audit").json())


@pytest.mark.parametrize("bad", [
    {"engagement_threshold": 1.5},
    {"engagement_threshold": 0.3, "weights": {"chat_rate": -1, "audio_loudness": 0.3, "reaction_rate": 0.2}},
    {"engagement_threshold": 0.3, "weights": {"chat_rate": 0, "audio_loudness": 0, "reaction_rate": 0}},
    {"engagement_threshold": 0.3, "chat_offset_seconds": 99},
])
def test_detection_settings_are_validated(client, bad):
    assert client.put("/api/settings/detection", json=bad).status_code == 422


def test_detector_picks_up_settings_changes_without_restart(session_factory, tmp_path):
    from app.detection.scoring import DetectorConfig
    from app.detection.worker import DetectionWorker
    from app.services.events import LocalEventBus
    from app.settings_store import DETECTION_KEY

    w = DetectionWorker(session_factory, media_root=tmp_path, bus=LocalEventBus(), config=DetectorConfig())
    with session_factory() as s:
        s.add(SystemConfiguration(key=DETECTION_KEY, value={
            "engagement_threshold": 0.33, "chat_offset_seconds": 4,
            "weights": {"chat_rate": 0.7, "audio_loudness": 0.2, "reaction_rate": 0.1}}))
        s.commit()
    run(w.tick(NOW))
    assert w.config.engagement_threshold == 0.33
    assert w.config.weights["chat_rate"] == 0.7
    assert w.chat_offset_seconds == 4


# ------------------------------------------------------------------- alerts
def test_alerts_report_what_needs_attention(client, session_factory):
    sid = make(client, username="dave").json()["id"]
    _live_streamer(session_factory, sid, recording="FAILED")
    alerts = client.get("/api/system/alerts").json()
    kinds = {a["kind"] for a in alerts}
    assert "monitor_stopped" in kinds  # no worker heartbeat in tests
    assert "recording_failed" in kinds
    assert all(a["level"] in ("error", "warning") and a["message"] and a["link"] for a in alerts)


def test_alerts_flag_chat_reconnect_needed(client, session_factory, app):
    from app.models import IntegrationCredential

    with session_factory() as s:
        s.add(IntegrationCredential(provider="twitch_user", account_login="me", scopes=[],
                                    secret_data=app.state.vault.encrypt({"access_token": "a", "refresh_token": "r"}),
                                    needs_reconnect=True))
        s.commit()
    assert "chat_reconnect" in {a["kind"] for a in client.get("/api/system/alerts").json()}


# ------------------------------------------------- Discord: separate channels
def test_moment_notification_goes_to_the_moments_channel_only():
    from app.services.notifier import DiscordNotifier

    sent = []

    def handler(request):
        sent.append(str(request.url))
        return httpx.Response(204)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    general = "https://discord.com/api/webhooks/1/general"
    moments = "https://discord.com/api/webhooks/2/moments"
    n = DiscordNotifier(general, client=client, moments_url=moments)
    assert run(n.moment_detected(streamer_name="eve", platform="twitch", event_type="chat_spike",
                                 engagement=0.42, link="http://dash/momentos")) is True
    assert sent == [moments]

    quiet = DiscordNotifier(general, client=client)  # no moments channel configured: nothing is sent
    assert run(quiet.moment_detected(streamer_name="eve", platform="twitch", event_type="chat_spike",
                                     engagement=0.42, link="x")) is False
    assert sent == [moments]


def test_recording_failures_go_to_the_alerts_channel_when_set():
    from app.services.notifier import DiscordNotifier

    sent = []
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: sent.append(str(r.url)) or httpx.Response(204)))
    n = DiscordNotifier("https://discord.com/api/webhooks/1/general", client=client,
                        alerts_url="https://discord.com/api/webhooks/3/alerts")
    run(n.recording_failed(streamer_name="eve", platform="twitch", error="x", dashboard_url="d"))
    assert sent == ["https://discord.com/api/webhooks/3/alerts"]


def test_extra_webhooks_must_be_discord_urls(settings):
    from pydantic import ValidationError

    from app.config import Settings

    with pytest.raises(ValidationError):
        Settings(**{**settings.model_dump(), "discord_webhook_moments": "https://evil.example/hook"})


def test_discord_test_message_reaches_every_configured_channel():
    from app.services.notifier import DiscordNotifier

    sent = []
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: sent.append(str(r.url)) or httpx.Response(204)))
    n = DiscordNotifier("https://discord.com/api/webhooks/1/general", client=client,
                        moments_url="https://discord.com/api/webhooks/2/moments",
                        alerts_url="https://discord.com/api/webhooks/3/alerts")
    assert run(n.test_channels("d")) == {"general": True, "moments": True, "alerts": True}
    assert len(sent) == 3

    sent.clear()
    only_general = DiscordNotifier("https://discord.com/api/webhooks/1/general", client=client)
    assert run(only_general.test_channels("d")) == {"general": True}
    assert len(sent) == 1
