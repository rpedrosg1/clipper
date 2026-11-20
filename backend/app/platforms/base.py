import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class Capabilities:
    monitoring: bool
    recording: bool
    chat: bool
    note: str | None = None


@dataclass(frozen=True)
class StreamerRef:
    id: uuid.UUID
    platform: str
    username: str
    platform_user_id: str | None = None


@dataclass(frozen=True)
class LiveStatus:
    is_live: bool
    title: str | None = None
    stream_id: str | None = None
    started_at: datetime | None = None
    viewers: int | None = None
    category_id: str | None = None
    category_name: str | None = None
    user_id: str | None = None  # the platform's id of the channel, when it sends one


class PlatformError(Exception):
    pass


class PlatformUnavailable(PlatformError):
    """Transient failure: state must be treated as unknown, never as offline."""


class RateLimited(PlatformError):
    def __init__(self, retry_after: float = 60):
        super().__init__(f"rate limited, retry in {retry_after:.0f}s")
        self.retry_after = retry_after


class PlatformAdapter(Protocol):
    platform: str
    capabilities: Capabilities

    async def fetch_status(self, refs: list[StreamerRef]) -> dict[uuid.UUID, LiveStatus]:
        """Return a status for every ref it could resolve. Missing ids mean unknown."""
