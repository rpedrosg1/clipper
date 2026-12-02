"""Uploads a clip to YouTube with the resumable protocol of videos.insert.

Validated against the official docs (2026-11-24 and 2026-12-02):
- POST https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status with the video
  resource as JSON and X-Upload-Content-Length / X-Upload-Content-Type; the session URI comes in `Location`.
- PUT the bytes (chunks a multiple of 256 KB, Content-Range bytes a-b/total): 201/200 done (video resource with `id`),
  308 incomplete (`Range: bytes=0-N`), 5xx retry later, 404 session expired. Status: PUT with `bytes */total`.
- status.privacyStatus defaults to **public** when left out, so it is always sent. status.selfDeclaredMadeForKids
  is settable on insert. snippet: title <= 100 chars, description <= 5000 bytes, both without < >; tags <= 500 chars
  (commas count, a tag with a space counts with quotes); categoryId comes from videoCategories.list (1 unit) and is
  only sent when "Gaming" is listed as assignable.
- Quota: 1 unit of the video uploads bucket ("100 calls per day").
"""

import logging
from pathlib import Path

import httpx

from app.platforms.base import PlatformError, PlatformUnavailable

log = logging.getLogger("clipper.publishing")

UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
CATEGORIES_URL = "https://www.googleapis.com/youtube/v3/videoCategories"
CHUNK = 256 * 1024
TITLE_MAX = 100
DESCRIPTION_MAX_BYTES = 5000
TAGS_MAX = 500
REGION = "PT"
CATEGORY = "Gaming"

REASONS = {
    "uploadLimitExceeded": "O YouTube diz que este canal atingiu o limite de envios: tenta mais tarde",
    "quotaExceeded": "A quota diária de envios da API do YouTube acabou: tenta amanhã",
    "forbiddenPrivacySetting": "O YouTube não aceitou a visibilidade escolhida",
    "invalidTitle": "O YouTube recusou o título",
    "invalidDescription": "O YouTube recusou a descrição",
    "invalidTags": "O YouTube recusou as etiquetas",
}


class SessionExpired(Exception):
    """The resumable session is gone (404): the upload must start again."""


def tag_length(tags: list[str]) -> int:
    """How YouTube counts tags: commas between them count, a tag with a space counts with its quotes."""
    return sum(len(t) + (2 if " " in t else 0) for t in tags) + max(len(tags) - 1, 0)


def _refusal(r: httpx.Response) -> PlatformError:
    if r.status_code >= 500:
        return PlatformUnavailable(f"YouTube respondeu {r.status_code}")
    try:
        error = r.json().get("error", {})
    except ValueError:
        error = {}
    reason = ((error.get("errors") or [{}])[0]).get("reason", "")
    if r.status_code == 401:
        return PlatformError("O YouTube recusou a autorização: volta a ligar o canal em Canais e contas")
    message = REASONS.get(reason) or f"O YouTube recusou o envio ({r.status_code} {reason}): {error.get('message', '')}"
    return PlatformError(message[:500])


class YouTubeUploader:
    def __init__(self, client: httpx.AsyncClient | None = None, chunk_size: int = 32 * CHUNK):
        if chunk_size % CHUNK:
            raise ValueError("chunk_size must be a multiple of 256 KB")
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(30, write=300))
        self._chunk = chunk_size
        self._category: str | None = None
        self._category_known = False

    async def _call(self, method: str, url: str, **kw) -> httpx.Response:
        try:
            return await self._client.request(method, url, **kw)
        except httpx.HTTPError as exc:
            raise PlatformUnavailable(f"YouTube inacessível: {type(exc).__name__}") from exc

    async def category(self, token: str) -> str | None:
        """The id of "Gaming" for Portugal, asked once; None (no category) when YouTube does not list it."""
        if not self._category_known:
            r = await self._call("GET", CATEGORIES_URL, params={"part": "snippet", "regionCode": REGION},
                                 headers={"Authorization": f"Bearer {token}"})
            if r.status_code == 200:
                for item in r.json().get("items", []):
                    snippet = item.get("snippet", {})
                    if snippet.get("title") == CATEGORY and snippet.get("assignable"):
                        self._category = item["id"]
                self._category_known = True
            else:
                log.warning("youtube categories not read", extra={"status": r.status_code})
        return self._category

    async def start(self, token: str, meta: dict, size: int) -> str:
        """Opens an upload session; returns its URI."""
        snippet = {"title": meta["title"], "description": meta.get("description", ""), "tags": meta.get("tags", [])}
        if meta.get("language"):
            snippet["defaultLanguage"] = meta["language"]
        category = await self.category(token)
        if category:
            snippet["categoryId"] = category
        body = {"snippet": snippet,
                "status": {"privacyStatus": meta["privacy"], "selfDeclaredMadeForKids": False}}
        r = await self._call("POST", UPLOAD_URL, params={"uploadType": "resumable", "part": "snippet,status"},
                             json=body, headers={"Authorization": f"Bearer {token}",
                                                 "X-Upload-Content-Length": str(size),
                                                 "X-Upload-Content-Type": "video/mp4"})
        if r.status_code != 200 or "Location" not in r.headers:
            raise _refusal(r)
        return r.headers["Location"]

    @staticmethod
    def _next(r: httpx.Response) -> tuple[str | None, int]:
        """(video id, None) when finished, else (None, the next byte to send)."""
        if r.status_code in (200, 201):
            return r.json()["id"], 0
        if r.status_code == 308:
            got = r.headers.get("Range")
            return None, int(got.rsplit("-", 1)[1]) + 1 if got else 0
        if r.status_code == 404:
            raise SessionExpired()
        raise _refusal(r)

    async def send(self, token: str, session_url: str, path: Path, resume: bool = False) -> str:
        """Sends the file (from where Google stopped, when resuming); returns the video id."""
        size = path.stat().st_size
        auth = {"Authorization": f"Bearer {token}"}
        offset = 0
        if resume:
            r = await self._call("PUT", session_url, headers=auth | {"Content-Range": f"bytes */{size}",
                                                                     "Content-Length": "0"})
            video_id, offset = self._next(r)
            if video_id:
                return video_id
        with path.open("rb") as f:
            while True:
                f.seek(offset)
                chunk = f.read(self._chunk)
                end = offset + len(chunk) - 1
                r = await self._call("PUT", session_url, content=chunk,
                                     headers=auth | {"Content-Range": f"bytes {offset}-{end}/{size}",
                                                     "Content-Type": "video/mp4"})
                video_id, offset = self._next(r)
                if video_id:
                    return video_id
