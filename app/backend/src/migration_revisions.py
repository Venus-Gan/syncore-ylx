"""H2 迁移 revision 的稳定标识与有序比较。

revision 是 Alembic 的字符串主键，不是可排序的版本号；这里集中声明当前迁移链
并使用显式顺序比较，避免启动、闸门与 CLI 各自比较字符串。
"""

from __future__ import annotations

REVISION_0016 = "0016_h2_expert_runtime_expand"
REVISION_0017 = "0017_h2_rewrite_history_ownership"
REVISION_0018 = "0018_h2_contract_cleanup"
REVISION_0019 = "0019_h2_expert_crud"
REVISION_0020 = "0020_h2_workspace_experts"
REVISION_0021 = "0021_h2_run_attempts"
REVISION_0022 = "0022_h2_conversation_participants"
REVISION_0024 = "0024_h2_memory_commits"
REVISION_0025 = "0025_h2_participants_merge"
REVISION_0026 = "0026_h2_workspace_expert_main"
REVISION_0027 = "0027_h2_run_composition"
REVISION_0028 = "0028_h2_snapshot_prompt"
REVISION_0029 = "0029_h2_workspace_expert_config"
REVISION_0030 = "0030_h3_execution_spool"
REVISION_0031 = "0031_h3_toolchain_snapshot"
REVISION_0032 = "0032_h3_shell_approvals"
REVISION_0033 = "0033_h3_change_set_patch"
REVISION_0034 = "0034_h4_side_effect_ledger"
REVISION_0035 = "0035_h4_resume_checkpoint"
REVISION_0036 = "0036_h4_shell_approval_attempt"
REVISION_0037 = "0037_h4_persistent_queue"

ORDERED_REVISIONS = (
    REVISION_0016,
    REVISION_0017,
    REVISION_0018,
    REVISION_0019,
    REVISION_0020,
    REVISION_0021,
    REVISION_0022,
    REVISION_0024,
    REVISION_0025,
    REVISION_0026,
    REVISION_0027,
    REVISION_0028,
    REVISION_0029,
    REVISION_0030,
    REVISION_0031,
    REVISION_0032,
    REVISION_0033,
    REVISION_0034,
    REVISION_0035,
    REVISION_0036,
    REVISION_0037,
)
PRECONTRACT_REVISION = REVISION_0017
CONTRACT_REVISION = REVISION_0018
# 普通启动在 0018 已应用后可以继续升级到的功能 head；新增后续迁移时同步前移。
FUNCTIONAL_HEAD = REVISION_0037


def revision_rank(revision: str | None) -> int:
    """返回 H2 revision 在链中的位置；0016 之前的旧 revision 为 -1。"""
    if revision is None:
        return -1
    try:
        return ORDERED_REVISIONS.index(revision)
    except ValueError:
        # 0001–0015 都早于 H2；未知未来 revision 交由 Alembic 自身失败。
        return -1


def is_at_or_after(revision: str | None, target: str) -> bool:
    return revision_rank(revision) >= revision_rank(target)


def revision_includes_participants(revision: str | None) -> bool:
    """0022 与 0024 是并行分支；旧 0024 不能被 rank 误判为含参与者表。"""

    if revision == REVISION_0022:
        return True
    if revision == REVISION_0024:
        return False
    return is_at_or_after(revision, REVISION_0025)


def revision_includes_memory_commits(revision: str | None) -> bool:
    """0024 或已到 merge 0025 的库才包含 memory_commits。"""

    if revision == REVISION_0024:
        return True
    return is_at_or_after(revision, REVISION_0025)
