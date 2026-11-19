"""clips: format chosen for each clip

Revision ID: 0012
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("clips") as batch:
        batch.add_column(sa.Column("template", sa.String(20), nullable=False, server_default="classic"))
        batch.add_column(sa.Column("template_options", sa.JSON(), nullable=False, server_default="{}"))
        batch.add_column(sa.Column("subtitles_enabled", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade() -> None:
    with op.batch_alter_table("clips") as batch:
        batch.drop_column("subtitles_enabled")
        batch.drop_column("template_options")
        batch.drop_column("template")
