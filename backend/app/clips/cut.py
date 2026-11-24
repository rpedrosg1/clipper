"""Where a clip starts and ends (M10): on complete sentences, never cutting the peak or the reaction to it.

Only trims: the moment video is 40 s before and 15 s after the peak, and nothing outside it exists any more.
"""

from app.clips.subtitles import Word

SENTENCE_END = (".", "!", "?", "…")
PAUSE = 0.7          # a silence this long also ends a sentence
MID_SPEECH = 0.6     # a word this close to the edge of the video means it was cut while talking
MAX_LEAD_TRIM = 12.0  # the start moves at most this far
BEFORE_PEAK = 5.0    # the clip keeps at least this much before the peak
AFTER_PEAK = 3.0     # ... and at least this much after it
PAD = 0.25           # breathing room around the first and last word


def _ends_sentence(words: list[Word], i: int) -> bool:
    if words[i].text.rstrip("\"'»)").endswith(SENTENCE_END):
        return True
    return i + 1 < len(words) and words[i + 1].start - words[i].end >= PAUSE


def sentence_cut(words: list[Word], peak: float, duration: float) -> tuple[float, float]:
    """(start, end) in seconds of the moment video. The whole video when there is nothing better."""
    start, end = 0.0, duration
    if not words:
        return start, end

    first = words[0].text.lstrip("\"'«(¿¡")
    if words[0].start < MID_SPEECH or first[:1].islower():  # mid-sentence (sentences start with a capital)
        for i in range(len(words) - 1):
            nxt = words[i + 1]
            if nxt.start > MAX_LEAD_TRIM:
                break
            if _ends_sentence(words, i):
                candidate = max(words[i].end, nxt.start - PAD)
                if candidate <= peak - BEFORE_PEAK:
                    start = candidate
                break

    if words[-1].end > duration - MID_SPEECH:  # ends mid-sentence: stop after the last complete one
        for j in range(len(words) - 2, -1, -1):
            if words[j].end < peak + AFTER_PEAK:
                break
            if _ends_sentence(words, j):
                end = min(words[j].end + PAD * 2, words[j + 1].start, duration)
                break

    return round(start, 2), round(end, 2)


def shift_words(words: list[Word], start: float, end: float) -> list[Word]:
    """The words said inside [start, end), with times counted from the start of the clip."""
    return [Word(w.text, max(0.0, w.start - start), min(end, w.end) - start)
            for w in words if w.end > start and w.start < end]
