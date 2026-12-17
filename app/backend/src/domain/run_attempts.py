"""RunAttempt 状态机与 Run 汇总状态的唯一领域事实源。

Attempt 表示一次不可变执行，只引用一个 ExecutionSnapshot。普通 HITL 在同一
Attempt 内往返；中止、未知副作用结算以及用户显式重试才创建新 Attempt。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal, cast


@dataclass(frozen=True, slots=True)
class AdmittedRun:
    """准入写事务返回的不可变 Run 快照，不携带 ORM 记录跨线程。"""

    id: str
    conversation_id: str
    operation_id: str
    status: str
    seq: int
    error: str | None
    workspace_id: str | None
    runtime_id: str | None
    scope_kind: str | None
    scope_id: str | None
    provider_id: str | None
    model: str | None
    thinking: bool | None
    reasoning_level: str | None
    a2ui_enabled: bool
    runtime_revision: int
    config_hash: str
    created_at: str
    updated_at: str

    @classmethod
    def from_record(cls, record: Any) -> AdmittedRun:
        return cls(
            id=record.id,
            conversation_id=record.conversation_id,
            operation_id=record.operation_id,
            status=record.status,
            seq=record.seq,
            error=record.error,
            workspace_id=record.workspace_id,
            runtime_id=record.runtime_id,
            scope_kind=record.scope_kind,
            scope_id=record.scope_id,
            provider_id=record.provider_id,
            model=record.model,
            thinking=record.thinking,
            reasoning_level=record.reasoning_level,
            a2ui_enabled=record.a2ui_enabled,
            runtime_revision=record.runtime_revision,
            config_hash=record.config_hash,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )


@dataclass(frozen=True, slots=True)
class Checkpoint:
    """运行时实际返回的根图暂停位置，不包含动作正文或授权。"""

    thread_id: str
    checkpoint_ns: str
    checkpoint_id: str
    graph_version: str
    runtime_version: str
    interrupt_hash: str

    def __post_init__(self) -> None:
        values = (self.thread_id, self.checkpoint_id, self.graph_version, self.runtime_version, self.interrupt_hash)
        if self.checkpoint_ns != "" or any(not isinstance(item, str) or not item.strip() for item in values):
            raise ValueError("缺少可验证的根图断点")


@dataclass(frozen=True, slots=True)
class CommittedApproval:
    """随新 Attempt 原子提交的审批事件，只携带不可变值跨出写线程。"""

    run_id: str
    attempt_id: str
    seq: int
    conversation_id: str
    operation_id: str
    payload_json: str


@dataclass(frozen=True, slots=True)
class CommittedTerminal:
    """随 Attempt 结算提交的终态事件，广播时沿用已分配的序号和最终载荷。"""

    run_id: str
    attempt_id: str
    seq: int
    conversation_id: str
    operation_id: str
    status: str
    event_type: str
    payload_json: str


@dataclass(frozen=True, slots=True)
class ModelSelection:
    """Resume 复核时不可变携带的模型选择，不散传四个配置字段。"""

    provider_id: str | None
    model: str | None
    thinking: bool | None
    reasoning_level: str | None

    @classmethod
    def from_config(cls, record) -> ModelSelection:
        return cls(record.provider_id, record.model, record.thinking, record.reasoning_level)


@dataclass(frozen=True, slots=True)
class ClaimedResume:
    """仅本次领取可用的恢复身份。旧字符串只兼容决策转换，不能授权文件写。"""

    attempt_id: str
    interrupt_id: str
    decision: str
    action_requests: int
    answer: str | None = None
    checkpoint: Checkpoint | None = None


ResumeDecision = ClaimedResume | str


AttemptStatus = Literal[
    "pending",
    "running",
    "waiting_for_approval",
    "succeeded",
    "failed",
    "cancelled",
    "interrupted",
]

ACTIVE_ATTEMPT_STATUSES: tuple[AttemptStatus, ...] = (
    "pending",
    "running",
    "waiting_for_approval",
)
TERMINAL_ATTEMPT_STATUSES: tuple[AttemptStatus, ...] = (
    "succeeded",
    "failed",
    "cancelled",
    "interrupted",
)
ATTEMPT_STATUSES: tuple[AttemptStatus, ...] = (*ACTIVE_ATTEMPT_STATUSES, *TERMINAL_ATTEMPT_STATUSES)
DEFAULT_ATTEMPT_STATUS: AttemptStatus = "pending"

# AgentInvocation 是持久的活动执行身份：pending/running 代表占用实例，终态可留历史。
ACTIVE_INVOCATION_STATUSES: tuple[str, ...] = ("pending", "running")
TERMINAL_INVOCATION_STATUSES: tuple[str, ...] = ("succeeded", "failed", "cancelled", "timed_out", "interrupted")
INVOCATION_STATUSES: tuple[str, ...] = (*ACTIVE_INVOCATION_STATUSES, *TERMINAL_INVOCATION_STATUSES)

ATTEMPT_TRANSITIONS: dict[AttemptStatus, frozenset[AttemptStatus]] = {
    "pending": frozenset({"running", "waiting_for_approval", "cancelled", "failed", "interrupted"}),
    "running": frozenset({"waiting_for_approval", "succeeded", "failed", "cancelled", "interrupted"}),
    "waiting_for_approval": frozenset({"running", "failed", "cancelled", "interrupted"}),
    "succeeded": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
    "interrupted": frozenset(),
}

# 显式重试/恢复不是通用状态迁移：它先结算旧 Attempt，再由受控用例创建新 Attempt。
RUN_REOPEN_SOURCES: frozenset[str] = frozenset({"succeeded", "failed", "cancelled", "interrupted"})

_ACTIVE_RUN_PRIORITY = ("running", "waiting_for_approval", "pending")


@dataclass(frozen=True, slots=True)
class RunAttempt:
    """一次执行的不可变身份；可变的 status/usage 由持久记录承载。"""

    id: str
    run_id: str
    execution_snapshot_id: str
    attempt_no: int
    status: AttemptStatus = DEFAULT_ATTEMPT_STATUS
    parent_attempt_id: str | None = None

    def __post_init__(self) -> None:
        for field_name in ("id", "run_id", "execution_snapshot_id"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"RunAttempt.{field_name} 必须是非空字符串")
        if isinstance(self.attempt_no, bool) or not isinstance(self.attempt_no, int) or self.attempt_no < 1:
            raise ValueError("RunAttempt.attempt_no 必须是从 1 开始的正整数")
        checked_attempt_status(self.status)
        if self.parent_attempt_id is not None and not self.parent_attempt_id.strip():
            raise ValueError("RunAttempt.parent_attempt_id 必须是非空字符串或 None")


def checked_attempt_status(status: str) -> AttemptStatus:
    if status not in ATTEMPT_STATUSES:
        raise ValueError(f"未知 RunAttempt 状态: {status}")
    return cast(AttemptStatus, status)


def attempt_transition_allowed(source: str, target: str) -> bool:
    checked_source = checked_attempt_status(source)
    checked_target = checked_attempt_status(target)
    return checked_target in ATTEMPT_TRANSITIONS[checked_source]


def run_status_to_attempt_status(status: str) -> AttemptStatus | None:
    """把兼容层 Run 状态映射到 Attempt；cancelling 没有独立 Attempt 状态。"""
    if status == "cancelling":
        return None
    return checked_attempt_status(status)


def aggregate_run_status(statuses: Iterable[str]) -> str:
    """只按 Attempt 事实汇总 Run 展示状态。

    活动 Attempt 优先于历史终态；多个活动 Attempt 不应存在，若旧数据出现则取
    最近写入的状态。没有 Attempt 的旧 Run 由兼容层返回 pending。
    """
    ordered = tuple(statuses)
    for candidate in _ACTIVE_RUN_PRIORITY:
        if candidate in ordered:
            return candidate
    if not ordered:
        return DEFAULT_ATTEMPT_STATUS
    allowed = set(ATTEMPT_STATUSES)
    for status in reversed(ordered):
        if status in allowed:
            return status
    return DEFAULT_ATTEMPT_STATUS
