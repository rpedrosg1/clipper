"""The text burned into a clip, drawn as transparent images: title and subtitles.

libass (ffmpeg's subtitle filter) draws no colour emoji (tested 2026-11-18), so the text is drawn with Pillow and
placed over the video. Being part of the picture, it looks the same on every platform.
"""

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app.clips.subtitles import Cue

COLORS = {"yellow": "#FFE000", "green": "#39E75F", "red": "#FF4D4D", "blue": "#4DC3FF", "pink": "#FF6FD8"}
WHITE, OUTLINE = "#FFFFFF", "#000000"
TEXT_WIDTH = 940
SUBTITLE_SIZE, MIN_SUBTITLE_SIZE = 72, 44
BIG_WORD = 1.3
EMOJI_SIZE = 1.1  # relative to the text
EMOJI_FONT_SIZE = 109  # the only size of Noto Color Emoji's bitmaps
LINE_HEIGHT = 1.2


@dataclass(frozen=True)
class SubtitleLook:
    color: str = WHITE  # words without a colour of their own
    bold: bool = False
    upper: bool = False
    stroke: float = 1.0  # outline thickness, relative to the classic one
    box: bool = False  # dark box behind each line instead of an outline


SUBTITLE_STYLES = {
    "classic": SubtitleLook(),
    "bold": SubtitleLook(bold=True, upper=True, stroke=1.6),
    "yellow": SubtitleLook(color=COLORS["yellow"], bold=True, stroke=1.3),
    "box": SubtitleLook(box=True, stroke=0),
}
BOX_COLOR = (0, 0, 0, 190)
BOX_PADDING = (22, 10)  # px left/right, top/bottom


def _first_file(*paths: str) -> str:
    return next((p for p in paths if Path(p).is_file()), paths[0])


