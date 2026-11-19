"""clips: vertical videos made from moments

Revision ID: 0009
"""

import sqlalchemy as sa
from alembic import op

from app.models import UTCDateTime

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "clips",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("event_id", sa.Uuid(), sa.ForeignKey("detected_events.id", ondelete="CASCADE"), nullable=False,
                  unique=True),
        sa.Column("streamer_id", sa.Uuid(), sa.ForeignKey("streamers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("livestream_id", sa.Uuid(), sa.ForeignKey("livestreams.id", ondelete="SET NULL")),
        sa.Column("platform", sa.String(16), nullable=False),
        sa.Column("start_at", UTCDateTime(), nullable=False),
        sa.Column("end_at", UTCDateTime(), nullable=False),
        sa.Column("engagement", sa.Float(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("video_path", sa.String(300)),
        sa.Column("duration_seconds", sa.Float()),
        sa.Column("width", sa.Integer()),
        sa.Column("height", sa.Integer()),
        sa.Column("size_bytes", sa.BigInteger()),
        sa.Column("error", sa.String(500)),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("rendered_at", UTCDateTime()),
        sa.Column("reviewed_at", UTCDateTime()),
    )
    op.create_index("ix_clips_streamer_id", "clips", ["streamer_id"])
    op.create_index("ix_clips_status", "clips", ["status"])


def downgrade() -> None:
    op.drop_index("ix_clips_status", "clips")
    op.drop_index("ix_clips_streamer_id", "clips")
    op.drop_table("clips")
