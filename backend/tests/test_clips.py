"""Phase 5: vertical clips made on request from moments the user rated as good. Never published here."""

import asyncio
import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from app.models import AuditLog, Clip, DetectedEvent, Streamer, SystemConfiguration

NOW = datetime(2026, 11, 18, 15, 0, tzinfo=timezone.utc)
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


def run(coro):
    return asyncio.run(coro)


def make_moment(session_factory, media, username="ana", rating="good", permission="GRANTED",
                footage=True, at=NOW, engagement=0.6):
    with session_factory() as s:
        st = s.scalars(select(Streamer).where(Streamer.username == username)).first()
        if st is None:
            st = Streamer(platform="twitch", username=username, stream_url=f"https://twitch.tv/{username}",
                          permission_status=permission)
            s.add(st)
            s.flush()
        e = DetectedEvent(streamer_id=st.id, platform="twitch", event_at=at, window_start=at - timedelta(seconds=40),
                          window_end=at + timedelta(seconds=15), event_type="combined", signals={}, confidence=0.6,
                          engagement=engagement, rating=rating, category_name="Grand Theft Auto VI")
        s.add(e)
        s.flush()
        if footage:
            path = Path(media) / "events" / f"{e.id}.mp4"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"source")
            e.footage_path = str(path)
        s.commit()
        return e.id


# ---------------------------------------------------------------- rendering
def make_video(path, size, audio=True):
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
           f"testsrc2=size={size}:rate=30:duration=2"]
    if audio:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:a", "aac", "-shortest"]
    subprocess.run([*cmd, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)], check=True)


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                         check=True, capture_output=True, text=True).stdout
    return json.loads(out)


@needs_ffmpeg
@pytest.mark.parametrize("size", ["640x360", "360x640", "300x900", "401x301"])
def test_render_makes_a_vertical_h264_aac_mp4_from_any_source_shape(tmp_path, size):
    from app.clips.render import RenderConfig, render_vertical

    src = tmp_path / "src.mp4"
    make_video(src, size)
    out = tmp_path / "clips" / "c.mp4"
    info = render_vertical(src, out, RenderConfig(preset="ultrafast"))

    streams = {s["codec_type"]: s for s in probe(out)["streams"]}
    assert (streams["video"]["width"], streams["video"]["height"]) == (1080, 1920)
    assert streams["video"]["codec_name"] == "h264" and streams["video"]["pix_fmt"] == "yuv420p"
    assert streams["audio"]["codec_name"] == "aac"
    assert (info.width, info.height) == (1080, 1920)
    assert info.duration_seconds == pytest.approx(2, abs=0.3)
    assert info.size_bytes == out.stat().st_size
    assert list(out.parent.iterdir()) == [out]  # no temporary file left behind


@needs_ffmpeg
def test_render_keeps_the_whole_picture_undistorted_in_the_middle(tmp_path):
    from app.clips.render import RenderConfig, render_vertical

    src = tmp_path / "src.mp4"  # left half red, right half blue
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "color=red:size=320x180:rate=30:duration=1", "-f", "lavfi", "-i",
                    "color=blue:size=320x180:rate=30:duration=1", "-filter_complex", "[0][1]hstack",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(src)], check=True)
    out = tmp_path / "c.mp4"
    render_vertical(src, out, RenderConfig(preset="ultrafast"))
    raw = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(out), "-frames:v", "1",
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], check=True, capture_output=True).stdout

    def pixel(x, y):
        i = (y * 1080 + x) * 3
        return tuple(raw[i:i + 3])

    r, _, b = pixel(20, 960)
    assert r > 180 and b < 80  # far left of the picture is still the left half
    r, _, b = pixel(1060, 960)
    assert b > 180 and r < 80  # far right is still the right half
    # 16:9 at full width is 608 px tall: just outside it is background, not picture
    assert pixel(20, 960 - 304 + 8)[0] > 180
    assert pixel(20, 960 - 304 - 40)[0] < pixel(20, 960)[0] - 10  # the background is dimmed


