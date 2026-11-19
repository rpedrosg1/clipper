"""Internal API errors of the last minutes, so the health page and the alerts can show them.

Kept in memory (the API is one process). Only the method, the route and the type of error: exception
messages can contain data and stay in the logs. 502/503 are other services failing, not this API.
"""

import re
from collections import deque
from datetime import datetime, timedelta

from app.models import utcnow

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


class ApiErrors:
    def __init__(self, window_seconds: int = 900):
        self._window = timedelta(seconds=window_seconds)
        self._errors: deque[dict] = deque(maxlen=200)

    def record(self, method: str, path: str, error: str, now: datetime | None = None) -> None:
        self._errors.append({"at": now or utcnow(), "method": method, "path": _UUID.sub("{id}", path), "error": error})

    def summary(self, now: datetime | None = None) -> dict:
        oldest = (now or utcnow()) - self._window
        recent = [e for e in self._errors if e["at"] >= oldest]
        last = {**recent[-1], "at": recent[-1]["at"].isoformat()} if recent else None
        return {"ok": not recent, "errors": len(recent), "window_minutes": int(self._window.total_seconds() // 60),
                "last": last}


class ApiErrorMiddleware:
    def __init__(self, app, errors: ApiErrors):
        self.app = app
        self.errors = errors

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def watch(message):
            if message["type"] == "http.response.start" and message["status"] == 500:
                self.errors.record(scope["method"], scope["path"], "HTTP 500")
            await send(message)

        try:
            await self.app(scope, receive, watch)
        except Exception as exc:
            self.errors.record(scope["method"], scope["path"], type(exc).__name__)
            raise
