"""0014：Workspace 与 Conversation 支持归档。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0014_workspace_conversation_archive"
down_revision = "0013_provider_model_capabilities"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("workspaces", sa.Column("archived_at", sa.String(length=40), nullable=True))
    op.create_index("ix_workspaces_archived_at", "workspaces", ["archived_at"])
    op.add_column("conversations", sa.Column("archived_at", sa.String(length=40), nullable=True))
    op.create_index("ix_conversations_archived_at", "conversations", ["archived_at"])


def downgrade() -> None:
    op.drop_index("ix_conversations_archived_at", table_name="conversations")
    op.drop_column("conversations", "archived_at")
    op.drop_index("ix_workspaces_archived_at", table_name="workspaces")
    op.drop_column("workspaces", "archived_at")
