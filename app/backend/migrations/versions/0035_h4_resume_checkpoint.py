"""为审批增加 Host 绑定的断点和事件水位。"""

import sqlalchemy as sa
from alembic import op

revision = "0035_h4_resume_checkpoint"
down_revision = "0034_h4_side_effect_ledger"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("approvals", sa.Column("checkpoint", sa.JSON(), nullable=True))


def downgrade() -> None:
    if op.get_bind().exec_driver_sql("SELECT 1 FROM approvals WHERE checkpoint IS NOT NULL LIMIT 1").first():
        raise RuntimeError("0035_downgrade_requires_review: 旧版本无法保留显式恢复证据")
    op.drop_column("approvals", "checkpoint")
