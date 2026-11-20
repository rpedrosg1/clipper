from pathlib import Path

from tests.conftest import PASSWORD


def make(client, **over):
    body = {"platform": "twitch", "username": "alice"}
    body.update(over)
    return client.post("/api/streamers", json=body)


# --- auth -----------------------------------------------------------------


def test_api_requires_login(anon_client):
    assert anon_client.get("/api/streamers").status_code == 401
    assert anon_client.get("/api/system/health").status_code == 401


def test_liveness_endpoint_is_public(anon_client):
    assert anon_client.get("/api/health").json() == {"status": "ok"}


def test_wrong_password_is_rejected(anon_client):
    r = anon_client.post("/api/auth/login", json={"username": "admin", "password": "nope"})
    assert r.status_code == 401


def test_login_is_rate_limited(anon_client):
    for _ in range(5):
        anon_client.post("/api/auth/login", json={"username": "admin", "password": "nope"})
    r = anon_client.post("/api/auth/login", json={"username": "admin", "password": PASSWORD})
    assert r.status_code == 429


def test_cookie_is_httponly_and_logout_clears_session(anon_client):
    r = anon_client.post("/api/auth/login", json={"username": "admin", "password": PASSWORD})
    assert "httponly" in r.headers["set-cookie"].lower()
    assert anon_client.get("/api/auth/me").status_code == 200
    anon_client.post("/api/auth/logout")
    assert anon_client.get("/api/auth/me").status_code == 401


def test_cross_origin_writes_are_blocked(client):
    r = client.post(
        "/api/streamers",
        json={"platform": "twitch", "username": "evil"},
        headers={"Origin": "https://evil.example"},
    )
    assert r.status_code == 403


# --- streamers ------------------------------------------------------------


def test_create_streamer_derives_url_and_defaults(client):
    r = make(client)
    assert r.status_code == 201
    s = r.json()
    assert s["stream_url"] == "https://twitch.tv/alice"
    assert s["monitoring_enabled"] is True
    assert s["recording_enabled"] is False
    assert s["permission_status"] == "UNKNOWN"
    assert s["is_live"] is False
    assert s["monitoring_supported"] is False  # real adapters arrive in phase 3


def test_duplicate_streamer_is_rejected_case_insensitively(client):
    assert make(client).status_code == 201
    assert make(client, username="ALICE").status_code == 409


def test_invalid_username_is_rejected(client):
    assert make(client, username="bad name!").status_code == 422
    assert make(client, platform="myspace").status_code == 422


def test_leading_at_sign_is_stripped(client):
    assert make(client, platform="youtube", username="@alice").json()["username"] == "alice"


def test_recording_requires_granted_permission(client):
    sid = make(client).json()["id"]
    r = client.patch(f"/api/streamers/{sid}", json={"recording_enabled": True})
    assert r.status_code == 422
    r = client.patch(
        f"/api/streamers/{sid}", json={"permission_status": "GRANTED", "recording_enabled": True}
    )
    assert r.status_code == 200 and r.json()["recording_enabled"] is True


def test_denying_permission_turns_recording_off(client):
    sid = make(client).json()["id"]
    client.patch(
        f"/api/streamers/{sid}", json={"permission_status": "GRANTED", "recording_enabled": True}
    )
    r = client.patch(f"/api/streamers/{sid}", json={"permission_status": "DENIED"})
    assert r.json()["recording_enabled"] is False


def test_streamer_livestream_history_endpoint(client):
    sid = make(client).json()["id"]
    r = client.get(f"/api/streamers/{sid}/livestreams")
    assert r.status_code == 200, r.text
    assert r.json() == []


def test_delete_streamer(client):
    sid = make(client).json()["id"]
    assert client.delete(f"/api/streamers/{sid}").status_code == 204
    assert client.get(f"/api/streamers/{sid}").status_code == 404


def test_changes_are_audited(client):
    sid = make(client).json()["id"]
    client.patch(f"/api/streamers/{sid}", json={"permission_status": "GRANTED"})
    actions = [a["action"] for a in client.get("/api/audit").json()]
    assert "streamer.created" in actions
    assert "streamer.updated" in actions


# --- simulation -----------------------------------------------------------


def test_simulation_only_for_simulated_platform(client):
    sid = make(client).json()["id"]
    r = client.post(f"/api/simulation/{sid}/live", json={"live": True})
    assert r.status_code == 400


