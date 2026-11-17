"""livestreams.current_viewers: viewers at the last check (peak_viewers keeps the maximum)

Revision ID: 0006
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("livestreams") as batch:
        batch.add_column(sa.Column("current_viewers", sa.Integer()))


def downgrade() -> None:
    with op.batch_alter_table("livestreams") as batch:
        batch.drop_column("current_viewers")
