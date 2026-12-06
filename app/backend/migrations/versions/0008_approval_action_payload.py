"""G2a Approval 动作快照与恢复元数据。

升级时旧的有效期/响应列保留；无法重新验证的旧 pending 记录转为 cancelled，
避免升级后继续暴露不可安全恢复的审批。降级会丢弃动作快照，属于有损回滚。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0008_approval_action_payload"
down_revision = "0007_approvals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("approvals") as batch:
        batch.add_column(sa.Column("action_payload", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("risk", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("decision_kind", sa.String(24), nullable=False, server_default="approval"))
        batch.add_column(sa.Column("runtime_revision", sa.Integer(), nullable=False, server_default="1"))
    op.execute("UPDATE approvals SET decision_kind = kind")
    op.execute(
        "UPDATE approvals SET runtime_revision = COALESCE("
        "(SELECT runtime_revision FROM runs WHERE runs.id = approvals.run_id), 1)"
    )
    op.execute(
        "UPDATE approvals SET status = 'cancelled', resolved_at = updated_at, "
        "error_code = 'upgraded_without_action_payload' "
        "WHERE status IN ('pending', 'responding')"
    )


def downgrade() -> None:
    with op.batch_alter_table("approvals") as batch:
        batch.drop_column("runtime_revision")
        batch.drop_column("decision_kind")
        batch.drop_column("risk")
        batch.drop_column("action_payload")
