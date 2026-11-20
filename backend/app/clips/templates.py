"""Clip formats: how the source video fills the 9:16 frame, and where the text goes in each one."""

from app.clips.subtitles import BOTTOM_SAFE_AREA, TITLE_LOWEST_START, subtitle_top, title_bottom

CLASSIC, FULLSCREEN, GAMEPLAY, SPLIT = "classic", "fullscreen", "gameplay", "split"
TEMPLATES = (CLASSIC, FULLSCREEN, GAMEPLAY, SPLIT)

# Split Screen: share of the height for the facecam (on top). About a third: the camera area then has nearly the
# shape of a 16:9 facecam (little of it is cut) and the game keeps two thirds; 50/50 would cut ~38% of the camera.
DEFAULT_SPLIT = 0.35
SPLIT_LIMITS = (0.25, 0.5)
SUBTITLE_HEIGHTS = (0.1, 0.9)  # limits for a subtitle height chosen by hand (middle of the line, share of height)

# Gameplay Focus: the facecam in a small window over the game
CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")
DEFAULT_CORNER = "top-right"
CAM_SIZES = (0.2, 0.5)  # window width, as a share of the clip width
DEFAULT_CAM_SIZE = 0.35
INSET = 36  # px between the window and the edge of the picture
TEXT_GAP = 30  # px kept between the window and the title or the subtitles
BORDER = 6  # white frame around the window
MAX_CAM_HEIGHT = 0.4  # of the clip height


def _text_overlay(with_text: bool) -> str:
    return "[mid];[1:v]format=rgba[text];[mid][text]overlay=0:0:eof_action=pass" if with_text else ""


def _background(width: int, height: int, blur: int, dim: int) -> str:
    small = f"{width // 4}:{height // 4}"
    return (f"[bg]scale={small}:force_original_aspect_ratio=increase,crop={small},gblur=sigma={blur},"
            f"scale={width}:{height},eq=brightness={-dim / 100:.2f}[back];")


def vertical_filter(width: int, height: int, with_text: bool = False, blur: int = 12, dim: int = 8) -> str:
    """Classic: the whole picture, centred over a blurred and darkened copy of itself."""
    return (
        "[0:v]split=2[bg][fg];"
        f"{_background(width, height, blur, dim)}"
        f"[fg]scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos[front];"
        f"[back][front]overlay=(W-w)/2:(H-h)/2,setsar=1{_text_overlay(with_text)},format=yuv420p[v]"
    )


def _picture_height(width: int, height: int, source_width: int, source_height: int, fill: float) -> int:
    """Height of the picture in Full Screen (and Gameplay Focus), as ffmpeg computes it."""
    fit = width * source_height / source_width
    return int(min(height, fit + (height - fit) * fill) / 2) * 2


def _fullscreen_body(width: int, height: int, crop_x: float, fill: float, blur: int, dim: int, src: str = "[0:v]") -> str:
    if fill < 1:
        fit = f"{width}*ih/iw"
        tall = f"'trunc(min({height},{fit}+({height}-{fit})*{fill:.3f})/2)*2'"
        return (
            f"{src}split=2[bg][fg];"
            f"{_background(width, height, blur, dim)}"
            f"[fg]scale=w=-2:h={tall}:flags=lanczos,crop='min(iw,{width})':ih:'(iw-ow)*{crop_x:.3f}':0[front];"
            "[back][front]overlay=(W-w)/2:(H-h)/2,setsar=1"
        )
    ratio = f"{width}/{height}"
    crop = f"crop='min(iw,ih*{ratio})':'min(ih,iw/({ratio}))':'(iw-ow)*{crop_x:.3f}':'(ih-oh)/2'"
    return f"{src}{crop},scale={width}:{height}:flags=lanczos,setsar=1"


def fullscreen_filter(width: int, height: int, with_text: bool = False, crop_x: float = 0.5, fill: float = 1.0,
                      blur: int = 12, dim: int = 8) -> str:
    """Full Screen: a 9:16 slice of the picture; crop_x says which part (0 = left, 1 = right).

    `fill` goes from 0 (the whole width, like Classic) to 1 (the screen filled). In between, the picture is
    cut at the sides and the blurred background fills what is left above and below.
    """
    return f"{_fullscreen_body(width, height, crop_x, fill, blur, dim)}{_text_overlay(with_text)},format=yuv420p[v]"


def _even(value: float) -> int:
    return max(2, int(value / 2) * 2)


def cam_window(corner: str, size: float, box: dict, source_width: int, source_height: int, fill: float = 1.0,
               width: int = 1080, height: int = 1920) -> tuple[int, int, int, int]:
    """(x, y, w, h) of the facecam window: x, y at its white frame, w, h the picture inside it.

    It sits in a corner of the game picture and moves away from the title and the subtitles when they would
    cover it (their place does not change).
    """
    w = _even(size * width)
    h = _even(w * (box["h"] * source_height) / (box["w"] * source_width))
    if h > height * MAX_CAM_HEIGHT:
        h = _even(height * MAX_CAM_HEIGHT)
        w = _even(h * (box["w"] * source_width) / (box["h"] * source_height))
    outer_w, outer_h = w + 2 * BORDER, h + 2 * BORDER
    picture = _picture_height(width, height, source_width, source_height, fill)
    top = (height - picture) // 2
    subtitles, title = text_positions(GAMEPLAY, source_width, source_height, width, height, fill)
    x = INSET if corner.endswith("left") else width - INSET - outer_w
    if corner.startswith("top"):
        y = max(top + INSET, title + TEXT_GAP)
    else:
        y = min(top + picture - INSET, subtitles - TEXT_GAP) - outer_h
    return x, max(0, min(y, height - outer_h)), w, h


