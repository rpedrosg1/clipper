"""Gameplay Focus (M3): the game large, the facecam in a small window that text never covers."""

import asyncio
import shutil
import subprocess
import uuid
from datetime import datetime, timezone

import pytest
from PIL import Image

from app.clips.facecam import Box, Detection, chosen_box, detection_dict
from app.clips.render import ClipJob, RenderConfig, render_vertical
from app.clips.templates import BORDER, INSET, TEXT_GAP, cam_window, text_positions
from app.models import Clip, DetectedEvent, Streamer
from tests.test_clip_subtitles import media, split_source  # noqa: F401
from tests.test_clips import fake_render, make_moment, queued_clip, request_clip, worker_for

NOW = datetime(2026, 11, 19, 12, 0, tzinfo=timezone.utc)
CFG = RenderConfig(preset="ultrafast")
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
CAM = {"x": 0.05, "y": 0.1, "w": 0.2, "h": 0.2}  # a 16:9 box on a 16:9 stream


# ---------------------------------------------------------------- where the window goes
def test_window_keeps_the_shape_of_the_facecam_and_the_chosen_width():
    x, y, w, h = cam_window("top-right", 0.35, CAM, 1920, 1080, fill=0.0)
    assert w == 378 and h == 212  # even sizes, same 16:9 shape as the box
    assert x == 1080 - INSET - w - 2 * BORDER


def test_window_sits_inside_the_picture_when_there_is_room_for_the_text_outside_it():
    picture_top = (1920 - 606) // 2  # ffmpeg makes the picture 606 px tall (even, rounded down)
    _, y, _, _ = cam_window("top-left", 0.35, CAM, 1920, 1080, fill=0.0)
    assert y == picture_top + INSET
    _, y, _, h = cam_window("bottom-left", 0.35, CAM, 1920, 1080, fill=0.0)
    assert y + h + 2 * BORDER == 1920 - picture_top - INSET


def test_window_moves_away_from_the_title_and_the_subtitles_when_the_picture_fills_the_screen():
    subtitles, title = text_positions("gameplay", 1920, 1080, fill=1.0)
    _, y, _, _ = cam_window("top-right", 0.35, CAM, 1920, 1080, fill=1.0)
    assert y >= title + TEXT_GAP
    _, y, _, h = cam_window("bottom-right", 0.35, CAM, 1920, 1080, fill=1.0)
    assert y + h + 2 * BORDER <= subtitles - TEXT_GAP


def test_a_tall_facecam_box_is_limited_in_height():
    _, _, w, h = cam_window("top-left", 0.5, {"x": 0, "y": 0, "w": 0.1, "h": 0.9}, 1920, 1080, fill=1.0)
    assert h <= 1920 * 0.4 and w % 2 == 0 and h % 2 == 0


def test_text_goes_where_it_goes_in_full_screen():
    for fill in (0.0, 0.5, 1.0):
        assert text_positions("gameplay", 1920, 1080, fill=fill) == text_positions("fullscreen", 1920, 1080, fill=fill)


# ---------------------------------------------------------------- render
def frame(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-frames:v", "1", "-f", "rawvideo",
                          "-pix_fmt", "rgb24", "-"], check=True, capture_output=True).stdout
    return Image.frombytes("RGB", (1080, 1920), raw)


