"""0029：固定 WorkspaceExpert 最近一次显式同步的执行配置。

仅同版实例可以从定义恢复。落后实例保留原 revision、覆盖和历史，等待显式同步。
"""

import sqlalchemy as sa
from alembic import op

revision = "0029_h2_workspace_expert_config"
down_revision = "0028_h2_snapshot_prompt"
branch_labels = None
depends_on = None


def _begin(bind) -> None:
    if not bind.connection.driver_connection.in_transaction:
        bind.exec_driver_sql("BEGIN")


def upgrade() -> None:
    bind = op.get_bind()
    _begin(bind)
    op.add_column("workspace_experts", sa.Column("pinned_config", sa.JSON(), nullable=True))
    # SQLite 的 BOOLEAN 以整数存储，转换为 JSON 布尔值，区分 false 和 null。
    bind.exec_driver_sql(
        """
        UPDATE workspace_experts AS w SET pinned_config = (
            SELECT json_object(
                'prompt', e.prompt, 'model', e.model, 'provider_id', e.provider_id,
                'thinking', json(CASE e.thinking WHEN 1 THEN 'true' WHEN 0 THEN 'false' ELSE 'null' END),
                'reasoning_level', e.reasoning_level
            ) FROM experts AS e WHERE e.id = w.expert_id AND e.runtime_revision = w.expert_revision
        )
        """
    )


def downgrade() -> None:
    bind = op.get_bind()
    _begin(bind)
    if bind.exec_driver_sql(
        "SELECT 1 FROM workspace_experts AS w JOIN experts AS e ON e.id = w.expert_id "
        "WHERE w.pinned_config IS NOT NULL AND w.expert_revision != e.runtime_revision LIMIT 1"
    ).first():
        raise RuntimeError("0029_downgrade_requires_review: 旧版无法保留已固定的历史专家配置")
    op.drop_column("workspace_experts", "pinned_config")
