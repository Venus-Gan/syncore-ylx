"""G2b：Run usage、A2UI 快照与 Workspace Artifact 归属。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010_g2b_tools_artifacts"
down_revision = "0009_approval_redaction"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column("a2ui_enabled", sa.Boolean(), nullable=False, server_default="1"),
    )
    op.add_column(
        "runs",
        sa.Column("a2ui_enabled", sa.Boolean(), nullable=False, server_default="1"),
    )
    op.add_column("runs", sa.Column("usage", sa.JSON(), nullable=True))
    op.add_column(
        "artifacts",
        sa.Column("root_kind", sa.String(16), nullable=False, server_default="agent_home"),
    )
    op.add_column("artifacts", sa.Column("content_hash", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("artifacts", "content_hash")
    op.drop_column("artifacts", "root_kind")
    op.drop_column("runs", "usage")
    op.drop_column("runs", "a2ui_enabled")
    op.drop_column("workspaces", "a2ui_enabled")
