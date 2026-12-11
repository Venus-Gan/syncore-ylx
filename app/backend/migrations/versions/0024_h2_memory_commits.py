"""0024：MemoryCommit 长期记忆提交。

长期记忆只有 Expert 与 Workspace 两种 owner；WorkspaceExpert 或 checkpoint 都
不能成为 owner。表保留显式来源链、actor、内容 hash、revision、审查/撤销/软删除
与跨作用域复制来源，删除只做软删除以保留审计链。

0022 由 ConversationParticipant 切片独立占用，与 0024 都从 0021 分叉；
0025_h2_participants_merge 负责在需要两个能力时合并两条分支。当前没有 0023。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0024_h2_memory_commits"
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
    bind.exec_driver_sql(
        "CREATE TABLE memory_commits ("
        "id VARCHAR(32) NOT NULL PRIMARY KEY, "
        "owner_kind VARCHAR(16) NOT NULL, "
        "owner_id VARCHAR(32) NOT NULL, "
        "source_conversation_id VARCHAR(32), "
        "source_run_id VARCHAR(32), "
        "source_attempt_id VARCHAR(32), "
        "actor_kind VARCHAR(16) NOT NULL, "
        "actor_id VARCHAR(64) NOT NULL, "
        "content TEXT NOT NULL, "
        "content_hash VARCHAR(64) NOT NULL, "
        "revision INTEGER NOT NULL, "
        "review_status VARCHAR(16) NOT NULL DEFAULT 'pending', "
        "created_at VARCHAR(40) NOT NULL, "
        "supersedes_id VARCHAR(32) REFERENCES memory_commits (id) ON DELETE SET NULL, "
        "copied_from_id VARCHAR(32) REFERENCES memory_commits (id) ON DELETE SET NULL, "
        "idempotency_key VARCHAR(120), "
        "reviewed_at VARCHAR(40), "
        "reviewed_by_kind VARCHAR(16), "
        "reviewed_by_id VARCHAR(64), "
        "revoked_at VARCHAR(40), "
        "revoked_by_kind VARCHAR(16), "
        "revoked_by_id VARCHAR(64), "
        "deleted_at VARCHAR(40), "
        "deleted_by_kind VARCHAR(16), "
        "deleted_by_id VARCHAR(64), "
        "CONSTRAINT ck_memory_commits_owner_kind CHECK (owner_kind IN ('expert', 'workspace')), "
        "CONSTRAINT ck_memory_commits_actor_kind CHECK (actor_kind IN ('user', 'runtime')), "
        "CONSTRAINT ck_memory_commits_review_status "
        "CHECK (review_status IN ('pending', 'approved', 'rejected')), "
        "CONSTRAINT ck_memory_commits_revision CHECK (revision >= 1), "
        "CONSTRAINT uq_memory_commits_owner_revision UNIQUE (owner_kind, owner_id, revision)"
        ")"
    )
    bind.exec_driver_sql(
        "CREATE UNIQUE INDEX uq_memory_commits_idempotency "
        "ON memory_commits (owner_kind, owner_id, idempotency_key) "
        "WHERE idempotency_key IS NOT NULL"
    )
    bind.exec_driver_sql(
        "CREATE UNIQUE INDEX uq_memory_commits_copy_target "
        "ON memory_commits (copied_from_id, owner_kind, owner_id) "
        "WHERE copied_from_id IS NOT NULL AND deleted_at IS NULL"
    )
    bind.exec_driver_sql(
        "CREATE INDEX ix_memory_commits_owner_created ON memory_commits (owner_kind, owner_id, created_at)"
    )
    bind.exec_driver_sql(
        "CREATE INDEX ix_memory_commits_owner_review ON memory_commits (owner_kind, owner_id, review_status)"
    )
    bind.exec_driver_sql(
        "CREATE INDEX ix_memory_commits_source_conversation_id ON memory_commits (source_conversation_id)"
    )
    bind.exec_driver_sql("CREATE INDEX ix_memory_commits_source_run_id ON memory_commits (source_run_id)")
    bind.exec_driver_sql("CREATE INDEX ix_memory_commits_source_attempt_id ON memory_commits (source_attempt_id)")
    bind.exec_driver_sql("CREATE INDEX ix_memory_commits_supersedes_id ON memory_commits (supersedes_id)")
    bind.exec_driver_sql("CREATE INDEX ix_memory_commits_copied_from_id ON memory_commits (copied_from_id)")


def downgrade() -> None:
    bind = op.get_bind()
    _begin(bind)
    for index in (
        "ix_memory_commits_copied_from_id",
        "ix_memory_commits_supersedes_id",
        "ix_memory_commits_source_attempt_id",
        "ix_memory_commits_source_run_id",
        "ix_memory_commits_source_conversation_id",
        "ix_memory_commits_owner_review",
        "ix_memory_commits_owner_created",
        "uq_memory_commits_copy_target",
        "uq_memory_commits_idempotency",
    ):
        bind.exec_driver_sql(f"DROP INDEX IF EXISTS {index}")
    bind.exec_driver_sql("DROP TABLE IF EXISTS memory_commits")
