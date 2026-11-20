"""First title and hashtags of a clip, without AI: only what is known, so nothing is invented.

The title is something actually said around the peak of the moment; the hashtags are the streamer, the game
and words repeated in the clip. They are a starting point: the user reviews and edits them before approving.
"""

import re
import unicodedata
from collections import Counter

BEFORE_PEAK = 20  # reactions and what caused them
AFTER_PEAK = 3
SENTENCE_GAP = 1.0  # seconds of silence that end a sentence
MIN_TITLE_CHARS, MAX_TITLE_CHARS = 8, 60
MIN_KEYWORD_CHARS = 5
MAX_HASHTAGS = 5
GAME_ALIASES = {  # the names people actually search for
    "grand theft auto vi": ["GTA6", "GTAVI"],
    "grand theft auto v": ["GTA5", "GTAV"],
    "red dead redemption 2": ["RDR2"],
    "escape from tarkov": ["Tarkov", "EFT"],
    "league of legends": ["LoL"],
    "counter-strike": ["CS2"],
    "counter-strike 2": ["CS2"],
    "call of duty: warzone": ["Warzone"],
}
_ENDINGS = (".", "!", "?", "…")
_WORD = re.compile(r"\w+", re.U)

SWEAR_WORDS = {
    "merda", "caralho", "porra", "foda", "fodase", "foder", "fodido", "cona", "puta", "puto", "bosta", "cacete",
    "fuck", "fucking", "fucked", "fucker", "shit", "bitch", "asshole", "bastard", "dick", "cunt", "nigga",
    "mierda", "joder", "coño", "scheisse", "scheiße",
}
COMMON_WORDS = {
    "porque", "quando", "agora", "ainda", "muito", "estou", "estas", "estes", "esses", "essas", "aquele", "aquela",
    "depois", "antes", "sobre", "entao", "assim", "tudo", "nada", "mesmo", "outra", "outro", "fazer", "vamos",
    "acho", "voce", "voces", "nunca", "sempre", "gente", "coisa", "coisas", "aqui", "where", "there", "their",
    "about", "would", "could", "should", "right", "think", "really", "going", "gonna", "wanna", "because", "people",
    "thing", "things", "these", "those", "which", "while", "after", "before", "never", "still", "porque", "cuando",
    "ahora", "tengo", "tienes", "quiero", "nicht", "keine", "einen", "einem", "aber", "schon",
}


def _plain(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def _sentences(cues: list[dict]) -> list[dict]:
    out: list[dict] = []
    current: dict | None = None
    for cue in cues:
        text = cue["text"].strip()
        if current and cue["start"] - current["end"] <= SENTENCE_GAP:
            current["text"] += f" {text}"
            current["end"] = cue["end"]
        else:
            current = {"start": cue["start"], "end": cue["end"], "text": text}
            out.append(current)
        if text.endswith(_ENDINGS):
            current = None
    return out


def _usable(text: str) -> bool:
    words = _words(text)
    return (MIN_TITLE_CHARS <= len(text) <= MAX_TITLE_CHARS and len(words) >= 2
            and not SWEAR_WORDS.intersection(words))


def _short_names(category: str | None, extra: dict | None) -> list[str]:
    if not category:
        return []
    known = {**GAME_ALIASES, **{k.lower(): v for k, v in (extra or {}).items()}}
    return known.get(category.lower(), [])


def suggest_title(cues: list[dict], peak_seconds: float, streamer: str, category: str | None,
                  aliases: dict | None = None) -> str:
    best, best_score = None, None
    for sentence in _sentences(cues):
        text = sentence["text"].rstrip(",;: ")
        if not peak_seconds - BEFORE_PEAK <= sentence["start"] <= peak_seconds + AFTER_PEAK or not _usable(text):
            continue
        emphasis = 3 if text.endswith("!") else 2 if text.endswith("?") else 0
        score = emphasis - abs(peak_seconds - sentence["end"]) / 10
        if best_score is None or score > best_score:
            best, best_score = text, score
    if best:
        return best[0].upper() + best[1:]
    short = _short_names(category, aliases)
    game = short[0] if short else category
    return f"{streamer} em {game}" if game else f"Momento de {streamer}"


def _game_tag(category: str) -> str:
    return "".join(w[0].upper() + w[1:] for w in _WORD.findall(_plain(category)))


def suggest_hashtags(streamer: str, category: str | None, cues: list[dict], aliases: dict | None = None) -> str:
    tags = [f"#{_plain(streamer).lower()}"]
    used = {_plain(streamer).lower()}
    short = _short_names(category, aliases)
    game_tags = short or ([_game_tag(category)] if category and _game_tag(category) else [])
    tags += [f"#{tag}" for tag in game_tags]
    used.update(tag.lower() for tag in game_tags)
    used.update(_words(_plain(category or "")))
    counts = Counter(_plain(w) for cue in cues for w in _words(cue["text"]) if w not in SWEAR_WORDS)
    for word, count in counts.most_common():
        if len(tags) >= MAX_HASHTAGS or count < 2:
            break
        if len(word) >= MIN_KEYWORD_CHARS and word not in COMMON_WORDS and word not in SWEAR_WORDS and word not in used:
            tags.append(f"#{word}")
    return " ".join(tags)


HIGHLIGHT_MIN_CHARS = 5
TWO_HIGHLIGHTS_FROM = 7  # words in a subtitle


def _highlight_rank(token: str) -> tuple | None:
    """Higher is stronger; None: never highlighted (short or common words)."""
    core = _plain(re.sub(r"[^\w]", "", token)).lower()
    if not core:
        return None
    if any(ch.isdigit() for ch in core):
        return (3, len(core))
    letters = re.sub(r"[^\w]", "", token)
    if core in COMMON_WORDS or core in SWEAR_WORDS:
        return None
    if len(letters) >= 3 and letters.isupper():
        return (2, len(core))
    if len(core) < HIGHLIGHT_MIN_CHARS:
        return None
    return (1 if token.endswith("!") else 0, len(core))


def highlight_words(cues: list[dict], color: str = "yellow") -> list[list[dict]]:
    """Word styles per subtitle: its strongest word or two, in `color` and bold.

    No AI: numbers first, then shouted words (capitals or "!"), then the longest uncommon word.
    A subtitle already styled by hand is left as it is.
    """
    out = []
    for cue in cues:
        if cue.get("styles"):
            out.append(list(cue["styles"]))
            continue
        tokens = cue["text"].split()
        ranked = sorted(((r, i) for i, t in enumerate(tokens) if (r := _highlight_rank(t)) is not None), reverse=True)
        keep = 2 if len(tokens) >= TWO_HIGHLIGHTS_FROM else 1
        out.append([{"word": i, "color": color, "bold": True} for _, i in sorted(ranked[:keep], key=lambda x: x[1])])
    return out
