from __future__ import annotations

from typing import Any, Protocol

from application.views import WorkspaceExpertView


class WorkspaceExpertReader(Protocol):
    def list(self, workspace_id: str, archived: bool = False) -> list[WorkspaceExpertView]: ...

    def get(self, workspace_expert_id: str) -> WorkspaceExpertView: ...


class WorkspaceExpertRuntime(Protocol):
    async def close_runtime(self, workspace_expert_id: str) -> None: ...


class WorkspaceExpertWriter(Protocol):
    """更新、同步与归档同时返回事务内的变更标志，供提交后失效 runtime。"""

    def get(self, workspace_expert_id: str) -> WorkspaceExpertView: ...

    def create(
        self,
        *,
        workspace_id: str,
        expert_id: str,
        config_overrides: dict[str, Any],
    ) -> WorkspaceExpertView: ...

    def update_config(
        self,
        workspace_expert_id: str,
        config_overrides: dict[str, Any],
    ) -> tuple[WorkspaceExpertView, bool]: ...

    def sync(self, workspace_expert_id: str) -> tuple[WorkspaceExpertView, bool]: ...

    def archive(self, workspace_expert_id: str) -> tuple[WorkspaceExpertView, bool]: ...

    def delete(self, workspace_expert_id: str) -> None: ...
