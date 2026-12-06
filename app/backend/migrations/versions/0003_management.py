from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_management"
down_revision = "0002_workspaces"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agent_profiles", sa.Column("provider_id", sa.String(64), nullable=True))
    op.add_column(
        "conversations",
        sa.Column("title_source", sa.String(16), nullable=False, server_default="auto"),
    )


def downgrade() -> None:
    op.drop_column("conversations", "title_source")
    op.drop_column("agent_profiles", "provider_id")
