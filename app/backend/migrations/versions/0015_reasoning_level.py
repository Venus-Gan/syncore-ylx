"""0015：Profile、Conversation 与 Run 支持不可变 Reasoning 档位快照。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0015_reasoning_level"
down_revision = "0014_workspace_conversation_archive"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("agent_profiles", "conversations", "runs"):
        op.add_column(table, sa.Column("reasoning_level", sa.String(length=24), nullable=True))


def downgrade() -> None:
    for table in ("runs", "conversations", "agent_profiles"):
        op.drop_column(table, "reasoning_level")
