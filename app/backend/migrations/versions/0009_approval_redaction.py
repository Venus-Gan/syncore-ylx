"""清理 G2a 早期 Approval 动作快照中的潜在原值。

0008 曾允许 Host 保存原始 request/args/content。0009 不尝试推断脱敏结果：
对所有既有快照直接清空，并取消无法安全恢复的 pending/responding 审批。
降级不能恢复被删除的数据，因此为不可逆安全清理。
"""

from __future__ import annotations

from alembic import op

revision = "0009_approval_redaction"
down_revision = "0008_approval_action_payload"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE approvals SET status = 'cancelled', "
        "resolved_at = COALESCE(resolved_at, updated_at), "
        "error_code = 'approval_payload_redacted' "
        "WHERE action_payload IS NOT NULL AND status IN ('pending', 'responding')"
    )
    op.execute("UPDATE approvals SET action_payload = NULL, risk = NULL WHERE action_payload IS NOT NULL")


def downgrade() -> None:
    # 被清理的原值无法重建；保留 0008 结构即可。
    pass
