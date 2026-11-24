"""Turn a moment's footage into a vertical clip (1080x1920, H.264/AAC MP4) with ffmpeg, in the chosen format."""

import json
import logging
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from app.clips.cut import sentence_cut, shift_words
from app.clips.suggestions import suggest_hashtags, suggest_title
from app.clips.subtitles import Cue, Transcript, cue_dict, group_cues
from app.clips.templates import (CLASSIC, subtitle_middle, DEFAULT_CAM_SIZE, DEFAULT_CORNER, DEFAULT_SPLIT, GAMEPLAY, SPLIT, cam_window,
                                 template_filter, text_positions)
from app.clips.textlayer import Fonts, build_text_layer

log = logging.getLogger("clipper.clips")


class RenderError(RuntimeError):
    pass


@dataclass(frozen=True)
class RenderConfig:
    width: int = 1080
    height: int = 1920
    crf: int = 20
    preset: str = "medium"
    threads: int = 4
    audio_bitrate: str = "192k"
    background_blur: int = 12
    background_dim: int = 8  # percent
    fonts: Fonts = field(default_factory=Fonts)
    game_aliases: dict = field(default_factory=dict)  # extra short names: {"game name": ["Tag"]}
    timeout_seconds: int = 900
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"


@dataclass(frozen=True)
class RenderResult:
    duration_seconds: float
    width: int
    height: int
    size_bytes: int
    language: str | None = None
    cues: list[dict] | None = None  # None: no speech recognition for this clip
    subtitle_error: str | None = None
    title: str | None = None  # suggested on the first transcription
    hashtags: str | None = None
    cut: tuple[float, float] | None = None  # found on the first transcription (seconds of the moment video)


@dataclass(frozen=True)
class ClipJob:
    """What the user decided for this clip."""

    title: str | None = None
    cues: list[dict] | None = None  # None: transcribe the speech
    language: str | None = None
    background_blur: int | None = None  # None: the configured default
    background_dim: int | None = None
    streamer: str | None = None  # with these, the first transcription also suggests title and hashtags
    category: str | None = None
    peak_seconds: float = 0
    template: str = CLASSIC
    show_subtitles: bool = True  # off: the text is kept, but not drawn on the video
    crop_x: float = 0.5
    fill: float = 1.0  # Full Screen: 0 = whole picture, 1 = screen filled
    cam: dict | None = None  # Gameplay Focus: facecam box in the original picture (0..1); None = no window
    cam_corner: str = DEFAULT_CORNER
    cam_size: float = DEFAULT_CAM_SIZE
    split: float = DEFAULT_SPLIT  # Split Screen: share of the height for the facecam
    subtitle_y: float | None = None  # chosen height of the subtitles (middle, share of height); None = automatic
    subtitle_style: str = "classic"  # one of textlayer.SUBTITLE_STYLES
    cut: tuple[float, float] | None = None  # part of the moment video to use; None = found on transcription (M10)
    auto_cut: bool = True  # off: the transcription still suggests a cut, but the whole moment is used
    title_y: float | None = None  # chosen height of the title (middle, share of height); None = automatic


def _or(value: int | None, default: int) -> int:
    return default if value is None else value


