"""initial schema: streamers, livestreams, audit log, system configuration

Revision ID: 0001
"""

import sqlalchemy as sa
from alembic import op

from app.models import UTCDateTime

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "streamers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("platform", sa.String(16), nullable=False),
        sa.Column("username", sa.String(64), nullable=False),
        sa.Column("display_name", sa.String(100)),
        sa.Column("platform_user_id", sa.String(64)),
        sa.Column("stream_url", sa.String(300), nullable=False),
        sa.Column("monitoring_enabled", sa.Boolean(), nullable=False),
        sa.Column("recording_enabled", sa.Boolean(), nullable=False),
        sa.Column("permission_status", sa.String(16), nullable=False),
        sa.Column("is_live", sa.Boolean(), nullable=False),
        sa.Column("last_live_at", UTCDateTime()),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.UniqueConstraint("platform", "username", name="uq_streamer_platform_username"),
    )
    op.create_table(
        "livestreams",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("streamer_id", sa.Uuid(), sa.ForeignKey("streamers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("platform_stream_id", sa.String(64)),
        sa.Column("title", sa.String(300)),
        sa.Column("peak_viewers", sa.Integer()),
        sa.Column("started_at", UTCDateTime(), nullable=False),
        sa.Column("ended_at", UTCDateTime()),
        sa.Column("ended_reason", sa.String(32)),
        sa.Column("start_notified", sa.Boolean(), nullable=False),
        sa.Column("end_notified", sa.Boolean(), nullable=False),
    )
    op.create_index("ix_livestreams_streamer_id", "livestreams", ["streamer_id"])
    op.create_index("ix_livestreams_started_at", "livestreams", ["started_at"])
    op.create_index(
        "uq_open_livestream",
        "livestreams",
        ["streamer_id"],
        unique=True,
        sqlite_where=sa.text("ended_at IS NULL"),
        postgresql_where=sa.text("ended_at IS NULL"),
    )
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("at", UTCDateTime(), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("entity_type", sa.String(32)),
        sa.Column("entity_id", sa.String(64)),
        sa.Column("details", sa.JSON()),
    )
    op.create_index("ix_audit_logs_at", "audit_logs", ["at"])
    op.create_table(
        "system_configuration",
        sa.Column("key", sa.String(100), primary_key=True),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("system_configuration")
    op.drop_table("audit_logs")
    op.drop_table("livestreams")
    op.drop_table("streamers")
