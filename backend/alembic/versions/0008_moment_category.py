"""game/category of the stream: current one on livestreams, the one at that moment on detected_events

Revision ID: 0008
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

TABLES = ("livestreams", "detected_events")


def upgrade() -> None:
    for table in TABLES:
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("category_id", sa.String(64)))
            batch.add_column(sa.Column("category_name", sa.String(200)))


def downgrade() -> None:
    for table in TABLES:
        with op.batch_alter_table(table) as batch:
            batch.drop_column("category_name")
            batch.drop_column("category_id")
