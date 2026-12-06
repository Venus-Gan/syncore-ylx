from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007_approvals"
down_revision = "0006_run_runtime_snapshot"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "approvals",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("run_id", sa.String(32), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("conversation_id", sa.String(32), sa.ForeignKey("conversations.id"), nullable=False),
        sa.Column("interrupt_id", sa.String(200), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False, server_default="approval"),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("title", sa.Text(), nullable=False, server_default=""),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("action", sa.String(120), nullable=False, server_default="tool_call"),
        sa.Column("action_hash", sa.String(64), nullable=False),
        sa.Column("allowed_decisions", sa.JSON(), nullable=False),
        sa.Column("config_hash", sa.String(64), nullable=False, server_default=""),
        sa.Column("response", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("expires_at", sa.String(40), nullable=True),
        sa.Column("resolved_at", sa.String(40), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.UniqueConstraint("run_id", "interrupt_id", name="uq_approval_interrupt"),
    )
    op.create_index("ix_approvals_run_id", "approvals", ["run_id"])
    op.create_index("ix_approvals_conversation_id", "approvals", ["conversation_id"])
    op.create_index("ix_approvals_status", "approvals", ["status"])
    op.create_index("ix_approvals_pending_run", "approvals", ["run_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_approvals_pending_run", table_name="approvals")
    op.drop_index("ix_approvals_status", table_name="approvals")
    op.drop_index("ix_approvals_conversation_id", table_name="approvals")
    op.drop_index("ix_approvals_run_id", table_name="approvals")
    op.drop_table("approvals")
