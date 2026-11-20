"""Measuring detection (M6): why a moment was bad, and what other weights would do to the rated moments."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.detection.evaluate import evaluate, rescore
from app.models import DetectedEvent, Streamer

NOW = datetime(2026, 11, 19, 12, 0, tzinfo=timezone.utc)
W = {"chat_rate": 0.4, "audio_loudness": 0.2, "reaction_rate": 0.3}


def sig(chat_z=None, audio_db=None, reactions_z=None):
    out = {}
    if chat_z is not None:
        out["chat_rate"] = {"value": 5, "z": chat_z, "score": 0}
    if audio_db is not None:
        out["audio_loudness"] = {"value": -20, "above_db": audio_db, "score": 0}
    if reactions_z is not None:
        out["reaction_rate"] = {"value": 2, "z": reactions_z, "score": 0}
    return out


# ---------------------------------------------------------------- the same arithmetic as the detector
def test_scores_are_recomputed_from_what_was_measured():
    # chat z=6 -> 1, audio +10 dB -> 0.5, reactions z=4 -> 0.5
    assert rescore(sig(6, 10, 4), W) == pytest.approx((0.4 * 1 + 0.2 * 0.5 + 0.3 * 0.5) / 0.9)


def test_a_signal_with_no_weight_is_left_out():
    assert rescore(sig(6, 0, 2), {"chat_rate": 1, "audio_loudness": 0, "reaction_rate": 0}) == 1


def test_audio_alone_counts_only_when_very_loud():
    assert rescore(sig(audio_db=10), W) is None
    assert rescore(sig(audio_db=15), W) == 1


def test_old_moments_without_measurements_use_their_stored_score():
    assert rescore({"chat_rate": {"score": 0.8}}, {"chat_rate": 1, "audio_loudness": 0, "reaction_rate": 0}) == 0.8


# ---------------------------------------------------------------- comparing with the ratings
def rated(rating, signals, reason=None):
    return {"rating": rating, "reason": reason, "signals": signals}


def test_counts_how_many_good_and_bad_moments_would_still_be_found():
    rows = [rated("good", sig(6, 12, 6)), rated("good", sig(4, 0, 6)), rated("bad", sig(6, 0, 0), "nothing"),
            rated("bad", sig(2, 14, 2), "noise")]
    result = evaluate(rows, W, threshold=0.5)
    assert result["good"] == {"total": 2, "kept": 2}
    assert result["bad"] == {"total": 2, "kept": 0}
    assert result["reasons"] == {"nothing": {"total": 1, "kept": 0}, "noise": {"total": 1, "kept": 0}}


def test_a_higher_threshold_drops_more():
    rows = [rated("good", sig(4, 10, 4)), rated("bad", sig(5, 10, 3))]
    assert evaluate(rows, W, threshold=0.3)["good"]["kept"] == 1
    assert evaluate(rows, W, threshold=0.9)["good"]["kept"] == 0


# ---------------------------------------------------------------- reason of a bad rating
def moment(session_factory, rating=None, signals=None, at=NOW):
    with session_factory() as s:
        st = s.query(Streamer).first() or Streamer(platform="twitch", username="ana", stream_url="https://twitch.tv/ana")
        s.add(st)
        s.flush()
        e = DetectedEvent(streamer_id=st.id, platform="twitch", event_at=at, window_start=at - timedelta(seconds=40),
                          window_end=at + timedelta(seconds=15), event_type="combined", signals=signals or {},
                          confidence=0.6, engagement=0.6, rating=rating)
        s.add(e)
        s.commit()
        return e.id


def test_a_bad_rating_can_say_why(client, session_factory):
    mid = moment(session_factory)
    r = client.patch(f"/api/moments/{mid}", json={"rating": "bad", "reason": "just_talk"}).json()
    assert (r["rating"], r["rating_reason"]) == ("bad", "just_talk")
    assert client.patch(f"/api/moments/{mid}", json={"rating": "bad"}).json()["rating_reason"] is None


def test_only_bad_ratings_keep_a_reason(client, session_factory):
    mid = moment(session_factory)
    assert client.patch(f"/api/moments/{mid}", json={"rating": "good", "reason": "noise"}).json()["rating_reason"] is None
    assert client.patch(f"/api/moments/{mid}", json={"rating": "bad", "reason": "boring"}).status_code == 422


def test_the_reasons_are_listed_for_the_dashboard(client):
    reasons = client.get("/api/moments/rating-reasons").json()
    assert {r["id"] for r in reasons} >= {"nothing", "just_talk", "noise", "bad_cut", "repeated", "other"}


# ---------------------------------------------------------------- api
def test_evaluate_compares_proposed_and_saved_settings_without_saving(client, session_factory):
    moment(session_factory, "good", sig(6, 12, 6))
    moment(session_factory, "bad", sig(6, 0, 0), at=NOW + timedelta(minutes=5))
    moment(session_factory, None, sig(6, 0, 0), at=NOW + timedelta(minutes=9))  # not rated: not counted
    body = {"engagement_threshold": 0.5, "weights": W, "chat_offset_seconds": 0}
    r = client.post("/api/settings/detection/evaluate", json=body).json()
    assert r["proposed"]["good"] == {"total": 1, "kept": 1} and r["proposed"]["bad"] == {"total": 1, "kept": 0}
    assert set(r["current"]) >= {"good", "bad"} and r["rated"] == 2
    with session_factory() as s:
        from app.models import SystemConfiguration

        assert s.get(SystemConfiguration, "settings:detection") is None


def test_evaluate_refuses_invalid_settings(client):
    body = {"engagement_threshold": 2, "weights": W}
    assert client.post("/api/settings/detection/evaluate", json=body).status_code == 422


def test_unknown_moment_is_404(client):
    assert client.patch(f"/api/moments/{uuid.uuid4()}", json={"rating": "bad", "reason": "noise"}).status_code == 404
