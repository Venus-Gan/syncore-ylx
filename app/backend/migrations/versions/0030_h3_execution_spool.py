"""0030：为 Host 执行输出补充关联与分流统计，旧 Artifact 保持 NULL。"""

import sqlalchemy as sa
from alembic import op

revision = "0030_h3_execution_spool"
down_revision = "0029_h2_workspace_expert_config"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("artifacts", sa.Column("execution_id", sa.String(128), nullable=True))
    op.add_column("artifacts", sa.Column("tool_call_id", sa.String(128), nullable=True))
    op.add_column("artifacts", sa.Column("stream", sa.String(6), nullable=True))
    op.add_column("artifacts", sa.Column("observed_bytes", sa.Integer(), nullable=True))
    op.add_column("artifacts", sa.Column("artifact_truncated", sa.Boolean(), nullable=True))


def downgrade() -> None:
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT 1 FROM artifacts WHERE root_kind='execution_spool' OR execution_id IS NOT NULL LIMIT 1"
        )
        .first()
    ):
        raise RuntimeError("0030_downgrade_requires_review: 旧版本无法保留执行输出关联")
    for column in ("artifact_truncated", "observed_bytes", "stream", "tool_call_id", "execution_id"):
        op.drop_column("artifacts", column)