def test_simulation_sets_shared_state(client):
    sid = make(client, platform="simulated", username="sim1").json()["id"]
    r = client.post(f"/api/simulation/{sid}/live", json={"live": True, "title": "Test"})
    assert r.status_code == 200
    assert client.get(f"/api/streamers/{sid}").json()["monitoring_supported"] is True


# --- system ---------------------------------------------------------------


def test_overview_counts(client):
    make(client, platform="simulated", username="s1")
    make(client, platform="simulated", username="s2")
    o = client.get("/api/overview").json()
    assert o["tracked_streamers"] == 2
    assert o["live_streamers"] == 0


def test_integrations_report_honest_platform_support(client):
    data = client.get("/api/system/integrations").json()
    by = {p["platform"]: p for p in data["platforms"]}
    assert by["twitch"]["monitoring"] is False
    assert by["simulated"]["monitoring"] is True
    assert data["discord"]["configured"] is False


def test_discord_test_without_webhook_is_a_clear_error(client):
    r = client.post("/api/system/discord/test")
    assert r.status_code == 409


def test_health_reports_database_and_monitor(client):
    h = client.get("/api/system/health").json()
    assert h["database"]["ok"] is True
    assert h["monitor"]["running"] is False  # no worker heartbeat in tests


def test_health_reports_active_simulation_mode(client):
    assert client.get("/api/system/health").json()["simulation_mode"] == "ok"
    client.post("/api/simulation/platform-mode", json={"mode": "rate_limited"})
    assert client.get("/api/system/health").json()["simulation_mode"] == "rate_limited"


def test_simulated_platform_is_refused_when_simulation_is_disabled(settings, session_factory):
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.services.events import LocalEventBus

    app = create_app(
        settings.model_copy(update={"simulation_enabled": False}),
        session_factory=session_factory,
        bus=LocalEventBus(),
    )
    with TestClient(app) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": PASSWORD})
        r = c.post("/api/streamers", json={"platform": "simulated", "username": "x"})
        assert r.status_code == 422


def test_simulated_platform_is_hidden_when_simulation_is_disabled(settings, session_factory):
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.models import SystemConfiguration
    from app.services.events import LocalEventBus
    from app.services.monitor import HEARTBEAT_KEY

    with session_factory() as s:
        s.add(SystemConfiguration(key=HEARTBEAT_KEY, value={
            "last_tick_at": "2026-11-20T12:00:00+00:00",
            "platforms": {"twitch": {"status": "ok"}, "simulated": {"status": "ok"}}}))
        s.commit()
    app = create_app(settings.model_copy(update={"simulation_enabled": False}),
                     session_factory=session_factory, bus=LocalEventBus())
    with TestClient(app) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": PASSWORD})
        names = {p["platform"] for p in c.get("/api/system/integrations").json()["platforms"]}
        assert "simulated" not in names and "twitch" in names
        assert set(c.get("/api/system/health").json()["monitor"]["platforms"]) == {"twitch"}


# --- recording in the API ---------------------------------------------------


def _live_with_recording(client, session_factory, status="RECORDING", error=None):
    from datetime import datetime, timezone

    from app.models import Livestream, Recording

    sid = make(client, platform="simulated", username="rec1").json()["id"]
    import uuid as _uuid

    with session_factory() as s:
        lv = Livestream(streamer_id=_uuid.UUID(sid), started_at=datetime.now(timezone.utc))
        s.add(lv)
        s.flush()
        s.add(Recording(livestream_id=lv.id, streamer_id=lv.streamer_id, status=status, quality="best",
                        segment_dir="/tmp/x", started_at=datetime.now(timezone.utc), restarts=0, error=error))
        s.commit()
        return sid, str(lv.id)


def test_overview_counts_active_recordings_and_shows_status(client, session_factory):
    _live_with_recording(client, session_factory)
    o = client.get("/api/overview").json()
    assert o["active_recordings"] == 1
    assert o["live_now"][0]["recording_status"] == "RECORDING"


def test_livestreams_include_recording_status_and_error(client, session_factory):
    _live_with_recording(client, session_factory, status="FAILED", error="No playable streams found")
    ls = client.get("/api/livestreams").json()
    assert ls[0]["recording_status"] == "FAILED"
    assert ls[0]["recording_error"] == "No playable streams found"


