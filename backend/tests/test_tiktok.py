"""M9: TikTok accounts (Login Kit for Web) and clips sent as drafts to the TikTok inbox (Content Posting API, Upload).

TikTok is never called: a fake transport answers like the documented endpoints (developers.tiktok.com, read 2026-12-02).
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.models import Clip, ClipStatus, IntegrationCredential, Publication
from app.platforms.tiktok_oauth import SCOPES, TikTokAccounts, TikTokOAuth
from app.publishing.tiktok import TikTokUploader
from app.publishing.worker import PublishWorker
from tests.test_youtube_publish import approved_clip, media  # noqa: F401

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
REDIRECT = "https://example.github.io/cliprush/tiktok/callback.html"
OPEN_ID = "723f24d7-e717-40f8-a2b6-cb8464cd23b4"
UPLOAD = "https://open-upload.tiktokapis.com/video/?upload_id=1&upload_token=x"


def ok(data):
    return {"data": data, "error": {"code": "ok", "message": "", "log_id": "L"}}


class FakeTikTok:
    def __init__(self, name="ClipRush Portugal"):
        self.name = name
        self.calls: list[httpx.Request] = []
        self.received = b""
        self.init_error: tuple[int, str] | None = None
        self.put_status = 201
        self.statuses = ["SEND_TO_USER_INBOX"]
        self.refresh_fails = False
        self.token_error = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        url = str(request.url)
        if url.startswith("https://open.tiktokapis.com/v2/oauth/token/"):
            form = parse_qs(request.content.decode())
            if self.token_error or (form["grant_type"] == ["refresh_token"] and self.refresh_fails):
                return httpx.Response(400, json={"error": "invalid_grant", "error_description": "bad", "log_id": "L"})
            n = "2" if form["grant_type"] == ["refresh_token"] else "1"
            return httpx.Response(200, json={"access_token": f"act.{n}", "refresh_token": f"rft.{n}", "open_id": OPEN_ID,
                                             "scope": ",".join(SCOPES), "expires_in": 7200,
                                             "refresh_expires_in": 15552000, "token_type": "Bearer"})
        if url.startswith("https://open.tiktokapis.com/v2/oauth/revoke/"):
            return httpx.Response(200)
        if url.startswith("https://open.tiktokapis.com/v2/user/info/"):
            return httpx.Response(200, json=ok({"user": {"open_id": OPEN_ID, "display_name": self.name}}))
        if url == "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/":
            if self.init_error:
                status, code = self.init_error
                return httpx.Response(status, json={"data": {}, "error": {"code": code, "message": "m", "log_id": "L"}})
            return httpx.Response(200, json=ok({"publish_id": "v_inbox_file~v2.1", "upload_url": UPLOAD}))
        if url == UPLOAD:
            self.received += request.content
            return httpx.Response(self.put_status)
        if url == "https://open.tiktokapis.com/v2/post/publish/status/fetch/":
            status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            return httpx.Response(200, json=ok({"status": status, "fail_reason": "duration_check_failed"
                                                if status == "FAILED" else None}))
        raise AssertionError(url)


def client(fake):
    return httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))


def oauth(fake):
    return TikTokOAuth("sbakey", "shh", REDIRECT, client=client(fake))


# ---------------------------------------------------------------- authorization
def test_the_link_asks_for_drafts_and_basic_info_with_state():
    q = parse_qs(urlparse(oauth(FakeTikTok()).auth_url("st")).query)
    assert urlparse(oauth(FakeTikTok()).auth_url("st")).netloc == "www.tiktok.com"
    assert q["client_key"] == ["sbakey"] and q["response_type"] == ["code"] and q["state"] == ["st"]
    assert q["redirect_uri"] == [REDIRECT] and set(q["scope"][0].split(",")) == {"user.info.basic", "video.upload"}


def test_code_is_exchanged_and_the_account_identified():
    fake = FakeTikTok()
    tokens, account = asyncio.run(oauth(fake).connect("the-code"))
    form = parse_qs(fake.calls[0].content.decode())
    assert form["grant_type"] == ["authorization_code"] and form["client_key"] == ["sbakey"]
    assert form["redirect_uri"] == [REDIRECT] and form["code"] == ["the-code"]
    assert tokens["refresh_token"] == "rft.1"
    assert account == {"id": OPEN_ID, "title": "ClipRush Portugal", "handle": None}
    assert fake.calls[1].headers["Authorization"] == "Bearer act.1"


def test_a_refused_code_is_reported():
    fake = FakeTikTok()
    fake.token_error = True
    with pytest.raises(Exception, match="TikTok"):
        asyncio.run(oauth(fake).connect("c"))


def accounts_for(session_factory, settings, fake):
    from app.crypto import Vault

    accounts = TikTokAccounts(session_factory, Vault(settings.secret_key), oauth(fake), now=lambda: NOW)
    tokens, account = asyncio.run(accounts.oauth.connect("c"))
    accounts.save(account, tokens)
    return accounts


def test_accounts_are_kept_apart_from_youtube_and_the_new_refresh_token_is_kept(session_factory, settings):
    fake = FakeTikTok()
    accounts = accounts_for(session_factory, settings, fake)
    [a] = accounts.list()
    assert a["title"] == "ClipRush Portugal" and a["language"] == "pt"
    with session_factory() as s:
        row = s.query(IntegrationCredential).one()
        assert row.provider == "tiktok:" + OPEN_ID and row.scopes == ["user.info.basic", "video.upload"]
    accounts._now = lambda: NOW + timedelta(hours=3)
    assert asyncio.run(accounts.access_token(OPEN_ID)) == "act.2"
    assert accounts.secret(OPEN_ID)["refresh_token"] == "rft.2"  # TikTok replaces it on every refresh


# ---------------------------------------------------------------- the upload
def test_a_small_clip_goes_in_one_piece_and_lands_in_the_inbox(tmp_path):
    fake = FakeTikTok()
    path = tmp_path / "c.mp4"
    path.write_bytes(b"v" * 3000)
    up = TikTokUploader(client=client(fake))
    publish_id, upload_url = asyncio.run(up.start("act.1", path.stat().st_size))
    init = fake.calls[0]
    assert init.headers["Authorization"] == "Bearer act.1"
    assert json.loads(init.content) == {"source_info": {"source": "FILE_UPLOAD", "video_size": 3000, "chunk_size": 3000,
                                                        "total_chunk_count": 1}}
    asyncio.run(up.send(upload_url, path))
    put = fake.calls[1]
    assert put.headers["Content-Range"] == "bytes 0-2999/3000" and put.headers["Content-Type"] == "video/mp4"
    assert fake.received == path.read_bytes()
    assert asyncio.run(up.status("act.1", publish_id)) == ("SEND_TO_USER_INBOX", None)


def test_chunks_follow_the_media_transfer_rules():
    from app.publishing.tiktok import chunking

    assert chunking(20 * 2**20) == (20 * 2**20, 1)  # up to 64 MB: one piece
    size = 150 * 2**20
    chunk, count = chunking(size)
    assert 5 * 2**20 <= chunk <= 64 * 2**20 and count == size // chunk
    assert size - chunk * (count - 1) <= 128 * 2**20  # the last one takes the rest


# ---------------------------------------------------------------- the worker
def tiktok_worker(session_factory, settings, fake):
    from tests.test_youtube_publish import FakeUpload, connected, uploader

    return PublishWorker(session_factory, settings.media_dir, connected(session_factory, settings), uploader(FakeUpload()),
                         tiktok=(accounts_for(session_factory, settings, fake), TikTokUploader(client=client(fake))),
                         now=lambda: NOW)


def queued_tiktok(session_factory, clip_id):
    with session_factory() as s:
        p = Publication(clip_id=clip_id, platform="tiktok", account_id=OPEN_ID, account_name="ClipRush Portugal",
                        title="Que jogada", description="", tags=[], language="pt", privacy="draft")
        s.add(p)
        s.commit()
        return p.id


def test_worker_sends_the_draft_and_marks_it_delivered(session_factory, settings, media):  # noqa: F811
    clip = approved_clip(session_factory, media)
    pid = queued_tiktok(session_factory, clip)
    fake = FakeTikTok()
    asyncio.run(tiktok_worker(session_factory, settings, fake).tick())
    with session_factory() as s:
        p = s.get(Publication, pid)
        assert p.status == "PUBLISHED" and p.external_id == "v_inbox_file~v2.1" and p.url is None
        assert s.get(Clip, clip).status == ClipStatus.PUBLISHED.value


def test_worker_waits_while_tiktok_processes_then_checks_again(session_factory, settings, media):  # noqa: F811
    pid = queued_tiktok(session_factory, approved_clip(session_factory, media))
    fake = FakeTikTok()
    fake.statuses = ["PROCESSING_UPLOAD", "SEND_TO_USER_INBOX"]
    w = tiktok_worker(session_factory, settings, fake)
    asyncio.run(w.tick())
    with session_factory() as s:
        p = s.get(Publication, pid)
        assert p.status == "QUEUED" and p.attempts == 0 and p.next_attempt_at > NOW
    w._now = lambda: NOW + timedelta(minutes=1)
    asyncio.run(w.tick())
    with session_factory() as s:
        assert s.get(Publication, pid).status == "PUBLISHED"
    inits = [c for c in fake.calls if str(c.url).endswith("/inbox/video/init/")]
    assert len(inits) == 1  # the file was not sent twice


def test_too_many_pending_drafts_fails_with_a_clear_message(session_factory, settings, media):  # noqa: F811
    pid = queued_tiktok(session_factory, approved_clip(session_factory, media))
    fake = FakeTikTok()
    fake.init_error = (403, "spam_risk_too_many_pending_share")
    asyncio.run(tiktok_worker(session_factory, settings, fake).tick())
    with session_factory() as s:
        p = s.get(Publication, pid)
        assert p.status == "FAILED" and "5 rascunhos" in p.error


def test_tiktok_refusing_the_video_fails_with_the_reason(session_factory, settings, media):  # noqa: F811
    pid = queued_tiktok(session_factory, approved_clip(session_factory, media))
    fake = FakeTikTok()
    fake.statuses = ["FAILED"]
    asyncio.run(tiktok_worker(session_factory, settings, fake).tick())
    with session_factory() as s:
        p = s.get(Publication, pid)
        assert p.status == "FAILED" and "duration_check_failed" in p.error


# ---------------------------------------------------------------- API
@pytest.fixture
def tt(client_app):
    return client_app


@pytest.fixture
def client_app(client, session_factory, settings):
    fake = FakeTikTok()
    accounts_for(session_factory, settings, fake)
    client.app.state.tiktok_oauth = oauth(fake)
    client.fake = fake
    return client


def test_tiktok_status_and_connect_flow(client, session_factory, settings):
    fake = FakeTikTok(name="ClipRush Global")
    client.app.state.tiktok_oauth = oauth(fake)
    r = client.get("/api/integrations/tiktok").json()
    assert r["available"] is True and r["redirect_uri"] == REDIRECT and r["accounts"] == []
    url = client.post("/api/integrations/tiktok/connect").json()["url"]
    state = parse_qs(urlparse(url).query)["state"][0]
    back = client.get(f"/api/integrations/tiktok/callback?code=abc&state={state}&scopes=video.upload",
                      follow_redirects=False)
    assert back.status_code == 303 and back.headers["location"].endswith("/integracoes?tiktok=ligado")
    [a] = client.get("/api/integrations/tiktok").json()["accounts"]
    assert a["title"] == "ClipRush Global" and a["language"] == "en"
    assert client.delete(f"/api/integrations/tiktok/{OPEN_ID}").status_code == 204
    revoke = [c for c in fake.calls if str(c.url).endswith("/oauth/revoke/")][0]
    assert parse_qs(revoke.content.decode())["token"] == ["act.1"]


def test_without_keys_tiktok_is_not_available(client):
    client.app.state.tiktok_oauth = None
    assert client.get("/api/integrations/tiktok").json()["available"] is False
    assert client.post("/api/integrations/tiktok/connect").status_code == 409


def test_a_clip_is_queued_as_a_tiktok_draft(tt, session_factory, media):  # noqa: F811
    clip = approved_clip(session_factory, media)
    r = tt.post(f"/api/clips/{clip}/publications", json={"platform": "tiktok", "account_id": OPEN_ID, "title": "Que jogada"})
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["platform"] == "tiktok" and p["privacy"] == "draft" and p["account_name"] == "ClipRush Portugal"
    assert tt.post(f"/api/clips/{clip}/publications",
                   json={"platform": "tiktok", "account_id": OPEN_ID, "title": "x"}).status_code == 409
