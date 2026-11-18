"""topics (games/categories to watch) and streamers.discovered_via

Revision ID: 0007
"""

import sqlalchemy as sa
from alembic import op

from app.models import UTCDateTime

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "topics",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("platform", sa.String(16), nullable=False),
        sa.Column("category_id", sa.String(64), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("box_art_url", sa.String(400)),
        sa.Column("top_n", sa.Integer(), nullable=False),
        sa.Column("language", sa.String(8)),
        sa.Column("auto_add", sa.Boolean(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("top", sa.JSON(), nullable=False),
        sa.Column("checked_at", UTCDateTime()),
        sa.Column("error", sa.String(300)),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.UniqueConstraint("platform", "category_id", name="uq_topic_platform_category"),
    )
    with op.batch_alter_table("streamers") as batch:
        batch.add_column(sa.Column("discovered_via", sa.String(200)))


def downgrade() -> None:
    with op.batch_alter_table("streamers") as batch:
        batch.drop_column("discovered_via")
    op.drop_table("topics")
