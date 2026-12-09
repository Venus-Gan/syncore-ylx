"""0013：Provider 模型能力增加 Reasoning 档位与逐字段来源。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0013_provider_model_capabilities"
down_revision = "0012_g4_provider_sqlite_secrets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "provider_models",
        sa.Column("reasoning_levels", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )
    op.add_column(
        "provider_models",
        sa.Column("default_reasoning_level", sa.String(length=24), nullable=True),
    )
    op.add_column(
        "provider_models",
        sa.Column("metadata_sources", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
    )


def downgrade() -> None:
    op.drop_column("provider_models", "metadata_sources")
    op.drop_column("provider_models", "default_reasoning_level")
    op.drop_column("provider_models", "reasoning_levels")
