"""longer account ids for TikTok (open_id) in integration_credentials and publications (M9)

Revision ID: 0017
"""

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("integration_credentials") as batch:
        batch.alter_column("provider", type_=sa.String(160), existing_type=sa.String(32))
        batch.alter_column("account_id", type_=sa.String(128), existing_type=sa.String(64))
    with op.batch_alter_table("publications") as batch:
        batch.alter_column("account_id", type_=sa.String(128), existing_type=sa.String(64))


def downgrade() -> None:
    with op.batch_alter_table("publications") as batch:
        batch.alter_column("account_id", type_=sa.String(64), existing_type=sa.String(128))
    with op.batch_alter_table("integration_credentials") as batch:
        batch.alter_column("account_id", type_=sa.String(64), existing_type=sa.String(128))
        batch.alter_column("provider", type_=sa.String(32), existing_type=sa.String(160))
