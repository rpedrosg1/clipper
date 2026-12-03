"""M8, part 2: sending approved clips to a connected YouTube channel, only when the user asks.

Google is never called: a fake transport answers like the documented resumable upload
(developers.google.com/youtube/v3/guides/using_resumable_upload_protocol, videos/insert).
"""

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from app.models import AuditLog, Clip, ClipStatus, Publication
from app.platforms.youtube_oauth import YouTubeAccounts
from app.publishing.worker import PublishWorker
from app.publishing.youtube import UPLOAD_URL, SessionExpired, YouTubeUploader, tag_length
from tests.test_clips import make_moment
from tests.test_youtube_accounts import FakeGoogle, oauth

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
CHANNEL = "UCabcdefghijklmnopqrstuv"
SESSION = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&upload_id=xyz"


class FakeUpload:
    """The resumable upload endpoint: keeps the bytes it got, can fail on purpose."""

    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.metadata: dict | None = None
        self.received = b""
        self.fail_next: list[int] = []  # status codes to answer instead of accepting a chunk
        self.error_reason: str | None = None
        self.categories = {"items": [{"id": "20", "snippet": {"title": "Gaming", "assignable": True}},
                                     {"id": "22", "snippet": {"title": "People & Blogs", "assignable": True}}]}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        url = str(request.url)
        if url.startswith("https://www.googleapis.com/youtube/v3/videoCategories"):
            return httpx.Response(200, json=self.categories)
        if request.method == "POST" and url.startswith(UPLOAD_URL):
            if self.error_reason:
                return httpx.Response(403, json={"error": {"code": 403, "errors": [{"reason": self.error_reason}],
                                                           "message": "nope"}})
            self.metadata = json.loads(request.content)
            return httpx.Response(200, headers={"Location": SESSION})
        if request.method == "PUT" and url == SESSION:
            total = int(request.headers["Content-Range"].rsplit("/", 1)[1])
            if request.headers["Content-Range"].startswith("bytes */"):  # status check
                return self._progress(total)
            if self.fail_next:
                return httpx.Response(self.fail_next.pop(0))
            self.received += request.content
            return self._progress(total)
        raise AssertionError(url)

    def _progress(self, total):
        if len(self.received) >= total:
            return httpx.Response(201, json={"id": "vid123", "status": {"privacyStatus": self.metadata["status"]["privacyStatus"]}})
        headers = {"Range": f"bytes=0-{len(self.received) - 1}"} if self.received else {}
        return httpx.Response(308, headers=headers)


def uploader(fake, chunk=256 * 1024):
    return YouTubeUploader(client=httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)), chunk_size=chunk)


