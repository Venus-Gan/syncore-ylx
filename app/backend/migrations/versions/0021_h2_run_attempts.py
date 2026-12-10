"""0021：RunAttempt、ExecutionSnapshot 与 AgentInvocation 基础。

目标：
- 为每个历史 Run 回填第 1 个 Attempt 和它唯一引用的 ExecutionSnapshot；
- 新建 attempt/event/approval/artifact 的事实关联列，历史行也同步回填；
- 不修改 0018/0019/0020，不删除旧 Run 列；旧列只保留为兼容投影。

失败时整批回滚，Alembic revision 不前进。downgrade 只恢复 0020 结构，不回滚
业务数据。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0021_h2_run_attempts"
down_revision = "0020_h2_workspace_experts"
branch_labels = None
depends_on = None

_ATTEMPT_TERMINAL = "('succeeded', 'failed', 'cancelled', 'interrupted')"


def _begin(bind) -> None:
    try:
        bind.exec_driver_sql("BEGIN")
    except sa.exc.OperationalError as exc:
        if "within a transaction" not in str(exc):
            raise


def _create_tables(bind) -> None:
    bind.exec_driver_sql(
        "CREATE TABLE execution_snapshots ("
        "id VARCHAR(32) NOT NULL PRIMARY KEY, "
        "run_id VARCHAR(32) NOT NULL REFERENCES runs (id) ON DELETE CASCADE, "
        "scope_kind VARCHAR(16) NOT NULL, "
        "scope_id VARCHAR(32) NOT NULL, "
        "workspace_id VARCHAR(32), "
        "runtime_id VARCHAR(32) NOT NULL, "
        "provider_id VARCHAR(64), "
        "model VARCHAR(200) NOT NULL, "
        "thinking BOOLEAN, "
        "reasoning_level VARCHAR(24), "
        "runtime_revision INTEGER NOT NULL DEFAULT 1, "
        "config_hash VARCHAR(64) NOT NULL DEFAULT '', "
        "policy_hash VARCHAR(64) NOT NULL DEFAULT '', "
        "policy TEXT NOT NULL DEFAULT '{}', "
        "resolved_capabilities TEXT NOT NULL DEFAULT '{}', "
        "working_root TEXT NOT NULL DEFAULT '', "
        "runtime_home TEXT NOT NULL DEFAULT '', "
        "memory_namespace VARCHAR(160) NOT NULL DEFAULT '', "
        "a2ui_enabled BOOLEAN NOT NULL DEFAULT 1, "
        "created_at VARCHAR(40) NOT NULL"
        ")"
    )
    bind.exec_driver_sql("CREATE INDEX ix_execution_snapshots_run_id ON execution_snapshots (run_id)")
    bind.exec_driver_sql(
        "CREATE INDEX ix_execution_snapshots_workspace_id ON execution_snapshots (workspace_id)"
    )
    bind.exec_driver_sql(
        "CREATE TABLE run_attempts ("
        "id VARCHAR(32) NOT NULL PRIMARY KEY, "
        "run_id VARCHAR(32) NOT NULL REFERENCES runs (id) ON DELETE CASCADE, "
        "execution_snapshot_id VARCHAR(32) NOT NULL REFERENCES execution_snapshots (id) ON DELETE RESTRICT, "
        "attempt_no INTEGER NOT NULL DEFAULT 1, "
        "parent_attempt_id VARCHAR(32) REFERENCES run_attempts (id) ON DELETE SET NULL, "
        "status VARCHAR(32) NOT NULL DEFAULT 'pending', "
        "error TEXT, "
        "usage TEXT, "
        "unknown_side_effects BOOLEAN NOT NULL DEFAULT 0, "
        "created_at VARCHAR(40) NOT NULL, "
        "started_at VARCHAR(40), "
        "ended_at VARCHAR(40), "
        "updated_at VARCHAR(40) NOT NULL, "
        "CONSTRAINT uq_run_attempt_number UNIQUE (run_id, attempt_no), "
        "CONSTRAINT uq_run_attempt_snapshot UNIQUE (execution_snapshot_id)"
        ")"
    )
    bind.exec_driver_sql("CREATE INDEX ix_run_attempts_run_id ON run_attempts (run_id)")
    bind.exec_driver_sql(
        "CREATE INDEX ix_run_attempts_execution_snapshot_id ON run_attempts (execution_snapshot_id)"
    )
    bind.exec_driver_sql(
        "CREATE INDEX ix_run_attempts_parent_attempt_id ON run_attempts (parent_attempt_id)"
    )
    bind.exec_driver_sql("CREATE INDEX ix_run_attempts_status ON run_attempts (status)")
    bind.exec_driver_sql(
        "CREATE UNIQUE INDEX uq_active_attempt_per_run ON run_attempts (run_id) "
        "WHERE status IN ('pending', 'running', 'waiting_for_approval')"
    )
    bind.exec_driver_sql(
        "CREATE TABLE agent_invocations ("
        "id VARCHAR(32) NOT NULL PRIMARY KEY, "
        "run_id VARCHAR(32) NOT NULL REFERENCES runs (id) ON DELETE CASCADE, "
        "attempt_id VARCHAR(32) NOT NULL REFERENCES run_attempts (id) ON DELETE CASCADE, "
        "parent_invocation_id VARCHAR(32) REFERENCES agent_invocations (id) ON DELETE SET NULL, "
        "workspace_expert_id VARCHAR(32), "
        "invocation_thread_id VARCHAR(200) NOT NULL, "
        "status VARCHAR(24) NOT NULL DEFAULT 'pending', "
        "usage TEXT, "
        "error TEXT, "
        "created_at VARCHAR(40) NOT NULL, "
        "started_at VARCHAR(40), "
        "ended_at VARCHAR(40), "
        "updated_at VARCHAR(40) NOT NULL"
        ")"
    )
    bind.exec_driver_sql("CREATE INDEX ix_agent_invocations_run_id ON agent_invocations (run_id)")
    bind.exec_driver_sql(
        "CREATE INDEX ix_agent_invocations_attempt_id ON agent_invocations (attempt_id)"
    )
    bind.exec_driver_sql(
        "CREATE INDEX ix_agent_invocations_parent_invocation_id ON agent_invocations (parent_invocation_id)"
    )
    bind.exec_driver_sql(
        "CREATE INDEX ix_agent_invocations_workspace_expert_id ON agent_invocations (workspace_expert_id)"
    )
    bind.exec_driver_sql("CREATE INDEX ix_agent_invocations_status ON agent_invocations (status)")
    bind.exec_driver_sql(
        "CREATE INDEX ix_agent_invocations_run_attempt ON agent_invocations (run_id, attempt_id)"
    )
    bind.exec_driver_sql(
        "CREATE INDEX ix_agent_invocations_thread ON agent_invocations (invocation_thread_id)"
    )


def _backfill(bind) -> None:
    bind.exec_driver_sql(
        "INSERT INTO execution_snapshots ("
        "id, run_id, scope_kind, scope_id, workspace_id, runtime_id, provider_id, model, thinking, "
        "reasoning_level, runtime_revision, config_hash, policy_hash, policy, resolved_capabilities, "
        "working_root, runtime_home, memory_namespace, a2ui_enabled, created_at"
        ") SELECT "
        "lower(hex(randomblob(16))), id, COALESCE(scope_kind, 'workspace'), "
        "COALESCE(scope_id, workspace_id, ''), workspace_id, COALESCE(runtime_id, ''), provider_id, "
        "COALESCE(model, ''), thinking, reasoning_level, COALESCE(runtime_revision, 1), "
        "COALESCE(config_hash, ''), '', '{}', '{}', '', '', '', COALESCE(a2ui_enabled, 1), created_at "
        "FROM runs"
    )
    bind.exec_driver_sql(
        "INSERT INTO run_attempts ("
        "id, run_id, execution_snapshot_id, attempt_no, parent_attempt_id, status, error, usage, "
        "unknown_side_effects, created_at, started_at, ended_at, updated_at"
        ") SELECT "
        "lower(hex(randomblob(16))), r.id, "
        "(SELECT s.id FROM execution_snapshots s WHERE s.run_id = r.id ORDER BY s.created_at DESC LIMIT 1), "
        "1, NULL, CASE r.status WHEN 'cancelling' THEN 'running' ELSE r.status END, r.error, r.usage, 0, "
        "r.created_at, CASE WHEN r.status = 'pending' THEN NULL ELSE r.created_at END, "
        f"CASE WHEN r.status IN {_ATTEMPT_TERMINAL} THEN r.updated_at ELSE NULL END, r.updated_at "
        "FROM runs r"
    )
    for table in ("approvals", "artifacts", "run_events"):
        bind.exec_driver_sql(
            f"ALTER TABLE {table} ADD COLUMN attempt_id VARCHAR(32) REFERENCES run_attempts (id) ON DELETE SET NULL"
        )
        bind.exec_driver_sql(f"CREATE INDEX ix_{table}_attempt_id ON {table} (attempt_id)")
        bind.exec_driver_sql(
            f"UPDATE {table} SET attempt_id = ("
            "SELECT a.id FROM run_attempts a WHERE a.run_id = "
            f"{table}.run_id ORDER BY a.attempt_no DESC LIMIT 1)"
        )
    bind.exec_driver_sql(
        "UPDATE run_events SET payload = json_set(payload, '$.attempt_id', attempt_id) "
        "WHERE attempt_id IS NOT NULL AND json_valid(payload)"
    )


def upgrade() -> None:
    bind = op.get_bind()
    _begin(bind)
    _create_tables(bind)
    _backfill(bind)


def downgrade() -> None:
    bind = op.get_bind()
    _begin(bind)
    for table in ("run_events", "artifacts", "approvals"):
        bind.exec_driver_sql(f"DROP INDEX IF EXISTS ix_{table}_attempt_id")
        bind.exec_driver_sql(f"ALTER TABLE {table} DROP COLUMN attempt_id")
    bind.exec_driver_sql("DROP TABLE agent_invocations")
    bind.exec_driver_sql("DROP TABLE run_attempts")
    bind.exec_driver_sql("DROP TABLE execution_snapshots")
