"""Clip formats (M1): chosen per clip before generating; Classic stays exactly as it was."""

import asyncio
import shutil
import subprocess
import uuid
from datetime import datetime, timezone

import pytest
from PIL import Image

from app.clips.render import ClipJob, RenderConfig, make_clip, render_vertical
from app.clips.subtitles import Transcript, Word
from app.clips.templates import template_filter, text_positions, vertical_filter
from app.models import Clip
from tests.test_clip_subtitles import media, source, split_source  # noqa: F401
from tests.test_clips import fake_render, make_moment, queued_clip, ready_clip, request_clip, worker_for

NOW = datetime(2026, 11, 19, 12, 0, tzinfo=timezone.utc)
CFG = RenderConfig(preset="ultrafast")
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


def frame(path, at=0.5):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(at), "-i", str(path), "-frames:v", "1", "-f", "rawvideo",
                          "-pix_fmt", "rgb24", "-"], check=True, capture_output=True).stdout
    return Image.frombytes("RGB", (1080, 1920), raw)


def test_classic_is_exactly_the_previous_format():
    assert template_filter("classic", 1080, 1920, True, 20, 30, 0.5) == vertical_filter(1080, 1920, True, 20, 30)


def test_text_goes_where_each_format_has_room():
    assert text_positions("classic", 1920, 1080) == (1334, 586)
    assert text_positions("fullscreen", 1920, 1080) == (1440, 420)


@needs_ffmpeg
@pytest.mark.parametrize("crop_x, red", [(0.0, True), (1.0, False)])
def test_full_screen_fills_the_video_and_follows_the_chosen_side(tmp_path, crop_x, red):
    out = tmp_path / "c.mp4"
    render_vertical(split_source(tmp_path), out, CFG, template="fullscreen", crop_x=crop_x)
    r, _, b = frame(out).getpixel((540, 100))  # no blurred background: the picture reaches the top
    assert (r > 180 and b < 80) if red else (b > 180 and r < 80)


@needs_ffmpeg
def test_full_screen_accepts_a_source_narrower_than_the_clip(tmp_path):
    src = tmp_path / "tall.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=green:size=300x900:rate=30:duration=1",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(src)], check=True)
    assert render_vertical(src, tmp_path / "c.mp4", CFG, template="fullscreen").height == 1920


def bright_band(path):
    return sum(1 for v in frame(path, 1).crop((0, 1320, 1080, 1520)).convert("L").get_flattened_data() if v > 230)


@needs_ffmpeg
def test_subtitles_off_leaves_them_out_of_the_video_but_keeps_the_text(tmp_path):
    cues = [{"start": 0, "end": 2, "text": "olá mundo"}]
    src = source(tmp_path)
    shown, hidden = tmp_path / "s.mp4", tmp_path / "h.mp4"
    make_clip(src, shown, CFG, None, ClipJob(cues=cues))
    result = make_clip(src, hidden, CFG, None, ClipJob(cues=cues, show_subtitles=False))
    assert bright_band(shown) > bright_band(hidden) + 200 and result.cues == cues


@needs_ffmpeg
def test_speech_is_still_transcribed_when_subtitles_start_off(tmp_path):
    words = [Word("olá", 0.1, 0.5)]
    result = make_clip(source(tmp_path), tmp_path / "c.mp4", CFG, lambda p: Transcript("pt", words),
                       ClipJob(show_subtitles=False))
    assert result.cues[0]["text"] == "olá"


def test_worker_gives_the_renderer_the_format_of_the_clip(session_factory, tmp_path):
    cid = queued_clip(session_factory, tmp_path)
    with session_factory() as s:
        c = s.get(Clip, cid)
        c.template, c.subtitles_enabled, c.template_options = "fullscreen", False, {"crop_x": 0.2}
        s.commit()
    jobs = []
    ok = fake_render()

    def render(path, out, job=None):
        jobs.append(job)
        return ok(path, out)

    asyncio.run(worker_for(session_factory, tmp_path, render).tick(NOW))
    assert (jobs[0].template, jobs[0].show_subtitles, jobs[0].crop_x) == ("fullscreen", False, 0.2)


# ---------------------------------------------------------------------- api
def test_a_clip_is_split_screen_with_subtitles_unless_chosen_otherwise(client, session_factory, media):  # noqa: F811
    c = request_clip(client, make_moment(session_factory, media)).json()
    assert (c["template"], c["subtitles_enabled"], c["crop_x"]) == ("split", True, 0.5)


