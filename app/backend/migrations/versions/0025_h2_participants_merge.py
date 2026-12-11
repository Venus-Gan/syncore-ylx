"""0025：参与者与 MemoryCommit 的 Alembic merge revision。

0022 与 0024 都是从 0021 分叉的独立功能分支：0022 增加参与者与
next_composition，0024 增加长期记忆。旧库可能已经单独升到 0022 或 0024，
因此不能用线性 down_revision 假定另一分支已经执行；本 merge revision 让
Alembic 在目标 0025 前补跑缺失分支。

本 revision 自己不再执行 DDL；upgrade 是 no-op，downgrade 也明确为 no-op，
由 Alembic 的 revision graph 决定回到哪个父分支。
"""

from __future__ import annotations

revision = "0025_h2_participants_merge"
down_revision = (
    "0022_h2_conversation_participants",
    "0024_h2_memory_commits",
)
branch_labels = None
depends_on = None


def upgrade() -> None:
    """两个父分支各自完成 schema；merge revision 不引入额外结构。"""


def downgrade() -> None:
    """merge revision 无自有结构；降级目标由 Alembic revision graph 决定。"""