def video(tmp_path, size=600 * 1024) -> Path:
    path = tmp_path / "clip.mp4"
    path.write_bytes(bytes(range(256)) * (size // 256))
    return path


META = {"title": "Que jogada", "description": "Clip de ana", "tags": ["ana", "gta"], "language": "pt",
        "privacy": "unlisted"}


# ---------------------------------------------------------------- the upload itself
def test_the_upload_says_the_privacy_explicitly_and_sends_the_file_in_chunks(tmp_path):
    fake, path = FakeUpload(), video(tmp_path)
    up = uploader(fake)
    session = asyncio.run(up.start("tok", META, path.stat().st_size))
    start = fake.calls[-1]
    assert start.url.params["uploadType"] == "resumable" and start.url.params["part"] == "snippet,status"
    assert start.headers["X-Upload-Content-Length"] == str(path.stat().st_size)
    assert start.headers["X-Upload-Content-Type"] == "video/mp4" and start.headers["Authorization"] == "Bearer tok"
    status = fake.metadata["status"]
    assert status["privacyStatus"] == "unlisted"  # left out, YouTube would make it public
    assert status["selfDeclaredMadeForKids"] is False
    assert fake.metadata["snippet"]["title"] == "Que jogada" and fake.metadata["snippet"]["defaultLanguage"] == "pt"
    assert fake.metadata["snippet"]["categoryId"] == "20"  # "Gaming", looked up, not assumed
    video_id = asyncio.run(up.send("tok", session, path))
    assert video_id == "vid123" and fake.received == path.read_bytes()
    puts = [c for c in fake.calls if c.method == "PUT"]
    assert len(puts) == 3 and all(len(c.content) % (256 * 1024) == 0 for c in puts[:-1])


def test_an_interrupted_upload_continues_where_google_says_it_stopped(tmp_path):
    fake, path = FakeUpload(), video(tmp_path)
    up = uploader(fake)
    session = asyncio.run(up.start("tok", META, path.stat().st_size))
    fake.fail_next = [503]
    fake.received = path.read_bytes()[: 256 * 1024]  # Google already has the first chunk
    with pytest.raises(Exception):
        asyncio.run(up.send("tok", session, path))
    assert asyncio.run(up.send("tok", session, path, resume=True)) == "vid123"  # asks Google where it stopped
    assert fake.received == path.read_bytes()


def test_an_expired_upload_session_is_reported(tmp_path):
    fake, path = FakeUpload(), video(tmp_path)
    up = uploader(fake)
    session = asyncio.run(up.start("tok", META, path.stat().st_size))
    fake.fail_next = [404]
    with pytest.raises(SessionExpired):
        asyncio.run(up.send("tok", session, path))


def test_tags_are_counted_like_youtube_does():
    assert tag_length(["ana", "gta"]) == 7  # the comma counts
    assert tag_length(["Foo Baz"]) == 9  # a tag with a space counts with quotes


# ---------------------------------------------------------------- the worker
@pytest.fixture
def media(settings):
    return settings.media_dir


def approved_clip(session_factory, media, status=ClipStatus.APPROVED.value):
    moment = make_moment(session_factory, media)
    path = Path(media) / "clips" / f"{uuid.uuid4()}.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * (300 * 1024))
    with session_factory() as s:
        from app.models import DetectedEvent
        e = s.get(DetectedEvent, moment)
        clip = Clip(event_id=e.id, streamer_id=e.streamer_id, platform="twitch", start_at=e.window_start,
                    end_at=e.window_end, engagement=0.6, status=status, video_path=str(path), title="Que jogada",
                    caption="Que momento", hashtags="#ana #gta")
        s.add(clip)
        s.commit()
        return clip.id


def connected(session_factory, settings):
    from app.crypto import Vault

    accounts = YouTubeAccounts(session_factory, Vault(settings.secret_key), oauth(FakeGoogle()), now=lambda: NOW)
    tokens, channel = asyncio.run(accounts.oauth.connect("c"))
    accounts.save(channel, tokens)
    return accounts


def queued(session_factory, clip_id, **kw):
    with session_factory() as s:
        p = Publication(clip_id=clip_id, platform="youtube", account_id=CHANNEL, account_name="ClipRush Portugal",
                        title="Que jogada", description="Clip de ana", tags=["ana"], language="pt",
                        privacy="private", **kw)
        s.add(p)
        s.commit()
        return p.id


def worker(session_factory, settings, fake):
    return PublishWorker(session_factory, settings.media_dir, connected(session_factory, settings), uploader(fake),
                         now=lambda: NOW)


def test_worker_publishes_and_marks_the_clip(session_factory, settings, media):
    clip = approved_clip(session_factory, media)
    pid = queued(session_factory, clip)
    fake = FakeUpload()
    assert asyncio.run(worker(session_factory, settings, fake).tick()) is True
    with session_factory() as s:
        p = s.get(Publication, pid)
        assert p.status == "PUBLISHED" and p.external_id == "vid123"
        assert p.url == "https://www.youtube.com/watch?v=vid123" and p.published_at is not None
        assert s.get(Clip, clip).status == ClipStatus.PUBLISHED.value
    assert fake.metadata["status"]["privacyStatus"] == "private"


def test_a_temporary_failure_is_tried_again_later(session_factory, settings, media):
    pid = queued(session_factory, approved_clip(session_factory, media))
    fake = FakeUpload()
    fake.fail_next = [503]
    w = worker(session_factory, settings, fake)
    asyncio.run(w.tick())
    with session_factory() as s:
        p = s.get(Publication, pid)
        assert p.status == "QUEUED" and p.attempts == 1 and p.next_attempt_at > NOW and p.upload_url == SESSION
    assert asyncio.run(w.tick()) is False  # not before the wait is over
    w._now = lambda: NOW + timedelta(minutes=30)
    asyncio.run(w.tick())
    with session_factory() as s:
        assert s.get(Publication, pid).status == "PUBLISHED"
    assert len([c for c in fake.calls if c.method == "POST"]) == 1  # the same upload session was continued


def test_youtube_refusing_the_video_fails_with_the_reason(session_factory, settings, media):
    pid = queued(session_factory, approved_clip(session_factory, media))
    fake = FakeUpload()
    fake.error_reason = "uploadLimitExceeded"
    asyncio.run(worker(session_factory, settings, fake).tick())
    with session_factory() as s:
        p = s.get(Publication, pid)
        assert p.status == "FAILED" and "limite" in p.error.lower()


def test_a_channel_that_must_be_connected_again_fails_clearly(session_factory, settings, media):
    pid = queued(session_factory, approved_clip(session_factory, media))
    w = worker(session_factory, settings, FakeUpload())
    with session_factory() as s:
        from app.models import IntegrationCredential
        s.query(IntegrationCredential).update({"needs_reconnect": True})
        s.commit()
    asyncio.run(w.tick())
    with session_factory() as s:
        assert "voltar a ser ligado" in s.get(Publication, pid).error


def test_an_upload_interrupted_by_a_restart_goes_back_to_the_queue(session_factory, settings, media):
    pid = queued(session_factory, approved_clip(session_factory, media), status="UPLOADING")
    worker(session_factory, settings, FakeUpload()).recover()
    with session_factory() as s:
        assert s.get(Publication, pid).status == "QUEUED"


# ---------------------------------------------------------------- API
@pytest.fixture
def yt(client, session_factory, settings):
    connected(session_factory, settings)
    client.app.state.youtube_oauth = oauth(FakeGoogle())
    return client


BODY = {"account_id": CHANNEL, "title": "Que jogada", "description": "Clip de ana", "tags": ["ana", "gta"],
        "privacy": "unlisted"}


def test_publishing_an_approved_clip_queues_it_and_is_audited(yt, session_factory, media):
    clip = approved_clip(session_factory, media)
    r = yt.post(f"/api/clips/{clip}/publications", json=BODY)
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["status"] == "QUEUED" and p["account_name"] == "ClipRush Portugal" and p["language"] == "pt"
    assert [x["id"] for x in yt.get(f"/api/clips/{clip}/publications").json()] == [p["id"]]
    with session_factory() as s:
        assert s.query(AuditLog).filter_by(action="publication.requested").count() == 1


def test_asking_twice_for_the_same_channel_is_refused(yt, session_factory, media):
    clip = approved_clip(session_factory, media)
    yt.post(f"/api/clips/{clip}/publications", json=BODY)
    assert yt.post(f"/api/clips/{clip}/publications", json=BODY).status_code == 409


@pytest.mark.parametrize("change", [{"privacy": "public"}, {"title": ""}, {"title": "a" * 101},
                                    {"title": "<b>x</b>"}, {"tags": ["x" * 300, "y" * 300]},
                                    {"description": "é" * 2600}])
def test_public_videos_and_what_youtube_refuses_are_stopped_here(yt, session_factory, media, change):
    clip = approved_clip(session_factory, media)
    assert yt.post(f"/api/clips/{clip}/publications", json=BODY | change).status_code == 422


@pytest.mark.parametrize("status", [ClipStatus.READY_FOR_REVIEW.value, ClipStatus.REJECTED.value])
def test_only_approved_clips_are_published(yt, session_factory, media, status):
    clip = approved_clip(session_factory, media, status=status)
    assert yt.post(f"/api/clips/{clip}/publications", json=BODY).status_code == 409


def test_a_channel_that_is_not_connected_is_refused(yt, session_factory, media):
    clip = approved_clip(session_factory, media)
    assert yt.post(f"/api/clips/{clip}/publications", json=BODY | {"account_id": "UCnope"}).status_code == 409


def test_a_streamer_without_permission_is_refused(yt, session_factory, media):
    clip = approved_clip(session_factory, media)
    with session_factory() as s:
        from app.models import Streamer
        st = s.get(Streamer, s.get(Clip, clip).streamer_id)
        st.permission_status = "DENIED"
        s.commit()
    assert yt.post(f"/api/clips/{clip}/publications", json=BODY).status_code == 403


def test_a_failed_publication_can_be_retried_or_removed(yt, session_factory, media):
    clip = approved_clip(session_factory, media)
    pid = queued(session_factory, clip, status="FAILED", error="x", attempts=5)
    r = yt.post(f"/api/publications/{pid}/retry").json()
    assert r["status"] == "QUEUED" and r["error"] is None
    assert yt.delete(f"/api/publications/{pid}").status_code == 204
    pid = queued(session_factory, clip, status="PUBLISHED")
    assert yt.delete(f"/api/publications/{pid}").status_code == 409  # it is on YouTube: remove it there


# ---------------------------------------------------------------- health
def test_health_shows_the_publisher_and_warns_when_it_is_stopped_with_work_waiting(client, session_factory, media):
    queued(session_factory, approved_clip(session_factory, media))
    h = client.get("/api/system/health").json()["publisher"]
    assert h == {"running": False, "queued": 1, "failed": 0}
    assert "publisher_stopped" in [a["kind"] for a in client.get("/api/system/alerts").json()]


# ---------------------------------------------------------------- where each clip went
def test_each_clip_says_where_it_was_published(yt, session_factory, media):
    clip = approved_clip(session_factory, media)
    queued(session_factory, clip, status="PUBLISHED", url="https://www.youtube.com/watch?v=v1", external_id="v1")
    [row] = [c for c in yt.get("/api/clips").json() if c["id"] == str(clip)]
    [p] = row["publications"]
    assert p["account_name"] == "ClipRush Portugal" and p["status"] == "PUBLISHED"
    assert p["url"] == "https://www.youtube.com/watch?v=v1" and p["privacy"] == "private" and p["title"] == "Que jogada"
    assert yt.get(f"/api/clips/{clip}").json()["publications"][0]["status"] == "PUBLISHED"


def test_all_publications_in_one_list_newest_first_with_the_clip(yt, session_factory, media):
    first = queued(session_factory, approved_clip(session_factory, media), status="PUBLISHED")
    second = queued(session_factory, approved_clip(session_factory, media), status="FAILED", error="x")
    rows = yt.get("/api/publications").json()
    assert [r["id"] for r in rows] == [str(second), str(first)]
    assert rows[0]["username"] == "ana" and rows[0]["category_name"] == "Grand Theft Auto VI"
    assert [r["id"] for r in yt.get("/api/publications?status=FAILED").json()] == [str(second)]


# ---------------------------------------------------------------- Shorts, deleting, the pipeline at a glance
@pytest.mark.parametrize("width,height,seconds", [(1920, 1080, 55), (1080, 1920, 181)])
def test_only_clips_that_youtube_takes_as_shorts_are_sent(yt, session_factory, media, width, height, seconds):
    """YouTube Help (answer 12779649): a Short is up to 3 minutes, square or vertical."""
    clip = approved_clip(session_factory, media)
    with session_factory() as s:
        c = s.get(Clip, clip)
        c.width, c.height, c.duration_seconds = width, height, seconds
        s.commit()
    r = yt.post(f"/api/clips/{clip}/publications", json=BODY)
    assert r.status_code == 409 and "Short" in r.json()["detail"]


def test_a_clip_that_is_on_youtube_cannot_be_deleted_here(yt, session_factory, media):
    clip = approved_clip(session_factory, media)
    queued(session_factory, clip, status="PUBLISHED")
    r = yt.delete(f"/api/clips/{clip}")
    assert r.status_code == 409 and "YouTube" in r.json()["detail"]


def test_overview_shows_the_pipeline_and_the_last_publications(yt, session_factory, media):
    make_moment(session_factory, media, rating=None)
    waiting = approved_clip(session_factory, media)
    sent = approved_clip(session_factory, media, status=ClipStatus.PUBLISHED.value)
    queued(session_factory, sent, status="PUBLISHED", url="https://www.youtube.com/watch?v=v1",
           published_at=datetime.now(timezone.utc))
    queued(session_factory, approved_clip(session_factory, media), status="FAILED")
    o = yt.get("/api/overview").json()
    assert o["pipeline"] == {"moments_to_rate": 1, "clips_to_review": 0, "approved_to_send": 2, "sending": 0, "scheduled": 0,
                             "sent_7d": 1, "failed": 1}
    [last] = o["recent_publications"][:1]
    assert last["account_name"] == "ClipRush Portugal" and last["username"] == "ana"
    assert waiting  # approved, nothing sent: counted in approved_to_send