def split_heights(share: float, height: int = 1920) -> tuple[int, int]:
    """(facecam, game) heights in px."""
    cam = _even(height * share)
    return cam, height - cam


def split_filter(width: int, height: int, with_text: bool, crop_x: float, blur: int, dim: int,
                 cam: dict | None = None, share: float = DEFAULT_SPLIT) -> str:
    """Split Screen: the facecam box filling the top, the game filling the rest (crop_x picks its part)."""
    if cam is None:
        return fullscreen_filter(width, height, with_text, crop_x, 1.0, blur, dim)
    top, bottom = split_heights(share, height)
    crop = (f"crop='trunc(iw*{cam['w']:.4f})':'trunc(ih*{cam['h']:.4f})':'trunc(iw*{cam['x']:.4f})'"
            f":'trunc(ih*{cam['y']:.4f})'")
    return (
        "[0:v]split=2[cam_in][game_in];"
        f"[cam_in]{crop},scale={width}:{top}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={width}:{top}[cam];"
        f"[game_in]scale={width}:{bottom}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={width}:{bottom}:'(iw-ow)*{crop_x:.3f}':'(ih-oh)/2'[game];"
        f"[cam][game]vstack,setsar=1{_text_overlay(with_text)},format=yuv420p[v]"
    )


def gameplay_filter(width: int, height: int, with_text: bool, crop_x: float, fill: float, blur: int, dim: int,
                    cam: dict | None = None, window: tuple[int, int, int, int] | None = None) -> str:
    """Gameplay Focus: Full Screen for the game, plus the facecam box in a small framed window."""
    if cam is None or window is None:
        return fullscreen_filter(width, height, with_text, crop_x, fill, blur, dim)
    x, y, w, h = window
    crop = (f"crop='trunc(iw*{cam['w']:.4f})':'trunc(ih*{cam['h']:.4f})':'trunc(iw*{cam['x']:.4f})'"
            f":'trunc(ih*{cam['y']:.4f})'")
    return (
        "[0:v]split=2[game_in][cam_in];"
        f"{_fullscreen_body(width, height, crop_x, fill, blur, dim, '[game_in]')}[game];"
        f"[cam_in]{crop},scale={w}:{h}:flags=lanczos,setsar=1,"
        f"pad={w + 2 * BORDER}:{h + 2 * BORDER}:{BORDER}:{BORDER}:color=white[win];"
        f"[game][win]overlay={x}:{y}{_text_overlay(with_text)},format=yuv420p[v]"
    )


def template_filter(template: str, width: int, height: int, with_text: bool, blur: int, dim: int,
                    crop_x: float = 0.5, fill: float = 1.0, cam: dict | None = None,
                    window: tuple[int, int, int, int] | None = None, split: float = DEFAULT_SPLIT) -> str:
    if template == SPLIT:
        return split_filter(width, height, with_text, crop_x, blur, dim, cam, split)
    if template == GAMEPLAY:
        return gameplay_filter(width, height, with_text, crop_x, fill, blur, dim, cam, window)
    if template == FULLSCREEN:
        return fullscreen_filter(width, height, with_text, crop_x, fill, blur, dim)
    return vertical_filter(width, height, with_text, blur, dim)


def text_positions(template: str, source_width: int, source_height: int, width: int = 1080,
                   height: int = 1920, fill: float = 1.0, split: float | None = None) -> tuple[int, int]:
    """(top of the subtitles, bottom of the title): next to the picture, or in the safe areas when it fills all.

    Split Screen (with a facecam, `split` given): the title at the top, the subtitles on the seam.
    """
    if template == SPLIT and split is not None:  # the subtitles go on the seam (see subtitle_middle)
        return height - BOTTOM_SAFE_AREA, TITLE_LOWEST_START
    if template == SPLIT:  # no facecam: rendered as Full Screen
        template = FULLSCREEN
    if template in (FULLSCREEN, GAMEPLAY):
        fit = min(height, width * source_height / source_width)
        source_width, source_height = width, round(fit + (height - fit) * fill)
    return (subtitle_top(source_width, source_height, width, height),
            title_bottom(source_width, source_height, width, height))


def subtitle_middle(template: str, split: float = DEFAULT_SPLIT, has_cam: bool = False, chosen: float | None = None,
                    height: int = 1920) -> int | None:
    """Line the subtitles are centred on, or None for the automatic place (right below the picture).

    A height chosen in the editor wins; Split Screen centres them on the seam between the facecam and the game.
    """
    if chosen is not None:
        return round(chosen * height)
    if template == SPLIT and has_cam:
        return split_heights(split, height)[0]
    return None
