"""0033：为 change_set_patch 保存不可变 ChangeSet 元数据。"""

import sqlalchemy as sa
from alembic import op

revision = "0033_h3_change_set_patch"
down_revision = "0032_h3_shell_approvals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("artifacts", sa.Column("change_set_metadata", sa.JSON(), nullable=True))


def downgrade() -> None:
    if op.get_bind().exec_driver_sql("SELECT 1 FROM artifacts WHERE root_kind='change_set_patch' LIMIT 1").first():
        raise RuntimeError("0033_downgrade_requires_review: 旧版本无法保留 ChangeSet 元数据")
    op.drop_column("artifacts", "change_set_metadata")
