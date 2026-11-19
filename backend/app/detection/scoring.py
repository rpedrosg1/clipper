"""Cheap, signal-based moment detection (Phase 4, step 1). Pure logic, no I/O.

One sample per second per streamer: {signal_name: value}, e.g. chat messages per second,
audio loudness (dB), emotes + laughs per second. Each signal is compared with the streamer's own
recent normal and turned into a 0..1 score: chat and reactions by standard deviations (exponentially
weighted mean/variance), audio by decibels above its usual level (see AudioLevel). The weighted
average of the available signals is the engagement; agreement between signals is the confidence.
Candidate seconds close together form one moment, reported once its window has closed.

Default weights (2026-11-18): the first 12 rated moments were all bad ("nothing happened"), and all had
a chat spike with a calm stream. Chat alone must therefore stay below the usual threshold: a moment
needs chat plus reactions, or chat plus something audible in the stream.
"""

import bisect
import math
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta

EVENT_TYPE = {"chat_rate": "chat_spike", "audio_loudness": "audio_spike", "reaction_rate": "reaction"}


class Baseline:
    """Exponentially weighted mean/variance; unbiased during warm-up (alpha >= 1/n)."""

    def __init__(self, half_life_seconds: float = 300, warmup_samples: int = 60, min_std: float = 0.5):
        self._alpha = 1 - 0.5 ** (1 / half_life_seconds)
        self._warmup = warmup_samples
        self._min_std = min_std
        self.n = 0
        self.mean = 0.0
        self.var = 0.0

    @property
    def ready(self) -> bool:
        return self.n >= self._warmup

    @property
    def std(self) -> float:
        return max(math.sqrt(self.var), self._min_std)

    def update(self, x: float) -> None:
        self.n += 1
        a = max(self._alpha, 1 / self.n)
        diff = x - self.mean
        incr = a * diff
        self.mean += incr
        self.var = (1 - a) * (self.var + diff * incr)

    def zscore(self, x: float) -> float:
        return (x - self.mean) / self.std if self.ready else 0.0


