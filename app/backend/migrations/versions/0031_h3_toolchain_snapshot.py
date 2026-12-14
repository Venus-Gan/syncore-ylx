"""0031：把不可变 ToolchainGrant 与 manifest hash 固化到 Attempt Snapshot。

旧 Snapshot 保持 toolchain=NULL、toolchain_manifest_hash=''；它们不能被解释为
可回退系统 PATH 的 Shell grant。升级不改变已有 Snapshot 的 config_hash。
"""

import sqlalchemy as sa
from alembic import op

revision = "0031_h3_toolchain_snapshot"
down_revision = "0030_h3_execution_spool"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("execution_snapshots", sa.Column("toolchain", sa.JSON(), nullable=True))
    op.add_column(
        "execution_snapshots",
        sa.Column("toolchain_manifest_hash", sa.String(64), nullable=False, server_default=""),
    )


def downgrade() -> None:
    bind = op.get_bind()
    # 保留 0030 的降级保护，避免先掉到 0030 再失败导致版本记录提前回退。
    if bind.exec_driver_sql(
        "SELECT 1 FROM artifacts WHERE root_kind='execution_spool' OR execution_id IS NOT NULL LIMIT 1"
    ).first():
        raise RuntimeError("0030_downgrade_requires_review: 旧版本无法保留执行输出关联")
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT 1 FROM execution_snapshots "
            "WHERE (toolchain IS NOT NULL AND CAST(toolchain AS TEXT) NOT IN ('null', '')) "
            "OR (toolchain_manifest_hash IS NOT NULL AND toolchain_manifest_hash != '') "
            "LIMIT 1"
        )
        .first()
    ):
        raise RuntimeError("0031_downgrade_requires_review: 旧版本无法保留 ToolchainGrant 冻结事实")
    op.drop_column("execution_snapshots", "toolchain_manifest_hash")
    op.drop_column("execution_snapshots", "toolchain")