@dataclass(frozen=True)
class Fonts:
    regular: str = field(default_factory=lambda: _first_file(
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf"))
    bold: str = field(default_factory=lambda: _first_file(
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"))
    emoji: str = "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"


@dataclass(frozen=True)
class Run:
    text: str
    emoji: bool = False
    color: str | None = None
    big: bool = False
    bold: bool = False


_BASE = "[\U0001F000-\U0001F1E5\U0001F200-\U0001FAFF☀-➿⭐⭕⌚⌛⏩-⏳]"
_EMOJI = re.compile(f"[\U0001F1E6-\U0001F1FF]{{2}}|{_BASE}[️\U0001F3FB-\U0001F3FF]*(?:‍{_BASE}[️\U0001F3FB-\U0001F3FF]*)*")


def split_runs(text: str, styles=()) -> list[list[Run]]:
    """One list of runs per word (a word never breaks across lines); `styles` refer to word positions."""
    by_word = {s["word"]: s for s in styles}
    words = []
    for index, word in enumerate(text.split()):
        style = by_word.get(index, {})
        look = {"color": style.get("color"), "big": bool(style.get("big")), "bold": bool(style.get("bold"))}
        runs, position = [], 0
        for match in _EMOJI.finditer(word):
            if match.start() > position:
                runs.append(Run(word[position:match.start()], **look))
            runs.append(Run(match.group(), emoji=True))
            position = match.end()
        if position < len(word):
            runs.append(Run(word[position:], **look))
        words.append(runs)
    return words


@lru_cache(maxsize=64)
def _font(path: str, size: int):
    return ImageFont.truetype(path, size) if Path(path).is_file() else ImageFont.load_default(size)


@lru_cache(maxsize=256)
def _emoji_image(path: str, emoji: str, size: int) -> Image.Image | None:
    if not Path(path).is_file():
        return None
    tile = Image.new("RGBA", (EMOJI_FONT_SIZE * 4, EMOJI_FONT_SIZE * 2), (0, 0, 0, 0))
    ImageDraw.Draw(tile).text((10, 10), emoji, font=_font(path, EMOJI_FONT_SIZE), embedded_color=True)
    box = tile.getchannel("A").getbbox()
    if box is None:
        return None
    glyph = tile.crop(box)
    return glyph.resize((max(1, round(glyph.width * size / glyph.height)), size), Image.LANCZOS)


def _run_size(run: Run, size: int) -> int:
    return round(size * BIG_WORD) if run.big else size


def _run_font(run: Run, size: int, fonts: Fonts, bold: bool):
    return _font(fonts.bold if bold or run.bold else fonts.regular, _run_size(run, size))


def _run_width(run: Run, size: int, fonts: Fonts, bold: bool) -> float:
    if run.emoji:
        image = _emoji_image(fonts.emoji, run.text, round(size * EMOJI_SIZE))
        return image.width if image else 0
    return _run_font(run, size, fonts, bold).getlength(run.text)


def _word_width(word: list[Run], size: int, fonts: Fonts, bold: bool) -> float:
    return sum(_run_width(r, size, fonts, bold) for r in word)


def _lines(words, size: int, fonts: Fonts, bold: bool, width: int) -> list[list[list[Run]]]:
    space = _font(fonts.regular, size).getlength(" ")
    lines, current, used = [], [], 0.0
    for word in words:
        w = _word_width(word, size, fonts, bold)
        if current and used + space + w > width:
            lines.append(current)
            current, used = [], 0.0
        used += (space if current else 0) + w
        current.append(word)
    if current:
        lines.append(current)
    return lines


def _line_size(line, size: int) -> int:
    return max(_run_size(r, size) for word in line for r in word)


def _height(lines, size: int) -> int:
    return round(sum(_line_size(line, size) * LINE_HEIGHT for line in lines))


def _draw_lines(image: Image.Image, lines, size: int, top: int, fonts: Fonts, bold: bool,
                look: SubtitleLook = SubtitleLook()) -> None:
    draw = ImageDraw.Draw(image)
    stroke = round(max(3, round(size / 12)) * look.stroke)
    space = _font(fonts.regular, size).getlength(" ")
    y = float(top)
    for line in lines:
        tallest = _line_size(line, size)
        baseline = round(y + tallest)
        total = sum(_word_width(w, size, fonts, bold) for w in line) + space * (len(line) - 1)
        x = (image.width - total) / 2
        if look.box:
            px, py = BOX_PADDING
            box = (round(x - px), round(y - py + tallest * 0.12), round(x + total + px), round(y + tallest * 1.12 + py))
            layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
            ImageDraw.Draw(layer).rounded_rectangle(box, radius=14, fill=BOX_COLOR)
            image.alpha_composite(layer)
            draw = ImageDraw.Draw(image)
        for word in line:
            for run in word:
                if run.emoji:
                    glyph = _emoji_image(fonts.emoji, run.text, round(size * EMOJI_SIZE))
                    if glyph is not None:
                        image.alpha_composite(glyph, (round(x), max(0, baseline - round(glyph.height * 0.9))))
                else:
                    draw.text((x, baseline), run.text, font=_run_font(run, size, fonts, bold), anchor="ls",
                              fill=COLORS.get(run.color, look.color), stroke_width=stroke, stroke_fill=OUTLINE)
                x += _run_width(run, size, fonts, bold)
            x += space
        y += tallest * LINE_HEIGHT


def draw_subtitle(image: Image.Image, cue: Cue, top: int, fonts: Fonts, middle: int | None = None,
                  style: str = "classic") -> None:
    """From `top` down, or centred on `middle` when given, in one of SUBTITLE_STYLES."""
    look = SUBTITLE_STYLES.get(style, SUBTITLE_STYLES["classic"])
    words = split_runs(cue.text.upper() if look.upper else cue.text, cue.styles)
    if not words:
        return
    size = SUBTITLE_SIZE  # on one line whenever it fits, in smaller letters if needed
    while size > MIN_SUBTITLE_SIZE and len(_lines(words, size, fonts, look.bold, TEXT_WIDTH)) > 1:
        size -= 2
    lines = _lines(words, size, fonts, look.bold, TEXT_WIDTH)
    if middle is not None:
        top = max(0, min(image.height - _height(lines, size), middle - _height(lines, size) // 2))
    _draw_lines(image, lines, size, top, fonts, look.bold, look)


def draw_title(image: Image.Image, title: str, bottom: int, fonts: Fonts, middle: int | None = None) -> None:
    """Ending at `bottom`, or centred on `middle` when the height was chosen in the editor."""
    words = split_runs(title)
    if not words:
        return
    length = len(title)
    size = 88 if length <= 24 else 76 if length <= 48 else 62
    lines = _lines(words, size, fonts, True, TEXT_WIDTH)
    height = _height(lines, size)
    top = bottom - height if middle is None else min(image.height - height, middle - height // 2)
    _draw_lines(image, lines, size, max(0, top), fonts, True)


def build_text_layer(cues: list[Cue], title: str | None, top: int, title_y: int, duration: float, folder: Path,
                     fonts: Fonts, width: int = 1080, height: int = 1920, subtitle_middle: int | None = None,
                     subtitle_style: str = "classic", title_middle: int | None = None) -> Path:
    """One image per stretch of the clip, listed for ffmpeg's concat reader. Returns the list."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    base = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    if title:
        draw_title(base, title, title_y, fonts, title_middle)
    base.save(folder / "base.png", compress_level=1)
    points = sorted({0.0, duration, *(min(max(t, 0.0), duration) for c in cues for t in (c.start, c.end))})
    entries: list[str] = []
    last = "base.png"
    for start, end in zip(points, points[1:]):
        middle = (start + end) / 2
        index = next((i for i, c in enumerate(cues) if c.start <= middle < c.end), None)
        last = "base.png" if index is None else f"cue{index}.png"
        if index is not None and not (folder / last).exists():
            image = base.copy()
            draw_subtitle(image, cues[index], top, fonts, subtitle_middle, subtitle_style)
            image.save(folder / last, compress_level=1)
        entries += [f"file '{last}'", f"duration {end - start:.3f}"]
    listing = folder / "layer.txt"
    listing.write_text("\n".join(["ffconcat version 1.0", *entries, f"file '{last}'"]) + "\n", encoding="utf-8")
    return listing
