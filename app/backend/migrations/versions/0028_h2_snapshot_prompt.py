"""0028：在 ExecutionSnapshot 冻结完整 system prompt。

0021–0027 的 Snapshot 只冻结模型、策略与路径，prompt 仍由 live Expert 重建。
本迁移新增 `system_prompt` 与 `prompt_hash`：新 Run 在准入解析出完整 prompt
（含 A2UI 后缀）后一次性写入，HITL/retry 只读 Snapshot。

历史 Snapshot 无法还原当时完整 prompt；升级时按 Run 已经持久化的 scope 从当前
WRC/Expert/WorkspaceExpert override 做一次显式回填，并写入对应 hash。A2UI 开启的
历史 Snapshot 追加升级时当前 A2UI prompt snippet；历史逐字后缀不可恢复，这是明确
的降级策略；若运行环境无法生成当前 snippet，迁移失败关闭而不是静默省略。该回填
是迁移时一次性兼容动作，不是运行时读取 live Expert；0028 之后的执行不再重建 prompt。
"""

from __future__ import annotations

import hashlib
import json

import sqlalchemy as sa
from alembic import op

revision = "0028_h2_snapshot_prompt"
down_revision = "0027_h2_run_composition"
branch_labels = None
depends_on = None


def _begin(bind) -> None:
    try:
        bind.exec_driver_sql("BEGIN")
    except sa.exc.OperationalError as exc:
        if "within a transaction" not in str(exc):
            raise


_A2UI_SUFFIX: str | None = None


def _current_a2ui_suffix() -> str:
    global _A2UI_SUFFIX
    if _A2UI_SUFFIX is not None:
        return _A2UI_SUFFIX
    try:
        from a2ui_projector import A2UIStreamProjector

        _A2UI_SUFFIX = A2UIStreamProjector().prompt_snippet
    except Exception as exc:  # noqa: BLE001 - 迁移必须显式失败，不能静默降级 prompt。
        raise RuntimeError(
            "0028_a2ui_prompt_unavailable: 无法生成当前 A2UI prompt snippet，拒绝省略历史 Snapshot 的 A2UI 契约"
        ) from exc
    return _A2UI_SUFFIX


def _prompt_for_snapshot(bind, row) -> str | None:
    scope_kind = row["scope_kind"]
    scope_id = row["scope_id"]
    workspace_id = row["workspace_id"]
    if scope_kind == "expert":
        return bind.execute(
            sa.text("SELECT prompt FROM experts WHERE id = :id"),
            {"id": scope_id},
        ).scalar()
    if scope_kind == "workspace_expert":
        record = (
            bind.execute(
                sa.text(
                    "SELECT e.prompt AS expert_prompt, we.config_overrides AS config_overrides "
                    "FROM workspace_experts we JOIN experts e ON e.id = we.expert_id "
                    "WHERE we.id = :id"
                ),
                {"id": scope_id},
            )
            .mappings()
            .first()
        )
        if record is None:
            return None
        prompt = record["expert_prompt"]
        raw_overrides = record["config_overrides"]
        if isinstance(raw_overrides, str):
            try:
                raw_overrides = json.loads(raw_overrides)
            except json.JSONDecodeError:
                raw_overrides = {}
        if isinstance(raw_overrides, dict) and raw_overrides.get("prompt") is not None:
            prompt = str(raw_overrides["prompt"])
        return prompt
    return bind.execute(
        sa.text("SELECT prompt FROM workspace_runtime_configs WHERE workspace_id = :id LIMIT 1"),
        {"id": workspace_id},
    ).scalar()


def _create_experts_table(bind, table: str, *, detached_source_allowed: bool) -> None:
    pairing = (
        "CHECK (working_root IS NOT NULL OR source_workspace_id IS NULL)"
        if detached_source_allowed
        else "CHECK ((source_workspace_id IS NULL) = (working_root IS NULL))"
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
        "updated_at VARCHAR(40) NOT NULL, "
        "CONSTRAINT ck_experts_kind CHECK (kind IN ('builtin', 'custom')), "
        f"CONSTRAINT ck_experts_source_root_pair {pairing}"
        ")"
    )


def _rebuild_experts(bind, *, detached_source_allowed: bool) -> None:
    _create_experts_table(bind, "experts_new", detached_source_allowed=detached_source_allowed)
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
    # Workspace 永久删除会解除来源指针但保留 working_root；旧 CHECK 要求两者
    # 同时为空，必须先放宽约束才能支持独立 Expert 定义。
    _rebuild_experts(bind, detached_source_allowed=True)
    bind.exec_driver_sql("ALTER TABLE execution_snapshots ADD COLUMN system_prompt TEXT NOT NULL DEFAULT ''")
    bind.exec_driver_sql("ALTER TABLE execution_snapshots ADD COLUMN prompt_hash VARCHAR(64) NOT NULL DEFAULT ''")
    rows = bind.execute(
        sa.text(
            "SELECT id, scope_kind, scope_id, workspace_id, a2ui_enabled "
            "FROM execution_snapshots ORDER BY created_at, id"
        )
    ).mappings()
    suffix: str | None = None
    for row in list(rows):
        prompt = _prompt_for_snapshot(bind, row)
        if not prompt:
            continue
        if bool(row["a2ui_enabled"]):
            if suffix is None:
                suffix = _current_a2ui_suffix()
            prompt += "\n" + suffix
        digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        bind.execute(
            sa.text(
                "UPDATE execution_snapshots SET system_prompt = :prompt, prompt_hash = :hash WHERE id = :snapshot_id"
            ),
            {"prompt": prompt, "hash": digest, "snapshot_id": row["id"]},
        )
    broken = bind.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    if broken:
        raise RuntimeError(f"0028 迁移后存在外键违规: {broken}")


def downgrade() -> None:
    bind = op.get_bind()
    _begin(bind)
    count = int(
        bind.execute(
            sa.text("SELECT COUNT(*) FROM experts WHERE source_workspace_id IS NULL AND working_root IS NOT NULL")
        ).scalar_one()
    )
    if count:
        raise RuntimeError(
            f"0028_downgrade_requires_source_review: {count} 个 Expert 已解除来源但保留工作根，"
            "不能静默恢复到旧来源/工作根成对约束"
        )
    bind.exec_driver_sql("ALTER TABLE execution_snapshots DROP COLUMN prompt_hash")
    bind.exec_driver_sql("ALTER TABLE execution_snapshots DROP COLUMN system_prompt")
    _rebuild_experts(bind, detached_source_allowed=False)
