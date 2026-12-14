"""0026：允许 WorkspaceExpert 作为下一 Attempt 的主执行者。

Run.scope_kind 在 0017/0018 只允许 workspace/expert。F06 需要把完全解析后的
workspace_expert 身份写入 Run 与 ExecutionSnapshot，因此以 SQLite 表重建方式
放宽 CHECK；历史列、唯一约束、活动 Run 唯一索引和外键保持不变。

downgrade 仅在不存在 workspace_expert Run 时恢复旧约束；否则明确拒绝，避免把
已发生的专家主执行历史静默改写或丢弃。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0026_h2_workspace_expert_main"
down_revision = "0025_h2_participants_merge"
branch_labels = None
depends_on = None

_BASE_COLUMNS = (
    "id",
    "conversation_id",
    "operation_id",
    "status",
    "seq",
    "error",
    "workspace_id",
    "runtime_id",
    "scope_kind",
    "scope_id",
    "provider_id",
    "model",
    "thinking",
    "reasoning_level",
    "a2ui_enabled",
    "usage",
    "runtime_revision",
    "config_hash",
    "created_at",
    "updated_at",
)


def _begin(bind) -> None:
    try:
        bind.exec_driver_sql("BEGIN")
    except sa.exc.OperationalError as exc:
        if "within a transaction" not in str(exc):
            raise


def _scope_check(scopes: tuple[str, ...]) -> str:
    values = ", ".join(f"'{scope}'" for scope in scopes)
    return f"CHECK (scope_kind IS NULL OR scope_kind IN ({values}))"


def _rebuild_runs(bind, scopes: tuple[str, ...]) -> None:
    bind.exec_driver_sql("DROP TABLE IF EXISTS runs_new")
    bind.exec_driver_sql(
        "CREATE TABLE runs_new ("
        "id VARCHAR(32) NOT NULL, "
        "conversation_id VARCHAR(32) NOT NULL, "
        "operation_id VARCHAR(120) NOT NULL, "
        "status VARCHAR(32) NOT NULL, "
        "seq INTEGER NOT NULL, "
        "error TEXT, "
        "created_at VARCHAR(40) NOT NULL, "
        "updated_at VARCHAR(40) NOT NULL, "
        "workspace_id VARCHAR(32), "
        "runtime_id VARCHAR(32), "
        "provider_id VARCHAR(64), "
        "model VARCHAR(200), "
        "thinking BOOLEAN, "
        "runtime_revision INTEGER NOT NULL DEFAULT '1', "
        "config_hash VARCHAR(64) NOT NULL DEFAULT '', "
        "a2ui_enabled BOOLEAN NOT NULL DEFAULT '1', "
        "usage JSON, "
        "reasoning_level VARCHAR(24), "
        f"scope_kind VARCHAR(16) {_scope_check(scopes)}, "
        "scope_id VARCHAR(32), "
        "PRIMARY KEY (id), "
        "CONSTRAINT uq_run_operation UNIQUE (conversation_id, operation_id), "
        "FOREIGN KEY(conversation_id) REFERENCES conversations (id)"
        ")"
    )
    columns = ", ".join(_BASE_COLUMNS)
    bind.exec_driver_sql(f"INSERT INTO runs_new ({columns}) SELECT {columns} FROM runs")
    bind.exec_driver_sql("DROP TABLE runs")
    bind.exec_driver_sql("ALTER TABLE runs_new RENAME TO runs")
    bind.exec_driver_sql("CREATE INDEX ix_runs_conversation_id ON runs (conversation_id)")
    bind.exec_driver_sql("CREATE INDEX ix_runs_provider_id ON runs (provider_id)")
    bind.exec_driver_sql("CREATE INDEX ix_runs_scope ON runs (scope_kind, scope_id)")
    bind.exec_driver_sql("CREATE INDEX ix_runs_status ON runs (status)")
    bind.exec_driver_sql(
        "CREATE UNIQUE INDEX uq_active_run_per_conversation ON runs (conversation_id) "
        "WHERE status IN ('pending', 'running', 'waiting_for_approval', 'cancelling')"
    )


def upgrade() -> None:
    bind = op.get_bind()
    _begin(bind)
    _rebuild_runs(bind, ("workspace", "expert", "workspace_expert"))
    broken = bind.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    if broken:
        raise RuntimeError(f"0026 迁移后存在外键违规: {broken}")


def downgrade() -> None:
    bind = op.get_bind()
    _begin(bind)
    count = int(bind.execute(sa.text("SELECT COUNT(*) FROM runs WHERE scope_kind = 'workspace_expert'")).scalar_one())
    if count:
        raise RuntimeError(
            f"0026_downgrade_requires_history_review: {count} 个 Run 使用 workspace_expert 主执行者，"
            "不能静默恢复到旧 CHECK"
        )
    _rebuild_runs(bind, ("workspace", "expert"))
    broken = bind.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    if broken:
        raise RuntimeError(f"0026 降级后存在外键违规: {broken}")
