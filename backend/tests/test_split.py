"""Split Screen (M4): the facecam on top, the game below, with an adjustable share of the height."""

import shutil
import subprocess

import pytest
from PIL import Image

from app.clips.render import RenderConfig, render_vertical
from app.clips.subtitles import Cue
from app.clips.templates import DEFAULT_SPLIT, split_heights, subtitle_middle, text_positions
from app.clips.textlayer import Fonts, draw_subtitle
from tests.test_clip_subtitles import media, split_source  # noqa: F401
from tests.test_clips import make_moment, request_clip
from tests.test_gameplay import CAM, gameplay_clip, run_worker

CFG = RenderConfig(preset="ultrafast")
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


def test_the_camera_takes_about_a_third_by_default():
    assert DEFAULT_SPLIT == 0.35
    cam, game = split_heights(DEFAULT_SPLIT)
    assert (cam, game) == (672, 1248) and cam + game == 1920


def test_heights_are_even_and_follow_the_chosen_share():
    for share in (0.25, 0.4, 0.5):
        cam, game = split_heights(share)
        assert cam % 2 == 0 and cam + game == 1920 and abs(cam - 1920 * share) <= 2


def test_subtitles_sit_on_the_seam_and_the_title_goes_to_the_top():
    assert subtitle_middle("split", split=0.35, has_cam=True) == 672
    _, title = text_positions("split", 1920, 1080, split=0.35)
    assert title == 420  # the lowest the title starts in the other formats, below the apps' top bar


def test_a_chosen_height_wins_over_the_automatic_one():
    assert subtitle_middle("split", split=0.35, has_cam=True, chosen=0.8) == 1536
    assert subtitle_middle("classic", chosen=0.25) == 480
    assert subtitle_middle("classic") is None  # automatic: right below the picture, as before
    assert subtitle_middle("split", split=0.35, has_cam=False) is None  # rendered as Full Screen


def test_a_subtitle_can_be_centred_on_a_line():
    from PIL import Image

    image = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    draw_subtitle(image, Cue(0, 1, "olá mundo"), 0, Fonts(), middle=700)
    top, bottom = image.getbbox()[1], image.getbbox()[3]
    assert abs((top + bottom) / 2 - 700) < 12


def frame(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-frames:v", "1", "-f", "rawvideo",
                          "-pix_fmt", "rgb24", "-"], check=True, capture_output=True).stdout
    return Image.frombytes("RGB", (1080, 1920), raw)


@needs_ffmpeg
def test_facecam_on_top_and_game_below(tmp_path):
    out = tmp_path / "c.mp4"
    # facecam box in the red half; the game shows the blue side
    render_vertical(split_source(tmp_path), out, CFG, template="split", crop_x=1.0, cam=CAM, split=0.4)
    image = frame(out)
    cam, _ = split_heights(0.4)
    r, _, b = image.getpixel((540, cam // 2))
    assert r > 180 and b < 80
    r, _, b = image.getpixel((540, cam + 300))
    assert b > 180 and r < 80


@needs_ffmpeg
def test_split_without_a_facecam_is_full_screen(tmp_path):
    out = tmp_path / "c.mp4"
    render_vertical(split_source(tmp_path), out, CFG, template="split", crop_x=1.0, cam=None)
    r, _, b = frame(out).getpixel((540, 200))
    assert b > 180 and r < 80


def test_worker_gives_the_renderer_the_box_and_the_share(session_factory, tmp_path):
    from app.models import Clip

    cid = gameplay_clip(session_factory, tmp_path, {"facecam": CAM, "facecam_source": "clip", "split": 0.3})
    with session_factory() as s:
        s.get(Clip, cid).template = "split"
        s.commit()
    job = run_worker(session_factory, tmp_path)
    assert (job.template, job.cam, job.split) == ("split", CAM, 0.3)


def test_split_has_subtitles_unless_switched_off(client, session_factory, media):  # noqa: F811
    c = client.post(f"/api/moments/{make_moment(session_factory, media)}/clip", json={"template": "split"}).json()
    assert (c["template"], c["subtitles_enabled"], c["split"], c["subtitle_y"]) == ("split", True, 0.35, None)
    body = {"template": "split", "subtitles_enabled": False, "split": 0.45}
    c = client.post(f"/api/moments/{make_moment(session_factory, media)}/clip", json=body).json()
    assert (c["subtitles_enabled"], c["split"]) == (False, 0.45)


def test_subtitle_height_is_chosen_and_reset_in_the_editor(client, session_factory, media):  # noqa: F811
    cid = request_clip(client, make_moment(session_factory, media)).json()["id"]
    assert client.patch(f"/api/clips/{cid}", json={"subtitle_y": 0.3}).json()["subtitle_y"] == 0.3
    assert client.patch(f"/api/clips/{cid}", json={"title": "x"}).json()["subtitle_y"] == 0.3  # untouched
    assert client.patch(f"/api/clips/{cid}", json={"subtitle_y": None}).json()["subtitle_y"] is None  # automatic
    for bad in (0.05, 0.95):
        assert client.patch(f"/api/clips/{cid}", json={"subtitle_y": bad}).status_code == 422


def test_worker_gives_the_renderer_the_subtitle_height(session_factory, tmp_path):
    gameplay_clip(session_factory, tmp_path, {"subtitle_y": 0.6})
    assert run_worker(session_factory, tmp_path).subtitle_y == 0.6


def test_share_can_be_changed_in_the_editor_within_limits(client, session_factory, media):  # noqa: F811
    cid = request_clip(client, make_moment(session_factory, media)).json()["id"]
    assert client.patch(f"/api/clips/{cid}", json={"template": "split", "split": 0.5}).json()["split"] == 0.5
    for bad in (0.2, 0.55):
        assert client.patch(f"/api/clips/{cid}", json={"split": bad}).status_code == 422
