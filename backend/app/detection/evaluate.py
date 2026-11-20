"""What other detection settings would do to the moments already rated (M6). Pure logic, no I/O.

Each moment keeps what was measured at its peak (z of chat and reactions, dB of audio above the usual level),
so its score can be recomputed with other weights, threshold or audio limits, the same way the detector does.

Limits: only moments that were found can be judged. A setting that would find new moments, or move the peak
inside a moment, cannot be measured here.
"""

from app.detection.scoring import DetectorConfig

_CFG = DetectorConfig()

# Signals recorded but not scored yet: None when the moment has no such measurement (older ones).
EXTRAS = {
    "viewer_clips": lambda s: s["viewer_clips"].get("count", 0) > 0 if "viewer_clips" in s else None,
    "clip_requests": lambda s: s["chat_extra"].get("clip_requests", 0) > 0 if s.get("chat_extra") else None,
}


def _signal_score(name: str, s: dict, cfg: DetectorConfig) -> float:
    if name == "audio_loudness" and "above_db" in s:
        span = cfg.audio_high_db - cfg.audio_low_db
        return min(1.0, max(0.0, (s["above_db"] - cfg.audio_low_db) / span))
    if "z" in s:
        return min(1.0, max(0.0, (s["z"] - cfg.z_low) / (cfg.z_high - cfg.z_low)))
    return float(s.get("score", 0))  # older moments: only the score was kept


def rescore(signals: dict, weights: dict, cfg: DetectorConfig = _CFG) -> float | None:
    """Engagement with these weights, or None when the detector would not even consider it."""
    used = {n: s for n, s in (signals or {}).items() if weights.get(n, 0) > 0 and isinstance(s, dict)}
    if not used:
        return None
    scores = {n: _signal_score(n, s, cfg) for n, s in used.items()}
    if set(scores) == {"audio_loudness"} and scores["audio_loudness"] < 1:
        return None  # audio alone counts only when very loud
    available = sum(weights[n] for n in scores)
    return sum(weights[n] * scores[n] for n in scores) / available


def evaluate(rows: list[dict], weights: dict, threshold: float, cfg: DetectorConfig = _CFG) -> dict:
    """rows: {"rating", "reason", "signals"}. How many good and bad moments these settings would keep."""
    out = {"good": {"total": 0, "kept": 0}, "bad": {"total": 0, "kept": 0}, "reasons": {}, "extras": {
        name: {"good": {"measured": 0, "with": 0}, "bad": {"measured": 0, "with": 0}} for name in EXTRAS}}
    for row in rows:
        if row["rating"] not in ("good", "bad"):
            continue
        score = rescore(row["signals"], weights, cfg)
        kept = int(score is not None and score >= threshold)
        out[row["rating"]]["total"] += 1
        out[row["rating"]]["kept"] += kept
        for name, present in EXTRAS.items():  # recorded only (M7): do good moments have them more often?
            value = present(row["signals"] or {})
            if value is not None:
                out["extras"][name][row["rating"]]["measured"] += 1
                out["extras"][name][row["rating"]]["with"] += int(value)
        if row["rating"] == "bad" and row.get("reason"):
            bucket = out["reasons"].setdefault(row["reason"], {"total": 0, "kept": 0})
            bucket["total"] += 1
            bucket["kept"] += kept
    return out
