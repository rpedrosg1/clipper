"""One recording = a source process writing MPEG-TS to a pipe, read by an ffmpeg segmenter.

Sources:
- twitch: Streamlink (https://streamlink.github.io/cli.html, v8.6): `--stdout` writes the stream to
  stdout; positional STREAM accepts fallbacks like "720p,480p,best". Ads are filtered by the Twitch
  plugin by default since 7.5.0, leaving a discontinuity where the ad was.
- youtube: Streamlink with the broadcast's watch?v= URL (video id from the monitor).
- simulated: ffmpeg test pattern + tone in real time (`-re`), for development without a real stream.

Segmenter: ffmpeg segment muxer with `-strftime 1` (names expanded at segment creation) and TZ=UTC,
so every file name is the UTC wall-clock start of that segment.
"""

import asyncio
import collections
import logging
import os
from pathlib import Path

from app.recording.buffer import FFMPEG_TEMPLATE

log = logging.getLogger("clipper.recording")

STOP_TIMEOUT = 10


def source_argv(platform: str, stream_url: str, quality: str, streamlink: str = "streamlink",
                ffmpeg: str = "ffmpeg", stream_id: str | None = None) -> list[str]:
    if platform == "twitch":
        return [streamlink, "--stdout", "--loglevel", "warning", stream_url, quality]
    if platform == "youtube":
        # The exact broadcast (a channel can have several lives at once); Streamlink's youtube plugin
        # accepted watch?v=, /@handle/live and /channel/<id>/live in a check on 2026-11-17.
        url = f"https://www.youtube.com/watch?v={stream_id}" if stream_id else stream_url.rstrip("/") + "/live"
        return [streamlink, "--stdout", "--loglevel", "warning", url, quality]
    if platform == "simulated":
        return [ffmpeg, "-hide_banner", "-loglevel", "error", "-re",
                "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                # quiet tone with a loud 3 s burst every 3 minutes, so detection has moments to find
                "-af", "volume='if(lt(mod(t,180),3),1,0.08)':eval=frame",
                "-c:v", "libx264", "-preset", "veryfast", "-g", "60", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-f", "mpegts", "pipe:1"]
    raise ValueError(f"no recording source for platform {platform!r}")


def segmenter_argv(directory: Path, segment_seconds: int, ffmpeg: str = "ffmpeg") -> list[str]:
    # Short probe: the first segment is only created after probing, and its name is its creation time.
    return [ffmpeg, "-hide_banner", "-loglevel", "error",
            "-analyzeduration", "1000000", "-probesize", "2000000", "-i", "pipe:0",
            "-map", "0:v?", "-map", "0:a?", "-c", "copy",
            "-f", "segment", "-segment_time", str(segment_seconds), "-segment_format", "mpegts",
            "-reset_timestamps", "1", "-strftime", "1",
            str(Path(directory) / FFMPEG_TEMPLATE)]


class RecordingProcess:
    def __init__(self, source: list[str], segmenter: list[str]):
        self._source_argv = source
        self._segmenter_argv = segmenter
        self._source: asyncio.subprocess.Process | None = None
        self._segmenter: asyncio.subprocess.Process | None = None
        self._source_err: collections.deque[str] = collections.deque(maxlen=20)
        self._segmenter_err: collections.deque[str] = collections.deque(maxlen=20)
        self._drains: list[asyncio.Task] = []

    async def start(self) -> None:
        Path(self._segmenter_argv[-1]).parent.mkdir(parents=True, exist_ok=True)
        read_fd, write_fd = os.pipe()
        try:
            self._source = await asyncio.create_subprocess_exec(
                *self._source_argv, stdin=asyncio.subprocess.DEVNULL, stdout=write_fd,
                stderr=asyncio.subprocess.PIPE,
            )
            self._segmenter = await asyncio.create_subprocess_exec(
                *self._segmenter_argv, stdin=read_fd, stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE, env={**os.environ, "TZ": "UTC"},
            )
        finally:
            os.close(read_fd)
            os.close(write_fd)
        for proc, sink in ((self._source, self._source_err), (self._segmenter, self._segmenter_err)):
            if proc and proc.stderr:
                self._drains.append(asyncio.create_task(self._drain(proc.stderr, sink)))

    @staticmethod
    async def _drain(stream: asyncio.StreamReader, sink: collections.deque) -> None:
        while line := await stream.readline():
            text = line.decode(errors="replace").strip()
            if text:
                sink.append(text)

    @property
    def running(self) -> bool:
        procs = [p for p in (self._source, self._segmenter) if p is not None]
        return bool(procs) and all(p.returncode is None for p in procs)

    @property
    def last_error(self) -> str | None:
        # The source's own message (e.g. "No playable streams found") explains more than the
        # segmenter's resulting "invalid data" on an empty pipe.
        lines = self._source_err or self._segmenter_err
        return " | ".join(list(lines)[-3:]) or None

    async def _end(self, proc: asyncio.subprocess.Process | None) -> None:
        if proc is None or proc.returncode is not None:
            return
        try:
            proc.terminate()
            await asyncio.wait_for(proc.wait(), STOP_TIMEOUT)
        except ProcessLookupError:
            pass
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()

    async def stop(self) -> None:
        # Stop the source first: the segmenter then sees EOF and closes its last segment cleanly.
        await self._end(self._source)
        if self._segmenter and self._segmenter.returncode is None:
            try:
                await asyncio.wait_for(self._segmenter.wait(), STOP_TIMEOUT)
            except asyncio.TimeoutError:
                await self._end(self._segmenter)
        for task in self._drains:
            try:
                await asyncio.wait_for(task, 2)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                task.cancel()
        self._drains.clear()


async def start_recording_process(source: list[str], segmenter: list[str], directory: Path) -> RecordingProcess:
    proc = RecordingProcess(source, segmenter)
    await proc.start()
    return proc
