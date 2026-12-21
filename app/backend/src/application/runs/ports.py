from __future__ import annotations

from collections.abc import AsyncGenerator, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from application.runs.call_scope import stop_requested as stop_requested
from application.runs.call_scope import track_call as track_call
from domain.run_attempts import Checkpoint, ResumeDecision
from domain.toolchain import ToolchainGrant
from runtime_request import RuntimeRequest


# 每次恢复单独绑定，缓存的 Agent 不能持有上一次执行的授权。
class FileReleasePort(Protocol):
    async def __call__(self, thread_id: str, payload: dict, arguments_hash: str) -> None: ...


file_release: ContextVar[FileReleasePort | None] = ContextVar("file_release", default=None)


class BudgetGatePort(Protocol):
    def __call__(self, action: str, kind: str, call_id: str, usage: dict | None = None) -> None: ...


budget_gate: ContextVar[BudgetGatePort | None] = ContextVar("budget_gate", default=None)


@dataclass(frozen=True, slots=True)
class AskExpertContext:
    """Host 在单次主 Agent 调用中显式传递的受控上下文。

    这些字段只由 Run 执行循环从持久化 Attempt 与 Workspace 所有权派生；工具参数
    本身不接受 scope、policy 或 memory 字段，避免模型自行提升权限。
    """

    run_id: str
    attempt_id: str
    conversation_id: str
    workspace_id: str
    operation_id: str
    memory_namespace: str
    scope_kind: str
    main_agent: bool


class AskExpertBackend(Protocol):
    """runtime 工具调用的窄应用 port；实现负责校验、Invocation 与子执行。"""

    async def invoke(
        self,
        *,
        context: AskExpertContext,
        workspace_expert_id: str,
        task: str,
    ) -> str: ...


class RuntimeExpertView(Protocol):
    """Runtime 装配所需的 Expert 明确子视图，不暴露持久化记录。"""

    id: str
    workspace_id: str
    workspace: str
    agent_home: str
    prompt: str
    model: str
    provider_id: str | None
    thinking: bool | None
    runtime_revision: int
    reasoning_level: str | None
    a2ui_enabled: bool


class RuntimeRunView(Protocol):
    """从 Run 重建执行快照所需的最小字段。"""

    id: str
    conversation_id: str
    operation_id: str
    workspace_id: str | None
    runtime_id: str | None
    provider_id: str | None
    model: str | None
    thinking: bool | None
    reasoning_level: str | None
    runtime_revision: int
    config_hash: str
    a2ui_enabled: bool


class ToolchainGrantResolver(Protocol):
    """Host 显式解析 ToolchainGrant；不读取模型提供的路径、env 或 hash。"""

    def resolve(
        self,
        *,
        working_root: Path,
        readable_roots: Sequence[Path],
        writable_roots: Sequence[Path],
    ) -> ToolchainGrant | None: ...


class RuntimeAdapter(Protocol):
    """由 application/runs 拥有的 runtime port，adapter 只实现该接口。"""

    async def checkpoint(self, runtime_id: str, thread_id: str) -> Checkpoint | None: ...

    async def prepare_request(
        self,
        expert: RuntimeExpertView,
        *,
        toolchain_manifest_hash: str | None = None,
    ) -> RuntimeRequest: ...

    def request_from_run(
        self,
        run: RuntimeRunView,
        expert: RuntimeExpertView,
        system_prompt: str | None = None,
    ) -> RuntimeRequest: ...

    def stream(
        self,
        request: RuntimeRequest,
        conversation_id: str,
        run_id: str,
        message: str | None,
        resume_decision: ResumeDecision | None,
    ) -> AsyncGenerator[dict[str, Any]]: ...

    def cancel(self, expert: RuntimeExpertView | RuntimeRequest, conversation_id: str) -> None: ...

    async def delete_conversation(self, expert: RuntimeExpertView | RuntimeRequest, conversation_id: str) -> None: ...

    async def reconfigure(self, expert: RuntimeExpertView) -> None: ...

    async def invalidate_runtimes(self, runtime_ids: set[str]) -> None: ...

    async def close_runtime(self, runtime_id: str) -> None: ...

    async def context_usage(self, expert: RuntimeExpertView, conversation_id: str) -> dict | None: ...

    async def close(self) -> None: ...
