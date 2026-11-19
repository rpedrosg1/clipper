"""clips: subtitles, title, caption and hashtags

Revision ID: 0010
"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("clips") as batch:
        batch.add_column(sa.Column("subtitle_language", sa.String(16)))
        batch.add_column(sa.Column("subtitle_cues", sa.JSON()))
        batch.add_column(sa.Column("subtitle_error", sa.String(300)))
        batch.add_column(sa.Column("title", sa.String(100)))
        batch.add_column(sa.Column("caption", sa.String(2200)))
        batch.add_column(sa.Column("hashtags", sa.String(500)))


def downgrade() -> None:
    with op.batch_alter_table("clips") as batch:
        for name in ("hashtags", "caption", "title", "subtitle_error", "subtitle_cues", "subtitle_language"):
            batch.drop_column(name)
