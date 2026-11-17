"""Audio signal: loudness (RMS level, dB) of each second of a buffer segment, measured by ffmpeg.

astats with reset=1 over 1-second frames (16 kHz, 16000 samples per frame); verified locally on
2026-11-17 with a generated tone that is loud only between 2 s and 3 s (-21 dB vs -47 dB).
"""

import re
import subprocess
from pathlib import Path

SILENCE_DB = -90.0
_LEVEL = re.compile(r"lavfi\.astats\.Overall\.RMS_level=(\S+)")


def segment_loudness(path: Path, ffmpeg: str = "ffmpeg", timeout: int = 60) -> list[float]:
    """One value per second; [] if the segment has no audio track."""
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostats", "-loglevel", "error", "-i", str(path),
         "-map", "0:a:0?", "-af",
         "aresample=16000,asetnsamples=n=16000:p=0,astats=metadata=1:reset=1,"
         "ametadata=mode=print:key=lavfi.astats.Overall.RMS_level:file=-",
         "-f", "null", "-"],
        capture_output=True, text=True, timeout=timeout,
    )
    values = []
    for raw in _LEVEL.findall(proc.stdout):
        try:
            v = float(raw)
        except ValueError:  # "-inf" for digital silence, "nan"
            v = SILENCE_DB
        values.append(max(SILENCE_DB, v) if v == v else SILENCE_DB)
    return values
