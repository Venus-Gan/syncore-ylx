from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0002_workspaces"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _data_root(bind) -> Path:
    database = bind.engine.url.database
    if database and database != ":memory:":
        return Path(database).resolve().parent
    return Path.home() / ".syncore-ylx"


def upgrade() -> None:
    bind = op.get_bind()
    op.create_table(
        "workspaces",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("root_path", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False, server_default="user"),
        sa.Column("last_opened_at", sa.String(40), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.UniqueConstraint("root_path", name="uq_workspaces_root_path"),
    )
    op.add_column("agent_profiles", sa.Column("workspace_id", sa.String(32), nullable=True))
    op.add_column(
        "agent_profiles",
        sa.Column("kind", sa.String(16), nullable=False, server_default="default"),
    )
    op.add_column("agent_profiles", sa.Column("agent_home", sa.Text(), nullable=True))

    roots = bind.execute(sa.text("SELECT DISTINCT workspace FROM agent_profiles")).scalars().all()
    now = _now()
    for root in roots:
        workspace_id = uuid.uuid4().hex
        name = Path(root).name or "Workspace"
        bind.execute(
            sa.text(
                "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
                "VALUES (:id, :name, :root_path, 'user', :now, :now, :now)"
            ),
            {"id": workspace_id, "name": name, "root_path": root, "now": now},
        )
        profile_ids = (
            bind.execute(
                sa.text("SELECT id FROM agent_profiles WHERE workspace = :root ORDER BY created_at, id"),
                {"root": root},
            )
            .scalars()
            .all()
        )
        for index, profile_id in enumerate(profile_ids):
            bind.execute(
                sa.text("UPDATE agent_profiles SET workspace_id = :workspace_id, kind = :kind WHERE id = :id"),
                {
                    "workspace_id": workspace_id,
                    "kind": "default" if index == 0 else "expert",
                    "id": profile_id,
                },
            )

    data_root = _data_root(bind)
    profile_ids = bind.execute(sa.text("SELECT id FROM agent_profiles")).scalars().all()
    for profile_id in profile_ids:
        bind.execute(
            sa.text("UPDATE agent_profiles SET agent_home = :agent_home WHERE id = :id"),
            {"agent_home": str(data_root / "agents" / profile_id), "id": profile_id},
        )

    op.create_table(
        "agent_profiles_new",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("workspace_id", sa.String(32), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False, server_default="default"),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("agent_home", sa.Text(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
    )
    bind.execute(
        sa.text(
            "INSERT INTO agent_profiles_new "
            "(id, workspace_id, kind, name, model, prompt, agent_home, created_at, updated_at) "
            "SELECT id, workspace_id, kind, name, model, prompt, agent_home, created_at, updated_at "
            "FROM agent_profiles"
        )
    )
    # 表重建期间子表仍引用旧名；延迟到重命名后再做 FK 校验。
    bind.execute(sa.text("PRAGMA defer_foreign_keys=ON"))
    op.drop_table("agent_profiles")
    op.rename_table("agent_profiles_new", "agent_profiles")
    op.create_index("ix_agent_profiles_workspace_id", "agent_profiles", ["workspace_id"])
    op.create_index(
        "uq_default_profile_per_workspace",
        "agent_profiles",
        ["workspace_id"],
        unique=True,
        sqlite_where=sa.text("kind = 'default'"),
    )


def downgrade() -> None:
    bind = op.get_bind()
    op.create_table(
        "agent_profiles_old",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("workspace", sa.Text(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.UniqueConstraint("name", name="uq_agent_profiles_name"),
    )
    bind.execute(
        sa.text(
            "INSERT INTO agent_profiles_old (id, name, model, prompt, workspace, created_at, updated_at) "
            "SELECT p.id, p.name, p.model, p.prompt, w.root_path, p.created_at, p.updated_at "
            "FROM agent_profiles p JOIN workspaces w ON w.id = p.workspace_id"
        )
    )
    bind.execute(sa.text("PRAGMA defer_foreign_keys=ON"))
    op.drop_table("agent_profiles")
    op.rename_table("agent_profiles_old", "agent_profiles")
    op.drop_table("workspaces")