@needs_ffmpeg
def test_render_accepts_a_source_without_audio(tmp_path):
    from app.clips.render import RenderConfig, render_vertical

    src = tmp_path / "src.mp4"
    make_video(src, "320x180", audio=False)
    out = tmp_path / "c.mp4"
    render_vertical(src, out, RenderConfig(preset="ultrafast"))
    assert [s["codec_type"] for s in probe(out)["streams"]] == ["video"]


@needs_ffmpeg
def test_failed_render_raises_and_leaves_nothing(tmp_path):
    from app.clips.render import RenderConfig, RenderError, render_vertical

    src = tmp_path / "broken.mp4"
    src.write_bytes(b"not a video")
    out = tmp_path / "clips" / "c.mp4"
    with pytest.raises(RenderError):
        render_vertical(src, out, RenderConfig(preset="ultrafast"))
    assert not out.exists() and list(out.parent.iterdir()) == []


# ------------------------------------------------------------------- worker
def fake_render(calls=None):
    from app.clips.render import RenderResult

    def render(source, out, job=None):
        if calls is not None:
            calls.append((Path(source), Path(out)))
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_bytes(b"clip")
        return RenderResult(duration_seconds=55.0, width=1080, height=1920, size_bytes=4)

    return render


def queued_clip(session_factory, media, **kw):
    event_id = make_moment(session_factory, media, **kw)
    with session_factory() as s:
        e = s.get(DetectedEvent, event_id)
        clip = Clip(event_id=e.id, streamer_id=e.streamer_id, platform=e.platform, start_at=e.window_start,
                    end_at=e.window_end, engagement=e.engagement, created_at=e.event_at)
        s.add(clip)
        s.commit()
        return clip.id


def worker_for(session_factory, media, render):
    from app.clips.worker import ClipWorker

    return ClipWorker(session_factory, media_root=media, render=render)


def test_worker_renders_the_oldest_queued_clip_and_leaves_it_for_review(session_factory, tmp_path):
    second = queued_clip(session_factory, tmp_path, at=NOW)
    first = queued_clip(session_factory, tmp_path, at=NOW - timedelta(minutes=5))
    calls = []
    w = worker_for(session_factory, tmp_path, fake_render(calls))

    assert run(w.tick(NOW)) is True
    with session_factory() as s:
        done, waiting = s.get(Clip, first), s.get(Clip, second)
        assert done.status == "READY_FOR_REVIEW" and done.error is None
        assert Path(done.video_path) == tmp_path / "clips" / f"{first}.mp4" and Path(done.video_path).is_file()
        assert (done.width, done.height, done.duration_seconds, done.size_bytes) == (1080, 1920, 55.0, 4)
        assert done.rendered_at == NOW
        assert waiting.status == "DETECTED"
    assert len(calls) == 1 and calls[0][0].parent == tmp_path / "events"
    assert run(w.tick(NOW)) is True
    assert run(w.tick(NOW)) is False  # nothing left


def test_worker_marks_a_failed_render_and_keeps_going(session_factory, tmp_path):
    bad = queued_clip(session_factory, tmp_path, at=NOW - timedelta(minutes=5))
    good = queued_clip(session_factory, tmp_path, at=NOW)
    ok = fake_render()

    def render(source, out, job=None):
        if str(bad) in str(out):
            raise RuntimeError("ffmpeg exploded")
        return ok(source, out)

    w = worker_for(session_factory, tmp_path, render)
    run(w.tick(NOW))
    run(w.tick(NOW))
    with session_factory() as s:
        assert s.get(Clip, bad).status == "FAILED" and "ffmpeg exploded" in s.get(Clip, bad).error
        assert s.get(Clip, good).status == "READY_FOR_REVIEW"


def test_worker_fails_clearly_when_the_moment_video_is_gone(session_factory, tmp_path):
    cid = queued_clip(session_factory, tmp_path, footage=False)
    calls = []
    run(worker_for(session_factory, tmp_path, fake_render(calls)).tick(NOW))
    with session_factory() as s:
        assert s.get(Clip, cid).status == "FAILED" and "vídeo" in s.get(Clip, cid).error
    assert calls == []


