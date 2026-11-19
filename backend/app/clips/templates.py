"""Clip formats: how the source video fills the 9:16 frame, and where the text goes in each one."""

from app.clips.subtitles import subtitle_top, title_bottom

CLASSIC, FULLSCREEN = "classic", "fullscreen"
TEMPLATES = (CLASSIC, FULLSCREEN)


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


def fullscreen_filter(width: int, height: int, with_text: bool = False, crop_x: float = 0.5, fill: float = 1.0,
                      blur: int = 12, dim: int = 8) -> str:
    """Full Screen: a 9:16 slice of the picture; crop_x says which part (0 = left, 1 = right).

    `fill` goes from 0 (the whole width, like Classic) to 1 (the screen filled). In between, the picture is
    cut at the sides and the blurred background fills what is left above and below.
    """
    if fill < 1:
        fit = f"{width}*ih/iw"
        tall = f"'trunc(min({height},{fit}+({height}-{fit})*{fill:.3f})/2)*2'"
        return (
            "[0:v]split=2[bg][fg];"
            f"{_background(width, height, blur, dim)}"
            f"[fg]scale=w=-2:h={tall}:flags=lanczos,crop='min(iw,{width})':ih:'(iw-ow)*{crop_x:.3f}':0[front];"
            f"[back][front]overlay=(W-w)/2:(H-h)/2,setsar=1{_text_overlay(with_text)},format=yuv420p[v]"
        )
    ratio = f"{width}/{height}"
    crop = f"crop='min(iw,ih*{ratio})':'min(ih,iw/({ratio}))':'(iw-ow)*{crop_x:.3f}':'(ih-oh)/2'"
    return (f"[0:v]{crop},scale={width}:{height}:flags=lanczos,setsar=1{_text_overlay(with_text)},"
            "format=yuv420p[v]")


def template_filter(template: str, width: int, height: int, with_text: bool, blur: int, dim: int,
                    crop_x: float = 0.5, fill: float = 1.0) -> str:
    if template == FULLSCREEN:
        return fullscreen_filter(width, height, with_text, crop_x, fill, blur, dim)
    return vertical_filter(width, height, with_text, blur, dim)


def text_positions(template: str, source_width: int, source_height: int, width: int = 1080,
                   height: int = 1920, fill: float = 1.0) -> tuple[int, int]:
    """(top of the subtitles, bottom of the title): next to the picture, or in the safe areas when it fills all."""
    if template == FULLSCREEN:
        fit = min(height, width * source_height / source_width)
        source_width, source_height = width, round(fit + (height - fit) * fill)
    return (subtitle_top(source_width, source_height, width, height),
            title_bottom(source_width, source_height, width, height))
