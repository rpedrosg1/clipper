"""Choices in the clip editor: cut on sentences or keep the whole moment, height of the title, Split Screen first."""

import uuid

import pytest
from PIL import Image

from app.clips.render import ClipJob, make_clip
from app.clips.subtitles import Transcript, Word
from app.clips.textlayer import Fonts, draw_title
from app.clips.worker import chosen_cut
from app.models import Clip
from tests.test_clip_subtitles import media  # noqa: F401
from tests.test_clips import make_moment, request_clip
from tests.test_cut import CFG, cut_clip, eight_seconds, gameplay_clip, needs_ffmpeg, run_worker, with_cues


# ---------------------------------------------------------------- cut on sentences, or not
@needs_ffmpeg
def test_without_the_automatic_cut_the_whole_moment_is_kept_but_the_cut_is_still_suggested(tmp_path):
    words = [Word("fim.", 0.0, 0.4), Word("Agora", 1.2, 1.6), Word("vai", 1.7, 2.0), Word("UAU!", 7.0, 7.5)]
    result = make_clip(eight_seconds(tmp_path), tmp_path / "c.mp4", CFG, lambda p: Transcript("pt", words),
                       ClipJob(peak_seconds=7.0, auto_cut=False))
    assert result.duration_seconds == pytest.approx(8.0, abs=0.15)
    assert result.cut is not None and result.cut[0] > 0  # kept, so turning it on needs no new transcription
    assert result.cues[0]["text"].startswith("fim") and result.cues[0]["start"] == 0.0


def test_the_automatic_cut_is_used_only_when_on():
    assert chosen_cut({"cut_auto": [1.0, 50.0]}) == (1.0, 50.0)
    assert chosen_cut({"cut_auto": [1.0, 50.0], "auto_cut": False}) is None
    assert chosen_cut({"cut_auto": [1.0, 50.0], "cut": [3.0, 40.0], "auto_cut": False}) == (3.0, 40.0)


def test_worker_tells_the_renderer_whether_to_cut(session_factory, tmp_path):
    with_cues(session_factory, gameplay_clip(session_factory, tmp_path, {"cut_auto": [1.0, 50.0], "auto_cut": False}))
    job = run_worker(session_factory, tmp_path)
    assert job.cut is None and job.auto_cut is False


def test_turning_the_automatic_cut_off_moves_the_subtitles_back(client, session_factory, media):  # noqa: F811
    cid = cut_clip(client, session_factory, media)  # automatic cut starts at 1 s; cues at 0 and 3 s of the clip
    r = client.patch(f"/api/clips/{cid}", json={"auto_cut": False}).json()
    assert r["auto_cut"] is False
    assert [(x["text"], x["start"]) for x in r["subtitles"]] == [("a", 1.0), ("b", 4.0)]
    r = client.patch(f"/api/clips/{cid}", json={"auto_cut": True}).json()
    assert r["auto_cut"] is True and r["subtitles"][0]["start"] == 0.0


def test_the_choice_is_made_when_asking_for_the_clip(client, session_factory, media):  # noqa: F811
    moment = make_moment(session_factory, media)
    c = client.post(f"/api/moments/{moment}/clip", json={"auto_cut": False}).json()
    assert c["auto_cut"] is False
    assert request_clip(client, make_moment(session_factory, media)).json()["auto_cut"] is True


# ---------------------------------------------------------------- height of the title
def canvas():
    return Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))


def test_a_chosen_title_height_centres_the_title_there():
    image = canvas()
    draw_title(image, "Título", 586, Fonts(), middle=1200)
    top, bottom = image.getchannel("A").getbbox()[1::2]
    assert top < 1200 < bottom and abs((top + bottom) / 2 - 1200) < 40


def test_worker_gives_the_renderer_the_title_height(session_factory, tmp_path):
    with_cues(session_factory, gameplay_clip(session_factory, tmp_path, {"title_y": 0.6}))
    assert run_worker(session_factory, tmp_path).title_y == 0.6


def test_title_height_is_saved_and_can_go_back_to_automatic(client, session_factory, media):  # noqa: F811
    cid = cut_clip(client, session_factory, media)
    assert client.patch(f"/api/clips/{cid}", json={"title_y": 0.3}).json()["title_y"] == 0.3
    with session_factory() as s:
        assert s.get(Clip, uuid.UUID(cid)).template_options["title_y"] == 0.3
    assert client.patch(f"/api/clips/{cid}", json={"title_y": None}).json()["title_y"] is None
    assert client.patch(f"/api/clips/{cid}", json={"title_y": 0.99}).status_code == 422


# ---------------------------------------------------------------- Split Screen first
def test_split_screen_is_the_default_format(client, session_factory, media):  # noqa: F811
    assert request_clip(client, make_moment(session_factory, media)).json()["template"] == "split"
