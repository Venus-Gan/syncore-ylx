"""Run 状态、终态集合与合法迁移的唯一领域事实源。

本模块不依赖持久化、框架或 runtime；Store 只负责按这里给出的迁移集合执行
原子条件更新，Coordinator/API 只消费同一状态契约。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Literal, cast

from domain.ownership import RuntimeScope
from domain.policy import SandboxPolicy
from domain.policy import policy_hash as _policy_hash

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


@dataclass(frozen=True, slots=True)
class ExecutionSnapshot:
    """执行所需的最小不可变快照；policy 只从 scope 读取。"""

    execution_snapshot_id: str
    scope: RuntimeScope
    policy_hash: str
    runtime_revision: int
    config_hash: str

    def __post_init__(self) -> None:
        for field_name in ("execution_snapshot_id", "config_hash"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"ExecutionSnapshot.{field_name} 必须是非空字符串")
        if isinstance(self.runtime_revision, bool) or not isinstance(self.runtime_revision, int):
            raise TypeError("ExecutionSnapshot.runtime_revision 必须是正整数")
        if self.runtime_revision < 1:
            raise ValueError("ExecutionSnapshot.runtime_revision 必须从 1 开始")
        if not isinstance(self.scope, RuntimeScope):
            raise TypeError("ExecutionSnapshot.scope 必须是 RuntimeScope")
        expected = _policy_hash(self.scope.policy)
        if self.policy_hash != expected:
            raise ValueError("ExecutionSnapshot.policy_hash 必须由 scope.policy 派生")

    @classmethod
    def create(
        cls,
        *,
        execution_snapshot_id: str,
        scope: RuntimeScope,
        runtime_revision: int,
        config_hash: str,
    ) -> ExecutionSnapshot:
        return cls(
            execution_snapshot_id=execution_snapshot_id,
            scope=scope,
            policy_hash=_policy_hash(scope.policy),
            runtime_revision=runtime_revision,
            config_hash=config_hash,
        )

    @property
    def policy(self) -> SandboxPolicy:
        """策略只有 scope 一个来源；快照只保存指纹。"""
        return self.scope.policy


def _required_identity(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"ExecutionRequest.{field_name} 必须是非空关联 ID")
    return value


@dataclass(frozen=True, slots=True)
class ExecutionRequest:
    """一次执行请求；策略由 scope 唯一提供，request 不复制 policy/limits。"""

    execution_id: str
    execution_snapshot_id: str
    scope: RuntimeScope
    command: str | tuple[str, ...]
    cwd: str
    env: Mapping[str, str]
    operation_id: str
    run_id: str
    attempt_id: str
    tool_call_id: str

    def __post_init__(self) -> None:
        for field_name in (
            "execution_id",
            "execution_snapshot_id",
            "operation_id",
            "run_id",
            "attempt_id",
            "tool_call_id",
        ):
            object.__setattr__(self, field_name, _required_identity(getattr(self, field_name), field_name))
        if not isinstance(self.scope, RuntimeScope):
            raise TypeError("ExecutionRequest.scope 必须是 RuntimeScope")

        if isinstance(self.command, str):
            if not self.command.strip():
                raise ValueError("ExecutionRequest.command 不能为空")
        elif isinstance(self.command, tuple):
            if not self.command or not all(isinstance(part, str) and part for part in self.command):
                raise ValueError("ExecutionRequest.command argv 必须是非空字符串元组")
        else:
            raise TypeError("ExecutionRequest.command 必须是字符串或 argv 元组")

        try:
            cwd = Path(self.cwd)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"ExecutionRequest.cwd 必须是受控绝对路径: {self.cwd}") from exc
        if not self.cwd.strip() or not cwd.is_absolute() or ".." in cwd.parts:
            raise ValueError(f"ExecutionRequest.cwd 必须是受控绝对路径: {self.cwd}")
        resolved_cwd = cwd.resolve(strict=False)
        if resolved_cwd != self.scope.working_root and not resolved_cwd.is_relative_to(self.scope.working_root):
            raise ValueError("ExecutionRequest.cwd 必须位于 RuntimeScope.working_root 内")
        object.__setattr__(self, "cwd", str(resolved_cwd))

        if not isinstance(self.env, Mapping):
            raise TypeError("ExecutionRequest.env 必须映射环境变量名到字符串")
        env: dict[str, str] = {}
        disallowed: list[str] = []
        for name, value in self.env.items():
            if not isinstance(name, str) or not name or not isinstance(value, str):
                raise TypeError("ExecutionRequest.env 的键和值必须是非空字符串")
            if name not in self.scope.policy.env_allowlist:
                disallowed.append(name)
                continue
            env[name] = value
        if disallowed:
            raise ValueError(
                "ExecutionRequest.env 含 SandboxPolicy.env_allowlist 之外的变量: " + ", ".join(sorted(disallowed))
            )
        object.__setattr__(self, "env", MappingProxyType(env))

    @property
    def policy(self) -> SandboxPolicy:
        return self.scope.policy

    @property
    def policy_hash(self) -> str:
        return _policy_hash(self.scope.policy)


ProcessEventType = Literal["started", "stdout", "stderr", "exited", "failed", "truncated", "artifact"]
_PROCESS_EVENT_TYPES = frozenset({"started", "stdout", "stderr", "exited", "failed", "truncated", "artifact"})


@dataclass(frozen=True, slots=True)
class ProcessEvent:
    """执行过程的有序事件；输出事件已经过上限约束。"""

    sequence: int
    type: ProcessEventType
    data: str = ""
    stream: Literal["stdout", "stderr"] | None = None
    exit_code: int | None = None
    timed_out: bool = False
    cancelled: bool = False
    artifact_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.sequence, int) or self.sequence < 1:
            raise ValueError("ProcessEvent.sequence 必须是从 1 开始的正整数")
        if self.type not in _PROCESS_EVENT_TYPES:
            raise ValueError(f"未知 ProcessEvent.type: {self.type}")
        if self.type == "stdout" and self.stream != "stdout":
            raise ValueError("stdout 事件必须声明 stream='stdout'")
        if self.type == "stderr" and self.stream != "stderr":
            raise ValueError("stderr 事件必须声明 stream='stderr'")
        if self.type not in {"stdout", "stderr"} and self.stream is not None:
            raise ValueError("只有 stdout/stderr 事件可以声明 stream")
        if self.type == "artifact" and (not isinstance(self.artifact_id, str) or not self.artifact_id.strip()):
            raise ValueError("artifact 事件必须带非空 artifact_id")

    @classmethod
    def started(cls, *, sequence: int) -> ProcessEvent:
        return cls(sequence=sequence, type="started")

    @classmethod
    def stdout(cls, *, sequence: int, data: str) -> ProcessEvent:
        return cls(sequence=sequence, type="stdout", data=data, stream="stdout")

    @classmethod
    def stderr(cls, *, sequence: int, data: str) -> ProcessEvent:
        return cls(sequence=sequence, type="stderr", data=data, stream="stderr")

    @classmethod
    def exited(
        cls,
        *,
        sequence: int,
        exit_code: int | None,
        timed_out: bool = False,
        cancelled: bool = False,
    ) -> ProcessEvent:
        return cls(
            sequence=sequence,
            type="exited",
            exit_code=exit_code,
            timed_out=timed_out,
            cancelled=cancelled,
        )

    @classmethod
    def failed(cls, *, sequence: int, data: str) -> ProcessEvent:
        return cls(sequence=sequence, type="failed", data=data)

    @classmethod
    def truncated(cls, *, sequence: int, data: str) -> ProcessEvent:
        return cls(sequence=sequence, type="truncated", data=data)

    @classmethod
    def artifact(cls, *, sequence: int, artifact_id: str) -> ProcessEvent:
        return cls(sequence=sequence, type="artifact", artifact_id=artifact_id)


@dataclass(frozen=True, slots=True)
class ProcessResult:
    """一次执行的最终结算；未知副作用必须显式，不伪装成普通失败。"""

    exit_code: int | None
    duration_seconds: float
    timed_out: bool = False
    cancelled: bool = False
    output_preview: str = ""
    spool_artifact: str | None = None
    unknown_side_effects: bool = False
    output_truncated: bool = False

    def __post_init__(self) -> None:
        if self.duration_seconds < 0:
            raise ValueError("ProcessResult.duration_seconds 必须大于等于 0")
        if self.timed_out and self.cancelled:
            raise ValueError("ProcessResult.timed_out 与 cancelled 不能同时为真")
        if not isinstance(self.output_preview, str):
            raise TypeError("ProcessResult.output_preview 必须是字符串")