def test_the_format_is_chosen_when_asking_for_the_clip(client, session_factory, media):  # noqa: F811
    moment = make_moment(session_factory, media)
    body = {"template": "fullscreen", "subtitles_enabled": False, "crop_x": 0.25}
    c = client.post(f"/api/moments/{moment}/clip", json=body).json()
    assert (c["template"], c["subtitles_enabled"], c["crop_x"]) == ("fullscreen", False, 0.25)


@pytest.mark.parametrize("body", [{"template": "nope"}, {"crop_x": 1.5}, {"crop_x": -0.1}])
def test_invalid_formats_are_refused(client, session_factory, media, body):  # noqa: F811
    assert client.post(f"/api/moments/{make_moment(session_factory, media)}/clip", json=body).status_code == 422


def test_asking_again_does_not_change_an_existing_clip(client, session_factory, media):  # noqa: F811
    moment = make_moment(session_factory, media)
    request_clip(client, moment)
    assert client.post(f"/api/moments/{moment}/clip", json={"template": "fullscreen"}).json()["template"] == "split"


def test_the_format_can_be_changed_in_the_editor(client, session_factory, media):  # noqa: F811
    cid = ready_clip(client, session_factory, media)
    c = client.patch(f"/api/clips/{cid}", json={"template": "fullscreen", "subtitles_enabled": False, "crop_x": 0.8}).json()
    assert (c["template"], c["subtitles_enabled"], c["crop_x"]) == ("fullscreen", False, 0.8)
    assert client.patch(f"/api/clips/{cid}", json={"template": "nope"}).status_code == 422
    with session_factory() as s:
        assert s.get(Clip, uuid.UUID(cid)).template_options == {"crop_x": 0.8, "fill": 1.0, "auto_cut": True, "split": 0.35}


@needs_ffmpeg
def test_format_preview_for_a_moment_and_for_a_clip(client, session_factory, media, tmp_path):  # noqa: F811
    from sqlalchemy import select

    from app.models import DetectedEvent

    moment = make_moment(session_factory, media)
    cid = ready_clip_for(client, session_factory, media, moment)
    with session_factory() as s:
        shutil.copy(split_source(tmp_path), s.scalars(select(DetectedEvent)).one().footage_path)
    for url in (f"/api/moments/{moment}/preview?template=fullscreen&crop_x=0&at=0.2",
                f"/api/clips/{cid}/background-preview?template=fullscreen&crop_x=1&at=0.2"):
        r = client.get(url)
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert client.get(f"/api/moments/{moment}/preview?template=nope").status_code == 422


def ready_clip_for(client, session_factory, media, moment):  # noqa: F811
    cid = request_clip(client, moment).json()["id"]
    asyncio.run(worker_for(session_factory, media, fake_render()).tick(NOW))
    return cid


# ------------------------------------------- Full Screen size: from the whole picture up to filling the screen
@needs_ffmpeg
def test_full_screen_can_shrink_to_show_the_whole_picture(tmp_path):
    out = tmp_path / "c.mp4"
    render_vertical(split_source(tmp_path), out, CFG, template="fullscreen", crop_x=0.5, fill=0.0)
    image = frame(out)
    assert image.getpixel((60, 960))[0] > 180 and image.getpixel((1020, 960))[2] > 180  # both halves visible
    r, _, b = image.getpixel((540, 100))
    assert not (r > 180 and b < 80) and not (b > 180 and r < 80)  # above the picture: the blurred background


def test_full_screen_text_follows_the_size_of_the_picture():
    assert text_positions("fullscreen", 1920, 1080, fill=0.0) == text_positions("classic", 1920, 1080)
    assert text_positions("fullscreen", 1920, 1080, fill=1.0) == (1440, 420)


def test_filling_the_screen_is_the_default_and_the_size_is_kept(client, session_factory, media):  # noqa: F811
    moment = make_moment(session_factory, media)
    c = client.post(f"/api/moments/{moment}/clip", json={"template": "fullscreen"}).json()
    assert c["fill"] == 1.0
    cid = c["id"]
    assert client.patch(f"/api/clips/{cid}", json={"fill": 0.4}).json()["fill"] == 0.4
    assert client.patch(f"/api/clips/{cid}", json={"fill": 1.2}).status_code == 422


def test_worker_gives_the_renderer_the_size_of_the_picture(session_factory, tmp_path):
    cid = queued_clip(session_factory, tmp_path)
    with session_factory() as s:
        c = s.get(Clip, cid)
        c.template, c.template_options = "fullscreen", {"crop_x": 0.2, "fill": 0.3}
        s.commit()
    jobs = []
    ok = fake_render()

    def render(path, out, job=None):
        jobs.append(job)
        return ok(path, out)

    asyncio.run(worker_for(session_factory, tmp_path, render).tick(NOW))
    assert jobs[0].fill == 0.3
