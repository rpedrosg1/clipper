"""integration_credentials: name and language of publishing accounts (M8)

Revision ID: 0015
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("integration_credentials") as batch:
        batch.add_column(sa.Column("account_name", sa.String(100)))
        batch.add_column(sa.Column("language", sa.String(8)))


def downgrade() -> None:
    with op.batch_alter_table("integration_credentials") as batch:
        batch.drop_column("language")
        batch.drop_column("account_name")
