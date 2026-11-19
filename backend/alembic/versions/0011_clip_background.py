"""clips: strength and darkness of the blurred background

Revision ID: 0011
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("clips") as batch:
        batch.add_column(sa.Column("background_blur", sa.Integer(), nullable=False, server_default="12"))
        batch.add_column(sa.Column("background_dim", sa.Integer(), nullable=False, server_default="8"))


def downgrade() -> None:
    with op.batch_alter_table("clips") as batch:
        batch.drop_column("background_dim")
        batch.drop_column("background_blur")
