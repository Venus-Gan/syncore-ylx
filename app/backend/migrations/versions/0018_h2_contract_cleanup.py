"""0018：H2 出口契约迁移，删除旧 Profile 表、映射与迁移期旧列。

执行前必须已经完成 0017（历史所有权已锁定）、运行数据复制与备份恢复验收。
Expert 的来源 Workspace、受管工作根以及 Run 的 scope_kind/scope_id 由 0017
写入；本迁移只在旧 0017 开发库缺少这些列时补列回填，然后以表重建方式删除
conversations/artifacts.profile_id、WRC 的 legacy 列、WorkspaceRetention 的
旧 profile 字段，并删除 agent_profiles 与 legacy_profile_expert_map。

SQLite 的父表重建在外键校验关闭的连接中执行；迁移末尾执行 foreign_key_check，
任一预检、计数、外键或所有权校验失败都抛错并整批回滚。契约删除不可逆，恢复只能
使用 09 前备份，因此 downgrade 明确失败关闭。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0018_h2_contract_cleanup"
down_revision = "0017_h2_rewrite_history_ownership"
branch_labels = None
depends_on = None

ACTIVE_STATUSES = ("pending", "running", "waiting_for_approval", "cancelling")
LEGACY_TABLES = ("legacy_profile_expert_map", "agent_profiles")


def _fail(reason: str) -> None:
    raise RuntimeError(f"h2_contract_validation_failed: {reason}")


def _count(bind, sql: str) -> int:
    return int(bind.execute(sa.text(sql)).scalar_one())


def _columns(bind, table: str) -> set[str]:
    return {str(row[1]) for row in bind.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()}


def _tables(bind) -> set[str]:
    return {
        str(row[0]) for row in bind.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    }


def _snapshot_counts(bind) -> dict[str, int]:
    tables = (
        "workspaces",
        "workspace_runtime_configs",
        "experts",
        "conversations",
        "runs",
        "messages",
        "a2ui_messages",
        "artifacts",
        "approvals",
        "run_events",
    )
    available = _tables(bind)
    return {table: _count(bind, f"SELECT COUNT(*) FROM {table}") for table in tables if table in available}


def _ensure_precontract_columns(bind) -> None:
    """兼容旧 0017 开发库：补齐 0017 review 新增的稳定字段后再做 contract 预检。"""
    run_columns = _columns(bind, "runs")
    if "scope_kind" not in run_columns:
        bind.exec_driver_sql(
            "ALTER TABLE runs ADD COLUMN scope_kind VARCHAR(16) "
            "CHECK (scope_kind IS NULL OR scope_kind IN ('workspace', 'expert'))"
        )
    if "scope_id" not in run_columns:
        bind.exec_driver_sql("ALTER TABLE runs ADD COLUMN scope_id VARCHAR(32)")
    bind.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_runs_scope ON runs (scope_kind, scope_id)")
    bind.execute(
        sa.text(
            "UPDATE runs SET "
            "scope_kind = (SELECT CASE WHEN c.workspace_id IS NOT NULL THEN 'workspace' ELSE 'expert' END "
            "FROM conversations c WHERE c.id = runs.conversation_id), "
            "scope_id = (SELECT COALESCE(c.workspace_id, c.expert_owner_id) "
            "FROM conversations c WHERE c.id = runs.conversation_id)"
        )
    )

    tables = _tables(bind)
    if "experts" in tables and "legacy_profile_expert_map" in tables:
        expert_columns = _columns(bind, "experts")
        if "source_workspace_id" not in expert_columns:
            bind.exec_driver_sql(
                "ALTER TABLE experts ADD COLUMN source_workspace_id VARCHAR(32) REFERENCES workspaces(id)"
            )
        if "working_root" not in expert_columns:
            bind.exec_driver_sql("ALTER TABLE experts ADD COLUMN working_root TEXT")
        bind.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_experts_source_workspace_id ON experts (source_workspace_id)"
        )
        bind.execute(
            sa.text(
                "UPDATE experts SET "
                "source_workspace_id = (SELECT m.source_workspace_id FROM legacy_profile_expert_map m "
                "WHERE m.expert_id = experts.id), "
                "working_root = (SELECT w.root_path FROM legacy_profile_expert_map m "
                "JOIN workspaces w ON w.id = m.source_workspace_id WHERE m.expert_id = experts.id)"
            )
        )


def _validate_before_contract(bind) -> None:
    columns = _columns(bind, "runs")
    if not {"scope_kind", "scope_id"} <= columns:
        _fail("runs 缺少 0017 写入的 scope_kind/scope_id")
    active = _count(bind, f"SELECT COUNT(*) FROM runs WHERE status IN {ACTIVE_STATUSES}")
    if active:
        _fail(f"{active} 个 Run 仍处于活动状态，契约迁移前必须停写并等待终态")

    invalid_scope = _count(
        bind,
        "SELECT COUNT(*) FROM runs r JOIN conversations c ON c.id = r.conversation_id "
        "WHERE r.scope_kind IS NULL OR r.scope_id IS NULL "
        "OR (c.workspace_id IS NOT NULL AND (r.scope_kind IS NOT 'workspace' OR r.scope_id IS NOT c.workspace_id)) "
        "OR (c.expert_owner_id IS NOT NULL AND (r.scope_kind IS NOT 'expert' OR r.scope_id IS NOT c.expert_owner_id))",
    )
    if invalid_scope:
        _fail(f"{invalid_scope} 个 Run 的 scope_kind/scope_id 与 Conversation 所有权不一致")

    invalid_owner = _count(
        bind,
        "SELECT COUNT(*) FROM conversations c "
        "LEFT JOIN workspaces w ON w.id = c.workspace_id "
        "LEFT JOIN experts e ON e.id = c.expert_owner_id "
        "WHERE (c.workspace_id IS NULL AND c.expert_owner_id IS NULL) "
        "OR (c.workspace_id IS NOT NULL AND c.expert_owner_id IS NOT NULL) "
        "OR (c.workspace_id IS NOT NULL AND w.id IS NULL) "
        "OR (c.expert_owner_id IS NOT NULL AND e.id IS NULL)",
    )
    if invalid_owner:
        _fail(f"{invalid_owner} 个 Conversation 不是恰好一个有效所有者")

    invalid_artifact = _count(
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
    if invalid_artifact:
        _fail(f"{invalid_artifact} 个 Artifact 所有者缺失、悬空或与所属 Conversation 不一致")

    unresolved_run = _count(
        bind,
        "SELECT COUNT(*) FROM runs r "
        "JOIN conversations c ON c.id = r.conversation_id "
        "LEFT JOIN workspace_runtime_configs wrc ON wrc.runtime_id = r.runtime_id "
        "LEFT JOIN experts e ON e.id = r.runtime_id "
        "WHERE r.runtime_id IS NULL OR (wrc.id IS NULL AND e.id IS NULL) "
        "OR (c.workspace_id IS NOT NULL AND (wrc.id IS NULL OR wrc.workspace_id IS NOT c.workspace_id)) "
        "OR (c.expert_owner_id IS NOT NULL AND (e.id IS NULL OR r.runtime_id IS NOT c.expert_owner_id))",
    )
    if unresolved_run:
        _fail(f"{unresolved_run} 个历史 Run 无法由 WRC/Expert 解释")

    missing_source = _count(
        bind,
        "SELECT COUNT(*) FROM experts e "
        "LEFT JOIN legacy_profile_expert_map m ON m.expert_id = e.id "
        "LEFT JOIN workspaces w ON w.id = m.source_workspace_id "
        "WHERE m.legacy_profile_id IS NULL OR w.id IS NULL",
    )
    if missing_source:
        _fail(f"{missing_source} 个 Expert 缺少稳定的来源 Workspace 映射")

    orphan_map = _count(
        bind,
        "SELECT COUNT(*) FROM legacy_profile_expert_map m "
        "LEFT JOIN experts e ON e.id = m.expert_id "
        "LEFT JOIN agent_profiles p ON p.id = m.legacy_profile_id "
        "WHERE e.id IS NULL OR p.id IS NULL",
    )
    if orphan_map:
        _fail(f"{orphan_map} 条旧映射缺少有效两端")

    foreign_keys = bind.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    if foreign_keys:
        _fail(f"{len(foreign_keys)} 条外键违规")


def _remap_expert_retention_values(bind) -> None:
    """把 retention 中旧 Expert profile_id 值映射到新 expert_id；default 保持不变。"""
    bind.execute(
        sa.text(
            "UPDATE workspace_retention_records SET profile_id = ("
            "SELECT m.expert_id FROM legacy_profile_expert_map m "
            "WHERE m.legacy_profile_id = workspace_retention_records.profile_id"
            ") WHERE EXISTS ("
            "SELECT 1 FROM legacy_profile_expert_map m "
            "WHERE m.legacy_profile_id = workspace_retention_records.profile_id"
            ")"
        )
    )


def _rebuild_conversations(bind) -> None:
    bind.exec_driver_sql(
        "CREATE TABLE conversations_new ("
        "id VARCHAR(32) NOT NULL PRIMARY KEY, "
        "workspace_id VARCHAR(32), "
        "expert_owner_id VARCHAR(32), "
        "title VARCHAR(200) NOT NULL, "
        "title_source VARCHAR(16) NOT NULL DEFAULT 'auto', "
        "provider_id VARCHAR(64), "
        "model VARCHAR(200), "
        "thinking BOOLEAN, "
        "reasoning_level VARCHAR(24), "
        "archived_at VARCHAR(40), "
        "created_at VARCHAR(40) NOT NULL, "
        "updated_at VARCHAR(40) NOT NULL, "
        "FOREIGN KEY(workspace_id) REFERENCES workspaces (id), "
        "FOREIGN KEY(expert_owner_id) REFERENCES experts (id), "
        "CONSTRAINT ck_conversations_exactly_one_owner "
        "CHECK ((workspace_id IS NULL) != (expert_owner_id IS NULL))"
        ")"
    )
    bind.exec_driver_sql(
        "INSERT INTO conversations_new "
        "(id, workspace_id, expert_owner_id, title, title_source, provider_id, model, thinking, "
        "reasoning_level, archived_at, created_at, updated_at) "
        "SELECT id, workspace_id, expert_owner_id, title, title_source, provider_id, model, thinking, "
        "reasoning_level, archived_at, created_at, updated_at FROM conversations"
    )
    bind.exec_driver_sql("DROP TABLE conversations")
    bind.exec_driver_sql("ALTER TABLE conversations_new RENAME TO conversations")
    bind.exec_driver_sql("CREATE INDEX ix_conversations_workspace_id ON conversations (workspace_id)")
    bind.exec_driver_sql("CREATE INDEX ix_conversations_expert_owner_id ON conversations (expert_owner_id)")
    bind.exec_driver_sql("CREATE INDEX ix_conversations_archived_at ON conversations (archived_at)")


def _rebuild_artifacts(bind) -> None:
    bind.exec_driver_sql(
        "CREATE TABLE artifacts_new ("
        "id VARCHAR(32) NOT NULL PRIMARY KEY, "
        "workspace_id VARCHAR(32), "
        "expert_owner_id VARCHAR(32), "
        "run_id VARCHAR(32) NOT NULL, "
        "name VARCHAR(200) NOT NULL, "
        "root_kind VARCHAR(16) NOT NULL DEFAULT 'agent_home', "
        "relative_path TEXT NOT NULL, "
        "content_type VARCHAR(120) NOT NULL, "
        "size INTEGER NOT NULL, "
        "content_hash VARCHAR(64), "
        "created_at VARCHAR(40) NOT NULL, "
        "FOREIGN KEY(workspace_id) REFERENCES workspaces (id), "
        "FOREIGN KEY(expert_owner_id) REFERENCES experts (id), "
        "FOREIGN KEY(run_id) REFERENCES runs (id), "
        "CONSTRAINT ck_artifacts_exactly_one_owner "
        "CHECK ((workspace_id IS NULL) != (expert_owner_id IS NULL))"
        ")"
    )
    bind.exec_driver_sql(
        "INSERT INTO artifacts_new "
        "(id, workspace_id, expert_owner_id, run_id, name, root_kind, relative_path, content_type, "
        "size, content_hash, created_at) "
        "SELECT id, workspace_id, expert_owner_id, run_id, name, root_kind, relative_path, content_type, "
        "size, content_hash, created_at FROM artifacts"
    )
    bind.exec_driver_sql("DROP TABLE artifacts")
    bind.exec_driver_sql("ALTER TABLE artifacts_new RENAME TO artifacts")
    bind.exec_driver_sql("CREATE INDEX ix_artifacts_workspace_id ON artifacts (workspace_id)")
    bind.exec_driver_sql("CREATE INDEX ix_artifacts_expert_owner_id ON artifacts (expert_owner_id)")
    bind.exec_driver_sql("CREATE INDEX ix_artifacts_run_id ON artifacts (run_id)")


def _rebuild_workspace_runtime_configs(bind) -> None:
    bind.exec_driver_sql(
        "CREATE TABLE workspace_runtime_configs_new ("
        "id VARCHAR(32) NOT NULL PRIMARY KEY, "
        "workspace_id VARCHAR(32) NOT NULL, "
        "runtime_id VARCHAR(32) NOT NULL, "
        "name VARCHAR(120) NOT NULL, "
        "model VARCHAR(200) NOT NULL, "
        "prompt TEXT NOT NULL, "
        "provider_id VARCHAR(64), "
        "thinking BOOLEAN, "
        "reasoning_level VARCHAR(24), "
        "runtime_revision INTEGER NOT NULL DEFAULT 1, "
        "runtime_home TEXT NOT NULL, "
        "created_at VARCHAR(40) NOT NULL, "
        "updated_at VARCHAR(40) NOT NULL, "
        "FOREIGN KEY(workspace_id) REFERENCES workspaces (id), "
        "UNIQUE (workspace_id), "
        "UNIQUE (runtime_id)"
        ")"
    )
    bind.exec_driver_sql(
        "INSERT INTO workspace_runtime_configs_new "
        "(id, workspace_id, runtime_id, name, model, prompt, provider_id, thinking, reasoning_level, "
        "runtime_revision, runtime_home, created_at, updated_at) "
        "SELECT id, workspace_id, runtime_id, name, model, prompt, provider_id, thinking, reasoning_level, "
        "runtime_revision, runtime_home, created_at, updated_at FROM workspace_runtime_configs"
    )
    bind.exec_driver_sql("DROP TABLE workspace_runtime_configs")
    bind.exec_driver_sql("ALTER TABLE workspace_runtime_configs_new RENAME TO workspace_runtime_configs")
    bind.exec_driver_sql(
        "CREATE INDEX ix_workspace_runtime_configs_workspace_id ON workspace_runtime_configs (workspace_id)"
    )


def _rename_retention_column(bind) -> None:
    bind.exec_driver_sql("ALTER TABLE workspace_retention_records RENAME COLUMN profile_id TO runtime_id")
    bind.exec_driver_sql("DROP INDEX IF EXISTS ix_workspace_retention_records_profile_id")
    bind.exec_driver_sql(
        "CREATE INDEX ix_workspace_retention_records_runtime_id ON workspace_retention_records (runtime_id)"
    )


def _drop_legacy_tables(bind) -> None:
    bind.exec_driver_sql("DROP INDEX IF EXISTS ix_legacy_profile_expert_map_source_workspace_id")
    bind.exec_driver_sql("DROP INDEX IF EXISTS ix_legacy_profile_expert_map_expert_id")
    bind.exec_driver_sql("DROP TABLE legacy_profile_expert_map")
    bind.exec_driver_sql("DROP INDEX IF EXISTS ix_agent_profiles_provider_id")
    bind.exec_driver_sql("DROP TABLE agent_profiles")


def _validate_after_contract(bind, before: dict[str, int]) -> None:
    after = _snapshot_counts(bind)
    if before != after:
        _fail(f"契约迁移改变了历史行数: before={before!r} after={after!r}")
    tables = _tables(bind)
    for table in LEGACY_TABLES:
        if table in tables:
            _fail(f"旧表仍然存在: {table}")
    for table, forbidden in (
        ("conversations", {"profile_id"}),
        ("artifacts", {"profile_id"}),
        ("workspace_runtime_configs", {"legacy_profile_id", "legacy_agent_home"}),
        ("workspace_retention_records", {"profile_id"}),
    ):
        remaining = forbidden & _columns(bind, table)
        if remaining:
            _fail(f"{table} 仍含迁移期旧列: {sorted(remaining)}")
    invalid_owner = _count(
        bind,
        "SELECT COUNT(*) FROM conversations WHERE (workspace_id IS NULL) = (expert_owner_id IS NULL)",
    )
    if invalid_owner:
        _fail(f"{invalid_owner} 个 Conversation 在新约束下不是恰好一个所有者")
    invalid_artifact = _count(
        bind,
        "SELECT COUNT(*) FROM artifacts WHERE (workspace_id IS NULL) = (expert_owner_id IS NULL)",
    )
    if invalid_artifact:
        _fail(f"{invalid_artifact} 个 Artifact 在新约束下不是恰好一个所有者")
    unresolved_run = _count(
        bind,
        "SELECT COUNT(*) FROM runs r "
        "JOIN conversations c ON c.id = r.conversation_id "
        "LEFT JOIN workspace_runtime_configs wrc ON wrc.runtime_id = r.runtime_id "
        "LEFT JOIN experts e ON e.id = r.runtime_id "
        "WHERE r.runtime_id IS NULL OR (wrc.id IS NULL AND e.id IS NULL) "
        "OR (c.workspace_id IS NOT NULL AND (wrc.id IS NULL OR wrc.workspace_id IS NOT c.workspace_id)) "
        "OR (c.expert_owner_id IS NOT NULL AND (e.id IS NULL OR r.runtime_id IS NOT c.expert_owner_id))",
    )
    if unresolved_run:
        _fail(f"{unresolved_run} 个历史 Run 在契约迁移后无法解析")
    foreign_keys = bind.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    if foreign_keys:
        _fail(f"{len(foreign_keys)} 条外键违规")


def upgrade() -> None:
    if not op.get_context().config.attributes.get("contract_authorized"):
        # 直接 alembic upgrade head 或任何未经 contract 命令的路径都必须在这里
        # 失败；此时还没有执行任何 DDL。
        raise RuntimeError(
            "h2_contract_not_authorized: 0018 只能通过 scripts/h2_contract_apply.py --apply "
            "在 E0/E4/恢复证据闸门通过后应用"
        )
    bind = op.get_bind()
    try:
        bind.exec_driver_sql("BEGIN")
    except sa.exc.OperationalError as exc:
        if "within a transaction" not in str(exc):
            raise
    _ensure_precontract_columns(bind)
    _validate_before_contract(bind)
    before = _snapshot_counts(bind)
    _rebuild_conversations(bind)
    _rebuild_artifacts(bind)
    _rebuild_workspace_runtime_configs(bind)
    _remap_expert_retention_values(bind)
    _rename_retention_column(bind)
    _drop_legacy_tables(bind)
    _validate_after_contract(bind, before)


def downgrade() -> None:
    raise RuntimeError(
        "h2_contract_cleanup_irreversible: 0018 已删除旧 Profile 表、映射与迁移期旧列；"
        "不能通过降级恢复，只能使用迁移前备份按 Runbook 恢复到新目录。"
    )
