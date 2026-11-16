import hmac
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request

COOKIE_NAME = "clipper_session"
_hasher = PasswordHasher()


class Authenticator:
    def __init__(self, settings):
        self._username = settings.admin_username
        self._hash = settings.admin_password_hash or _hasher.hash(settings.admin_password)

    def verify(self, username: str, password: str) -> bool:
        # always run the hash check so timing does not reveal whether the username exists
        try:
            password_ok = _hasher.verify(self._hash, password)
        except (VerificationError, InvalidHashError):
            password_ok = False
        user_ok = hmac.compare_digest(username.encode(), self._username.encode())
        return password_ok and user_ok


class FailureLimiter:
    """Blocks a client after `limit` failed attempts inside `window` seconds."""

    def __init__(self, limit: int = 5, window: int = 60):
        self._limit, self._window = limit, window
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, key: str) -> deque[float]:
        q = self._failures[key]
        cutoff = time.monotonic() - self._window
        while q and q[0] < cutoff:
            q.popleft()
        return q

    def blocked(self, key: str) -> bool:
        return len(self._prune(key)) >= self._limit

    def fail(self, key: str) -> None:
        self._prune(key).append(time.monotonic())

    def clear(self, key: str) -> None:
        self._failures.pop(key, None)


def create_token(settings, username: str) -> str:
    exp = datetime.now(timezone.utc) + timedelta(hours=settings.session_hours)
    return jwt.encode({"sub": username, "exp": exp}, settings.secret_key, algorithm="HS256")


def decode_token(settings, token: str) -> str | None:
    try:
        return jwt.decode(token, settings.secret_key, algorithms=["HS256"])["sub"]
    except jwt.PyJWTError:
        return None


def current_user(request: Request) -> str:
    token = request.cookies.get(COOKIE_NAME)
    user = decode_token(request.app.state.settings, token) if token else None
    if user is None:
        raise HTTPException(status_code=401, detail="Sessão inválida ou expirada")
    return user


def csrf_guard(request: Request) -> None:
    """Reject cross-site writes. Cookies are SameSite=Lax; this is a second layer."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    origin = request.headers.get("origin")
    if not origin:
        return
    host = request.headers.get("host", "")
    allowed = set(request.app.state.settings.cors_origins)
    if origin.split("://", 1)[-1] == host or origin in allowed:
        return
    raise HTTPException(status_code=403, detail="Origem não permitida")


CurrentUser = Depends(current_user)
