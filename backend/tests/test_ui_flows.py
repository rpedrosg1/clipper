"""UI review (2026-12-02): the dashboard says why live streams are not being recorded."""

import uuid
from datetime import datetime, timezone

from app.models import Livestream, Streamer
from tests.test_api import make

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)


def live(session_factory, sid, recording=False, permission="GRANTED"):
    with session_factory() as s:
        st = s.get(Streamer, uuid.UUID(sid))
        st.is_live, st.recording_enabled, st.permission_status = True, recording, permission
        s.add(Livestream(streamer_id=st.id, started_at=NOW))
        s.commit()


def test_live_streams_with_nothing_set_to_record_raise_a_warning(client, session_factory):
    live(session_factory, make(client, username="ana").json()["id"])
    [alert] = [a for a in client.get("/api/system/alerts").json() if a["kind"] == "nothing_recording"]
    assert alert["level"] == "warning" and alert["link"] == "/streamers" and "Gravar" in alert["message"]


def test_no_warning_when_some_streamer_is_set_to_record(client, session_factory):
    live(session_factory, make(client, username="ana").json()["id"])
    live(session_factory, make(client, username="bia").json()["id"], recording=True)
    assert "nothing_recording" not in [a["kind"] for a in client.get("/api/system/alerts").json()]


def test_each_live_row_says_why_it_is_not_recorded(client, session_factory):
    live(session_factory, make(client, username="ana").json()["id"])
    live(session_factory, make(client, username="bia").json()["id"], permission="UNKNOWN")
    rows = {r["username"]: r for r in client.get("/api/overview").json()["live_now"]}
    assert rows["ana"]["not_recording"] == "gravação desligada"
    assert rows["bia"]["not_recording"] == "sem permissão"


# ---------------------------------------------------------------- moments that lost their video
def test_moments_without_video_no_longer_count_as_to_rate(client, session_factory, settings):
    from app.models import DetectedEvent
    from tests.test_clips import make_moment

    keep = make_moment(session_factory, settings.media_dir, rating=None)
    gone = make_moment(session_factory, settings.media_dir, rating=None, footage=False)
    with session_factory() as s:
        e = s.get(DetectedEvent, gone)
        e.error = "Vídeo apagado pela política de retenção (mais antigo que o limite)"
        s.commit()
    summary = client.get("/api/moments/summary").json()
    assert summary["unrated"] == 1 and summary["unrated_no_video"] == 1
    assert [m["id"] for m in client.get("/api/moments?rating=unrated").json()] == [str(keep)]
    assert client.get("/api/overview").json()["pipeline"]["moments_to_rate"] == 1


def test_only_good_moments_with_video_and_no_clip_are_offered_for_clips(client, session_factory, settings):
    from app.models import Clip, DetectedEvent
    from tests.test_clips import make_moment

    make_moment(session_factory, settings.media_dir, rating="good")  # can become a clip
    make_moment(session_factory, settings.media_dir, rating="good", footage=False)  # video gone
    with_clip = make_moment(session_factory, settings.media_dir, rating="good")
    with session_factory() as s:
        e = s.get(DetectedEvent, with_clip)
        s.add(Clip(event_id=e.id, streamer_id=e.streamer_id, platform="twitch", start_at=e.window_start,
                   end_at=e.window_end, engagement=0.6))
        s.commit()
    summary = client.get("/api/moments/summary").json()
    assert summary["good"] == 3 and summary["good_to_clip"] == 1


def test_a_streamer_with_clips_on_youtube_or_tiktok_cannot_be_removed(client, session_factory, settings):
    from app.models import Clip, DetectedEvent, Publication
    from tests.test_clips import make_moment

    moment = make_moment(session_factory, settings.media_dir, rating="good")
    with session_factory() as s:
        e = s.get(DetectedEvent, moment)
        clip = Clip(event_id=e.id, streamer_id=e.streamer_id, platform="twitch", start_at=e.window_start,
                    end_at=e.window_end, engagement=0.6, status="PUBLISHED")
        s.add(clip)
        s.flush()
        s.add(Publication(clip_id=clip.id, platform="youtube", account_id="UC1", title="t", privacy="private",
                          status="PUBLISHED"))
        s.commit()
        sid = e.streamer_id
    r = client.delete(f"/api/streamers/{sid}")
    assert r.status_code == 409 and "publicad" in r.json()["detail"]
    with session_factory() as s:
        assert s.query(Publication).count() == 1
