"""detected_events: candidate moments from the signal-based detector

Revision ID: 0003
"""

import sqlalchemy as sa
from alembic import op

from app.models import UTCDateTime

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "detected_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("streamer_id", sa.Uuid(), sa.ForeignKey("streamers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("livestream_id", sa.Uuid(), sa.ForeignKey("livestreams.id", ondelete="SET NULL")),
        sa.Column("platform", sa.String(16), nullable=False),
        sa.Column("event_at", UTCDateTime(), nullable=False),
        sa.Column("window_start", UTCDateTime(), nullable=False),
        sa.Column("window_end", UTCDateTime(), nullable=False),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("signals", sa.JSON(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("engagement", sa.Float(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("footage_path", sa.String(300)),
        sa.Column("error", sa.String(500)),
        sa.Column("created_at", UTCDateTime(), nullable=False),
    )
    op.create_index("ix_detected_events_streamer_id", "detected_events", ["streamer_id"])
    op.create_index("ix_detected_events_event_at", "detected_events", ["event_at"])


def downgrade() -> None:
    op.drop_index("ix_detected_events_event_at", table_name="detected_events")
    op.drop_index("ix_detected_events_streamer_id", table_name="detected_events")
    op.drop_table("detected_events")
