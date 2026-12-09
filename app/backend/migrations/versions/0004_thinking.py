from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004_thinking"
down_revision = "0003_management"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agent_profiles", sa.Column("thinking", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_profiles", "thinking")
