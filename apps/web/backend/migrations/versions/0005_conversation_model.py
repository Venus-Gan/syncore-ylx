from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_conversation_model"
down_revision = "0004_thinking"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("provider_id", sa.String(64), nullable=True))
    op.add_column("conversations", sa.Column("model", sa.String(200), nullable=True))
    op.add_column("conversations", sa.Column("thinking", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("conversations", "thinking")
    op.drop_column("conversations", "model")
    op.drop_column("conversations", "provider_id")
