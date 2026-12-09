"""0016：增量建立 Expert、WorkspaceRuntimeConfig 与历史所有权映射。

本迁移只扩展结构并回填新结构，不移动文件、不删除旧表、旧列或旧目录。
default Profile 迁入 workspace_runtime_configs；kind=expert 的 Profile 分配新 ID
并在 legacy_profile_expert_map 中保留一一映射。迁移失败时整批回滚。
"""

from __future__ import annotations

import uuid
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0016_h2_expert_runtime_expand"
down_revision = "0015_reasoning_level"
branch_labels = None
depends_on = None


def _data_root(bind) -> Path:
    database = bind.engine.url.database
    if database and database != ":memory:":
        return Path(database).resolve().parent
    return Path.home() / ".syncore-ylx"


def _new_id(used: set[str]) -> str:
    while True:
        candidate = uuid.uuid4().hex
        if candidate not in used:
            used.add(candidate)
            return candidate


def _fail(reason: str) -> None:
    raise RuntimeError(f"h2_expand_validation_failed: {reason}")


def _validate(bind) -> None:
    unknown = bind.execute(
        sa.text("SELECT COUNT(*) FROM agent_profiles WHERE kind NOT IN ('default', 'expert')")
    ).scalar_one()
    if unknown:
        _fail(f"{unknown} 个 Profile 的 kind 不属于 default/expert")

    missing_workspace_config = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM workspaces w "
            "LEFT JOIN workspace_runtime_configs c ON c.workspace_id = w.id "
            "WHERE c.id IS NULL"
        )
    ).scalar_one()
    if missing_workspace_config:
        _fail(f"{missing_workspace_config} 个 Workspace 缺少 WorkspaceRuntimeConfig")

    default_count = bind.execute(sa.text("SELECT COUNT(*) FROM agent_profiles WHERE kind = 'default'")).scalar_one()
    config_count = bind.execute(sa.text("SELECT COUNT(*) FROM workspace_runtime_configs")).scalar_one()
    if default_count != config_count:
        _fail("default Profile 与 WorkspaceRuntimeConfig 数量不一致")

    missing_default_config = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM agent_profiles p "
            "LEFT JOIN workspace_runtime_configs c ON c.legacy_profile_id = p.id "
            "WHERE p.kind = 'default' AND c.id IS NULL"
        )
    ).scalar_one()
    if missing_default_config:
        _fail(f"{missing_default_config} 个 default Profile 缺少 WorkspaceRuntimeConfig")

    expert_count = bind.execute(sa.text("SELECT COUNT(*) FROM agent_profiles WHERE kind = 'expert'")).scalar_one()
    migrated_expert_count = bind.execute(sa.text("SELECT COUNT(*) FROM experts")).scalar_one()
    if expert_count != migrated_expert_count:
        _fail("用户 Expert 与 experts 行数不一致")

    missing_expert_mapping = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM agent_profiles p "
            "LEFT JOIN legacy_profile_expert_map m ON m.legacy_profile_id = p.id "
            "LEFT JOIN experts e ON e.id = m.expert_id "
            "WHERE p.kind = 'expert' AND (m.legacy_profile_id IS NULL OR e.id IS NULL)"
        )
    ).scalar_one()
    if missing_expert_mapping:
        _fail(f"{missing_expert_mapping} 个用户 Expert 缺少新 Expert 映射")

    orphan_mapping = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM legacy_profile_expert_map m "
            "LEFT JOIN experts e ON e.id = m.expert_id "
            "LEFT JOIN agent_profiles p ON p.id = m.legacy_profile_id "
            "WHERE e.id IS NULL OR p.id IS NULL OR p.kind != 'expert'"
        )
    ).scalar_one()
    if orphan_mapping:
        _fail(f"{orphan_mapping} 条 legacy_profile_expert_map 缺少有效两端")

    invalid_conversation_owner = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM conversations c "
            "JOIN agent_profiles p ON p.id = c.profile_id "
            "LEFT JOIN legacy_profile_expert_map m ON m.legacy_profile_id = p.id "
            "WHERE (p.kind = 'default' AND "
            "(c.workspace_id IS NOT p.workspace_id OR c.expert_owner_id IS NOT NULL)) "
            "OR (p.kind = 'expert' AND (c.workspace_id IS NOT NULL OR c.expert_owner_id IS NULL "
            "OR c.expert_owner_id IS NOT m.expert_id))"
        )
    ).scalar_one()
    if invalid_conversation_owner:
        _fail(f"{invalid_conversation_owner} 个 Conversation 的所有权回填不一致")

    invalid_artifact_owner = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM artifacts a "
            "JOIN agent_profiles p ON p.id = a.profile_id "
            "LEFT JOIN legacy_profile_expert_map m ON m.legacy_profile_id = p.id "
            "WHERE (p.kind = 'default' AND "
            "(a.workspace_id IS NOT p.workspace_id OR a.expert_owner_id IS NOT NULL)) "
            "OR (p.kind = 'expert' AND (a.workspace_id IS NOT NULL OR a.expert_owner_id IS NULL "
            "OR a.expert_owner_id IS NOT m.expert_id))"
        )
    ).scalar_one()
    if invalid_artifact_owner:
        _fail(f"{invalid_artifact_owner} 个 Artifact 的所有权回填不一致")


