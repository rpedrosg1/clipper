"""M11: the switch that pauses and resumes all recordings, in the API and in the alerts."""


def test_recordings_are_not_paused_at_first(client):
    assert client.get("/api/recording/pause").json() == {"paused": False, "since": None}


def test_pausing_and_resuming_is_kept_and_audited(client, session_factory):
    from sqlalchemy import select

    from app.models import AuditLog

    r = client.put("/api/recording/pause", json={"paused": True})
    assert r.status_code == 200 and r.json()["paused"] is True and r.json()["since"]
    assert client.get("/api/recording/pause").json()["paused"] is True
    alert = next(a for a in client.get("/api/system/alerts").json() if a["kind"] == "recording_paused")
    assert alert["level"] == "warning" and alert["link"] == "/streamers"

    assert client.put("/api/recording/pause", json={"paused": False}).json() == {"paused": False, "since": None}
    assert "recording_paused" not in [a["kind"] for a in client.get("/api/system/alerts").json()]
    with session_factory() as s:
        actions = list(s.scalars(select(AuditLog.action).where(AuditLog.action.like("recording.%"))
                                 .order_by(AuditLog.at)))
    assert actions == ["recording.paused", "recording.resumed"]


def test_only_the_logged_in_user_can_pause(anon_client):
    assert anon_client.put("/api/recording/pause", json={"paused": True}).status_code == 401
