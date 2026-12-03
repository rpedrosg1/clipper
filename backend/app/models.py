import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from app.db import Base


class Platform(str, enum.Enum):
    TWITCH = "twitch"
    YOUTUBE = "youtube"
    KICK = "kick"
    SIMULATED = "simulated"


class PermissionStatus(str, enum.Enum):
    UNKNOWN = "UNKNOWN"
    GRANTED = "GRANTED"
    DENIED = "DENIED"


class UTCDateTime(TypeDecorator):
    """Always timezone-aware UTC, also on SQLite (which drops tzinfo)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime is not allowed")
        return value.astimezone(timezone.utc)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Streamer(Base):
    __tablename__ = "streamers"
    __table_args__ = (UniqueConstraint("platform", "username", name="uq_streamer_platform_username"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    platform: Mapped[str] = mapped_column(String(16))
    username: Mapped[str] = mapped_column(String(64))  # stored lower-case
    display_name: Mapped[str | None] = mapped_column(String(100))
    platform_user_id: Mapped[str | None] = mapped_column(String(64))
    stream_url: Mapped[str] = mapped_column(String(300))
    monitoring_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    recording_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    permission_status: Mapped[str] = mapped_column(String(16), default=PermissionStatus.UNKNOWN.value)
    is_live: Mapped[bool] = mapped_column(Boolean, default=False)
    last_live_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    discovered_via: Mapped[str | None] = mapped_column(String(200))  # topic that suggested this streamer
    facecam_box: Mapped[dict | None] = mapped_column(JSON)  # default webcam position (M2), relative 0..1

    livestreams: Mapped[list["Livestream"]] = relationship(
        back_populates="streamer", cascade="all, delete-orphan", passive_deletes=True
    )


class Livestream(Base):
    __tablename__ = "livestreams"
    __table_args__ = (
        # at most one open livestream per streamer: protects against duplicates
        Index(
            "uq_open_livestream",
            "streamer_id",
            unique=True,
            sqlite_where=text("ended_at IS NULL"),
            postgresql_where=text("ended_at IS NULL"),
        ),
        Index("ix_livestreams_started_at", "started_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    streamer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("streamers.id", ondelete="CASCADE"), index=True
    )
    platform_stream_id: Mapped[str | None] = mapped_column(String(64))
    title: Mapped[str | None] = mapped_column(String(300))
    peak_viewers: Mapped[int | None] = mapped_column(Integer)
    current_viewers: Mapped[int | None] = mapped_column(Integer)
    category_id: Mapped[str | None] = mapped_column(String(64))  # game/category (Twitch), when known
    category_name: Mapped[str | None] = mapped_column(String(200))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ended_reason: Mapped[str | None] = mapped_column(String(32))
    start_notified: Mapped[bool] = mapped_column(Boolean, default=False)
    end_notified: Mapped[bool] = mapped_column(Boolean, default=False)

    streamer: Mapped[Streamer] = relationship(back_populates="livestreams")
    recording: Mapped["Recording | None"] = relationship(
        primaryjoin="Livestream.id == foreign(Recording.livestream_id)", uselist=False, viewonly=True
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_logs_at", "at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    actor: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    entity_type: Mapped[str | None] = mapped_column(String(32))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict | None] = mapped_column(JSON)


class SystemConfiguration(Base):
    __tablename__ = "system_configuration"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class RecordingStatus(str, enum.Enum):
    RECORDING = "RECORDING"
    RECONNECTING = "RECONNECTING"
    FAILED = "FAILED"
    STOPPED = "STOPPED"


ACTIVE_RECORDING = (RecordingStatus.RECORDING.value, RecordingStatus.RECONNECTING.value, RecordingStatus.FAILED.value)


class Recording(Base):
    """One per livestream (unique): reconnects reuse the same row, so a stream is never recorded twice."""

    __tablename__ = "recordings"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    livestream_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("livestreams.id", ondelete="CASCADE"), unique=True
    )
    streamer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("streamers.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(16), default=RecordingStatus.RECORDING.value)
    quality: Mapped[str] = mapped_column(String(64))
    segment_dir: Mapped[str] = mapped_column(String(300))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_segment_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    restarts: Mapped[int] = mapped_column(Integer, default=0)
    stop_reason: Mapped[str | None] = mapped_column(String(32))
    error: Mapped[str | None] = mapped_column(String(500))


class EventStatus(str, enum.Enum):
    DETECTED = "DETECTED"
    PROCESSING = "PROCESSING"
    READY_FOR_REVIEW = "READY_FOR_REVIEW"
    DISCARDED = "DISCARDED"
    FAILED = "FAILED"


class DetectedEvent(Base):
    """A candidate moment found by the signal-based detector (Phase 4)."""

    __tablename__ = "detected_events"
    __table_args__ = (Index("ix_detected_events_event_at", "event_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    streamer_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("streamers.id", ondelete="CASCADE"), index=True)
    livestream_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("livestreams.id", ondelete="SET NULL"))
    platform: Mapped[str] = mapped_column(String(16))
    event_at: Mapped[datetime] = mapped_column(UTCDateTime)  # peak
    window_start: Mapped[datetime] = mapped_column(UTCDateTime)
    window_end: Mapped[datetime] = mapped_column(UTCDateTime)
    event_type: Mapped[str] = mapped_column(String(32))
    signals: Mapped[dict] = mapped_column(JSON)
    confidence: Mapped[float] = mapped_column(Float)
    engagement: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20), default=EventStatus.DETECTED.value)
    footage_path: Mapped[str | None] = mapped_column(String(300))  # raw window copied out of the buffer
    category_id: Mapped[str | None] = mapped_column(String(64))  # game/category (Twitch), when known
    category_name: Mapped[str | None] = mapped_column(String(200))
    rating: Mapped[str | None] = mapped_column(String(8))  # good | bad | None (user feedback, for calibration)
    rating_note: Mapped[str | None] = mapped_column(String(300))
    rating_reason: Mapped[str | None] = mapped_column(String(32))  # why it was bad (RATING_REASONS), optional
    rated_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ClipStatus(str, enum.Enum):
    DETECTED = "DETECTED"  # requested, waiting for the worker
    PROCESSING = "PROCESSING"
    READY_FOR_REVIEW = "READY_FOR_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"


def video_lost():
    """Moments whose video is gone for good (pruned or failed): they can no longer be rated, so they wait for no one."""
    from sqlalchemy import and_

    return and_(DetectedEvent.footage_path.is_(None), DetectedEvent.error.is_not(None))


class Clip(Base):
    """A vertical video made from one moment. Approving it publishes nothing."""

    __tablename__ = "clips"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("detected_events.id", ondelete="CASCADE"), unique=True)
    streamer_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("streamers.id", ondelete="CASCADE"), index=True)
    livestream_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("livestreams.id", ondelete="SET NULL"))
    platform: Mapped[str] = mapped_column(String(16))
    start_at: Mapped[datetime] = mapped_column(UTCDateTime)
    end_at: Mapped[datetime] = mapped_column(UTCDateTime)
    engagement: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20), default=ClipStatus.DETECTED.value, index=True)
    video_path: Mapped[str | None] = mapped_column(String(300))
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    subtitle_language: Mapped[str | None] = mapped_column(String(16))
    subtitle_cues: Mapped[list | None] = mapped_column(JSON)
    subtitle_error: Mapped[str | None] = mapped_column(String(300))
    title: Mapped[str | None] = mapped_column(String(100))
    caption: Mapped[str | None] = mapped_column(String(2200))
    hashtags: Mapped[str | None] = mapped_column(String(500))
    background_blur: Mapped[int] = mapped_column(Integer, default=12, server_default="12")
    background_dim: Mapped[int] = mapped_column(Integer, default=8, server_default="8")
    template: Mapped[str] = mapped_column(String(20), default="classic", server_default="classic")
    template_options: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    subtitles_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    rendered_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class PublicationStatus(str, enum.Enum):
    QUEUED = "QUEUED"  # asked for by the user, waiting for the publisher
    UPLOADING = "UPLOADING"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"


class Publication(Base):
    """One approved clip sent to one account, only because the user asked (never automatic)."""

    __tablename__ = "publications"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    clip_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("clips.id", ondelete="CASCADE"), index=True)
    platform: Mapped[str] = mapped_column(String(16))  # "youtube" | "tiktok"
    account_id: Mapped[str] = mapped_column(String(128))  # the YouTube channel id or the TikTok open_id
    account_name: Mapped[str | None] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list] = mapped_column(JSON, default=list)
    language: Mapped[str | None] = mapped_column(String(8))
    privacy: Mapped[str] = mapped_column(String(16))  # private | unlisted (public needs real authorization)
    status: Mapped[str] = mapped_column(String(16), default=PublicationStatus.QUEUED.value, index=True)
    upload_url: Mapped[str | None] = mapped_column(String(2000))  # resumable session, to continue after a failure
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    scheduled_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)  # agenda: not sent before this
    external_id: Mapped[str | None] = mapped_column(String(64))
    url: Mapped[str | None] = mapped_column(String(300))
    error: Mapped[str | None] = mapped_column(String(500))
    requested_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class IntegrationCredential(Base):
    """OAuth tokens for an integration; `secret_data` is encrypted (app.crypto.Vault)."""

    __tablename__ = "integration_credentials"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    provider: Mapped[str] = mapped_column(String(160), unique=True)  # e.g. "twitch_user", "tiktok:<open_id>"
    account_login: Mapped[str | None] = mapped_column(String(64))
    account_id: Mapped[str | None] = mapped_column(String(128))
    account_name: Mapped[str | None] = mapped_column(String(100))  # e.g. the YouTube channel title
    language: Mapped[str | None] = mapped_column(String(8))  # publishing accounts: language of what goes there
    scopes: Mapped[list] = mapped_column(JSON, default=list)
    secret_data: Mapped[str] = mapped_column(Text)
    access_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    needs_reconnect: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class Topic(Base):
    """A game/category whose most watched live streams are tracked (Twitch only for now)."""

    __tablename__ = "topics"
    __table_args__ = (UniqueConstraint("platform", "category_id", name="uq_topic_platform_category"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    platform: Mapped[str] = mapped_column(String(16), default="twitch")
    category_id: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    box_art_url: Mapped[str | None] = mapped_column(String(400))
    top_n: Mapped[int] = mapped_column(Integer, default=3)
    language: Mapped[str | None] = mapped_column(String(8))
    auto_add: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    top: Mapped[list] = mapped_column(JSON, default=list)
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    error: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
