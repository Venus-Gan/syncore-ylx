from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Protocol

from runtime_request import RuntimeRequest


class RuntimeProfileView(Protocol):
    """Runtime 装配所需的 Profile 明确子视图，不暴露持久化记录。"""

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

    async def prepare_request(self, profile: RuntimeProfileView) -> RuntimeRequest: ...

    def request_from_run(self, run: RuntimeRunView, profile: RuntimeProfileView) -> RuntimeRequest: ...

    async def stream(
        self,
        request: RuntimeRequest,
        conversation_id: str,
        run_id: str,
        message: str | None,
        resume_decision: str | None,
    ) -> AsyncIterator[dict[str, Any]]: ...

    def cancel(self, profile: RuntimeProfileView | RuntimeRequest, conversation_id: str) -> None: ...

    async def delete_conversation(self, profile: RuntimeProfileView | RuntimeRequest, conversation_id: str) -> None: ...

    async def reconfigure(self, profile: RuntimeProfileView) -> None: ...

    async def invalidate_profiles(self, profile_ids: set[str]) -> None: ...

    async def close_profile(self, profile_id: str) -> None: ...

    async def context_usage(self, profile: RuntimeProfileView, conversation_id: str) -> dict | None: ...

    async def close(self) -> None: ...