@needs_ffmpeg
def test_the_facecam_window_shows_the_box_over_the_game(tmp_path):
    out = tmp_path / "c.mp4"
    # game: the right (blue) side; facecam box: inside the left (red) half
    render_vertical(split_source(tmp_path), out, CFG, template="gameplay", crop_x=1.0, cam=CAM,
                    cam_corner="top-left", cam_size=0.35)
    image = frame(out)
    x, y, w, h = cam_window("top-left", 0.35, CAM, 640, 180, fill=1.0)
    r, _, b = image.getpixel((x + BORDER + w // 2, y + BORDER + h // 2))
    assert r > 180 and b < 80  # the window: red
    r, _, b = image.getpixel((x + BORDER // 2, y + BORDER // 2))
    assert min(r, b) > 200  # white border
    r, _, b = image.getpixel((540, 1700))
    assert b > 180 and r < 80  # the game around it: blue


@needs_ffmpeg
def test_without_a_facecam_it_is_simply_full_screen(tmp_path):
    out = tmp_path / "c.mp4"
    render_vertical(split_source(tmp_path), out, CFG, template="gameplay", crop_x=1.0, cam=None)
    r, _, b = frame(out).getpixel((200, 600))
    assert b > 180 and r < 80


# ---------------------------------------------------------------- which facecam box
def test_the_box_set_in_the_clip_wins_then_the_streamer_then_the_cached_detection():
    streamer = {"x": 0.7, "y": 0.7, "w": 0.2, "h": 0.2}
    auto = {"box": CAM, "kind": "overlay", "found": 9, "total": 12}
    assert chosen_box({"facecam": CAM, "facecam_source": "clip"}, streamer) == (CAM, "clip")
    assert chosen_box({"facecam": None, "facecam_source": "none"}, streamer) == (None, "none")
    assert chosen_box({"facecam_auto": auto}, streamer) == (streamer, "streamer")
    assert chosen_box({"facecam_auto": auto}, None) == (CAM, "auto")
    assert chosen_box({}, None) == (None, "unknown")


def gameplay_clip(session_factory, media, options=None, streamer_box=None):  # noqa: F811
    cid = queued_clip(session_factory, media)
    with session_factory() as s:
        c = s.get(Clip, cid)
        c.template = "gameplay"
        c.template_options = {"crop_x": 0.3, "cam_corner": "bottom-left", "cam_size": 0.4, **(options or {})}
        s.get(Streamer, c.streamer_id).facecam_box = streamer_box
        s.commit()
    return cid


def run_worker(session_factory, media, detect=None):  # noqa: F811
    jobs = []
    ok = fake_render()

    def render(path, out, job=None):
        jobs.append(job)
        return ok(path, out)

    worker = worker_for(session_factory, media, render)
    worker._detect = detect
    asyncio.run(worker.tick(NOW))
    return jobs[0]


def test_worker_gives_the_renderer_the_window_and_the_box(session_factory, tmp_path):
    gameplay_clip(session_factory, tmp_path, {"facecam": CAM, "facecam_source": "clip"})
    job = run_worker(session_factory, tmp_path)
    assert (job.template, job.cam, job.cam_corner, job.cam_size) == ("gameplay", CAM, "bottom-left", 0.4)


def test_worker_looks_for_the_facecam_once_when_nothing_is_known(session_factory, tmp_path):
    cid = gameplay_clip(session_factory, tmp_path)
    calls = []

    def detect(path):
        calls.append(path)
        return Detection(Box(**CAM), "overlay", 10, 12)

    assert run_worker(session_factory, tmp_path, detect).cam == CAM and len(calls) == 1
    with session_factory() as s:
        assert s.get(Clip, cid).template_options["facecam_auto"]["box"] == CAM  # kept for the editor


def test_worker_renders_without_a_window_when_the_clip_has_no_facecam(session_factory, tmp_path):
    gameplay_clip(session_factory, tmp_path, {"facecam": None, "facecam_source": "none"}, streamer_box=CAM)
    assert run_worker(session_factory, tmp_path).cam is None


def test_other_formats_never_look_for_a_facecam(session_factory, tmp_path):
    queued_clip(session_factory, tmp_path)
    assert run_worker(session_factory, tmp_path, detect=lambda p: pytest.fail("not needed")).cam is None


# ---------------------------------------------------------------- api
def test_gameplay_is_chosen_with_its_window_when_asking_for_the_clip(client, session_factory, media):  # noqa: F811
    moment = make_moment(session_factory, media)
    body = {"template": "gameplay", "cam_corner": "bottom-right", "cam_size": 0.3}
    c = client.post(f"/api/moments/{moment}/clip", json=body).json()
    assert (c["template"], c["cam_corner"], c["cam_size"]) == ("gameplay", "bottom-right", 0.3)


def test_window_defaults_and_editor_changes(client, session_factory, media):  # noqa: F811
    c = request_clip(client, make_moment(session_factory, media)).json()
    assert (c["cam_corner"], c["cam_size"]) == ("top-right", 0.35)
    c = client.patch(f"/api/clips/{c['id']}", json={"template": "gameplay", "cam_corner": "top-left", "cam_size": 0.5}).json()
    assert (c["template"], c["cam_corner"], c["cam_size"]) == ("gameplay", "top-left", 0.5)
    with session_factory() as s:
        assert s.get(Clip, uuid.UUID(c["id"])).template_options["cam_corner"] == "top-left"


@pytest.mark.parametrize("body", [{"cam_corner": "middle"}, {"cam_size": 0.1}, {"cam_size": 0.6}])
def test_invalid_windows_are_refused(client, session_factory, media, body):  # noqa: F811
    assert client.post(f"/api/moments/{make_moment(session_factory, media)}/clip", json=body).status_code == 422


def test_a_moment_tells_which_facecam_box_a_clip_would_use(client, session_factory, media):  # noqa: F811
    moment = make_moment(session_factory, media)
    with session_factory() as s:
        s.get(Streamer, s.get(DetectedEvent, moment).streamer_id).facecam_box = CAM
        s.commit()
    r = client.get(f"/api/moments/{moment}/facecam").json()
    assert (r["box"], r["source"]) == (CAM, "streamer")


def test_a_detection_can_be_sent_as_json_even_with_numpy_numbers():
    import json

    import numpy as np

    found = Detection(Box(*(np.float32(v) for v in (0.1, 0.2, 0.3, 0.4))), "overlay", np.int64(9), 12)
    assert json.loads(json.dumps(detection_dict(found)))["box"]["w"] == pytest.approx(0.3)