def test_health_reports_recorder(client, session_factory):
    from datetime import datetime, timezone

    from app.models import SystemConfiguration
    from app.recording.manager import HEARTBEAT_KEY

    assert client.get("/api/system/health").json()["recorder"]["running"] is False
    with session_factory() as s:
        s.add(SystemConfiguration(key=HEARTBEAT_KEY, value={
            "last_tick_at": datetime.now(timezone.utc).isoformat(), "active": 2,
            "buffer_bytes": 123, "buffer_limit_bytes": 1000, "buffer_seconds": 300}))
        s.commit()
    r = client.get("/api/system/health").json()["recorder"]
    assert r["running"] is True
    assert r["active"] == 2 and r["buffer_bytes"] == 123 and r["buffer_limit_bytes"] == 1000


# --- detected moments --------------------------------------------------------


def _event(session_factory, sid, footage=None, engagement=0.8, minutes_ago=1):
    import uuid as _uuid
    from datetime import datetime, timedelta, timezone

    from app.models import DetectedEvent

    at = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    with session_factory() as s:
        e = DetectedEvent(streamer_id=_uuid.UUID(sid), platform="simulated", event_at=at,
                          window_start=at - timedelta(seconds=40), window_end=at + timedelta(seconds=15),
                          event_type="audio_spike", signals={"audio_loudness": {"value": -8, "z": 9, "score": 1}},
                          confidence=0.7, engagement=engagement, status="DETECTED",
                          footage_path=str(footage) if footage else None)
        s.add(e)
        s.commit()
        return str(e.id)


def test_moments_are_listed_newest_first_with_streamer(client, session_factory):
    sid = make(client, platform="simulated", username="m1").json()["id"]
    _event(session_factory, sid, engagement=0.5, minutes_ago=10)
    newest = _event(session_factory, sid, engagement=0.9, minutes_ago=1)
    data = client.get("/api/moments").json()
    assert [m["id"] for m in data][0] == newest
    assert data[0]["username"] == "m1" and data[0]["engagement"] == 0.9
    assert data[0]["has_footage"] is False
    by_score = client.get("/api/moments?sort=engagement").json()
    assert by_score[0]["engagement"] == 0.9


def test_moment_footage_is_served_only_from_the_media_folder(client, session_factory, tmp_path, settings):
    sid = make(client, platform="simulated", username="m2").json()["id"]
    media = Path(settings.media_dir) / "events"
    media.mkdir(parents=True, exist_ok=True)
    clip = media / "ok.mp4"
    clip.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    ok = _event(session_factory, sid, footage=clip)
    r = client.get(f"/api/moments/{ok}/footage")
    assert r.status_code == 200 and r.headers["content-type"] == "video/mp4"

    outside = tmp_path / "secret.mp4"
    outside.write_bytes(b"nope")
    bad = _event(session_factory, sid, footage=outside)
    assert client.get(f"/api/moments/{bad}/footage").status_code == 404


def test_moments_require_login(anon_client):
    assert anon_client.get("/api/moments").status_code == 401


# --- Twitch chat connection (Device Code Flow) ---------------------------------


class _FakeUserAuth:
    def __init__(self):
        from app.platforms.twitch_user import DeviceStart, PollResult

        self.start = DeviceStart("dc-secret", "ABCD1234", "https://www.twitch.tv/activate?device-code=ABCD1234", 5, 1800)
        self.results = [PollResult("pending"),
                        PollResult("connected", tokens={"access_token": "at", "refresh_token": "rt", "expires_in": 14400},
                                   login="eu", user_id="42", scopes=["user:read:chat"])]
        self.polled_with = []

    async def start_device(self):
        return self.start

    async def poll_device(self, device_code):
        self.polled_with.append(device_code)
        return self.results.pop(0)


def test_twitch_chat_connect_flow(client, app):
    fake = _FakeUserAuth()
    app.state.twitch_user_auth = fake
    assert client.get("/api/integrations/twitch-chat").json()["connected"] is False

    r = client.post("/api/integrations/twitch-chat/connect").json()
    assert r["user_code"] == "ABCD1234" and r["verification_uri"].startswith("https://www.twitch.tv/activate")
    assert "device_code" not in r and "dc-secret" not in str(r)  # stays server-side

    assert client.post("/api/integrations/twitch-chat/poll").json()["status"] == "pending"
    done = client.post("/api/integrations/twitch-chat/poll").json()
    assert done["status"] == "connected" and done["login"] == "eu"
    assert fake.polled_with == ["dc-secret", "dc-secret"]

    st = client.get("/api/integrations/twitch-chat").json()
    assert st["connected"] is True and st["login"] == "eu"
    assert "rt" not in str(st)

    assert client.delete("/api/integrations/twitch-chat").status_code == 204
    assert client.get("/api/integrations/twitch-chat").json()["connected"] is False


