"""streamers: default position of the facecam

Revision ID: 0013
"""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("streamers") as batch:
        batch.add_column(sa.Column("facecam_box", sa.JSON()))


def downgrade() -> None:
    with op.batch_alter_table("streamers") as batch:
        batch.drop_column("facecam_box")