def test_clip_interrupted_by_a_restart_goes_back_to_the_queue(session_factory, tmp_path):
    cid = queued_clip(session_factory, tmp_path)
    with session_factory() as s:
        s.get(Clip, cid).status = "PROCESSING"
        s.commit()
    part = tmp_path / "clips" / f"{cid}.part.mp4"
    part.parent.mkdir()
    part.write_bytes(b"half")
    w = worker_for(session_factory, tmp_path, fake_render())
    w.recover()
    with session_factory() as s:
        assert s.get(Clip, cid).status == "DETECTED"
    assert not part.exists()


def test_clip_removed_while_rendering_leaves_no_file(session_factory, tmp_path):
    cid = queued_clip(session_factory, tmp_path)
    ok = fake_render()

    def render(source, out, job=None):
        result = ok(source, out)
        with session_factory() as s:  # e.g. the streamer was deleted meanwhile
            s.delete(s.get(Clip, cid))
            s.commit()
        return result

    run(worker_for(session_factory, tmp_path, render).tick(NOW))
    assert not (tmp_path / "clips" / f"{cid}.mp4").exists()


def test_worker_reports_that_it_is_alive(session_factory, tmp_path):
    from app.clips.worker import HEARTBEAT_KEY

    run(worker_for(session_factory, tmp_path, fake_render()).tick(NOW))
    with session_factory() as s:
        assert s.get(SystemConfiguration, HEARTBEAT_KEY).value["last_tick_at"] == NOW.isoformat()


# ---------------------------------------------------------------------- api
@pytest.fixture
def media(settings):
    return Path(settings.media_dir)


def request_clip(client, moment):
    return client.post(f"/api/moments/{moment}/clip")


def ready_clip(client, session_factory, media, **kw):
    moment = make_moment(session_factory, media, **kw)
    cid = request_clip(client, moment).json()["id"]
    run(worker_for(session_factory, media, fake_render()).tick(NOW))
    return cid


def test_generating_a_clip_from_a_good_moment_queues_it(client, session_factory, media):
    moment = make_moment(session_factory, media)
    r = request_clip(client, moment)
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["status"] == "DETECTED" and c["event_id"] == str(moment) and c["username"] == "ana"
    assert c["platform"] == "twitch" and c["engagement"] == 0.6 and c["has_video"] is False
    assert c["category_name"] == "Grand Theft Auto VI" and c["stream_url"] == "https://twitch.tv/ana"
    m = client.get("/api/moments").json()[0]
    assert m["clip_id"] == c["id"] and m["clip_status"] == "DETECTED"
    with session_factory() as s:
        assert s.scalars(select(AuditLog).where(AuditLog.action == "clip.requested")).first() is not None


def test_asking_twice_does_not_make_a_second_clip(client, session_factory, media):
    moment = make_moment(session_factory, media)
    first = request_clip(client, moment).json()
    again = request_clip(client, moment)
    assert again.status_code == 200 and again.json()["id"] == first["id"]
    assert len(client.get("/api/clips").json()) == 1


@pytest.mark.parametrize("kw, status", [
    ({"rating": None}, 409), ({"rating": "bad"}, 409), ({"footage": False}, 409),
    ({"permission": "UNKNOWN"}, 403), ({"permission": "DENIED"}, 403),
])
def test_clip_needs_a_good_moment_with_video_and_permission(client, session_factory, media, kw, status):
    assert request_clip(client, make_moment(session_factory, media, **kw)).status_code == status
    assert client.get("/api/clips").json() == []


def test_unknown_moment_and_login_are_refused(client, anon_client, session_factory, media):
    moment = make_moment(session_factory, media)
    assert client.post("/api/moments/00000000-0000-0000-0000-000000000000/clip").status_code == 404
    client.post("/api/auth/logout")
    assert client.post(f"/api/moments/{moment}/clip").status_code == 401
    assert client.get("/api/clips").status_code == 401


def test_a_failed_clip_can_be_retried(client, session_factory, media):
    moment = make_moment(session_factory, media)
    cid = request_clip(client, moment).json()["id"]

    def broken(source, out, job=None):
        raise RuntimeError("boom")

    run(worker_for(session_factory, media, broken).tick(NOW))
    assert client.get("/api/clips").json()[0]["status"] == "FAILED"
    r = request_clip(client, moment)
    assert r.status_code == 200 and r.json()["id"] == cid
    assert r.json()["status"] == "DETECTED" and r.json()["error"] is None


