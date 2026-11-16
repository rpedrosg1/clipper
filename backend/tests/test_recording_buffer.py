"""Rolling buffer on disk: segment naming, pruning and window extraction.

Uses the real ffmpeg (skipped if it is not installed) with generated test video.
"""

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.recording.buffer import (
    BufferMiss,
    buffer_usage,
    extract_window,
    list_segments,
    prune,
    segment_name,
)

T0 = datetime(2026, 11, 16, 12, 0, 0, tzinfo=timezone.utc)
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


def fake_segment(d: Path, start: datetime, size: int = 1000, end: datetime | None = None) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    p = d / segment_name(start)
    p.write_bytes(b"\0" * size)
    end = end or start + timedelta(seconds=10)
    os.utime(p, (end.timestamp(), end.timestamp()))
    return p


def test_segment_name_is_utc_and_parseable(tmp_path):
    assert segment_name(T0) == "20261116T120000Z.ts"
    fake_segment(tmp_path, T0)
    fake_segment(tmp_path, T0 + timedelta(seconds=10))
    (tmp_path / "notes.txt").write_text("ignored")
    segs = list_segments(tmp_path)
    assert [s.start for s in segs] == [T0, T0 + timedelta(seconds=10)]
    assert segs[0].end == T0 + timedelta(seconds=10)


def test_prune_drops_segments_older_than_the_buffer(tmp_path):
    d = tmp_path / "streamer"
    for i in range(40):  # 400 s of 10 s segments
        fake_segment(d, T0 + timedelta(seconds=10 * i))
    now = T0 + timedelta(seconds=400)
    prune(tmp_path, keep_seconds=300, max_total_bytes=10**9, now=now)
    segs = list_segments(d)
    assert segs[0].end >= now - timedelta(seconds=300)
    assert len(segs) == 30


def test_prune_enforces_total_size_oldest_first_but_never_the_live_segment(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for i in range(5):
        fake_segment(a, T0 + timedelta(seconds=10 * i), size=100)
        fake_segment(b, T0 + timedelta(seconds=10 * i + 5), size=100)
    now = T0 + timedelta(seconds=60)
    prune(tmp_path, keep_seconds=3600, max_total_bytes=350, now=now)
    assert buffer_usage(tmp_path) <= 350
    # newest segment of each streamer (still being written) is kept
    assert list_segments(a)[-1].start == T0 + timedelta(seconds=40)
    assert list_segments(b)[-1].start == T0 + timedelta(seconds=45)


def test_extract_window_raises_when_buffer_does_not_cover_it(tmp_path):
    fake_segment(tmp_path, T0)
    with pytest.raises(BufferMiss):
        extract_window(tmp_path, T0 + timedelta(minutes=10), T0 + timedelta(minutes=11), tmp_path / "out.mp4")


def _make_ts_segments(d: Path, count: int, seconds: int) -> None:
    """Real MPEG-TS segments, named the way the recorder names them."""
    d.mkdir(parents=True, exist_ok=True)
    for i in range(count):
        start = T0 + timedelta(seconds=seconds * i)
        out = d / segment_name(start)
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
             f"testsrc2=size=320x240:rate=25:duration={seconds}", "-f", "lavfi", "-i",
             f"sine=frequency=440:sample_rate=48000:duration={seconds}",
             "-c:v", "libx264", "-g", "25", "-c:a", "aac", "-f", "mpegts", str(out)],
            check=True,
        )
        end = start + timedelta(seconds=seconds)
        os.utime(out, (end.timestamp(), end.timestamp()))


def _duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout
    return float(json.loads(out)["format"]["duration"])


@needs_ffmpeg
def test_extract_window_across_segments_produces_mp4_of_requested_length(tmp_path):
    d = tmp_path / "buf"
    _make_ts_segments(d, count=4, seconds=3)  # 12 s buffer
    out = tmp_path / "clip.mp4"
    start, end = T0 + timedelta(seconds=2), T0 + timedelta(seconds=9)  # spans 3 segments
    covered = extract_window(d, start, end, out)
    assert out.exists()
    assert covered == (start, end)
    assert _duration(out) == pytest.approx(7, abs=1.2)  # stream copy cuts on keyframes (1 s GOP)


@needs_ffmpeg
def test_extract_window_is_clamped_to_what_the_buffer_has(tmp_path):
    d = tmp_path / "buf"
    _make_ts_segments(d, count=2, seconds=3)  # 6 s buffer
    out = tmp_path / "clip.mp4"
    covered = extract_window(d, T0 - timedelta(seconds=30), T0 + timedelta(seconds=4), out)
    assert covered == (T0, T0 + timedelta(seconds=4))
    assert _duration(out) == pytest.approx(4, abs=1.2)


def test_prune_clears_inactive_streamers_completely_and_removes_empty_dirs(tmp_path):
    live, gone = tmp_path / "live", tmp_path / "gone"
    fake_segment(live, T0)
    fake_segment(gone, T0)  # last segment of a streamer no longer recorded (e.g. deleted)
    now = T0 + timedelta(minutes=10)
    prune(tmp_path, keep_seconds=300, max_total_bytes=10**9, now=now, recording={"live"})
    assert len(list_segments(live)) == 1  # may still be being written
    assert not gone.exists()
