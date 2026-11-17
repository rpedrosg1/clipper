"""detected_events: user rating (good/bad) for calibrating detection

Revision ID: 0005
"""

import sqlalchemy as sa
from alembic import op

from app.models import UTCDateTime

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("detected_events") as batch:
        batch.add_column(sa.Column("rating", sa.String(8)))
        batch.add_column(sa.Column("rating_note", sa.String(300)))
        batch.add_column(sa.Column("rated_at", UTCDateTime()))


def downgrade() -> None:
    with op.batch_alter_table("detected_events") as batch:
        batch.drop_column("rated_at")
        batch.drop_column("rating_note")
        batch.drop_column("rating")
