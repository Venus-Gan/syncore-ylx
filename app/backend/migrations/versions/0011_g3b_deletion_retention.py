"""G3b：Workspace 删除后 Agent Home 保留诊断。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0011_g3b_deletion_retention"
down_revision = "0010_g2b_tools_artifacts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workspace_retention_records",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("workspace_id", sa.String(32), nullable=False),
        sa.Column("workspace_name", sa.String(120), nullable=False),
        sa.Column("workspace_root", sa.Text(), nullable=False),
        sa.Column("profile_id", sa.String(32), nullable=False),
        sa.Column("agent_home", sa.Text(), nullable=False),
        sa.Column("reason", sa.String(80), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.String(40), nullable=False),
    )
    op.create_index(
        "ix_workspace_retention_records_workspace_id",
        "workspace_retention_records",
        ["workspace_id"],
    )
    op.create_index(
        "ix_workspace_retention_records_profile_id",
        "workspace_retention_records",
        ["profile_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_workspace_retention_records_profile_id", table_name="workspace_retention_records")
    op.drop_index("ix_workspace_retention_records_workspace_id", table_name="workspace_retention_records")
    op.drop_table("workspace_retention_records")