def background_preview(source: Path, at: float, cfg: RenderConfig, blur: int, dim: int, template: str = CLASSIC,
                       crop_x: float = 0.5, fill: float = 1.0) -> bytes:
    """One frame of the clip layout (JPEG, half size), to judge the format without generating the clip."""
    graph = (template_filter(template, cfg.width, cfg.height, False, blur, dim, crop_x, fill)
             + f";[v]scale={cfg.width // 2}:-2[small]")
    proc = subprocess.run(
        [cfg.ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{at:.2f}", "-i", str(source), "-filter_complex",
         graph, "-map", "[small]", "-frames:v", "1", "-c:v", "mjpeg", "-q:v", "4", "-f", "image2pipe", "-"],
        capture_output=True, timeout=30,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise RenderError(f"ffmpeg failed: {proc.stderr.decode(errors='replace').strip()[-300:]}")
    return proc.stdout


def source_frame(source: Path, at: float, cfg: RenderConfig, width: int = 960) -> bytes:
    """One frame of the original video (JPEG), e.g. to draw the facecam box on."""
    proc = subprocess.run(
        [cfg.ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{at:.2f}", "-i", str(source), "-frames:v", "1",
         "-vf", f"scale={width}:-2", "-c:v", "mjpeg", "-q:v", "4", "-f", "image2pipe", "-"],
        capture_output=True, timeout=30,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise RenderError(f"ffmpeg failed: {proc.stderr.decode(errors='replace').strip()[-300:]}")
    return proc.stdout


def _probe(path: Path, cfg: RenderConfig) -> RenderResult:
    proc = subprocess.run(
        [cfg.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height:format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, timeout=60,
    )
    if proc.returncode != 0:
        raise RenderError(f"ffprobe failed: {proc.stderr.strip()[-300:]}")
    data = json.loads(proc.stdout)
    stream = data["streams"][0]
    return RenderResult(round(float(data["format"]["duration"]), 2), stream["width"], stream["height"],
                        path.stat().st_size)


def render_vertical(source: Path, out: Path, cfg: RenderConfig | None = None, text_layer: Path | None = None,
                    blur: int | None = None, dim: int | None = None, template: str = CLASSIC,
                    crop_x: float = 0.5, fill: float = 1.0, cam: dict | None = None,
                    cam_corner: str = DEFAULT_CORNER, cam_size: float = DEFAULT_CAM_SIZE,
                    split: float = DEFAULT_SPLIT, cut: tuple[float, float] | None = None) -> RenderResult:
    """Render to a temporary file and move it into place only once it is known to be good."""
    cfg = cfg or RenderConfig()
    source, out = Path(source), Path(out)
    window = None
    if template == GAMEPLAY and cam:
        size = _probe(source, cfg)
        window = cam_window(cam_corner, cam_size, cam, size.width, size.height, fill, cfg.width, cfg.height)
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_suffix(".part.mp4")
    cmd = [
        cfg.ffmpeg, "-y", "-hide_banner", "-nostats", "-loglevel", "error",
        *(["-ss", f"{cut[0]:.3f}", "-t", f"{cut[1] - cut[0]:.3f}"] if cut else []), "-i", str(source),
        *(["-f", "concat", "-safe", "0", "-i", str(text_layer)] if text_layer else []),
        "-filter_complex", template_filter(template, cfg.width, cfg.height, bool(text_layer),
                                           _or(blur, cfg.background_blur), _or(dim, cfg.background_dim), crop_x, fill,
                                           cam, window, split),
        "-map", "[v]", "-map", "0:a:0?",
        "-c:v", "libx264", "-preset", cfg.preset, "-crf", str(cfg.crf), "-threads", str(cfg.threads),
        "-c:a", "aac", "-b:a", cfg.audio_bitrate, "-ar", "48000", "-movflags", "+faststart", "-f", "mp4", str(part),
    ]
    try:
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=cfg.timeout_seconds)
        except subprocess.TimeoutExpired as exc:
            raise RenderError(f"ffmpeg took more than {cfg.timeout_seconds} s") from exc
        if proc.returncode != 0:
            raise RenderError(f"ffmpeg failed: {proc.stderr.strip()[-300:]}")
        result = _probe(part, cfg)
        part.replace(out)
        return result
    finally:
        part.unlink(missing_ok=True)


def make_clip(source: Path, out: Path, cfg: RenderConfig | None = None,
              transcribe: Callable[[Path], Transcript] | None = None, job: ClipJob | None = None) -> RenderResult:
    """The vertical clip with its title and subtitles. Speech recognition problems never block a clip."""
    cfg = cfg or RenderConfig()
    job = job or ClipJob()
    source, out = Path(source), Path(out)
    cues: list[Cue] = []
    extra: dict = {}
    cut = job.cut
    if job.cues is not None:  # saved (possibly corrected by the user): never overwritten by a new transcription
        cues = [Cue(float(c["start"]), float(c["end"]), c["text"], tuple(c.get("styles") or [])) for c in job.cues]
        extra = {"language": job.language, "cues": job.cues}
    elif transcribe is not None:
        try:
            transcript = transcribe(source)
            if cut is None:  # first time: start and end on complete sentences
                found = sentence_cut(transcript.words, job.peak_seconds, _probe(source, cfg).duration_seconds)
                extra["cut"] = found
                cut = found if job.auto_cut else None
            cues = group_cues(shift_words(transcript.words, *cut) if cut else transcript.words)
            extra.update(language=transcript.language, cues=[cue_dict(c) for c in cues])
        except Exception as exc:
            extra = {"subtitle_error": f"{type(exc).__name__}: {exc}"[:300]}
            log.warning("subtitles failed", extra={"clip": out.stem, "error": extra["subtitle_error"]})
        if job.streamer:
            said = [cue_dict(c) for c in cues]
            peak = job.peak_seconds - (cut[0] if cut else 0)
            extra["hashtags"] = suggest_hashtags(job.streamer, job.category, said, cfg.game_aliases)
            if not job.title:
                extra["title"] = suggest_title(said, peak, job.streamer, job.category, cfg.game_aliases)
    title = job.title or extra.get("title")
    look = {"blur": job.background_blur, "dim": job.background_dim, "template": job.template, "crop_x": job.crop_x,
            "fill": job.fill, "cam": job.cam, "cam_corner": job.cam_corner, "cam_size": job.cam_size,
            "split": job.split, "cut": cut}
    shown = cues if job.show_subtitles else []
    if not shown and not title:
        return replace(render_vertical(source, out, cfg, **look), **extra)
    out.parent.mkdir(parents=True, exist_ok=True)
    folder = out.with_suffix(".text")
    try:
        size = _probe(source, cfg)
        top, title_y = text_positions(job.template, size.width, size.height, cfg.width, cfg.height, job.fill,
                                      job.split if job.template == SPLIT and job.cam else None)
        middle = subtitle_middle(job.template, job.split, bool(job.cam), job.subtitle_y, cfg.height)
        length = cut[1] - cut[0] if cut else size.duration_seconds
        title_middle = round(job.title_y * cfg.height) if job.title_y is not None else None
        layer = build_text_layer(shown, title, top, title_y, length, folder, cfg.fonts,
                                 cfg.width, cfg.height, middle, job.subtitle_style, title_middle)
        return replace(render_vertical(source, out, cfg, text_layer=layer, **look), **extra)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
