"""0019：Expert CRUD 与直属 Conversation 的功能迁移。

本迁移不改写 0018 已删除的旧结构，只补齐 Expert 与 Conversation 的稳定约束：

- experts 以表重建方式增加 kind（builtin/custom）检查，并要求 source_workspace_id
  与 working_root 同时存在或同时为空；名称选择不唯一，调用方以 ID 标识。
- 为专家名称、归档状态和来源 Workspace 建立普通索引。
- 为 Expert 直属会话建立 (expert_owner_id, updated_at) 部分索引，支撑按专家列出
  活跃历史会话。

迁移沿用 0016/0018 的显式事务与父表重建方式；失败时整体回滚，Alembic 版本不前进。
downgrade 只恢复旧表形状，不回滚业务数据。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0019_h2_expert_crud"
down_revision = "0018_h2_contract_cleanup"
branch_labels = None
depends_on = None


def _begin(bind) -> None:
    try:
        bind.exec_driver_sql("BEGIN")
    except sa.exc.OperationalError as exc:
        if "within a transaction" not in str(exc):
            raise


def _create_experts_table(bind, table: str, *, constrained: bool) -> None:
    constraints = (
        ", CONSTRAINT ck_experts_kind CHECK (kind IN ('builtin', 'custom'))"
        ", CONSTRAINT ck_experts_source_root_pair "
        "CHECK ((source_workspace_id IS NULL) = (working_root IS NULL))"
        if constrained
        else ""
    )
    bind.exec_driver_sql(
        f"CREATE TABLE {table} ("
        "id VARCHAR(32) NOT NULL PRIMARY KEY, "
        "kind VARCHAR(16) NOT NULL DEFAULT 'custom', "
        "name VARCHAR(120) NOT NULL, "
        "description TEXT, "
        "prompt TEXT NOT NULL, "
        "provider_id VARCHAR(64), "
        "model VARCHAR(200) NOT NULL, "
        "thinking BOOLEAN, "
        "reasoning_level VARCHAR(24), "
        "runtime_revision INTEGER NOT NULL DEFAULT 1, "
        "agent_home TEXT NOT NULL, "
        "source_workspace_id VARCHAR(32) REFERENCES workspaces (id), "
        "working_root TEXT, "
        "archived_at VARCHAR(40), "
        "created_at VARCHAR(40) NOT NULL, "
        "updated_at VARCHAR(40) NOT NULL"
        f"{constraints}"
        ")"
    )


def _rebuild_experts(bind, *, constrained: bool) -> None:
    _create_experts_table(bind, "experts_new", constrained=constrained)
    bind.exec_driver_sql(
        "INSERT INTO experts_new "
        "(id, kind, name, description, prompt, provider_id, model, thinking, reasoning_level, "
        "runtime_revision, agent_home, source_workspace_id, working_root, archived_at, created_at, updated_at) "
        "SELECT id, kind, name, description, prompt, provider_id, model, thinking, reasoning_level, "
        "runtime_revision, agent_home, source_workspace_id, working_root, archived_at, created_at, updated_at "
        "FROM experts"
    )
    bind.exec_driver_sql("DROP TABLE experts")
    bind.exec_driver_sql("ALTER TABLE experts_new RENAME TO experts")
    bind.exec_driver_sql("CREATE INDEX ix_experts_archived_at ON experts (archived_at)")
    bind.exec_driver_sql("CREATE INDEX ix_experts_source_workspace_id ON experts (source_workspace_id)")
    bind.exec_driver_sql("CREATE INDEX ix_experts_name ON experts (name)")


def upgrade() -> None:
    bind = op.get_bind()
    _begin(bind)
    _rebuild_experts(bind, constrained=True)
    bind.exec_driver_sql(
        "CREATE INDEX ix_conversations_expert_owner_updated "
        "ON conversations (expert_owner_id, updated_at DESC) "
        "WHERE expert_owner_id IS NOT NULL AND archived_at IS NULL"
    )


def downgrade() -> None:
    bind = op.get_bind()
    _begin(bind)
    bind.exec_driver_sql("DROP INDEX IF EXISTS ix_conversations_expert_owner_updated")
    _rebuild_experts(bind, constrained=False)
    bind.exec_driver_sql("DROP INDEX IF EXISTS ix_experts_name")
