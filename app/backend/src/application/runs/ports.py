from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Protocol

from runtime_request import RuntimeRequest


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


class RuntimeAdapter(Protocol):
    """由 application/runs 拥有的 runtime port，adapter 只实现该接口。"""

    async def prepare_request(self, expert: RuntimeExpertView) -> RuntimeRequest: ...

    def request_from_run(self, run: RuntimeRunView, expert: RuntimeExpertView) -> RuntimeRequest: ...

    async def stream(
        self,
        request: RuntimeRequest,
        conversation_id: str,
        run_id: str,
        message: str | None,
        resume_decision: str | None,
    ) -> AsyncIterator[dict[str, Any]]: ...

    def cancel(self, expert: RuntimeExpertView | RuntimeRequest, conversation_id: str) -> None: ...

    async def delete_conversation(self, expert: RuntimeExpertView | RuntimeRequest, conversation_id: str) -> None: ...

    async def reconfigure(self, expert: RuntimeExpertView) -> None: ...

    async def invalidate_runtimes(self, runtime_ids: set[str]) -> None: ...

    async def close_runtime(self, runtime_id: str) -> None: ...

    async def context_usage(self, expert: RuntimeExpertView, conversation_id: str) -> dict | None: ...

    async def close(self) -> None: ...
