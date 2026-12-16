"""0036：Shell 审批身份加入 Attempt，允许 Retry 后重新申请同一 tool_call。

0032 的唯一键只有 (run_id, tool_call_id)。Retry 产生新 Attempt 后，运行时可能以
相同 tool_call_id 重新请求升级；旧行虽然已 cancelled/expired，仍会以
"已有 Shell 审批" 拒绝，唯一键实际缺 attempt_id。本迁移以 SQLite 表重建方式把唯一
约束改为 (run_id, attempt_id, tool_call_id)，并保留全部旧审计行。

旧行的 attempt_id 是后续补上的可空列，可能为空；这里只从同一条 action_payload 的
attempt_id 回填，不从活动 Attempt 推断。回填后仍为空说明该证据无法证明身份，迁移
直接失败而不是丢弃或伪造。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0036_h4_shell_approval_attempt"
down_revision = "0035_h4_resume_checkpoint"
branch_labels = None
depends_on = None

_COLUMNS = (
    "id",
    "run_id",
    "attempt_id",
    "conversation_id",
    "tool_call_id",
    "status",
    "action_hash",
    "action_payload",
    "expires_at",
    "claimed_at",
    "consumed_at",
    "resolved_at",
    "error_code",
    "created_at",
    "updated_at",
)


def _begin(bind) -> None:
    try:
        bind.exec_driver_sql("BEGIN")
    except sa.exc.OperationalError as exc:
        if "within a transaction" not in str(exc):
            raise


def _create_table(bind, name: str, unique_call: str) -> None:
    bind.exec_driver_sql(
        f"CREATE TABLE {name} ("
        "id VARCHAR(32) NOT NULL, "
        "run_id VARCHAR(32) NOT NULL, "
        "attempt_id VARCHAR(32), "
        "conversation_id VARCHAR(32) NOT NULL, "
        "tool_call_id VARCHAR(128) NOT NULL, "
        "status VARCHAR(24) NOT NULL DEFAULT 'pending', "
        "action_hash VARCHAR(64) NOT NULL, "
        "action_payload JSON NOT NULL, "
        "expires_at VARCHAR(40) NOT NULL, "
        "claimed_at VARCHAR(40), "
        "consumed_at VARCHAR(40), "
        "resolved_at VARCHAR(40), "
        "error_code VARCHAR(64), "
        "created_at VARCHAR(40) NOT NULL, "
        "updated_at VARCHAR(40) NOT NULL, "
        "PRIMARY KEY (id), "
        f"CONSTRAINT {unique_call} UNIQUE (run_id, attempt_id, tool_call_id), "
        "FOREIGN KEY(run_id) REFERENCES runs (id), "
        "FOREIGN KEY(attempt_id) REFERENCES run_attempts (id) ON DELETE SET NULL, "
        "FOREIGN KEY(conversation_id) REFERENCES conversations (id)"
        ")"
    )


def _indexes(bind) -> None:
    bind.exec_driver_sql("CREATE INDEX ix_shell_approvals_run_id ON shell_approvals (run_id)")
    bind.exec_driver_sql("CREATE INDEX ix_shell_approvals_attempt_id ON shell_approvals (attempt_id)")
    bind.exec_driver_sql("CREATE INDEX ix_shell_approvals_conversation_id ON shell_approvals (conversation_id)")
    bind.exec_driver_sql("CREATE INDEX ix_shell_approvals_status ON shell_approvals (status)")
    bind.exec_driver_sql("CREATE INDEX ix_shell_approvals_pending_run ON shell_approvals (run_id, status)")


def upgrade() -> None:
    bind = op.get_bind()
    _begin(bind)
    bind.exec_driver_sql("DROP TABLE IF EXISTS shell_approvals_new")
    _create_table(bind, "shell_approvals_new", "uq_shell_approval_attempt_call")
    columns = ", ".join(_COLUMNS)
    bind.exec_driver_sql(
        f"INSERT INTO shell_approvals_new ({columns}) "
        "SELECT id, run_id, "
        "COALESCE(attempt_id, json_extract(action_payload, '$.attempt_id')), "
        "conversation_id, tool_call_id, status, action_hash, action_payload, expires_at, "
        "claimed_at, consumed_at, resolved_at, error_code, created_at, updated_at "
        "FROM shell_approvals"
    )
    unidentified = int(
        bind.exec_driver_sql("SELECT COUNT(*) FROM shell_approvals_new WHERE attempt_id IS NULL").scalar_one()
    )
    if unidentified:
        raise RuntimeError(
            f"0036_upgrade_requires_attempt_identity: {unidentified} 条 Shell 审批缺少可回填的 Attempt 身份，"
            "拒绝迁移而不是丢弃旧证据"
        )
    bind.exec_driver_sql("DROP TABLE shell_approvals")
    bind.exec_driver_sql("ALTER TABLE shell_approvals_new RENAME TO shell_approvals")
    _indexes(bind)
    broken = bind.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    if broken:
        raise RuntimeError(f"0036 迁移后存在外键违规: {broken}")


def downgrade() -> None:
    bind = op.get_bind()
    _begin(bind)
    repeated = bind.exec_driver_sql(
        "SELECT run_id, tool_call_id FROM shell_approvals GROUP BY run_id, tool_call_id HAVING COUNT(*) > 1 LIMIT 1"
    ).first()
    if repeated:
        raise RuntimeError(
            "0036_downgrade_requires_history_review: 同一 tool_call 已跨 Attempt 存在多条审批，"
            "旧唯一键无法保留这些证据"
        )
    bind.exec_driver_sql("DROP TABLE IF EXISTS shell_approvals_old")
    bind.exec_driver_sql(
        "CREATE TABLE shell_approvals_old ("
        "id VARCHAR(32) NOT NULL, "
        "run_id VARCHAR(32) NOT NULL, "
        "attempt_id VARCHAR(32), "
        "conversation_id VARCHAR(32) NOT NULL, "
        "tool_call_id VARCHAR(128) NOT NULL, "
        "status VARCHAR(24) NOT NULL DEFAULT 'pending', "
        "action_hash VARCHAR(64) NOT NULL, "
        "action_payload JSON NOT NULL, "
        "expires_at VARCHAR(40) NOT NULL, "
        "claimed_at VARCHAR(40), "
        "consumed_at VARCHAR(40), "
        "resolved_at VARCHAR(40), "
        "error_code VARCHAR(64), "
        "created_at VARCHAR(40) NOT NULL, "
        "updated_at VARCHAR(40) NOT NULL, "
        "PRIMARY KEY (id), "
        "CONSTRAINT uq_shell_approval_call UNIQUE (run_id, tool_call_id), "
        "FOREIGN KEY(run_id) REFERENCES runs (id), "
        "FOREIGN KEY(attempt_id) REFERENCES run_attempts (id) ON DELETE SET NULL, "
        "FOREIGN KEY(conversation_id) REFERENCES conversations (id)"
        ")"
    )
    columns = ", ".join(_COLUMNS)
    bind.exec_driver_sql(f"INSERT INTO shell_approvals_old ({columns}) SELECT {columns} FROM shell_approvals")
    bind.exec_driver_sql("DROP TABLE shell_approvals")
    bind.exec_driver_sql("ALTER TABLE shell_approvals_old RENAME TO shell_approvals")
    _indexes(bind)
    broken = bind.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    if broken:
        raise RuntimeError(f"0036 降级后存在外键违规: {broken}")
