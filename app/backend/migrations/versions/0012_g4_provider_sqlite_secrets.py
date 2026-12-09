"""G4：Provider 权威配置进入 SQLite，密钥只保留 secret_ref。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0012_g4_provider_sqlite_secrets"
down_revision = "0011_g3b_deletion_retention"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "provider_accounts",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("protocol", sa.String(32), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=False),
        sa.Column("models_path", sa.String(512), nullable=True),
        sa.Column("default_headers", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("secret_ref", sa.String(255), nullable=True),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.UniqueConstraint("secret_ref", name="uq_provider_accounts_secret_ref"),
    )
    op.create_table(
        "provider_models",
        sa.Column(
            "provider_id",
            sa.String(64),
            sa.ForeignKey("provider_accounts.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("id", sa.String(200), primary_key=True),
        sa.Column("position", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("context_window", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("max_output_tokens", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("application_context_window", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("application_max_output_tokens", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("input_modalities", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("thinking", sa.Boolean(), nullable=True),
        sa.Column("metadata_source", sa.String(24), nullable=False, server_default="manual"),
        sa.Column("fetched_at", sa.String(40), nullable=True),
    )
    op.create_index("ix_provider_models_provider_id", "provider_models", ["provider_id"])
    op.create_table(
        "provider_config_imports",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("source_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("backup_path", sa.Text(), nullable=False),
        sa.Column("provider_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("imported_at", sa.String(40), nullable=False),
    )
    # 既有 Provider 引用列此前没有索引；迁移后需要按 Provider 做引用检查。
    op.create_index("ix_agent_profiles_provider_id", "agent_profiles", ["provider_id"])
    op.create_index("ix_conversations_provider_id", "conversations", ["provider_id"])
    op.create_index("ix_runs_provider_id", "runs", ["provider_id"])


def downgrade() -> None:
    op.drop_index("ix_runs_provider_id", table_name="runs")
    op.drop_index("ix_conversations_provider_id", table_name="conversations")
    op.drop_index("ix_agent_profiles_provider_id", table_name="agent_profiles")
    op.drop_table("provider_config_imports")
    op.drop_index("ix_provider_models_provider_id", table_name="provider_models")
    op.drop_table("provider_models")
    op.drop_table("provider_accounts")