class AudioLevel:
    """How far the last seconds are above the streamer's usual level, in dB.

    Measured on real streams (2026-11-18): the pauses in speech give loudness a deviation of 5-14 dB, so a
    shout was rarely 2 deviations above the mean and audio scored 0 on every moment. The median of the
    last minutes ignores pauses and shouts alike, and a few seconds of average energy ignore single words.
    """

    def __init__(self, window_seconds: int = 300, warmup_samples: int = 60, smooth_seconds: int = 3):
        self._window = window_seconds
        self._warmup = warmup_samples
        self._recent_power: deque[float] = deque(maxlen=max(1, smooth_seconds))
        self._levels: deque[float] = deque()
        self._sorted: list[float] = []

    def add(self, db: float) -> tuple[float, float]:
        """Returns (level over the last seconds, dB above the usual level; 0 while still learning)."""
        self._recent_power.append(10 ** (db / 10))
        level = 10 * math.log10(sum(self._recent_power) / len(self._recent_power))
        above = level - self._sorted[len(self._sorted) // 2] if len(self._sorted) >= self._warmup else 0.0
        bisect.insort(self._sorted, level)
        self._levels.append(level)
        if len(self._levels) > self._window:
            self._sorted.pop(bisect.bisect_left(self._sorted, self._levels.popleft()))
        return level, above


@dataclass(frozen=True)
class DetectorConfig:
    weights: dict = field(default_factory=lambda: {"chat_rate": 0.35, "audio_loudness": 0.4, "reaction_rate": 0.25})
    z_low: float = 2.0  # below this, a signal scores 0
    z_high: float = 6.0  # at or above this, a signal scores 1
    audio_low_db: float = 6.0  # dB above the usual level where audio starts to count
    audio_high_db: float = 14.0  # dB above the usual level where audio scores 1
    audio_smooth_seconds: int = 3
    audio_window_seconds: int = 300
    active_score: float = 0.25  # a signal "agrees" when its score is above this
    engagement_threshold: float = 0.45
    merge_gap_seconds: int = 30  # candidates closer than this are the same moment
    audio_lookback_seconds: int = 20  # chat reacts after the event: a recent audio peak still backs it up
    half_life_seconds: float = 300
    warmup_samples: int = 60
    min_std: dict = field(default_factory=lambda: {"chat_rate": 0.5, "audio_loudness": 0.5, "reaction_rate": 0.5})


@dataclass(frozen=True)
class Moment:
    peak_at: datetime
    start_at: datetime
    end_at: datetime
    engagement: float
    confidence: float
    event_type: str
    signals: dict  # at the peak: {name: {"value", "z", "score"}}


@dataclass
class _Candidate:
    at: datetime
    engagement: float
    confidence: float
    z_total: float
    signals: dict
    event_type: str


class MomentDetector:
    """Per-streamer detector. Feed it with add(); it returns moments as their windows close."""

    def __init__(self, config: DetectorConfig):
        self.cfg = config
        self._baselines: dict[str, Baseline] = {}
        self._cluster: list[_Candidate] = []
        self._recent_audio: deque[tuple[datetime, dict]] = deque()
        self._audio_level = AudioLevel(config.audio_window_seconds, config.warmup_samples,
                                       config.audio_smooth_seconds)

    def _baseline(self, name: str) -> Baseline:
        if name not in self._baselines:
            self._baselines[name] = Baseline(
                self.cfg.half_life_seconds, self.cfg.warmup_samples, self.cfg.min_std.get(name, 0.5)
            )
        return self._baselines[name]

    def _score(self, z: float) -> float:
        return min(1.0, max(0.0, (z - self.cfg.z_low) / (self.cfg.z_high - self.cfg.z_low)))

    def _audio_signal(self, db: float) -> dict:
        level, above = self._audio_level.add(db)
        span = self.cfg.audio_high_db - self.cfg.audio_low_db
        score = min(1.0, max(0.0, (above - self.cfg.audio_low_db) / span))
        return {"value": round(level, 3), "above_db": round(above, 1), "score": round(score, 3)}

    def add(self, at: datetime, values: dict[str, float]) -> list[Moment]:
        signals = {}
        for name, value in values.items():
            if value is None or self.cfg.weights.get(name, 0) <= 0:
                continue
            if name == "audio_loudness":
                signals[name] = self._audio_signal(value)
                continue
            base = self._baseline(name)
            z = base.zscore(value)
            signals[name] = {"value": round(value, 3), "z": round(z, 2), "score": round(self._score(z), 3)}
            # A spike must not become the new normal: clip what the baseline learns.
            base.update(min(value, base.mean + 3 * base.std) if base.ready else value)

        self._use_recent_audio(at, signals)
        out = []
        if self._cluster and (at - self._cluster[-1].at).total_seconds() > self.cfg.merge_gap_seconds:
            out = self.flush()

        candidate = self._evaluate(at, signals)
        if candidate:
            self._cluster.append(candidate)
        return out

    def _use_recent_audio(self, at: datetime, signals: dict) -> None:
        """Viewers react seconds after what they heard: judge chat against the loudest recent second."""
        audio = signals.get("audio_loudness")
        if audio is None:
            return
        self._recent_audio.append((at, audio))
        oldest = at - timedelta(seconds=self.cfg.audio_lookback_seconds)
        while self._recent_audio[0][0] < oldest:
            self._recent_audio.popleft()
        if len(signals) == 1:  # no chat data: nothing is reacting, audio stands for itself
            return
        best_at, best = max(self._recent_audio, key=lambda item: item[1]["score"])
        if best["score"] > audio["score"]:
            signals["audio_loudness"] = {**best, "lag_seconds": int((at - best_at).total_seconds())}

    def _evaluate(self, at: datetime, signals: dict) -> _Candidate | None:
        if not signals:
            return None
        if set(signals) == {"audio_loudness"} and signals["audio_loudness"]["score"] < 1:
            return None  # nothing else to confirm it: only a very strong sound counts
        weights = {n: self.cfg.weights[n] for n in signals}
        total_weight = sum(self.cfg.weights.values())
        available = sum(weights.values())
        engagement = sum(weights[n] * s["score"] for n, s in signals.items()) / available
        if engagement < self.cfg.engagement_threshold:
            return None
        active = [n for n, s in signals.items() if s["score"] > self.cfg.active_score]
        agreement = sum(weights[n] for n in active) / available
        coverage = available / total_weight  # fewer signals available -> less certainty
        confidence = agreement * (0.6 + 0.4 * coverage)
        if len(active) > 1:
            event_type = "combined"
        else:
            event_type = EVENT_TYPE.get(active[0], active[0]) if active else "unknown"
        return _Candidate(at, round(engagement, 3), round(confidence, 3),
                          sum(s.get("z", s.get("above_db", 0)) for s in signals.values()), signals, event_type)

    def flush(self) -> list[Moment]:
        if not self._cluster:
            return []
        cluster, self._cluster = self._cluster, []
        peak = max(cluster, key=lambda c: (c.engagement, c.z_total))
        return [Moment(
            peak_at=peak.at,
            start_at=cluster[0].at,
            end_at=cluster[-1].at,
            engagement=peak.engagement,
            confidence=peak.confidence,
            event_type=peak.event_type,
            signals=peak.signals,
        )]


def window_for(moment: Moment, before_seconds: int = 40, after_seconds: int = 15) -> tuple[datetime, datetime]:
    """Clip window around a moment (spec: ~40 s before, ~15 s after; configurable)."""
    return moment.peak_at - timedelta(seconds=before_seconds), moment.peak_at + timedelta(seconds=after_seconds)
