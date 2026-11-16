"""recordings: one row per recorded livestream

Revision ID: 0002
"""

import sqlalchemy as sa
from alembic import op

from app.models import UTCDateTime

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "recordings",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("livestream_id", sa.Uuid(), sa.ForeignKey("livestreams.id", ondelete="CASCADE"), nullable=False),
        sa.Column("streamer_id", sa.Uuid(), sa.ForeignKey("streamers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("quality", sa.String(64), nullable=False),
        sa.Column("segment_dir", sa.String(300), nullable=False),
        sa.Column("started_at", UTCDateTime(), nullable=False),
        sa.Column("ended_at", UTCDateTime()),
        sa.Column("last_segment_at", UTCDateTime()),
        sa.Column("restarts", sa.Integer(), nullable=False),
        sa.Column("stop_reason", sa.String(32)),
        sa.Column("error", sa.String(500)),
        sa.UniqueConstraint("livestream_id"),
    )
    op.create_index("ix_recordings_streamer_id", "recordings", ["streamer_id"])


def downgrade() -> None:
    op.drop_index("ix_recordings_streamer_id", table_name="recordings")
    op.drop_table("recordings")
