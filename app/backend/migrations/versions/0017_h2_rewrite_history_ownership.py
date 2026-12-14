"""0017：锁定历史所有权，重写 Expert Run 身份，并让 Artifact 旧 Profile 列可空。

本迁移不移动文件、不删除旧表/旧 Home。default Run 保留原 runtime_id，后续由
WorkspaceRuntimeConfig 解析；用户 Expert Run 的 runtime_id 改写为 experts.id，
后续由 Expert 解析。artifacts 以表重建方式保留旧行 profile_id，同时允许
0017 pre-contract 阶段的新 Artifact 只写 workspace_id/expert_owner_id。任一计数、
映射、外键或活动 Run 门禁失败时整批回滚，Alembic 版本不前进。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0017_h2_rewrite_history_ownership"
down_revision = "0016_h2_expert_runtime_expand"
branch_labels = None
depends_on = None

ACTIVE_STATUSES = ("pending", "running", "waiting_for_approval", "cancelling")


def _fail(reason: str) -> None:
    raise RuntimeError(f"h2_history_ownership_validation_failed: {reason}")


def _count(bind, sql: str) -> int:
    return int(bind.execute(sa.text(sql)).scalar_one())


def _add_scope_and_expert_source_columns(bind) -> None:
    """增加 Run 显式作用域与 Expert 稳定来源；0017 副本即可被 pre-contract 验收读取。"""
    bind.exec_driver_sql(
        "ALTER TABLE runs ADD COLUMN scope_kind VARCHAR(16) "
        "CHECK (scope_kind IS NULL OR scope_kind IN ('workspace', 'expert'))"
    )
    bind.exec_driver_sql("ALTER TABLE runs ADD COLUMN scope_id VARCHAR(32)")
    bind.exec_driver_sql("CREATE INDEX ix_runs_scope ON runs (scope_kind, scope_id)")
    bind.exec_driver_sql("ALTER TABLE experts ADD COLUMN source_workspace_id VARCHAR(32) REFERENCES workspaces(id)")
    bind.exec_driver_sql("ALTER TABLE experts ADD COLUMN working_root TEXT")
    bind.exec_driver_sql("CREATE INDEX ix_experts_source_workspace_id ON experts (source_workspace_id)")
    bind.execute(
        sa.text(
            "UPDATE experts SET "
            "source_workspace_id = (SELECT m.source_workspace_id FROM legacy_profile_expert_map m "
            "WHERE m.expert_id = experts.id), "
            "working_root = (SELECT w.root_path FROM legacy_profile_expert_map m "
            "JOIN workspaces w ON w.id = m.source_workspace_id WHERE m.expert_id = experts.id)"
        )
    )
    missing = _count(
        bind,
        "SELECT COUNT(*) FROM experts e LEFT JOIN workspaces w ON w.id = e.source_workspace_id "
        "WHERE e.source_workspace_id IS NULL OR w.id IS NULL OR e.working_root IS NULL OR e.working_root = ''",
    )
    if missing:
        _fail(f"{missing} 个 Expert 的来源 Workspace 或受管工作根为空")


def _backfill_run_scopes(bind) -> None:
    bind.execute(
        sa.text(
            "UPDATE runs SET "
            "scope_kind = (SELECT CASE WHEN c.workspace_id IS NOT NULL THEN 'workspace' ELSE 'expert' END "
            "FROM conversations c WHERE c.id = runs.conversation_id), "
            "scope_id = (SELECT COALESCE(c.workspace_id, c.expert_owner_id) "
            "FROM conversations c WHERE c.id = runs.conversation_id)"
        )
    )


def _backfill_missing_default_runtime(bind) -> None:
    """0006 之前的合成/早期行可能没有快照；只补空值，不改已有 runtime_id。"""
    bind.execute(
        sa.text(
            "UPDATE runs SET runtime_id = ("
            "SELECT wrc.runtime_id FROM conversations c "
            "JOIN workspace_runtime_configs wrc ON wrc.workspace_id = c.workspace_id "
            "WHERE c.id = runs.conversation_id"
            ") WHERE runs.runtime_id IS NULL AND EXISTS ("
            "SELECT 1 FROM conversations c WHERE c.id = runs.conversation_id "
            "AND c.workspace_id IS NOT NULL"
            ")"
        )
    )
    bind.execute(
        sa.text(
            "UPDATE runs SET workspace_id = ("
            "SELECT c.workspace_id FROM conversations c WHERE c.id = runs.conversation_id"
            ") WHERE runs.workspace_id IS NULL AND EXISTS ("
            "SELECT 1 FROM conversations c WHERE c.id = runs.conversation_id "
            "AND c.workspace_id IS NOT NULL"
            ")"
        )
    )


def _validate_before_rewrite(bind) -> None:
    active = _count(
        bind,
        "SELECT COUNT(*) FROM runs WHERE status IN ('pending', 'running', 'waiting_for_approval', 'cancelling')",
    )
    if active:
        _fail(f"{active} 个 Run 仍处于活动状态，迁移前必须停写并等待终态")

    orphan_conversation_owner = _count(
        bind,
        "SELECT COUNT(*) FROM conversations c "
        "LEFT JOIN workspaces w ON w.id = c.workspace_id "
        "LEFT JOIN experts e ON e.id = c.expert_owner_id "
        "WHERE c.workspace_id IS NULL AND c.expert_owner_id IS NULL "
        "OR (c.workspace_id IS NOT NULL AND c.expert_owner_id IS NOT NULL) "
        "OR (c.workspace_id IS NOT NULL AND w.id IS NULL) "
        "OR (c.expert_owner_id IS NOT NULL AND e.id IS NULL)",
    )
    if orphan_conversation_owner:
        _fail(f"{orphan_conversation_owner} 个 Conversation 不是恰好一个有效所有者")

    orphan_artifact_owner = _count(
        bind,
        "SELECT COUNT(*) FROM artifacts a "
        "JOIN runs r ON r.id = a.run_id "
        "JOIN conversations c ON c.id = r.conversation_id "
        "LEFT JOIN workspaces w ON w.id = a.workspace_id "
        "LEFT JOIN experts e ON e.id = a.expert_owner_id "
        "WHERE (a.workspace_id IS NULL AND a.expert_owner_id IS NULL) "
        "OR (a.workspace_id IS NOT NULL AND a.expert_owner_id IS NOT NULL) "
        "OR (a.workspace_id IS NOT NULL AND w.id IS NULL) "
        "OR (a.expert_owner_id IS NOT NULL AND e.id IS NULL) "
        "OR a.workspace_id IS NOT c.workspace_id "
        "OR a.expert_owner_id IS NOT c.expert_owner_id",
    )
    if orphan_artifact_owner:
        _fail(f"{orphan_artifact_owner} 个 Artifact 所有者缺失、悬空或与 Run 会话不一致")

    invalid_workspace_owner = _count(
        bind,
        "SELECT COUNT(*) FROM conversations c "
        "JOIN agent_profiles p ON p.id = c.profile_id "
        "WHERE c.workspace_id IS NOT NULL AND "
        "(p.kind != 'default' OR p.workspace_id IS NOT c.workspace_id)",
    )
    if invalid_workspace_owner:
        _fail(f"{invalid_workspace_owner} 个 Workspace Conversation 的旧 Profile 与 Workspace 所有权不一致")

    missing_default_config = _count(
        bind,
        "SELECT COUNT(*) FROM conversations c "
        "LEFT JOIN workspace_runtime_configs wrc ON wrc.workspace_id = c.workspace_id "
        "WHERE c.workspace_id IS NOT NULL AND wrc.id IS NULL",
    )
    if missing_default_config:
        _fail(f"{missing_default_config} 个 Workspace 会话缺少 WorkspaceRuntimeConfig")

    invalid_default_run = _count(
        bind,
        "SELECT COUNT(*) FROM runs r "
        "JOIN conversations c ON c.id = r.conversation_id "
        "JOIN workspace_runtime_configs wrc ON wrc.workspace_id = c.workspace_id "
        "WHERE c.workspace_id IS NOT NULL AND "
        "(r.runtime_id IS NULL OR r.runtime_id IS NOT wrc.runtime_id)",
    )
    if invalid_default_run:
        _fail(f"{invalid_default_run} 个 default Run 的 runtime_id 无法由 WorkspaceRuntimeConfig 解释")

    invalid_expert_mapping = _count(
        bind,
        "SELECT COUNT(*) FROM conversations c "
        "JOIN agent_profiles p ON p.id = c.profile_id "
        "LEFT JOIN legacy_profile_expert_map m ON m.legacy_profile_id = p.id "
        "WHERE c.expert_owner_id IS NOT NULL AND (p.kind != 'expert' OR m.expert_id IS NOT c.expert_owner_id)",
    )
    if invalid_expert_mapping:
        _fail(f"{invalid_expert_mapping} 个 Expert Conversation 缺少匹配的新 Expert 映射")

    invalid_expert_run = _count(
        bind,
        "SELECT COUNT(*) FROM runs r "
        "JOIN conversations c ON c.id = r.conversation_id "
        "WHERE c.expert_owner_id IS NOT NULL AND "
        "(r.runtime_id IS NULL OR r.runtime_id IS NOT c.profile_id)",
    )
    if invalid_expert_run:
        _fail(f"{invalid_expert_run} 个 Expert Run 的 runtime_id 与旧 Profile 不一致")

    foreign_key_violations = list(bind.execute(sa.text("PRAGMA foreign_key_check")).mappings())
    if foreign_key_violations:
        _fail(f"{len(foreign_key_violations)} 条外键违规")


def _validate_after_rewrite(bind) -> None:
    invalid_scope = _count(
        bind,
        "SELECT COUNT(*) FROM runs r JOIN conversations c ON c.id = r.conversation_id "
        "WHERE r.scope_kind IS NULL OR r.scope_id IS NULL "
        "OR (c.workspace_id IS NOT NULL AND (r.scope_kind IS NOT 'workspace' OR r.scope_id IS NOT c.workspace_id)) "
        "OR (c.expert_owner_id IS NOT NULL AND (r.scope_kind IS NOT 'expert' OR r.scope_id IS NOT c.expert_owner_id))",
    )
    if invalid_scope:
        _fail(f"{invalid_scope} 个 Run 的 scope_kind/scope_id 与 Conversation 所有权不一致")

    unresolved_expert_run = _count(
        bind,
        "SELECT COUNT(*) FROM runs r "
        "JOIN conversations c ON c.id = r.conversation_id "
        "LEFT JOIN experts e ON e.id = r.runtime_id "
        "WHERE c.expert_owner_id IS NOT NULL AND (r.runtime_id IS NOT c.expert_owner_id OR e.id IS NULL)",
    )
    if unresolved_expert_run:
        _fail(f"{unresolved_expert_run} 个 Expert Run 未指向有效 Expert")

    mismatched_ownership = _count(
        bind,
        "SELECT COUNT(*) FROM conversations c "
        "LEFT JOIN runs r ON r.conversation_id = c.id "
        "LEFT JOIN artifacts a ON a.run_id = r.id "
        "WHERE (c.workspace_id IS NOT NULL AND a.id IS NOT NULL AND a.workspace_id IS NOT c.workspace_id) "
        "OR (c.expert_owner_id IS NOT NULL AND a.id IS NOT NULL AND a.expert_owner_id IS NOT c.expert_owner_id)",
    )
    if mismatched_ownership:
        _fail(f"{mismatched_ownership} 个 Artifact 未继承所属 Conversation 所有权")


def _create_artifacts_table(bind, table: str, *, profile_nullable: bool) -> None:
    profile_column = "profile_id VARCHAR(32)" if profile_nullable else "profile_id VARCHAR(32) NOT NULL"
    bind.exec_driver_sql(
        f"CREATE TABLE {table} ("
        "id VARCHAR(32) NOT NULL, "
        f"{profile_column}, "
        "run_id VARCHAR(32) NOT NULL, "
        "name VARCHAR(200) NOT NULL, "
        "relative_path TEXT NOT NULL, "
        "content_type VARCHAR(120) NOT NULL, "
        "size INTEGER NOT NULL, "
        "created_at VARCHAR(40) NOT NULL, "
        "root_kind VARCHAR(16) NOT NULL DEFAULT 'agent_home', "
        "content_hash VARCHAR(64), "
        "workspace_id VARCHAR(32) REFERENCES workspaces (id), "
        "expert_owner_id VARCHAR(32) REFERENCES experts (id), "
        "PRIMARY KEY (id), "
        "FOREIGN KEY(profile_id) REFERENCES agent_profiles (id), "
        "FOREIGN KEY(run_id) REFERENCES runs (id)"
        ")"
    )


def _create_artifact_indexes(bind) -> None:
    bind.exec_driver_sql("CREATE INDEX ix_artifacts_profile_id ON artifacts (profile_id)")
    bind.exec_driver_sql("CREATE INDEX ix_artifacts_run_id ON artifacts (run_id)")
    bind.exec_driver_sql("CREATE INDEX ix_artifacts_workspace_id ON artifacts (workspace_id)")
    bind.exec_driver_sql("CREATE INDEX ix_artifacts_expert_owner_id ON artifacts (expert_owner_id)")


def _copy_artifacts(bind) -> None:
    bind.exec_driver_sql(
        "INSERT INTO artifacts_new "
        "(id, profile_id, run_id, name, relative_path, content_type, size, created_at, root_kind, "
        "content_hash, workspace_id, expert_owner_id) "
        "SELECT id, profile_id, run_id, name, relative_path, content_type, size, created_at, root_kind, "
        "content_hash, workspace_id, expert_owner_id FROM artifacts"
    )
    bind.exec_driver_sql("DROP TABLE artifacts")
    bind.exec_driver_sql("ALTER TABLE artifacts_new RENAME TO artifacts")
    _create_artifact_indexes(bind)


def _rebuild_artifacts_with_nullable_profile(bind) -> None:
    """保留旧行 profile_id，并允许 0017 新 Artifact 不提供该旧列。"""
    _create_artifacts_table(bind, "artifacts_new", profile_nullable=True)
    _copy_artifacts(bind)


def _restore_required_artifact_profiles(bind) -> None:
    """降级前用 Run 所属 Conversation 的旧 Profile 回填 0017 新写入的 Artifact。"""
    bind.execute(
        sa.text(
            "UPDATE artifacts SET profile_id = ("
            "SELECT c.profile_id FROM runs r JOIN conversations c ON c.id = r.conversation_id "
            "WHERE r.id = artifacts.run_id"
            ") WHERE profile_id IS NULL"
        )
    )
    unresolved = _count(bind, "SELECT COUNT(*) FROM artifacts WHERE profile_id IS NULL")
    if unresolved:
        _fail(f"{unresolved} 个 Artifact 缺少可回填的旧 Profile，不能降级到 0016")
    _create_artifacts_table(bind, "artifacts_new", profile_nullable=False)
    _copy_artifacts(bind)


def _rewrite_runs_to_experts(bind) -> None:
    bind.execute(
        sa.text(
            "UPDATE runs SET runtime_id = ("
            "SELECT c.expert_owner_id FROM conversations c WHERE c.id = runs.conversation_id"
            ") WHERE EXISTS ("
            "SELECT 1 FROM conversations c WHERE c.id = runs.conversation_id AND c.expert_owner_id IS NOT NULL"
            ")"
        )
    )


def _restore_runs_to_legacy_profiles(bind) -> None:
    bind.execute(
        sa.text(
            "UPDATE runs SET runtime_id = ("
            "SELECT c.profile_id FROM conversations c WHERE c.id = runs.conversation_id"
            ") WHERE EXISTS ("
            "SELECT 1 FROM conversations c WHERE c.id = runs.conversation_id AND c.expert_owner_id IS NOT NULL"
            ")"
        )
    )


def upgrade() -> None:
    bind = op.get_bind()
    try:
        bind.exec_driver_sql("BEGIN")
    except sa.exc.OperationalError as exc:
        if "within a transaction" not in str(exc):
            raise
    _add_scope_and_expert_source_columns(bind)
    _backfill_missing_default_runtime(bind)
    _backfill_run_scopes(bind)
    _validate_before_rewrite(bind)
    _rewrite_runs_to_experts(bind)
    _validate_after_rewrite(bind)
    _rebuild_artifacts_with_nullable_profile(bind)


def downgrade() -> None:
    bind = op.get_bind()
    try:
        bind.exec_driver_sql("BEGIN")
    except sa.exc.OperationalError as exc:
        if "within a transaction" not in str(exc):
            raise
    active = _count(
        bind,
        "SELECT COUNT(*) FROM runs WHERE status IN ('pending', 'running', 'waiting_for_approval', 'cancelling')",
    )
    if active:
        _fail(f"{active} 个 Run 仍处于活动状态，不能降级历史身份迁移")
    _restore_runs_to_legacy_profiles(bind)
    _restore_required_artifact_profiles(bind)
    bind.exec_driver_sql("DROP INDEX IF EXISTS ix_runs_scope")
    bind.exec_driver_sql("ALTER TABLE runs DROP COLUMN scope_id")
    bind.exec_driver_sql("ALTER TABLE runs DROP COLUMN scope_kind")
    bind.exec_driver_sql("DROP INDEX IF EXISTS ix_experts_source_workspace_id")
    bind.exec_driver_sql("ALTER TABLE experts DROP COLUMN working_root")
    bind.exec_driver_sql("ALTER TABLE experts DROP COLUMN source_workspace_id")
