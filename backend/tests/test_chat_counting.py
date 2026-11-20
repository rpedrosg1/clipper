"""Chat signal: classify messages, count per second, store next to the buffer."""

from datetime import datetime, timedelta, timezone

from app.chat.counter import ChatAggregator, classify
from app.chat.store import ChatStore

T0 = datetime(2026, 11, 17, 20, 0, 0, tzinfo=timezone.utc)


def event(text, emotes=0):
    fragments = [{"type": "text", "text": text}] + [{"type": "emote", "text": "Kappa", "emote": {"id": "25"}}] * emotes
    return {"message": {"text": text, "fragments": fragments}}


def test_classify_counts_emotes_and_laughter_in_several_languages():
    assert classify(event("hello there")) == {"m": 1, "e": 0, "l": 0, "c": 0, "s": 0}
    assert classify(event("KEKW", emotes=1)) == {"m": 1, "e": 1, "l": 1, "c": 0, "s": 0}
    assert classify(event("kkkkkkk")) == {"m": 1, "e": 0, "l": 1, "c": 0, "s": 0}
    assert classify(event("ahahahah que isto")) == {"m": 1, "e": 0, "l": 1, "c": 0, "s": 1}  # "que isto": surprise
    assert classify(event("LMAOOO")) == {"m": 1, "e": 0, "l": 1, "c": 0, "s": 0}
    assert classify(event("lollipop")) == {"m": 1, "e": 0, "l": 0, "c": 0, "s": 0}  # not a laugh
    assert classify({"message": {"text": "", "fragments": None}}) == {"m": 1, "e": 0, "l": 0, "c": 0, "s": 0}


def test_aggregator_reports_every_finished_second_including_silent_ones():
    agg = ChatAggregator()
    agg.watch("s1", since=T0)
    agg.add("s1", T0 + timedelta(seconds=0.2), {"m": 1, "e": 1, "l": 0})
    agg.add("s1", T0 + timedelta(seconds=0.9), {"m": 1, "e": 0, "l": 1})
    agg.add("s1", T0 + timedelta(seconds=2.5), {"m": 1, "e": 0, "l": 0})
    out = agg.flush(T0 + timedelta(seconds=3.1))  # seconds 0, 1, 2 are complete
    zero = {"c": 0, "s": 0, "u": 0, "r": 0}  # no author given: nobody to count as a person or a repeat
    assert out["s1"] == [
        (T0, {"m": 2, "e": 1, "l": 1, **zero}),
        (T0 + timedelta(seconds=1), {"m": 0, "e": 0, "l": 0, **zero}),
        (T0 + timedelta(seconds=2), {"m": 1, "e": 0, "l": 0, **zero}),
    ]
    assert agg.flush(T0 + timedelta(seconds=3.5)) == {"s1": []}


def test_unwatched_channels_are_ignored():
    agg = ChatAggregator()
    agg.add("ghost", T0, {"m": 1, "e": 0, "l": 0})
    assert agg.flush(T0 + timedelta(seconds=5)) == {}


def test_store_round_trip_and_coverage(tmp_path):
    store = ChatStore(tmp_path)
    store.write("s1", [(T0, {"m": 3, "e": 1, "l": 0}), (T0 + timedelta(seconds=1), {"m": 0, "e": 0, "l": 0})])
    store.write("s1", [(T0 + timedelta(seconds=61), {"m": 5, "e": 0, "l": 2})])  # next minute file
    got = store.read("s1", T0, T0 + timedelta(seconds=70))
    assert got[T0] == {"m": 3, "e": 1, "l": 0}
    assert got[T0 + timedelta(seconds=1)] == {"m": 0, "e": 0, "l": 0}  # silent but covered
    assert got[T0 + timedelta(seconds=61)]["l"] == 2
    assert T0 + timedelta(seconds=30) not in got  # not covered: no chat data
    assert store.read("other", T0, T0 + timedelta(seconds=70)) == {}


def test_store_prunes_old_minutes(tmp_path):
    store = ChatStore(tmp_path)
    store.write("s1", [(T0, {"m": 1, "e": 0, "l": 0})])
    store.write("s1", [(T0 + timedelta(minutes=10), {"m": 1, "e": 0, "l": 0})])
    store.prune(keep_seconds=300, now=T0 + timedelta(minutes=10, seconds=5))
    assert T0 not in store.read("s1", T0, T0 + timedelta(minutes=11))
    assert T0 + timedelta(minutes=10) in store.read("s1", T0, T0 + timedelta(minutes=11))
