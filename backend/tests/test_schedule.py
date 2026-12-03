"""Agenda (feature 1, 2026-12-03): publications sent at a chosen time, or several spaced out within allowed hours."""

import asyncio
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.models import AuditLog, Publication
from app.publishing.schedule import spaced_times
from tests.test_youtube_publish import (BODY, CHANNEL, FakeUpload, approved_clip, connected, media, queued,  # noqa: F401
                                        uploader, yt)
from app.publishing.worker import PublishWorker

LISBON = ZoneInfo("Europe/Lisbon")


def local(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=LISBON)


# ---------------------------------------------------------------- the times
def test_times_are_spaced_by_the_interval():
    times = spaced_times(local(2026, 12, 5, 10), 3, timedelta(minutes=30))
    assert times == [local(2026, 12, 5, 10), local(2026, 12, 5, 10, 30), local(2026, 12, 5, 11)]


def test_times_outside_the_allowed_hours_move_to_the_next_window():
    times = spaced_times(local(2026, 12, 5, 22), 4, timedelta(minutes=30), window=(time(12), time(23)))
    assert times == [local(2026, 12, 5, 22), local(2026, 12, 5, 22, 30), local(2026, 12, 6, 12), local(2026, 12, 6, 12, 30)]


def test_a_start_before_the_window_waits_for_it():
    assert spaced_times(local(2026, 12, 5, 8), 1, timedelta(hours=1), window=(time(12), time(23))) == [local(2026, 12, 5, 12)]


def test_times_follow_the_local_clock_across_daylight_saving():
    # 2027-03-28: Portugal moves from UTC+0 to UTC+1; "12:00 every day" stays 12:00 local
    times = spaced_times(local(2027, 3, 27, 12), 2, timedelta(hours=24), window=(time(12), time(13)))
    assert [t.astimezone(LISBON).hour for t in times] == [12, 12]
    assert times[1].astimezone(timezone.utc).hour == 11


# ---------------------------------------------------------------- the worker waits
def test_a_scheduled_publication_is_not_sent_before_its_time(session_factory, settings, media):  # noqa: F811
    at = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
    pid = queued(session_factory, approved_clip(session_factory, media), scheduled_at=at)
    fake = FakeUpload()
    w = PublishWorker(session_factory, settings.media_dir, connected(session_factory, settings), uploader(fake),
                      now=lambda: at - timedelta(minutes=1))
    assert asyncio.run(w.tick()) is False and fake.calls == []
    w._now = lambda: at
    asyncio.run(w.tick())
    with session_factory() as s:
        assert s.get(Publication, pid).status == "PUBLISHED"


# ---------------------------------------------------------------- API
def future(minutes=60):
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def test_one_clip_can_be_scheduled_and_moved(yt, session_factory, media):  # noqa: F811
    clip = approved_clip(session_factory, media)
    p = yt.post(f"/api/clips/{clip}/publications", json=BODY | {"scheduled_at": future(90)}).json()
    assert p["status"] == "QUEUED" and p["scheduled_at"] is not None
    moved = yt.patch(f"/api/publications/{p['id']}", json={"scheduled_at": future(180)})
    assert moved.status_code == 200 and moved.json()["scheduled_at"] > p["scheduled_at"]
    now = yt.patch(f"/api/publications/{p['id']}", json={"scheduled_at": None}).json()
    assert now["scheduled_at"] is None  # "send now"


def test_a_time_in_the_past_is_refused(yt, session_factory, media):  # noqa: F811
    clip = approved_clip(session_factory, media)
    assert yt.post(f"/api/clips/{clip}/publications", json=BODY | {"scheduled_at": future(-30)}).status_code == 422


def test_several_clips_are_scheduled_spaced_out_in_one_go(yt, session_factory, media):  # noqa: F811
    clips = [approved_clip(session_factory, media) for _ in range(3)]
    start = datetime.now(LISBON).replace(second=0, microsecond=0) + timedelta(days=1)
    start = start.replace(hour=20, minute=0)
    r = yt.post("/api/publications/schedule", json={
        "clip_ids": [str(c) for c in clips], "platform": "youtube", "account_id": CHANNEL, "privacy": "unlisted",
        "start_at": start.isoformat(), "interval_minutes": 30, "window_start": "12:00", "window_end": "21:00",
        "timezone": "Europe/Lisbon"})
    assert r.status_code == 201, r.text
    rows = r.json()
    assert [datetime.fromisoformat(p["scheduled_at"]).astimezone(LISBON).strftime("%d %H:%M") for p in rows] == [
        start.strftime("%d 20:00"), start.strftime("%d 20:30"), (start + timedelta(days=1)).strftime("%d 12:00")]
    assert all(p["privacy"] == "unlisted" and p["title"] == "Que jogada" for p in rows)
    assert "Clip de ana" in rows[0]["description"]  # same suggestion as the editor, in the channel's language
    with session_factory() as s:
        assert s.query(AuditLog).filter_by(action="publication.scheduled").count() == 1


def test_a_batch_with_one_clip_that_cannot_go_creates_nothing(yt, session_factory, media):  # noqa: F811
    ok = approved_clip(session_factory, media)
    not_approved = approved_clip(session_factory, media, status="READY_FOR_REVIEW")
    r = yt.post("/api/publications/schedule", json={
        "clip_ids": [str(ok), str(not_approved)], "platform": "youtube", "account_id": CHANNEL, "privacy": "private",
        "start_at": future(60), "interval_minutes": 30})
    assert r.status_code == 409
    with session_factory() as s:
        assert s.query(Publication).count() == 0


def test_the_overview_counts_what_is_scheduled(yt, session_factory, media):  # noqa: F811
    clip = approved_clip(session_factory, media)
    yt.post(f"/api/clips/{clip}/publications", json=BODY | {"scheduled_at": future(90)})
    pipeline = yt.get("/api/overview").json()["pipeline"]
    assert pipeline["scheduled"] == 1 and pipeline["sending"] == 0
