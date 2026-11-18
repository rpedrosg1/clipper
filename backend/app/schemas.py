import re
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

PlatformName = Literal["twitch", "youtube", "kick", "simulated"]
PermissionName = Literal["UNKNOWN", "GRANTED", "DENIED"]
_USERNAME = re.compile(r"^[a-z0-9_.-]{1,50}$")


class LoginIn(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=200)


class StreamerCreate(BaseModel):
    platform: PlatformName
    username: str
    display_name: str | None = Field(default=None, max_length=100)
    platform_user_id: str | None = Field(default=None, max_length=64)

    @field_validator("username")
    @classmethod
    def _username(cls, v: str) -> str:
        v = v.strip().lstrip("@").lower()
        if not _USERNAME.match(v):
            raise ValueError("Use 1-50 caracteres: letras, números, _ . -")
        return v


class StreamerUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=100)
    platform_user_id: str | None = Field(default=None, max_length=64)
    monitoring_enabled: bool | None = None
    recording_enabled: bool | None = None
    permission_status: PermissionName | None = None


class StreamerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    platform: str
    username: str
    display_name: str | None
    platform_user_id: str | None
    stream_url: str
    monitoring_enabled: bool
    recording_enabled: bool
    permission_status: str
    is_live: bool
    last_live_at: datetime | None
    created_at: datetime
    monitoring_supported: bool = False
    current_viewers: int | None = None
    recording_status: str | None = None
    moments: dict = Field(default_factory=lambda: {"total": 0, "good": 0, "bad": 0})
    discovered_via: str | None = None


class LivestreamOut(BaseModel):
    id: uuid.UUID
    streamer_id: uuid.UUID
    username: str
    platform: str
    title: str | None
    peak_viewers: int | None
    started_at: datetime
    ended_at: datetime | None
    ended_reason: str | None
    duration_seconds: int
    recording_status: str | None = None
    recording_error: str | None = None
    moments: int = 0


class SimLive(BaseModel):
    live: bool
    title: str | None = Field(default=None, max_length=300)
    viewers: int | None = Field(default=None, ge=0)


class SimMode(BaseModel):
    mode: Literal["ok", "error", "rate_limited"]


class AuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    at: datetime
    actor: str
    action: str
    entity_type: str | None
    entity_id: str | None
    details: dict | None
