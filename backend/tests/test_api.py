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