def test_no_new_clips_once_the_space_limit_is_reached(client, app, session_factory, media):
    app.state.settings.clips_max_total_gb = 0.0
    assert request_clip(client, make_moment(session_factory, media)).status_code == 409


def test_ready_clip_can_be_played_and_downloaded(client, session_factory, media):
    cid = ready_clip(client, session_factory, media)
    c = client.get("/api/clips").json()[0]
    assert c["has_video"] is True and c["status"] == "READY_FOR_REVIEW" and c["duration_seconds"] == 55.0
    r = client.get(f"/api/clips/{cid}/video")
    assert r.status_code == 200 and r.content == b"clip" and r.headers["content-type"] == "video/mp4"
    assert "ana" in r.headers["content-disposition"]


def test_video_outside_the_media_folder_is_never_served(client, session_factory, media, tmp_path):
    cid = ready_clip(client, session_factory, media)
    secret = tmp_path / "secret.mp4"
    secret.write_bytes(b"x")
    with session_factory() as s:
        s.get(Clip, __import__("uuid").UUID(cid)).video_path = str(secret)
        s.commit()
    assert client.get(f"/api/clips/{cid}/video").status_code == 404


def test_review_approves_rejects_and_undoes(client, session_factory, media):
    cid = ready_clip(client, session_factory, media)
    for status in ("APPROVED", "REJECTED", "READY_FOR_REVIEW"):
        r = client.patch(f"/api/clips/{cid}", json={"status": status})
        assert r.status_code == 200 and r.json()["status"] == status
    assert r.json()["reviewed_at"] is None
    assert client.patch(f"/api/clips/{cid}", json={"status": "PUBLISHED"}).status_code == 422
    with session_factory() as s:
        assert s.scalars(select(AuditLog).where(AuditLog.action == "clip.reviewed")).first() is not None


def test_unfinished_clip_cannot_be_approved(client, session_factory, media):
    cid = request_clip(client, make_moment(session_factory, media)).json()["id"]
    assert client.patch(f"/api/clips/{cid}", json={"status": "APPROVED"}).status_code == 409


def test_clip_cannot_be_approved_after_permission_is_withdrawn(client, session_factory, media):
    cid = ready_clip(client, session_factory, media)
    with session_factory() as s:
        s.scalars(select(Streamer)).one().permission_status = "DENIED"
        s.commit()
    assert client.patch(f"/api/clips/{cid}", json={"status": "APPROVED"}).status_code == 403
    assert client.patch(f"/api/clips/{cid}", json={"status": "REJECTED"}).status_code == 200


def test_deleting_a_clip_removes_its_file_and_allows_a_new_one(client, session_factory, media):
    moment = make_moment(session_factory, media)
    cid = request_clip(client, moment).json()["id"]
    assert client.delete(f"/api/clips/{cid}").status_code == 204  # still queued: nothing to wait for
    cid = request_clip(client, moment).json()["id"]
    run(worker_for(session_factory, media, fake_render()).tick(NOW))
    path = media / "clips" / f"{cid}.mp4"
    assert path.is_file()
    assert client.delete(f"/api/clips/{cid}").status_code == 204
    assert not path.exists() and client.get("/api/clips").json() == []
    assert client.get("/api/moments").json()[0]["clip_id"] is None
    assert request_clip(client, moment).status_code == 201


def test_clip_being_rendered_cannot_be_deleted(client, session_factory, media):
    cid = request_clip(client, make_moment(session_factory, media)).json()["id"]
    with session_factory() as s:
        s.scalars(select(Clip)).one().status = "PROCESSING"
        s.commit()
    assert client.delete(f"/api/clips/{cid}").status_code == 409


def test_deleting_a_streamer_removes_their_clip_files(client, session_factory, media):
    cid = ready_clip(client, session_factory, media)
    sid = client.get("/api/clips").json()[0]["streamer_id"]
    assert client.delete(f"/api/streamers/{sid}").status_code == 204
    assert not (media / "clips" / f"{cid}.mp4").exists()
    assert client.get("/api/clips").json() == []


