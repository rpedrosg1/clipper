"""The real recording pipeline (source | ffmpeg segmenter) with the simulated source."""

import asyncio
import shutil

import pytest

from app.recording.buffer import list_segments
from app.recording.process import RecordingProcess, segmenter_argv, source_argv

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


def test_twitch_source_uses_streamlink_stdout_with_quality():
    argv = source_argv("twitch", "https://www.twitch.tv/alice", quality="720p,best")
    assert argv[0] == "streamlink"
    assert "--stdout" in argv
    assert argv[-2:] == ["https://www.twitch.tv/alice", "720p,best"]


def test_unsupported_platform_has_no_source():
    with pytest.raises(ValueError):
        source_argv("kick", "https://kick.com/alice", quality="best")


def test_segmenter_names_segments_by_utc_wall_clock(tmp_path):
    argv = segmenter_argv(tmp_path, segment_seconds=10)
    assert argv[argv.index("-f") + 1] == "segment"
    assert argv[argv.index("-segment_time") + 1] == "10"
    assert argv[argv.index("-strftime") + 1] == "1"
    assert argv[-1].endswith("%Y%m%dT%H%M%SZ.ts")


@needs_ffmpeg
def test_simulated_recording_writes_rolling_segments_and_stops_cleanly(tmp_path):
    async def scenario():
        proc = RecordingProcess(
            source_argv("simulated", "simulated://x", quality="best"),
            segmenter_argv(tmp_path, segment_seconds=1),
        )
        await proc.start()
        for _ in range(100):  # until 3 segments exist (2 s GOP), at most 10 s
            if len(list_segments(tmp_path)) >= 3:
                break
            await asyncio.sleep(0.1)
        assert proc.running
        await proc.stop()
        assert not proc.running

    asyncio.run(scenario())
    segs = list_segments(tmp_path)
    assert len(segs) >= 2
    assert all(s.size > 0 for s in segs)


@needs_ffmpeg
def test_source_failure_ends_the_process_and_keeps_the_error(tmp_path):
    async def scenario():
        proc = RecordingProcess(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", "/does/not/exist.ts", "-f", "mpegts", "pipe:1"],
            segmenter_argv(tmp_path, segment_seconds=1),
        )
        await proc.start()
        for _ in range(50):
            if not proc.running:
                break
            await asyncio.sleep(0.1)
        assert not proc.running
        assert "exist" in (proc.last_error or "").lower()
        await proc.stop()  # idempotent

    asyncio.run(scenario())


def test_youtube_source_records_the_exact_broadcast():
    argv = source_argv("youtube", "https://www.youtube.com/@alice", quality="best", stream_id="abc123")
    assert argv[0] == "streamlink" and "--stdout" in argv
    assert argv[-2:] == ["https://www.youtube.com/watch?v=abc123", "best"]


def test_youtube_source_without_broadcast_id_uses_the_channel_live_page():
    argv = source_argv("youtube", "https://www.youtube.com/@alice", quality="best")
    assert argv[-2] == "https://www.youtube.com/@alice/live"
