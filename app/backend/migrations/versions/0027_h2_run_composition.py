"""0027：请求级 RunComposition 与 Snapshot 组合投影。

Run 准入时把 Conversation.next_composition 与参与者 roster 冻结为
RunComposition，并同时写入 runs.composition_json 与 execution_snapshots.
composition_json。0021–0026 的历史 Run 没有请求级组合事实，迁移按 Run 已持久化
的 scope_kind/scope_id 回填 legacy composition（空参与者），不读取当前草稿。

失败时整批回滚，Alembic revision 不前进。downgrade 删除两列，历史组合事实随之
丢弃；重新升级会再次按 legacy 形状回填，不会伪造参与者。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0027_h2_run_composition"
down_revision = "0026_h2_workspace_expert_main"
branch_labels = None
depends_on = None


def _begin(bind) -> None:
    try:
        bind.exec_driver_sql("BEGIN")
    except sa.exc.OperationalError as exc:
        if "within a transaction" not in str(exc):
            raise


def _canonical_hash(payload: dict[str, Any]) -> str:
    canonical = {
        "primary_kind": payload["primary_kind"],
        "primary_id": payload["primary_id"],
        "participant_workspace_expert_ids": payload["participant_workspace_expert_ids"],
        "requested_revision": payload["requested_revision"],
        "created_at": payload["created_at"],
    }
    encoded = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _legacy_composition(row: Any) -> dict[str, Any]:
    kind = row["scope_kind"] if row["scope_kind"] in {"workspace", "workspace_expert", "expert"} else "workspace"
    identity = row["scope_id"] or row["workspace_id"] or row["id"]
    revision = int(row["runtime_revision"] or 1)
    payload = {
        "primary_kind": kind,
        "primary_id": str(identity),
        "participant_workspace_expert_ids": [],
        "requested_revision": max(1, revision),
        "created_at": str(row["created_at"]),
    }
    payload["hash"] = _canonical_hash(payload)
    return payload


def upgrade() -> None:
    bind = op.get_bind()
    _begin(bind)
    bind.exec_driver_sql("ALTER TABLE runs ADD COLUMN composition_json JSON")
    bind.exec_driver_sql("ALTER TABLE execution_snapshots ADD COLUMN composition_json JSON")

    rows = bind.execute(
        sa.text(
            "SELECT id, scope_kind, scope_id, workspace_id, runtime_revision, created_at "
            "FROM runs ORDER BY created_at, id"
        )
    ).mappings()
    compositions: list[tuple[str, str]] = []
    for row in rows:
        value = json.dumps(_legacy_composition(row), ensure_ascii=False, sort_keys=True)
        compositions.append((str(row["id"]), value))
    for run_id, value in compositions:
        bind.execute(
            sa.text("UPDATE runs SET composition_json = :value WHERE id = :run_id"),
            {"value": value, "run_id": run_id},
        )
        bind.execute(
            sa.text("UPDATE execution_snapshots SET composition_json = :value WHERE run_id = :run_id"),
            {"value": value, "run_id": run_id},
        )


def downgrade() -> None:
    bind = op.get_bind()
    _begin(bind)
    bind.exec_driver_sql("ALTER TABLE execution_snapshots DROP COLUMN composition_json")
    bind.exec_driver_sql("ALTER TABLE runs DROP COLUMN composition_json")
