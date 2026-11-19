"""Subtitles from local speech recognition (faster-whisper, MIT; "small" model, MIT, runs on CPU).

Checked on real moments (2026-11-18): with `multilingual` a Portuguese streamer playing a game with English
dialogue is transcribed in both languages; word probabilities filter out most of what it invents.
PyAV 's current version does not work with faster-whisper 1.2.1, so ffmpeg decodes the audio here.
"""

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

MIN_WORD_PROBABILITY = 0.45
MAX_NO_SPEECH_PROBABILITY = 0.6
SAMPLE_RATE = 16000
MIN_CUE_SECONDS = 0.5  # for words the recogniser returns without duration
BELOW_PICTURE = 70  # px between the picture and the subtitles
BOTTOM_SAFE_AREA = 480  # px kept free for the buttons and texts of Shorts/TikTok
ABOVE_PICTURE = 70  # px between the title and the picture
TITLE_LOWEST_START = 420  # the title never ends higher than this: the apps' top bar is above it
_HAS_LETTER = re.compile(r"\w", re.U)


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    text: str
    styles: tuple = ()  # per word: {"word": position, "color", "big", "bold"}


def cue_dict(cue: Cue) -> dict:
    out = {"start": cue.start, "end": cue.end, "text": cue.text}
    return {**out, "styles": list(cue.styles)} if cue.styles else out


@dataclass(frozen=True)
class Transcript:
    language: str | None
    words: list[Word]


def clean_words(raw_words) -> list[Word]:
    out = []
    for w in raw_words:
        text = w.word.strip()
        if w.probability >= MIN_WORD_PROBABILITY and _HAS_LETTER.search(text) and "¤" not in text:
            out.append(Word(text, float(w.start), float(w.end)))
    return out


def repair_cue_times(cues: list[dict]) -> list[dict]:
    """Every cue ends after it starts: as long as the minimum allows without covering the next one."""
    out = []
    for i, cue in enumerate(cues):
        start, end = cue["start"], cue["end"]
        if end <= start:
            following = cues[i + 1]["start"] if i + 1 < len(cues) else None
            longest = start + MIN_CUE_SECONDS
            end = round(min(longest, following) if following is not None and following > start else longest, 2)
        out.append({**cue, "end": end})
    return out


def group_cues(words: list[Word], max_words: int = 4, max_chars: int = 20, max_gap: float = 0.6,
               max_seconds: float = 2.5) -> list[Cue]:
    """Short groups of words, shown while they are said, ending where sentences and phrases end."""
    cues: list[Cue] = []
    current: list[Word] = []

    def close():
        if current:
            text = " ".join(w.text for w in current).rstrip(",;:")
            cues.append(Cue(round(current[0].start, 2), round(current[-1].end, 2), text))
            current.clear()

    for word in words:
        if current and (
            len(current) >= max_words
            or word.start - current[-1].end > max_gap
            or word.end - current[0].start > max_seconds
            or len(" ".join(w.text for w in current)) + 1 + len(word.text) > max_chars
        ):
            close()
        current.append(word)
        if word.text.endswith((".", "!", "?", "…")) or (word.text.endswith(",") and len(current) >= 2):
            close()
    close()
    return [Cue(**c) for c in repair_cue_times([cue_dict(c) for c in cues])]


def subtitle_top(source_width: int, source_height: int, width: int = 1080, height: int = 1920) -> int:
    """Automatic position: right below the picture, over the blurred background."""
    picture = min(height, round(width * source_height / source_width))
    return min((height + picture) // 2 + BELOW_PICTURE, height - BOTTOM_SAFE_AREA)


def title_bottom(source_width: int, source_height: int, width: int = 1080, height: int = 1920) -> int:
    """Automatic position: the title ends right above the picture, over the blurred background."""
    picture = min(height, round(width * source_height / source_width))
    return max((height - picture) // 2 - ABOVE_PICTURE, TITLE_LOWEST_START)


class WhisperTranscriber:
    """Loads the model on first use (downloaded once from Hugging Face into `download_root`)."""

    def __init__(self, model: str = "small", threads: int = 4, download_root: str | Path | None = None,
                 ffmpeg: str = "ffmpeg"):
        self._name, self._threads, self._root, self._ffmpeg = model, threads, download_root, ffmpeg
        self._model = None

    def _load(self):
        if self._model is None:
            import onnxruntime  # used by faster-whisper to find speech; reports usage to Microsoft by default

            onnxruntime.disable_telemetry_events()
            from faster_whisper import WhisperModel  # heavy: only the clip worker needs it

            self._model = WhisperModel(self._name, device="cpu", compute_type="int8", cpu_threads=self._threads,
                                       download_root=str(self._root) if self._root else None)
        return self._model

    def __call__(self, path: Path) -> Transcript:
        import numpy as np

        pcm = subprocess.run(
            [self._ffmpeg, "-v", "error", "-i", str(path), "-map", "0:a:0?", "-ac", "1", "-ar", str(SAMPLE_RATE),
             "-f", "f32le", "-"], capture_output=True, check=True, timeout=120).stdout
        if not pcm:
            return Transcript(None, [])
        segments, info = self._load().transcribe(
            np.frombuffer(pcm, dtype=np.float32), word_timestamps=True, vad_filter=True,
            condition_on_previous_text=False, multilingual=True)
        raw = [w for seg in segments if seg.no_speech_prob < MAX_NO_SPEECH_PROBABILITY for w in (seg.words or [])]
        return Transcript(info.language, clean_words(raw))