def test_twitch_chat_needs_twitch_app_credentials(client, app):
    app.state.twitch_user_auth = None
    assert client.get("/api/integrations/twitch-chat").json()["available"] is False
    assert client.post("/api/integrations/twitch-chat/connect").status_code == 409


def test_poll_without_a_pending_connection_is_a_clear_answer(client, app):
    app.state.twitch_user_auth = _FakeUserAuth()
    assert client.post("/api/integrations/twitch-chat/poll").json()["status"] == "not_started"


def test_health_reports_chat_reader(client, session_factory):
    from datetime import datetime, timezone

    from app.chat.worker import HEARTBEAT_KEY
    from app.models import SystemConfiguration

    assert client.get("/api/system/health").json()["chat"]["running"] is False
    with session_factory() as s:
        s.add(SystemConfiguration(key=HEARTBEAT_KEY, value={
            "last_tick_at": datetime.now(timezone.utc).isoformat(), "connected": True, "account": "eu",
            "channels": 3, "total_cost": 0, "last_error": None}))
        s.commit()
    c = client.get("/api/system/health").json()["chat"]
    assert c["running"] is True and c["channels"] == 3 and c["account"] == "eu"


def test_moment_can_be_rated_good_bad_or_cleared(client, session_factory):
    sid = make(client, platform="simulated", username="r1").json()["id"]
    mid = _event(session_factory, sid)
    assert client.get("/api/moments").json()[0]["rating"] is None

    r = client.patch(f"/api/moments/{mid}", json={"rating": "good", "note": "grande reação"})
    assert r.status_code == 200 and r.json()["rating"] == "good" and r.json()["rating_note"] == "grande reação"
    assert client.patch(f"/api/moments/{mid}", json={"rating": "bad"}).json()["rating"] == "bad"
    assert client.patch(f"/api/moments/{mid}", json={"rating": None}).json()["rating"] is None
    assert client.patch(f"/api/moments/{mid}", json={"rating": "meh"}).status_code == 422
    assert any(a["action"] == "moment.rated" for a in client.get("/api/audit").json())


def test_moments_can_be_filtered_by_rating_and_summarised(client, session_factory):
    sid = make(client, platform="simulated", username="r2").json()["id"]
    good = _event(session_factory, sid, engagement=0.8)
    bad = _event(session_factory, sid, engagement=0.35)
    _event(session_factory, sid, engagement=0.5)
    client.patch(f"/api/moments/{good}", json={"rating": "good"})
    client.patch(f"/api/moments/{bad}", json={"rating": "bad"})
    assert [m["id"] for m in client.get("/api/moments?rating=good").json()] == [good]
    assert len(client.get("/api/moments?rating=unrated").json()) == 1
    s = client.get("/api/moments/summary").json()
    assert s["total"] == 3 and s["good"] == 1 and s["bad"] == 1 and s["unrated"] == 1
    assert s["avg_engagement_good"] == 0.8 and s["avg_engagement_bad"] == 0.35


def test_integrations_show_twitch_chat_and_whether_it_is_connected(client, app, settings):
    from app.config import Settings
    from app.platforms.registry import build_adapters

    app.state.adapters = build_adapters(None, Settings(**{**settings.model_dump(), "twitch_client_id": "cid",
                                                         "twitch_client_secret": "sec"}))
    app.state.twitch_user_auth = _FakeUserAuth()
    twitch = {p["platform"]: p for p in client.get("/api/system/integrations").json()["platforms"]}["twitch"]
    assert twitch["chat"] is True and twitch["chat_connected"] is False
    client.post("/api/integrations/twitch-chat/connect")
    client.post("/api/integrations/twitch-chat/poll")
    client.post("/api/integrations/twitch-chat/poll")
    twitch = {p["platform"]: p for p in client.get("/api/system/integrations").json()["platforms"]}["twitch"]
    assert twitch["chat_connected"] is True
