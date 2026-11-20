"""detected_events: why a moment was rated bad (optional)

Revision ID: 0014
"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("detected_events") as batch:
        batch.add_column(sa.Column("rating_reason", sa.String(32)))


def downgrade() -> None:
    with op.batch_alter_table("detected_events") as batch:
        batch.drop_column("rating_reason")
