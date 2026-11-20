"""Subtitle styles and automatic word highlight (M5): ready-made looks, always editable afterwards."""

import pytest
from PIL import Image

from app.clips.subtitles import Cue
from app.clips.suggestions import highlight_words
from app.clips.textlayer import SUBTITLE_STYLES, Fonts, draw_subtitle
from tests.test_clip_subtitles import media  # noqa: F401
from tests.test_clips import make_moment, request_clip
from tests.test_gameplay import gameplay_clip, run_worker


# ---------------------------------------------------------------- highlight
def picked(text, **kw):
    styles = highlight_words([{"text": text}], **kw)[0]
    return [text.split()[s["word"]] for s in styles]


def test_one_strong_word_per_subtitle_is_highlighted():
    assert picked("isto foi completamente absurdo") == ["completamente"]


def test_numbers_and_shouted_words_come_first():
    assert picked("ganhei 500 euros hoje") == ["500"]
    assert picked("ele caiu outra vez BRUTAL") == ["BRUTAL"]
    assert picked("não acredito nisto!") == ["nisto!"]


def test_common_and_short_words_are_never_highlighted():
    assert picked("eu não sei") == []
    assert picked("porque sempre assim") == []


def test_highlight_uses_the_chosen_colour_and_bold():
    styles = highlight_words([{"text": "completamente absurdo"}], color="green")[0]
    assert styles == [{"word": 0, "color": "green", "bold": True}]


def test_words_already_styled_by_hand_are_kept():
    mine = [{"word": 1, "color": "red"}]
    assert highlight_words([{"text": "isto foi espetacular", "styles": mine}])[0] == mine


def test_long_subtitles_get_two_highlights():
    assert len(highlight_words([{"text": "o carro voou pela estrada inteira fora do mapa"}])[0]) == 2


# ---------------------------------------------------------------- styles
def bbox_pixels(style):
    image = Image.new("RGBA", (1080, 400), (0, 0, 0, 0))
    draw_subtitle(image, Cue(0, 1, "olá mundo"), 100, Fonts(), style=style)
    return image


def test_every_style_draws_the_text():
    for style in SUBTITLE_STYLES:
        assert bbox_pixels(style).getbbox() is not None, style


def test_the_box_style_draws_a_dark_box_behind_the_text():
    image = bbox_pixels("box")
    left, top, right, bottom = image.getbbox()
    r, g, b, a = image.getpixel((left + 4, (top + bottom) // 2))  # inside the box, left of the letters
    assert a > 120 and max(r, g, b) < 60


def test_yellow_style_writes_in_yellow():
    image = bbox_pixels("yellow").convert("RGB")
    colours = image.getcolors(1080 * 400)
    assert any(r > 220 and g > 200 and b < 60 for _, (r, g, b) in colours)


def test_bold_style_writes_in_capitals_and_wider():
    assert bbox_pixels("bold").getbbox()[2] - bbox_pixels("bold").getbbox()[0] > \
        bbox_pixels("classic").getbbox()[2] - bbox_pixels("classic").getbbox()[0]


# ---------------------------------------------------------------- api and worker
def test_style_is_classic_by_default_and_changed_in_the_editor(client, session_factory, media):  # noqa: F811
    c = request_clip(client, make_moment(session_factory, media)).json()
    assert c["subtitle_style"] == "classic"
    assert client.patch(f"/api/clips/{c['id']}", json={"subtitle_style": "box"}).json()["subtitle_style"] == "box"
    assert client.patch(f"/api/clips/{c['id']}", json={"subtitle_style": "neon"}).status_code == 422


def test_worker_gives_the_renderer_the_style(session_factory, tmp_path):
    gameplay_clip(session_factory, tmp_path, {"subtitle_style": "yellow"})
    assert run_worker(session_factory, tmp_path).subtitle_style == "yellow"


def test_highlight_endpoint_only_suggests(client):
    body = {"cues": [{"text": "foi completamente absurdo"}, {"text": "eu sei"}], "color": "yellow"}
    r = client.post("/api/clips/highlight-words", json=body)
    assert r.status_code == 200
    assert r.json() == {"styles": [[{"word": 1, "color": "yellow", "bold": True}], []]}


@pytest.mark.parametrize("body", [{"cues": [], "color": "neon"}, {"cues": [{"text": "x" * 501}]}])
def test_highlight_endpoint_refuses_bad_input(client, body):
    assert client.post("/api/clips/highlight-words", json=body).status_code == 422
