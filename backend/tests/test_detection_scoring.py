"""Signal-based moment detection: baselines, weighted scoring and clustering (pure logic)."""

import random
from datetime import datetime, timedelta, timezone

import pytest

from app.detection.scoring import Baseline, DetectorConfig, MomentDetector

T0 = datetime(2026, 11, 17, 20, tzinfo=timezone.utc)


def feed(det, seconds, values_at):
    """Feed one sample per second; values_at(i) -> {signal: value}. Returns all emitted moments."""
    out = []
    for i in range(seconds):
        out += det.add(T0 + timedelta(seconds=i), values_at(i))
    return out


def noisy(base, spread, seed=1):
    rng = random.Random(seed)
    return lambda: base + rng.uniform(-spread, spread)


def test_baseline_learns_the_streamers_normal_level():
    b = Baseline(half_life_seconds=60, warmup_samples=30)
    rng = random.Random(0)
    for _ in range(300):
        b.update(10 + rng.uniform(-1, 1))
    assert b.ready
    assert b.mean == pytest.approx(10, abs=0.5)
    assert b.zscore(10) == pytest.approx(0, abs=1)
    assert b.zscore(20) > 5


def test_baseline_is_not_trusted_before_warmup():
    b = Baseline(half_life_seconds=60, warmup_samples=30)
    for _ in range(10):
        b.update(5)
    assert not b.ready
    assert b.zscore(500) == 0


def test_quiet_stream_produces_no_moments():
    det = MomentDetector(DetectorConfig())
    chat, audio = noisy(5, 2, 1), noisy(-30, 2, 2)
    assert feed(det, 600, lambda i: {"chat_rate": chat(), "audio_loudness": audio()}) == []


def test_chat_and_audio_spike_together_is_a_moment_at_the_peak():
    det = MomentDetector(DetectorConfig())
    chat, audio = noisy(5, 1, 1), noisy(-30, 1, 2)

    def values(i):
        if 300 <= i < 306:  # 6 s of hype, peak at 303
            bump = 3 - abs(303 - i)
            return {"chat_rate": 5 + 10 * bump, "audio_loudness": -30 + 6 * bump}
        return {"chat_rate": chat(), "audio_loudness": audio()}

    moments = feed(det, 400, values)
    assert len(moments) == 1
    m = moments[0]
    assert m.peak_at == T0 + timedelta(seconds=303)
    assert m.event_type == "combined"
    assert 0.5 <= m.engagement <= 1
    assert m.confidence >= 0.9  # both available signals agree
    assert set(m.signals) >= {"chat_rate", "audio_loudness"}


def test_a_loud_noise_alone_is_not_enough_when_chat_is_available():
    det = MomentDetector(DetectorConfig())
    chat, audio, reactions = noisy(5, 1, 1), noisy(-30, 1, 2), noisy(1, 1, 3)

    def values(i):
        a = -5 if i == 300 else audio()  # one very loud second, chat does not react
        return {"chat_rate": chat(), "reaction_rate": reactions(), "audio_loudness": a}  # as the worker sends them

    assert feed(det, 400, values) == []


def test_with_only_audio_available_a_strong_audio_spike_counts():
    det = MomentDetector(DetectorConfig())
    audio = noisy(-30, 1, 2)

    def values(i):
        return {"audio_loudness": -8 if 300 <= i < 304 else audio()}

    moments = feed(det, 400, values)
    assert len(moments) == 1
    assert moments[0].event_type == "audio_spike"
    assert moments[0].confidence < 0.9  # a single signal is less certain


def test_one_long_hype_is_one_moment_not_many():
    det = MomentDetector(DetectorConfig(merge_gap_seconds=30))
    chat, audio = noisy(5, 1, 1), noisy(-30, 1, 2)

    def values(i):
        if 300 <= i < 360 and i % 10 < 6:  # bursts every 10 s for a minute
            return {"chat_rate": 40, "audio_loudness": -12}
        return {"chat_rate": chat(), "audio_loudness": audio()}

    assert len(feed(det, 500, values)) == 1


def test_two_moments_far_apart_are_both_reported():
    det = MomentDetector(DetectorConfig(merge_gap_seconds=30))
    chat, audio = noisy(5, 1, 1), noisy(-30, 1, 2)

    def values(i):
        if 300 <= i < 304 or 500 <= i < 504:
            return {"chat_rate": 40, "audio_loudness": -12}
        return {"chat_rate": chat(), "audio_loudness": audio()}

    moments = feed(det, 700, values)
    assert [m.peak_at.second for m in moments] == [(T0 + timedelta(seconds=300)).second,
                                                    (T0 + timedelta(seconds=500)).second]


def test_moment_is_only_emitted_after_its_window_closes():
    det = MomentDetector(DetectorConfig(merge_gap_seconds=30))
    chat = noisy(5, 1, 1)
    early = feed(det, 310, lambda i: {"chat_rate": 50 if 300 <= i < 304 else chat()})
    assert early == []  # still inside the merge window
    late = []
    for i in range(310, 340):
        late += det.add(T0 + timedelta(seconds=i), {"chat_rate": chat()})
    assert len(late) == 1


def test_flush_emits_a_pending_moment_when_the_stream_ends():
    det = MomentDetector(DetectorConfig())
    chat = noisy(5, 1, 1)
    feed(det, 304, lambda i: {"chat_rate": 50 if i >= 300 else chat()})
    assert len(det.flush()) == 1
    assert det.flush() == []


def test_weights_are_configurable():
    cfg = DetectorConfig(weights={"chat_rate": 0.0, "audio_loudness": 1.0})
    det = MomentDetector(cfg)
    chat, audio = noisy(5, 1, 1), noisy(-30, 1, 2)

    def values(i):
        return {"chat_rate": 60 if 300 <= i < 304 else chat(), "audio_loudness": audio()}

    assert feed(det, 400, values) == []  # chat ignored entirely
