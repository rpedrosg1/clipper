"""Rolling buffer on disk.

Layout: <media>/buffer/<streamer_id>/<YYYYmmddTHHMMSSZ>.ts, one MPEG-TS file per segment.
The name is the UTC wall-clock time at which ffmpeg created the segment
(segment muxer `-strftime 1`: "filename expansion with strftime at segment creation"),
and the file's mtime is the time of its last write, i.e. roughly its end.
"""

import logging
import re
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger("clipper.buffer")

NAME_FORMAT = "%Y%m%dT%H%M%SZ"
FFMPEG_TEMPLATE = NAME_FORMAT + ".ts"
_NAME = re.compile(r"^(\d{8}T\d{6}Z)\.ts$")


class BufferMiss(Exception):
    """The requested time window is not (or no longer) in the buffer."""


@dataclass(frozen=True)
class Segment:
    path: Path
    start: datetime
    end: datetime  # next segment's start, or the file's last write for the newest one
    size: int


def segment_name(start: datetime) -> str:
    return start.astimezone(timezone.utc).strftime(FFMPEG_TEMPLATE)


def list_segments(directory: Path) -> list[Segment]:
    directory = Path(directory)
    if not directory.is_dir():
        return []
    found = []
    for p in directory.iterdir():
        m = _NAME.match(p.name)
        if not m:
            continue
        try:
            st = p.stat()
        except FileNotFoundError:  # pruned meanwhile
            continue
        start = datetime.strptime(m.group(1), NAME_FORMAT).replace(tzinfo=timezone.utc)
        found.append((start, p, st))
    found.sort(key=lambda t: t[0])
    out = []
    for i, (start, p, st) in enumerate(found):
        if i + 1 < len(found):
            end = found[i + 1][0]
        else:
            end = max(start, datetime.fromtimestamp(st.st_mtime, timezone.utc))
        out.append(Segment(p, start, end, st.st_size))
    return out


def _streamer_dirs(root: Path) -> list[Path]:
    root = Path(root)
    return [d for d in root.iterdir() if d.is_dir()] if root.is_dir() else []


def buffer_usage(root: Path) -> int:
    return sum(s.size for d in _streamer_dirs(root) for s in list_segments(d))


def _delete(seg: Segment) -> None:
    try:
        seg.path.unlink()
    except FileNotFoundError:
        pass


def prune(root: Path, keep_seconds: int, max_total_bytes: int, now: datetime,
          recording: set[str] | None = None) -> int:
    """Delete footage older than `keep_seconds`, then the oldest footage while over `max_total_bytes`.

    The newest segment of a streamer being recorded is never deleted (it may still be being
    written). `recording` names the directories being recorded; None means "assume all".
    Directories of streamers no longer recorded are emptied once their footage expires, and removed.
    Returns the number of bytes deleted.
    """
    cutoff = now - timedelta(seconds=keep_seconds)
    freed = 0
    candidates: list[Segment] = []
    total = 0
    for d in _streamer_dirs(root):
        segs = list_segments(d)
        protect_newest = recording is None or d.name in recording
        for i, seg in enumerate(segs):
            newest = protect_newest and i == len(segs) - 1
            if not newest and seg.end <= cutoff:
                _delete(seg)
                freed += seg.size
                continue
            total += seg.size
            if not newest:
                candidates.append(seg)
        if not protect_newest and not any(d.iterdir()):
            try:
                d.rmdir()
            except OSError:
                pass

    candidates.sort(key=lambda s: s.start)
    for seg in candidates:
        if total <= max_total_bytes:
            break
        _delete(seg)
        total -= seg.size
        freed += seg.size
    if total > max_total_bytes:
        log.warning("buffer over limit", extra={"bytes": total, "limit": max_total_bytes})
    return freed


def footage_seconds(path: Path, ffprobe: str = "ffprobe") -> float:
    """How many seconds of video a file really has (0 when it is empty or unreadable)."""
    try:
        proc = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=60,
        )
        return float(proc.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def extract_window(
    directory: Path, start: datetime, end: datetime, out: Path, ffmpeg: str = "ffmpeg"
) -> tuple[datetime, datetime]:
    """Copy [start, end) out of the buffer into an MP4 (stream copy, cut on keyframes).

    The window is clamped to the footage available; returns the (start, end) actually covered.
    """
    segs = [s for s in list_segments(directory) if s.end > start and s.start < end]
    if not segs:
        raise BufferMiss(f"no footage between {start.isoformat()} and {end.isoformat()}")
    real_start = max(start, segs[0].start)
    real_end = min(end, segs[-1].end)
    offset = (real_start - segs[0].start).total_seconds()
    duration = (real_end - real_start).total_seconds()

    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".ffconcat", delete=False) as f:
        f.write("ffconcat version 1.0\n")
        for s in segs:
            escaped = str(s.path.resolve()).replace("'", "'\\''")
            f.write(f"file '{escaped}'\n")
        listing = Path(f.name)
    try:
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
             "-f", "concat", "-safe", "0", "-i", str(listing),
             "-ss", f"{offset:.3f}", "-t", f"{duration:.3f}",
             "-map", "0:v?", "-map", "0:a?", "-c", "copy", "-movflags", "+faststart", str(out)],
            check=True, capture_output=True, text=True, timeout=600,
        )
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"ffmpeg failed: {exc.stderr.strip()[-300:]}") from exc
    finally:
        listing.unlink(missing_ok=True)
    return real_start, real_end
