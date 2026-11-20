"""Turn chat messages into per-second counts: messages, emotes, laughter, "clip!" requests and hype (M7),
plus different people writing in the last seconds and lines repeated by several people.

Who wrote and what they wrote are only held in memory for REPEAT_SECONDS to count them, never stored.
"""

import math
import re
import unicodedata
from collections import deque
from datetime import datetime, timedelta, timezone

ZERO = {"m": 0, "e": 0, "l": 0, "c": 0, "s": 0, "u": 0, "r": 0}
REPEAT_SECONDS = 10  # people and repeated lines are counted over this many seconds

# Viewers asking for a clip: "clip it", "clipa", "clipe", "clipem", "clip that" (not "clipboard", "eclipse").
_CLIP = re.compile(r"(?<![\w])(?:clip|clips|clipa|clipe|clipem|clipar|clipem|clipit|clipped|clipping)(?![\w])",
                   re.IGNORECASE)
# Shock and hype across languages and Twitch culture.
_HYPE = re.compile(
    r"(?<![\w])(?:omg|wtf|no+ ?way|po+g+(?:gers|champ)?|holy|insane|crazy|wow+|no{3,}|caralho|cara+lho|"
    r"meu deus|que isto|incr[ií]vel|brutal|absurdo|dios m[ií]o|madre m[ií]a)(?![\w])|[\U0001F631\U0001F92F\U0001F525]",
    re.IGNORECASE,
)

# Laughter in chat, across languages and Twitch culture. Whole words only ("lollipop" is not a laugh).
_LAUGH = re.compile(
    r"(?<![\w])(?:"
    r"kekw|kekl|lulw?|omegalul|icant|pepelaugh|lmf?ao+|rofl|lo+l+|xd+|"
    r"k{3,}|a?(?:ha){2,}h?|(?:he){2,}h?|(?:ja){2,}|(?:rs){2,}"
    r")(?![\w])|[\U0001F602\U0001F923]",
    re.IGNORECASE,
)


def text_counts(text: str) -> dict:
    """Laugh, clip request and hype flags of one message (0/1 each)."""
    return {"l": 1 if _LAUGH.search(text) else 0, "c": 1 if _CLIP.search(text) else 0,
            "s": 1 if _HYPE.search(text) else 0}


def classify(event: dict) -> dict:
    """One EventSub channel.chat.message event -> {"m": 1, "e": emotes, "l", "c", "s": 0/1}."""
    message = event.get("message") or {}
    text = message.get("text") or ""
    fragments = message.get("fragments") or []
    emotes = sum(1 for f in fragments if f.get("type") == "emote")
    return {"m": 1, "e": emotes, **text_counts(text)}


def line_key(text: str) -> str:
    """Same line for "LMAO", "lmao" and "LMAO!!": letters and digits only, lower case, no accents."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", plain) or text.strip()


def chat_extra(rows: dict, peak: datetime, before: int = 15, after: int = 15) -> dict | None:
    """Around the peak: most different people, repeated lines, clip requests and hype. None without chat data."""
    near = [rows[t] for t in (peak + timedelta(seconds=i) for i in range(-before, after + 1)) if t in rows]
    if not near:
        return None
    return {"people": max(r.get("u", 0) for r in near), "repeated": sum(r.get("r", 0) for r in near),
            "clip_requests": sum(r.get("c", 0) for r in near), "hype": sum(r.get("s", 0) for r in near)}


def _second(at: datetime) -> int:
    return math.floor(at.timestamp())


class ChatAggregator:
    """Per-channel counters; flush() returns every finished second, silent ones included."""

    def __init__(self):
        self._cursor: dict[str, int] = {}
        self._buckets: dict[str, dict[int, dict]] = {}
        self._who: dict[str, deque] = {}  # (second, who): in memory only
        self._lines: dict[str, deque] = {}  # (second, who, line key): in memory only

    def watch(self, channel: str, since: datetime) -> None:
        if channel not in self._cursor:
            self._cursor[channel] = _second(since)
            self._buckets[channel] = {}

    def unwatch(self, channel: str) -> None:
        self._cursor.pop(channel, None)
        self._buckets.pop(channel, None)
        self._who.pop(channel, None)
        self._lines.pop(channel, None)

    @property
    def channels(self) -> set[str]:
        return set(self._cursor)

    def add(self, channel: str, at: datetime, counts: dict, who: str | None = None, text: str | None = None) -> None:
        if channel not in self._cursor:
            return
        sec = _second(at)
        if sec < self._cursor[channel]:
            return  # that second was already reported
        bucket = self._buckets[channel].setdefault(sec, dict(ZERO))
        for k, v in counts.items():
            bucket[k] = bucket.get(k, 0) + v
        if who is None:
            return
        self._who.setdefault(channel, deque()).append((sec, who))
        if text:
            lines = self._lines.setdefault(channel, deque())
            while lines and lines[0][0] <= sec - REPEAT_SECONDS:
                lines.popleft()
            key = line_key(text)
            said = [w for s, w, k in lines if k == key]
            if said and who not in said:  # someone else said it, and this person had not
                bucket["r"] += 1
            lines.append((sec, who, key))

    def _people(self, channel: str, sec: int) -> int:
        who = self._who.get(channel)
        if not who:
            return 0
        while who and who[0][0] <= sec - REPEAT_SECONDS:
            who.popleft()
        return len({w for s, w in who if s <= sec})

    def flush(self, now: datetime, channels: set[str] | None = None) -> dict[str, list[tuple[datetime, dict]]]:
        upto = _second(now)  # seconds < upto are finished
        out = {}
        for channel, cursor in self._cursor.items():
            if channels is not None and channel not in channels:
                continue
            buckets = self._buckets[channel]
            rows = []
            for sec in range(cursor, upto):
                row = buckets.pop(sec, dict(ZERO))
                row["u"] = self._people(channel, sec)
                rows.append((datetime.fromtimestamp(sec, timezone.utc), row))
            self._cursor[channel] = max(cursor, upto)
            out[channel] = rows
        return out
