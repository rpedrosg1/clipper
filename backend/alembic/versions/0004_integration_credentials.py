"""integration_credentials: encrypted OAuth tokens (e.g. Twitch user token for chat)

Revision ID: 0004
"""

import sqlalchemy as sa
from alembic import op

from app.models import UTCDateTime

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "integration_credentials",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("account_login", sa.String(64)),
        sa.Column("account_id", sa.String(64)),
        sa.Column("scopes", sa.JSON(), nullable=False),
        sa.Column("secret_data", sa.Text(), nullable=False),
        sa.Column("access_expires_at", UTCDateTime()),
        sa.Column("needs_reconnect", sa.Boolean(), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.UniqueConstraint("provider"),
    )


def downgrade() -> None:
    op.drop_table("integration_credentials")
