"""Turn chat messages into per-second counts: messages, emotes and laughter."""

import math
import re
from datetime import datetime, timezone

ZERO = {"m": 0, "e": 0, "l": 0}

# Laughter in chat, across languages and Twitch culture. Whole words only ("lollipop" is not a laugh).
_LAUGH = re.compile(
    r"(?<![\w])(?:"
    r"kekw|kekl|lulw?|omegalul|icant|pepelaugh|lmf?ao+|rofl|lo+l+|xd+|"
    r"k{3,}|a?(?:ha){2,}h?|(?:he){2,}h?|(?:ja){2,}|(?:rs){2,}"
    r")(?![\w])|[\U0001F602\U0001F923]",
    re.IGNORECASE,
)


def classify(event: dict) -> dict:
    """One EventSub channel.chat.message event -> {"m": 1, "e": emotes, "l": 0/1}."""
    message = event.get("message") or {}
    text = message.get("text") or ""
    fragments = message.get("fragments") or []
    emotes = sum(1 for f in fragments if f.get("type") == "emote")
    return {"m": 1, "e": emotes, "l": 1 if _LAUGH.search(text) else 0}


def _second(at: datetime) -> int:
    return math.floor(at.timestamp())


class ChatAggregator:
    """Per-channel counters; flush() returns every finished second, silent ones included."""

    def __init__(self):
        self._cursor: dict[str, int] = {}
        self._buckets: dict[str, dict[int, dict]] = {}

    def watch(self, channel: str, since: datetime) -> None:
        if channel not in self._cursor:
            self._cursor[channel] = _second(since)
            self._buckets[channel] = {}

    def unwatch(self, channel: str) -> None:
        self._cursor.pop(channel, None)
        self._buckets.pop(channel, None)

    @property
    def channels(self) -> set[str]:
        return set(self._cursor)

    def add(self, channel: str, at: datetime, counts: dict) -> None:
        if channel not in self._cursor:
            return
        sec = _second(at)
        if sec < self._cursor[channel]:
            return  # that second was already reported
        bucket = self._buckets[channel].setdefault(sec, dict(ZERO))
        for k, v in counts.items():
            bucket[k] = bucket.get(k, 0) + v

    def flush(self, now: datetime, channels: set[str] | None = None) -> dict[str, list[tuple[datetime, dict]]]:
        upto = _second(now)  # seconds < upto are finished
        out = {}
        for channel, cursor in self._cursor.items():
            if channels is not None and channel not in channels:
                continue
            buckets = self._buckets[channel]
            rows = []
            for sec in range(cursor, upto):
                rows.append((datetime.fromtimestamp(sec, timezone.utc), buckets.pop(sec, dict(ZERO))))
            self._cursor[channel] = max(cursor, upto)
            out[channel] = rows
        return out
