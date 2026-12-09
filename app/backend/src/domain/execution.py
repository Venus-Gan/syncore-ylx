"""Run 状态、终态集合与合法迁移的唯一领域事实源。

本模块不依赖持久化、框架或 runtime；Store 只负责按这里给出的迁移集合执行
原子条件更新，Coordinator/API 只消费同一状态契约。
"""

from __future__ import annotations

from typing import Literal, cast

RunStatus = Literal[
    "pending",
    "running",
    "waiting_for_approval",
    "cancelling",
    "succeeded",
    "failed",
    "cancelled",
    "interrupted",
]

ACTIVE_STATUSES: tuple[RunStatus, ...] = (
    "pending",
    "running",
    "waiting_for_approval",
    "cancelling",
)
TERMINAL_STATUSES: tuple[RunStatus, ...] = (
    "succeeded",
    "failed",
    "cancelled",
    "interrupted",
)
RUN_STATUSES: tuple[RunStatus, ...] = (*ACTIVE_STATUSES, *TERMINAL_STATUSES)
DEFAULT_RUN_STATUS: RunStatus = "pending"

# 只声明允许的下一步；同状态重复回调由 Store 作为幂等 no-op 单独处理。
RUN_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    "pending": frozenset({"running", "waiting_for_approval", "cancelling", "cancelled", "interrupted", "failed"}),
    "running": frozenset({"waiting_for_approval", "cancelling", "succeeded", "failed", "cancelled", "interrupted"}),
    "waiting_for_approval": frozenset({"running", "cancelling", "failed", "cancelled", "interrupted"}),
    "cancelling": frozenset({"cancelled", "interrupted"}),
    "succeeded": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
    "interrupted": frozenset(),
}


def _checked_status(status: str) -> RunStatus:
    if status not in RUN_STATUSES:
        raise ValueError(f"未知 Run 状态: {status}")
    return cast(RunStatus, status)


def run_transition_sources(target: str) -> frozenset[RunStatus]:
    """返回允许迁移到 target 的来源状态；未知目标立即拒绝。"""
    checked = _checked_status(target)
    return frozenset(source for source, targets in RUN_TRANSITIONS.items() if checked in targets)


def run_transition_allowed(source: str, target: str) -> bool:
    """判断一次显式状态推进是否合法；同状态不算迁移。"""
    checked_source = _checked_status(source)
    checked_target = _checked_status(target)
    return checked_target in RUN_TRANSITIONS[checked_source]
