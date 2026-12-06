from __future__ import annotations

import hashlib
import json

import sqlalchemy as sa
from alembic import op

revision = "0006_run_runtime_snapshot"
down_revision = "0005_conversation_model"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agent_profiles",
        sa.Column("runtime_revision", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column("runs", sa.Column("workspace_id", sa.String(32), nullable=True))
    op.add_column("runs", sa.Column("runtime_id", sa.String(32), nullable=True))
    op.add_column("runs", sa.Column("provider_id", sa.String(64), nullable=True))
    op.add_column("runs", sa.Column("model", sa.String(200), nullable=True))
    op.add_column("runs", sa.Column("thinking", sa.Boolean(), nullable=True))
    op.add_column(
        "runs",
        sa.Column("runtime_revision", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "runs",
        sa.Column("config_hash", sa.String(64), nullable=False, server_default=""),
    )

    bind = op.get_bind()
    bind.execute(
        sa.text(
            """
            UPDATE runs SET
                workspace_id = (
                    SELECT p.workspace_id FROM conversations c
                    JOIN agent_profiles p ON p.id = c.profile_id
                    WHERE c.id = runs.conversation_id
                ),
                runtime_id = (
                    SELECT c.profile_id FROM conversations c
                    WHERE c.id = runs.conversation_id
                ),
                provider_id = COALESCE(
                    (SELECT c.provider_id FROM conversations c WHERE c.id = runs.conversation_id),
                    (SELECT p.provider_id FROM conversations c
                     JOIN agent_profiles p ON p.id = c.profile_id
                     WHERE c.id = runs.conversation_id)
                ),
                model = COALESCE(
                    (SELECT c.model FROM conversations c WHERE c.id = runs.conversation_id),
                    (SELECT p.model FROM conversations c
                     JOIN agent_profiles p ON p.id = c.profile_id
                     WHERE c.id = runs.conversation_id)
                ),
                thinking = COALESCE(
                    (SELECT c.thinking FROM conversations c WHERE c.id = runs.conversation_id),
                    (SELECT p.thinking FROM conversations c
                     JOIN agent_profiles p ON p.id = c.profile_id
                     WHERE c.id = runs.conversation_id)
                ),
                runtime_revision = COALESCE(
                    (SELECT p.runtime_revision FROM conversations c
                     JOIN agent_profiles p ON p.id = c.profile_id
                     WHERE c.id = runs.conversation_id),
                    1
                )
            """
        )
    )

    # 历史 Run 没有执行时的真实运行时配置；以可追溯的回填字段生成稳定摘要，
    # 而不是伪造当前配置的 hash。
    rows = bind.execute(
        sa.text("SELECT id, workspace_id, runtime_id, provider_id, model, thinking, runtime_revision FROM runs")
    ).mappings()
    for row in rows:
        payload = {
            "snapshot_version": "legacy-0006",
            "workspace_id": row["workspace_id"],
            "runtime_id": row["runtime_id"],
            "provider_id": row["provider_id"],
            "model": row["model"],
            "thinking": bool(row["thinking"]) if row["thinking"] is not None else None,
            "runtime_revision": row["runtime_revision"],
        }
        digest = hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        bind.execute(
            sa.text("UPDATE runs SET config_hash = :config_hash WHERE id = :id"),
            {"config_hash": digest, "id": row["id"]},
        )


def downgrade() -> None:
    op.drop_column("runs", "config_hash")
    op.drop_column("runs", "runtime_revision")
    op.drop_column("runs", "thinking")
    op.drop_column("runs", "model")
    op.drop_column("runs", "provider_id")
    op.drop_column("runs", "runtime_id")
    op.drop_column("runs", "workspace_id")
    op.drop_column("agent_profiles", "runtime_revision")