def test_list_filters_and_sorts(client, session_factory, media):
    low = request_clip(client, make_moment(session_factory, media, engagement=0.5, at=NOW)).json()
    high = request_clip(client, make_moment(session_factory, media, username="bia", engagement=0.9,
                                            at=NOW - timedelta(days=2))).json()
    ids = lambda q="": [c["id"] for c in client.get(f"/api/clips{q}").json()]
    assert ids("?sort=engagement") == [high["id"], low["id"]]
    assert ids(f"?streamer_id={high['streamer_id']}") == [high["id"]]
    assert ids("?platform=youtube") == []
    assert set(ids("?status=DETECTED")) == {low["id"], high["id"]} and ids("?status=APPROVED") == []
    since = (NOW - timedelta(days=1)).isoformat().replace("+00:00", "Z")
    until = (NOW - timedelta(days=1)).isoformat().replace("+00:00", "Z")
    assert ids(f"?date_from={since}") == [low["id"]]
    assert ids(f"?date_to={until}") == [high["id"]]


def test_health_and_alerts_show_when_queued_clips_have_no_worker(client, session_factory, media):
    request_clip(client, make_moment(session_factory, media))
    health = client.get("/api/system/health").json()["clips"]
    assert health["running"] is False and health["queued"] == 1
    assert "clips_stopped" in [a["kind"] for a in client.get("/api/system/alerts").json()]

    run(worker_for(session_factory, media, fake_render()).tick(datetime.now(timezone.utc)))
    health = client.get("/api/system/health").json()["clips"]
    assert health["running"] is True and health["queued"] == 0 and health["ready"] == 1 and health["bytes"] == 4
    assert "clips_stopped" not in [a["kind"] for a in client.get("/api/system/alerts").json()]


# ------------------------------------------------------------------ discord
class FakeNotifier:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    async def clip_ready(self, **kw):
        self.sent.append(kw)
        if self.fail:
            raise RuntimeError("discord down")
        return True


def test_finished_clip_is_announced_with_a_link_to_the_clips_page(session_factory, tmp_path):
    from app.clips.worker import ClipWorker

    queued_clip(session_factory, tmp_path)
    notifier = FakeNotifier()
    w = ClipWorker(session_factory, media_root=tmp_path, render=fake_render(), notifier=notifier,
                   dashboard_url="http://clipper.local/")
    run(w.tick(NOW))
    assert notifier.sent == [{"streamer_name": "ana", "platform": "twitch", "engagement": 0.6,
                              "duration_seconds": 55.0, "category": "Grand Theft Auto VI",
                              "link": "http://clipper.local/clips"}]


def test_failed_clip_is_not_announced_and_discord_trouble_changes_nothing(session_factory, tmp_path):
    from app.clips.worker import ClipWorker

    def broken(source, out, job=None):
        raise RuntimeError("boom")

    bad = queued_clip(session_factory, tmp_path, at=NOW - timedelta(minutes=1))
    good = queued_clip(session_factory, tmp_path, at=NOW)
    notifier = FakeNotifier(fail=True)
    run(ClipWorker(session_factory, media_root=tmp_path, render=broken, notifier=notifier).tick(NOW))
    assert notifier.sent == []
    run(ClipWorker(session_factory, media_root=tmp_path, render=fake_render(), notifier=notifier).tick(NOW))
    assert len(notifier.sent) == 1
    with session_factory() as s:
        assert s.get(Clip, bad).status == "FAILED" and s.get(Clip, good).status == "READY_FOR_REVIEW"


def test_notifier_sends_clips_only_to_their_own_channel():
    import httpx

    from app.services.notifier import DiscordNotifier

    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(204)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    kw = dict(streamer_name="ana", platform="twitch", engagement=0.6, duration_seconds=55.0, category=None,
              link="http://x/clips")
    assert run(DiscordNotifier("https://d/general", client=client).clip_ready(**kw)) is False
    assert seen == []
    n = DiscordNotifier("https://d/general", client=client, clips_url="https://d/clips")
    assert n.channels["clips"] is True
    assert run(n.clip_ready(**kw)) is True
    assert seen == ["https://d/clips"]
    assert run(n.test_channels("http://x"))["clips"] is True