def upgrade() -> None:
    bind = op.get_bind()
    # Python sqlite3 的 legacy 事务模式不会为裸 DDL 自动 BEGIN；SQLAlchemy 的
    # begin() 在这里也不足以保护 DDL。显式开启数据库事务，让建表、回填和映射
    # 在同一事务内失败回滚，不留下半套结构。
    try:
        bind.exec_driver_sql("BEGIN")
    except sa.exc.OperationalError as exc:
        if "within a transaction" not in str(exc):
            raise
    op.create_table(
        "workspace_runtime_configs",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("workspace_id", sa.String(32), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("legacy_profile_id", sa.String(32), nullable=False),
        sa.Column("runtime_id", sa.String(32), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("provider_id", sa.String(64), nullable=True),
        sa.Column("thinking", sa.Boolean(), nullable=True),
        sa.Column("reasoning_level", sa.String(24), nullable=True),
        sa.Column("runtime_revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("runtime_home", sa.Text(), nullable=False),
        sa.Column("legacy_agent_home", sa.Text(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.UniqueConstraint("workspace_id", name="uq_workspace_runtime_configs_workspace"),
        sa.UniqueConstraint("runtime_id", name="uq_workspace_runtime_configs_runtime_id"),
        sa.UniqueConstraint("legacy_profile_id", name="uq_workspace_runtime_configs_legacy_profile"),
    )
    op.create_index(
        "ix_workspace_runtime_configs_workspace_id",
        "workspace_runtime_configs",
        ["workspace_id"],
    )

    op.create_table(
        "experts",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False, server_default="custom"),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("provider_id", sa.String(64), nullable=True),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("thinking", sa.Boolean(), nullable=True),
        sa.Column("reasoning_level", sa.String(24), nullable=True),
        sa.Column("runtime_revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("agent_home", sa.Text(), nullable=False),
        sa.Column("archived_at", sa.String(40), nullable=True),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
    )
    op.create_index("ix_experts_archived_at", "experts", ["archived_at"])

    op.create_table(
        "legacy_profile_expert_map",
        sa.Column("legacy_profile_id", sa.String(32), primary_key=True),
        sa.Column("expert_id", sa.String(32), sa.ForeignKey("experts.id"), nullable=False),
        sa.Column("source_workspace_id", sa.String(32), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("legacy_agent_home", sa.Text(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.UniqueConstraint("expert_id", name="uq_legacy_profile_expert_map_expert"),
    )
    op.create_index("ix_legacy_profile_expert_map_expert_id", "legacy_profile_expert_map", ["expert_id"])
    op.create_index(
        "ix_legacy_profile_expert_map_source_workspace_id",
        "legacy_profile_expert_map",
        ["source_workspace_id"],
    )

    # SQLite 不支持通过 ALTER TABLE 单独添加约束；直接在 ADD COLUMN 中声明
    # REFERENCES 可保留外键，同时不重建仍被 Run/Message 引用的父表。
    op.execute("ALTER TABLE conversations ADD COLUMN workspace_id VARCHAR(32) REFERENCES workspaces(id)")
    op.execute("ALTER TABLE conversations ADD COLUMN expert_owner_id VARCHAR(32) REFERENCES experts(id)")
    op.create_index("ix_conversations_workspace_id", "conversations", ["workspace_id"])
    op.create_index("ix_conversations_expert_owner_id", "conversations", ["expert_owner_id"])

    op.execute("ALTER TABLE artifacts ADD COLUMN workspace_id VARCHAR(32) REFERENCES workspaces(id)")
    op.execute("ALTER TABLE artifacts ADD COLUMN expert_owner_id VARCHAR(32) REFERENCES experts(id)")
    op.create_index("ix_artifacts_workspace_id", "artifacts", ["workspace_id"])
    op.create_index("ix_artifacts_expert_owner_id", "artifacts", ["expert_owner_id"])

    rows = [
        dict(row)
        for row in bind.execute(
            sa.text("SELECT * FROM agent_profiles ORDER BY workspace_id, created_at, id")
        ).mappings()
    ]
    used_ids = {row["id"] for row in rows}
    data_root = _data_root(bind)

    for row in rows:
        if row["kind"] == "default":
            bind.execute(
                sa.text(
                    "INSERT INTO workspace_runtime_configs "
                    "(id, workspace_id, legacy_profile_id, runtime_id, name, model, prompt, provider_id, thinking, "
                    "reasoning_level, runtime_revision, runtime_home, legacy_agent_home, created_at, updated_at) "
                    "VALUES (:id, :workspace_id, :legacy_profile_id, :runtime_id, :name, :model, "
                    ":prompt, :provider_id, :thinking, :reasoning_level, :runtime_revision, "
                    ":runtime_home, :legacy_agent_home, :created_at, :updated_at)"
                ),
                {
                    "id": _new_id(used_ids),
                    "workspace_id": row["workspace_id"],
                    "legacy_profile_id": row["id"],
                    "runtime_id": row["id"],
                    "name": row["name"],
                    "model": row["model"],
                    "prompt": row["prompt"],
                    "provider_id": row["provider_id"],
                    "thinking": row["thinking"],
                    "reasoning_level": row["reasoning_level"],
                    "runtime_revision": row["runtime_revision"] or 1,
                    "runtime_home": row["agent_home"],
                    "legacy_agent_home": row["agent_home"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                },
            )
        elif row["kind"] == "expert":
            expert_id = _new_id(used_ids)
            bind.execute(
                sa.text(
                    "INSERT INTO experts "
                    "(id, kind, name, description, prompt, provider_id, model, thinking, reasoning_level, "
                    "runtime_revision, agent_home, archived_at, created_at, updated_at) "
                    "VALUES (:id, 'custom', :name, NULL, :prompt, :provider_id, :model, :thinking, :reasoning_level, "
                    ":runtime_revision, :agent_home, NULL, :created_at, :updated_at)"
                ),
                {
                    "id": expert_id,
                    "name": row["name"],
                    "prompt": row["prompt"],
                    "provider_id": row["provider_id"],
                    "model": row["model"],
                    "thinking": row["thinking"],
                    "reasoning_level": row["reasoning_level"],
                    "runtime_revision": row["runtime_revision"] or 1,
                    "agent_home": str(data_root / "experts" / expert_id),
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                },
            )
            bind.execute(
                sa.text(
                    "INSERT INTO legacy_profile_expert_map "
                    "(legacy_profile_id, expert_id, source_workspace_id, legacy_agent_home, created_at) "
                    "VALUES (:legacy_profile_id, :expert_id, :source_workspace_id, :legacy_agent_home, :created_at)"
                ),
                {
                    "legacy_profile_id": row["id"],
                    "expert_id": expert_id,
                    "source_workspace_id": row["workspace_id"],
                    "legacy_agent_home": row["agent_home"],
                    "created_at": row["created_at"],
                },
            )

    bind.execute(
        sa.text(
            """
            UPDATE conversations SET
                workspace_id = CASE
                    WHEN (SELECT p.kind FROM agent_profiles p WHERE p.id = conversations.profile_id) = 'default'
                    THEN (SELECT p.workspace_id FROM agent_profiles p WHERE p.id = conversations.profile_id)
                    ELSE NULL
                END,
                expert_owner_id = CASE
                    WHEN (SELECT p.kind FROM agent_profiles p WHERE p.id = conversations.profile_id) = 'expert'
                    THEN (SELECT m.expert_id FROM legacy_profile_expert_map m
                          WHERE m.legacy_profile_id = conversations.profile_id)
                    ELSE NULL
                END
            """
        )
    )
    bind.execute(
        sa.text(
            """
            UPDATE artifacts SET
                workspace_id = CASE
                    WHEN (SELECT p.kind FROM agent_profiles p WHERE p.id = artifacts.profile_id) = 'default'
                    THEN (SELECT p.workspace_id FROM agent_profiles p WHERE p.id = artifacts.profile_id)
                    ELSE NULL
                END,
                expert_owner_id = CASE
                    WHEN (SELECT p.kind FROM agent_profiles p WHERE p.id = artifacts.profile_id) = 'expert'
                    THEN (SELECT m.expert_id FROM legacy_profile_expert_map m
                          WHERE m.legacy_profile_id = artifacts.profile_id)
                    ELSE NULL
                END
            """
        )
    )

    _validate(bind)


def downgrade() -> None:
    op.drop_index("ix_artifacts_expert_owner_id", table_name="artifacts")
    op.drop_index("ix_artifacts_workspace_id", table_name="artifacts")
    op.drop_column("artifacts", "expert_owner_id")
    op.drop_column("artifacts", "workspace_id")

    op.drop_index("ix_conversations_expert_owner_id", table_name="conversations")
    op.drop_index("ix_conversations_workspace_id", table_name="conversations")
    op.drop_column("conversations", "expert_owner_id")
    op.drop_column("conversations", "workspace_id")

    op.drop_index(
        "ix_legacy_profile_expert_map_source_workspace_id",
        table_name="legacy_profile_expert_map",
    )
    op.drop_index("ix_legacy_profile_expert_map_expert_id", table_name="legacy_profile_expert_map")
    op.drop_table("legacy_profile_expert_map")
    op.drop_index("ix_experts_archived_at", table_name="experts")
    op.drop_table("experts")
    op.drop_index(
        "ix_workspace_runtime_configs_workspace_id",
        table_name="workspace_runtime_configs",
    )
    op.drop_table("workspace_runtime_configs")
