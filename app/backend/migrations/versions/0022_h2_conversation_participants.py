"""0022：ConversationParticipant 与 Conversation.next_composition 草稿。

ConversationParticipant 只表达 Workspace Conversation 与 WorkspaceExpert 的参与
关系，不改变 Conversation 所有权。next_composition 是可编辑 JSON 草稿，由应用层
按固定键规范化；迁移只增加存储，不回填任何历史会话。

失败时整批回滚，Alembic revision 不前进。downgrade 只恢复 0021 结构，不回滚
业务数据。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0022_h2_conversation_participants"
down_revision = "0021_h2_run_attempts"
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
    bind.exec_driver_sql("ALTER TABLE conversations ADD COLUMN next_composition JSON")
    bind.exec_driver_sql(
        "CREATE TABLE conversation_participants ("
        "id VARCHAR(32) NOT NULL PRIMARY KEY, "
        "conversation_id VARCHAR(32) NOT NULL REFERENCES conversations (id) ON DELETE CASCADE, "
        "workspace_expert_id VARCHAR(32) NOT NULL REFERENCES workspace_experts (id) ON DELETE CASCADE, "
        "role VARCHAR(24) NOT NULL DEFAULT 'participant', "
        "created_at VARCHAR(40) NOT NULL, "
        "CONSTRAINT ck_conversation_participants_role CHECK (role = 'participant')"
        ")"
    )
    bind.exec_driver_sql(
        "CREATE UNIQUE INDEX uq_conversation_participants_pair "
        "ON conversation_participants (conversation_id, workspace_expert_id)"
    )
    bind.exec_driver_sql(
        "CREATE INDEX ix_conversation_participants_conversation_id ON conversation_participants (conversation_id)"
    )
    bind.exec_driver_sql(
        "CREATE INDEX ix_conversation_participants_workspace_expert_id "
        "ON conversation_participants (workspace_expert_id)"
    )


def downgrade() -> None:
    bind = op.get_bind()
    _begin(bind)
    bind.exec_driver_sql("DROP INDEX IF EXISTS ix_conversation_participants_workspace_expert_id")
    bind.exec_driver_sql("DROP INDEX IF EXISTS ix_conversation_participants_conversation_id")
    bind.exec_driver_sql("DROP INDEX IF EXISTS uq_conversation_participants_pair")
    bind.exec_driver_sql("DROP TABLE IF EXISTS conversation_participants")
    bind.exec_driver_sql("ALTER TABLE conversations DROP COLUMN next_composition")
