"""0032：新增一次性 Shell 升级审批；旧库不自动生成任何 pending 授权。

本表与 HITL approvals 分离：Shell 审批只绑定精确命令摘要与执行上下文，
不形成命令前缀或 session 授权。存在 pending/claimed 审批时拒绝降级，避免留下
可继续消费的授权；cancelled/expired 审计行不阻塞降级。
"""

import sqlalchemy as sa
from alembic import op

revision = "0032_h3_shell_approvals"
down_revision = "0031_h3_toolchain_snapshot"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "shell_approvals",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("run_id", sa.String(32), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column(
            "attempt_id",
            sa.String(32),
            sa.ForeignKey("run_attempts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("conversation_id", sa.String(32), sa.ForeignKey("conversations.id"), nullable=False),
        sa.Column("tool_call_id", sa.String(128), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("action_hash", sa.String(64), nullable=False),
        sa.Column("action_payload", sa.JSON(), nullable=False),
        sa.Column("expires_at", sa.String(40), nullable=False),
        sa.Column("claimed_at", sa.String(40), nullable=True),
        sa.Column("consumed_at", sa.String(40), nullable=True),
        sa.Column("resolved_at", sa.String(40), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.UniqueConstraint("run_id", "tool_call_id", name="uq_shell_approval_call"),
    )
    op.create_index("ix_shell_approvals_run_id", "shell_approvals", ["run_id"])
    op.create_index("ix_shell_approvals_attempt_id", "shell_approvals", ["attempt_id"])
    op.create_index("ix_shell_approvals_conversation_id", "shell_approvals", ["conversation_id"])
    op.create_index("ix_shell_approvals_status", "shell_approvals", ["status"])
    op.create_index("ix_shell_approvals_pending_run", "shell_approvals", ["run_id", "status"])


def downgrade() -> None:
    if (
        op.get_bind()
        .exec_driver_sql("SELECT 1 FROM shell_approvals WHERE status IN ('pending', 'claimed') LIMIT 1")
        .first()
    ):
        raise RuntimeError("0032_downgrade_requires_review: 旧版本无法保留活动 Shell 审批")
    op.drop_index("ix_shell_approvals_pending_run", table_name="shell_approvals")
    op.drop_index("ix_shell_approvals_status", table_name="shell_approvals")
    op.drop_index("ix_shell_approvals_conversation_id", table_name="shell_approvals")
    op.drop_index("ix_shell_approvals_attempt_id", table_name="shell_approvals")
    op.drop_index("ix_shell_approvals_run_id", table_name="shell_approvals")
    op.drop_table("shell_approvals")
