"""publications.scheduled_at: send at a chosen time (agenda)

Revision ID: 0018
"""

import sqlalchemy as sa
from alembic import op

from app.models import UTCDateTime

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("publications") as batch:
        batch.add_column(sa.Column("scheduled_at", UTCDateTime()))
    op.create_index("ix_publications_scheduled_at", "publications", ["scheduled_at"])


def downgrade() -> None:
    op.drop_index("ix_publications_scheduled_at", "publications")
    with op.batch_alter_table("publications") as batch:
        batch.drop_column("scheduled_at")
