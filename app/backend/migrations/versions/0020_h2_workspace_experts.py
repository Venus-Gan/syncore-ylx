"""0020：WorkspaceExpert 生命周期表。

WorkspaceExpert 是 Expert 在特定 Workspace 内的参与实例，固定创建时的
expert_revision，可持有受控 config_overrides；runtime_home 指向
workspaces/<workspace-id>/runtime/participants/<instance-id>，只保存执行状态，
不建立实例私有的长期 memory namespace。

活跃实例以 (workspace_id, expert_id) 唯一；归档实例保留历史读取，并释放该唯一键，
允许同一 Expert 在归档后重新加入同一 Workspace。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0020_h2_workspace_experts"
down_revision = "0019_h2_expert_crud"
branch_labels = None
depends_on = None


def _begin(bind) -> None:
    try:
        bind.exec_driver_sql("BEGIN")
    except sa.exc.OperationalError as exc:
        if "within a transaction" not in str(exc):
            raise


def upgrade() -> None:
    bind = op.get_bind()
    _begin(bind)
    bind.exec_driver_sql(
        "CREATE TABLE workspace_experts ("
        "id VARCHAR(32) NOT NULL PRIMARY KEY, "
        "workspace_id VARCHAR(32) NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE, "
        "expert_id VARCHAR(32) NOT NULL REFERENCES experts (id) ON DELETE RESTRICT, "
        "expert_revision INTEGER NOT NULL, "
        "config_overrides JSON NOT NULL DEFAULT '{}', "
        "runtime_home TEXT NOT NULL, "
        "archived_at VARCHAR(40), "
        "created_at VARCHAR(40) NOT NULL, "
        "updated_at VARCHAR(40) NOT NULL, "
        "CONSTRAINT ck_workspace_experts_revision CHECK (expert_revision >= 1)"
        ")"
    )
    bind.exec_driver_sql(
        "CREATE UNIQUE INDEX uq_workspace_experts_active_pair "
        "ON workspace_experts (workspace_id, expert_id) WHERE archived_at IS NULL"
    )
    bind.exec_driver_sql(
        "CREATE INDEX ix_workspace_experts_workspace_archived ON workspace_experts (workspace_id, archived_at)"
    )
    bind.exec_driver_sql("CREATE INDEX ix_workspace_experts_expert_id ON workspace_experts (expert_id)")


def downgrade() -> None:
    bind = op.get_bind()
    _begin(bind)
    bind.exec_driver_sql("DROP INDEX IF EXISTS ix_workspace_experts_expert_id")
    bind.exec_driver_sql("DROP INDEX IF EXISTS ix_workspace_experts_workspace_archived")
    bind.exec_driver_sql("DROP INDEX IF EXISTS uq_workspace_experts_active_pair")
    bind.exec_driver_sql("DROP TABLE IF EXISTS workspace_experts")
