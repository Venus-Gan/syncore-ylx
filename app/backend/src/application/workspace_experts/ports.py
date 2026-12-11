from __future__ import annotations

from typing import Any, Protocol

from application.views import WorkspaceExpertView


class WorkspaceExpertReader(Protocol):
    def list(self, workspace_id: str, archived: bool = False) -> list[WorkspaceExpertView]: ...

    def get(self, workspace_expert_id: str) -> WorkspaceExpertView: ...


class WorkspaceExpertRuntime(Protocol):
    async def close_runtime(self, workspace_expert_id: str) -> None: ...


class WorkspaceExpertWriter(Protocol):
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
    ) -> WorkspaceExpertView: ...

    def sync(self, workspace_expert_id: str) -> WorkspaceExpertView: ...

    def archive(self, workspace_expert_id: str) -> WorkspaceExpertView: ...

    def delete(self, workspace_expert_id: str) -> None: ...
