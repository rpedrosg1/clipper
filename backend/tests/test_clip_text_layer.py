"""Text burned into clips: title and subtitles with emoji, colours, bigger and bolder words."""

import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from app.clips.render import ClipJob, RenderConfig, make_clip
from app.clips.subtitles import Cue
from app.clips.suggestions import suggest_hashtags, suggest_title
from app.clips.textlayer import COLORS, Fonts, build_text_layer, draw_subtitle, draw_title, split_runs
from tests.test_clip_subtitles import CFG, clip_with_subtitles, media, source  # noqa: F401

FONTS = Fonts()
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
needs_emoji = pytest.mark.skipif(not Path(FONTS.emoji).is_file(), reason="emoji font not installed")


def canvas():
    return Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))


def count(image, wanted):
    return sum(1 for p in image.convert("RGBA").get_flattened_data() if wanted(p))


def is_color(hex_color):
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return lambda p: p[3] > 200 and abs(p[0] - r) < 25 and abs(p[1] - g) < 25 and abs(p[2] - b) < 25


def width_of(image):
    return image.getchannel("A").getbbox()[2] - image.getchannel("A").getbbox()[0]


def subtitle(text, styles=()):
    image = canvas()
    draw_subtitle(image, Cue(0, 1, text, tuple(styles)), 1334, FONTS)
    return image


def test_styles_apply_to_the_chosen_word_and_emoji_are_separate():
    runs = split_runs("olá mundo😂 fim", [{"word": 1, "color": "yellow", "big": True, "bold": True}])
    assert [(r.text, r.emoji, r.color, r.big, r.bold) for r in runs[0]] == [("olá", False, None, False, False)]
    assert [(r.text, r.emoji, r.color, r.big, r.bold) for r in runs[1]] == [
        ("mundo", False, "yellow", True, True), ("😂", True, None, False, False)]
    assert runs[2][0].color is None


def test_joined_emoji_stay_together():
    assert [r.text for r in split_runs("👨‍👩‍👧 🇵🇹 👍🏽", [])[0]] == ["👨‍👩‍👧"]
    assert [t[0].text for t in split_runs("👨‍👩‍👧 🇵🇹 👍🏽", [])] == ["👨‍👩‍👧", "🇵🇹", "👍🏽"]


def test_a_coloured_word_is_drawn_in_that_colour():
    yellow = is_color(COLORS["yellow"])
    assert count(subtitle("olha isto"), yellow) == 0
    assert count(subtitle("olha isto", [{"word": 1, "color": "yellow"}]), yellow) > 300


def test_bigger_and_bold_words_take_more_room():
    plain = width_of(subtitle("palavra"))
    assert width_of(subtitle("palavra", [{"word": 0, "big": True}])) > plain * 1.15
    assert count(subtitle("palavra", [{"word": 0, "bold": True}]), lambda p: p[:3] == (255, 255, 255) and p[3] == 255) > count(
        subtitle("palavra"), lambda p: p[:3] == (255, 255, 255) and p[3] == 255)


def test_long_text_stays_inside_the_video():
    box = subtitle("uma legenda mesmo muito comprida que nunca caberia numa linha só no ecrã do telemóvel").getchannel("A").getbbox()
    assert box[0] >= 40 and box[2] <= 1040 and box[3] > 1334


@needs_emoji
def test_emoji_keep_their_colours_in_subtitles_and_titles():
    colourful = lambda p: p[3] > 200 and max(p[:3]) - min(p[:3]) > 60
    assert count(subtitle("boa 😂"), colourful) > 300
    image = canvas()
    draw_title(image, "Que susto 😱", 586, FONTS)
    assert count(image, colourful) > 300


def test_title_ends_above_the_picture():
    image = canvas()
    draw_title(image, "Título", 586, FONTS)
    assert image.getchannel("A").getbbox()[3] <= 600


def test_text_layer_covers_the_whole_clip_with_title_and_gaps(tmp_path):
    listing = build_text_layer([Cue(1, 2, "a"), Cue(4, 5, "b")], "Título", 1334, 586, 6.0, tmp_path, FONTS)
    lines = listing.read_text().splitlines()
    durations = [float(x.split()[1]) for x in lines if x.startswith("duration")]
    assert sum(durations) == pytest.approx(6.0) and len(durations) == 5
    files = [x.split("'")[1] for x in lines if x.startswith("file")]
    assert all((tmp_path / f).is_file() for f in files) and files[0] == files[2]  # same picture when nothing changes


@needs_ffmpeg
def test_styled_word_reaches_the_final_video(tmp_path):
    cue = {"start": 0, "end": 2, "text": "olha isto", "styles": [{"word": 1, "color": "yellow", "bold": True}]}
    out = tmp_path / "c.mp4"
    make_clip(source(tmp_path), out, RenderConfig(preset="ultrafast"), None, ClipJob(cues=[cue], title="Topo"))
    frame = subprocess.run(["ffmpeg", "-v", "error", "-ss", "1", "-i", str(out), "-frames:v", "1", "-f", "rawvideo",
                            "-pix_fmt", "rgb24", "-"], check=True, capture_output=True).stdout
    image = Image.frombytes("RGB", (1080, 1920), frame).crop((0, 1300, 1080, 1500))
    assert sum(1 for r, g, b in image.get_flattened_data() if r > 200 and g > 180 and b < 110) > 150
    assert sorted(p.name for p in tmp_path.iterdir()) == ["c.mp4", "src.mp4"]


# ---------------------------------------------------------------------- api
STYLE = {"word": 0, "color": "green", "big": True, "bold": False}


def test_word_styles_are_saved_with_the_subtitle(client, session_factory, media):  # noqa: F811
    cid = clip_with_subtitles(client, session_factory, media)
    r = client.patch(f"/api/clips/{cid}", json={"subtitles": [{"start": 0, "end": 1, "text": "olá 😂", "styles": [STYLE]}]})
    assert r.status_code == 200 and r.json()["subtitles"][0]["styles"] == [STYLE]
    assert client.get("/api/clips").json()[0]["subtitles"][0]["text"] == "olá 😂"


@pytest.mark.parametrize("style", [{"word": -1}, {"word": 0, "color": "#123456"}])
def test_invalid_word_styles_are_refused(client, session_factory, media, style):  # noqa: F811
    cid = clip_with_subtitles(client, session_factory, media)
    body = {"subtitles": [{"start": 0, "end": 1, "text": "x", "styles": [style]}]}
    assert client.patch(f"/api/clips/{cid}", json=body).status_code == 422


# ---------------------------------------------------------- short game names
def test_known_games_use_the_names_people_search_for():
    assert suggest_hashtags("ana", "Grand Theft Auto VI", []) == "#ana #GTA6 #GTAVI"
    assert suggest_title([], 40, "ana", "Grand Theft Auto VI") == "ana em GTA6"


def test_other_short_names_can_be_configured():
    assert suggest_hashtags("ana", "Jogo Novo", [], {"jogo novo": ["JN"]}) == "#ana #JN"
    assert suggest_hashtags("ana", "Jogo Novo", []) == "#ana #JogoNovo"
