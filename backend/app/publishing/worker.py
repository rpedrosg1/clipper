"""Sends queued publications one at a time. Only publications the user asked for exist: nothing is automatic."""

import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import or_, select

from app.clips.storage import stored_file
from app.models import AuditLog, Clip, ClipStatus, Publication, PublicationStatus, SystemConfiguration, utcnow
from app.platforms.base import PlatformError, PlatformUnavailable
from app.publishing.tiktok import DELIVERED as TIKTOK_DELIVERED, UploadExpired
from app.publishing.youtube import SessionExpired, YouTubeUploader

log = logging.getLogger("clipper.publishing")

HEARTBEAT_KEY = "publisher:heartbeat"
MAX_ATTEMPTS = 6
FIRST_WAIT = timedelta(minutes=5)
LONGEST_WAIT = timedelta(hours=1)
TIKTOK_CHECK = timedelta(seconds=30)


def watch_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


class PublishWorker:
    def __init__(self, session_factory, media_root, accounts, uploader: YouTubeUploader, bus=None,
                 now: Callable[[], datetime] = utcnow, tiktok: tuple | None = None):
        self._sf = session_factory
        self._media = media_root
        self._accounts = accounts
        self._uploader = uploader
        self._bus = bus
        self._now = now
        self._tiktok = tiktok  # (TikTokAccounts, TikTokUploader), when the TikTok keys are configured

    def recover(self) -> None:
        """After a restart, an upload in progress goes back to the queue (its session is kept, to continue it)."""
        with self._sf() as s:
            for p in s.scalars(select(Publication).where(Publication.status == PublicationStatus.UPLOADING.value)):
                p.status = PublicationStatus.QUEUED.value
            s.commit()

    def heartbeat(self) -> None:
        with self._sf() as s:
            row = s.get(SystemConfiguration, HEARTBEAT_KEY)
            value = {"last_tick_at": self._now().isoformat()}
            if row is None:
                s.add(SystemConfiguration(key=HEARTBEAT_KEY, value=value))
            else:
                row.value = value
            s.commit()

    def _claim(self) -> dict | None:
        now = self._now()
        with self._sf() as s:
            p = s.scalars(
                select(Publication)
                .where(Publication.status == PublicationStatus.QUEUED.value,
                       or_(Publication.next_attempt_at.is_(None), Publication.next_attempt_at <= now),
                       or_(Publication.scheduled_at.is_(None), Publication.scheduled_at <= now))
                .order_by(Publication.scheduled_at.is_(None), Publication.scheduled_at, Publication.created_at,
                          Publication.id).limit(1)
            ).first()
            if p is None:
                return None
            p.status = PublicationStatus.UPLOADING.value
            p.error = None
            clip = s.get(Clip, p.clip_id)
            job = {"id": p.id, "clip_id": p.clip_id, "account": p.account_id, "upload_url": p.upload_url,
                   "platform": p.platform, "external_id": p.external_id,
                   "path": stored_file(self._media, clip.video_path if clip else None),
                   "meta": {"title": p.title, "description": p.description, "tags": p.tags or [],
                            "language": p.language, "privacy": p.privacy}}
            s.commit()
            return job

    def _update(self, pid, **fields) -> None:
        with self._sf() as s:
            p = s.get(Publication, pid)
            if p is None:  # removed meanwhile
                return
            for k, v in fields.items():
                setattr(p, k, v)
            if fields.get("status") == PublicationStatus.PUBLISHED.value:
                clip = s.get(Clip, p.clip_id)
                if clip is not None:
                    clip.status = ClipStatus.PUBLISHED.value
                s.add(AuditLog(actor="publisher", action="publication.published", entity_type="publication",
                               entity_id=str(p.id), details={"clip": str(p.clip_id), "account": p.account_name,
                                                              "url": p.url, "privacy": p.privacy}))
            s.commit()

    def _later(self, pid, error: str) -> None:
        with self._sf() as s:
            p = s.get(Publication, pid)
            if p is None:
                return
            p.attempts += 1
            if p.attempts >= MAX_ATTEMPTS:
                p.status, p.error = PublicationStatus.FAILED.value, f"Desisti após {p.attempts} tentativas: {error}"[:500]
            else:
                p.status, p.error = PublicationStatus.QUEUED.value, f"Vai tentar de novo: {error}"[:500]
                p.next_attempt_at = self._now() + min(FIRST_WAIT * 2 ** (p.attempts - 1), LONGEST_WAIT)
            s.commit()

    async def _announce(self, clip_id) -> None:
        if self._bus is None:
            return
        try:
            await self._bus.publish("clip.updated", {"id": str(clip_id)})
        except Exception:  # the dashboard also refreshes by itself
            log.warning("publication event not sent", extra={"clip": str(clip_id)})

    def _check_again(self, pid, note: str) -> None:
        """Not a failure: TikTok is still processing. Look again shortly."""
        self._update(pid, status=PublicationStatus.QUEUED.value, error=note,
                     next_attempt_at=self._now() + TIKTOK_CHECK)

    async def _to_tiktok(self, job: dict) -> None:
        """Sends the file once, then follows its status until the draft is in the TikTok inbox."""
        pid, failed = job["id"], PublicationStatus.FAILED.value
        if self._tiktok is None:
            self._update(pid, status=failed, error="Faltam TIKTOK_CLIENT_KEY e TIKTOK_CLIENT_SECRET no .env")
            return
        accounts, uploader = self._tiktok
        try:
            token = await accounts.access_token(job["account"])
            if token is None:
                self._update(pid, status=failed, error="Esta conta do TikTok precisa de voltar a ser ligada em Canais e contas")
                return
            publish_id = job["external_id"]
            if not publish_id:
                publish_id, upload_url = await uploader.start(token, job["path"].stat().st_size)
                try:
                    await uploader.send(upload_url, job["path"])
                except UploadExpired:
                    self._later(pid, "o endereço de envio do TikTok expirou; recomeça")
                    return
                self._update(pid, external_id=publish_id)
            status, reason = await uploader.status(token, publish_id)
        except PlatformUnavailable as exc:
            log.warning("tiktok publication postponed", extra={"publication": str(pid), "error": str(exc)})
            self._later(pid, str(exc))
            return
        except PlatformError as exc:
            log.error("tiktok publication refused", extra={"publication": str(pid), "error": str(exc)})
            self._update(pid, status=failed, error=str(exc)[:500])
            return
        if status in TIKTOK_DELIVERED:
            self._update(pid, status=PublicationStatus.PUBLISHED.value, published_at=self._now(), error=None)
            log.info("clip sent to the tiktok inbox", extra={"publication": str(pid)})
            await self._announce(job["clip_id"])
        elif status == "FAILED":
            self._update(pid, status=failed, external_id=None,
                         error=f"O TikTok não aceitou o vídeo ({reason or 'sem motivo'})")
        else:
            self._check_again(pid, "O TikTok está a processar o vídeo")

    async def tick(self) -> bool:
        """Handles one publication; False when there was nothing to do."""
        job = self._claim()
        if job is None:
            return False
        pid = job["id"]
        failed = PublicationStatus.FAILED.value
        if job["path"] is None:
            self._update(pid, status=failed, error="O vídeo do clip já não existe: gera-o de novo")
            return True
        if job["platform"] == "tiktok":
            await self._to_tiktok(job)
            return True
        if self._accounts.oauth is None:
            self._update(pid, status=failed, error="Faltam YOUTUBE_OAUTH_CLIENT_ID e YOUTUBE_OAUTH_CLIENT_SECRET no .env")
            return True
        try:
            token = await self._accounts.access_token(job["account"])
            if token is None:
                self._update(pid, status=failed, error="Este canal precisa de voltar a ser ligado em Canais e contas")
                return True
            session_url, resume = job["upload_url"], bool(job["upload_url"])
            if not session_url:
                session_url = await self._uploader.start(token, job["meta"], job["path"].stat().st_size)
                self._update(pid, upload_url=session_url)
            try:
                video_id = await self._uploader.send(token, session_url, job["path"], resume=resume)
            except SessionExpired:
                self._update(pid, upload_url=None)
                self._later(pid, "a sessão de envio expirou; recomeça do início")
                return True
        except PlatformUnavailable as exc:
            log.warning("publication postponed", extra={"publication": str(pid), "error": str(exc)})
            self._later(pid, str(exc))
            return True
        except PlatformError as exc:
            log.error("publication refused", extra={"publication": str(pid), "error": str(exc)})
            self._update(pid, status=failed, error=str(exc)[:500])
            return True
        self._update(pid, status=PublicationStatus.PUBLISHED.value, external_id=video_id, url=watch_url(video_id),
                     published_at=self._now(), error=None, upload_url=None)
        log.info("clip published", extra={"publication": str(pid), "video": video_id})
        await self._announce(job["clip_id"])
        return True
