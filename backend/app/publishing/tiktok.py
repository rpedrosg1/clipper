"""Sends a clip as a draft to the TikTok inbox (Content Posting API, "Upload"; scope video.upload).

Validated against the official docs on 2026-12-02 (content-posting-api-reference-upload-video,
content-posting-api-media-transfer-guide, content-posting-api-reference-get-video-status):
- POST /v2/post/publish/inbox/video/init/ {"source_info": {"source": "FILE_UPLOAD", video_size, chunk_size,
  total_chunk_count}} -> data.publish_id, data.upload_url (valid 1 hour). Errors: error.code, e.g. 403
  spam_risk_too_many_pending_share (max 5 pending drafts in 24 h), 401 access_token_invalid / scope_not_authorized,
  429 rate_limit_exceeded (6 per minute per token), 5xx retry.
- PUT the bytes to upload_url with Content-Type, Content-Length, Content-Range: 206 more parts, 201 all received;
  403 URL expired, 404 no upload task, 5xx resend. Chunks 5-64 MB (the last up to 128 MB), count = size // chunk;
  under 5 MB (we also use up to 64 MB) in one piece.
- POST /v2/post/publish/status/fetch/ {"publish_id"} -> data.status: PROCESSING_UPLOAD, PROCESSING_DOWNLOAD,
  SEND_TO_USER_INBOX (the draft reached the inbox), PUBLISH_COMPLETE, FAILED (data.fail_reason).
The text and the visibility are chosen by the user in the TikTok app: the inbox upload takes no caption.
"""

from pathlib import Path

import httpx

from app.platforms.base import PlatformError, PlatformUnavailable

API = "https://open.tiktokapis.com/v2/post/publish"
MB = 2**20
CHUNK = 10 * MB
ONE_PIECE_MAX = 64 * MB
DELIVERED = {"SEND_TO_USER_INBOX", "PUBLISH_COMPLETE"}

CODES = {
    "spam_risk_too_many_pending_share": "O TikTok já tem 5 rascunhos por concluir nas últimas 24 h: publica ou apaga "
                                        "alguns na app e tenta de novo",
    "spam_risk_user_banned_from_posting": "O TikTok não deixa esta conta publicar neste momento",
    "access_token_invalid": "O TikTok recusou a autorização: volta a ligar a conta em Canais e contas",
    "scope_not_authorized": "A conta foi ligada sem a permissão de enviar vídeos: volta a ligá-la e aceita tudo",
    "unaudited_client_can_only_post_to_private_accounts": "Enquanto a app não for auditada, a conta do TikTok tem de "
                                                          "estar em privado",
}


class UploadExpired(Exception):
    """The upload URL is gone (403/404): start again with a new init."""


def chunking(size: int) -> tuple[int, int]:
    """(chunk_size, total_chunk_count) following the media transfer rules."""
    if size <= ONE_PIECE_MAX:
        return size, 1
    return CHUNK, size // CHUNK


def _refusal(r: httpx.Response) -> PlatformError:
    try:
        error = r.json().get("error") or {}
    except ValueError:
        error = {}
    code = error.get("code", "") if isinstance(error, dict) else str(error)
    if r.status_code >= 500 or r.status_code == 429 or code in ("rate_limit_exceeded", "internal_error"):
        return PlatformUnavailable(f"TikTok respondeu {r.status_code} {code}".strip())
    return PlatformError((CODES.get(code) or f"O TikTok recusou o envio ({r.status_code} {code}): "
                                              f"{error.get('message', '') if isinstance(error, dict) else ''}")[:500])


class TikTokUploader:
    def __init__(self, client: httpx.AsyncClient | None = None):
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(30, write=300))

    async def _call(self, method: str, url: str, **kw) -> httpx.Response:
        try:
            return await self._client.request(method, url, **kw)
        except httpx.HTTPError as exc:
            raise PlatformUnavailable(f"TikTok inacessível: {type(exc).__name__}") from exc

    @staticmethod
    def _auth(token: str) -> dict:
        return {"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"}

    async def start(self, token: str, size: int) -> tuple[str, str]:
        chunk, count = chunking(size)
        r = await self._call("POST", f"{API}/inbox/video/init/", headers=self._auth(token), json={
            "source_info": {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk, "total_chunk_count": count}})
        data = (r.json().get("data") or {}) if r.status_code == 200 else {}
        if r.status_code != 200 or not data.get("upload_url"):
            raise _refusal(r)
        return data["publish_id"], data["upload_url"]

    async def send(self, upload_url: str, path: Path) -> None:
        size = path.stat().st_size
        chunk, count = chunking(size)
        with path.open("rb") as f:
            for i in range(count):
                start = i * chunk
                end = size - 1 if i == count - 1 else start + chunk - 1
                f.seek(start)
                body = f.read(end - start + 1)
                r = await self._call("PUT", upload_url, content=body, headers={
                    "Content-Type": "video/mp4", "Content-Length": str(len(body)),
                    "Content-Range": f"bytes {start}-{end}/{size}"})
                if r.status_code in (403, 404):
                    raise UploadExpired()
                if r.status_code not in (200, 201, 206):
                    raise _refusal(r)

    async def status(self, token: str, publish_id: str) -> tuple[str, str | None]:
        r = await self._call("POST", f"{API}/status/fetch/", headers=self._auth(token), json={"publish_id": publish_id})
        if r.status_code != 200:
            raise _refusal(r)
        data = r.json().get("data") or {}
        return data.get("status", ""), data.get("fail_reason")
