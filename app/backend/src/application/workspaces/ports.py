from __future__ import annotations

from pathlib import Path
from typing import Protocol

from application.views import (
    HomeFailure,
    HostHome,
    RuntimeHomeSummary,
    WorkspaceRuntimeConfigView,
    WorkspaceView,
)


class WorkspaceReader(Protocol):
    def list(self, archived: bool = False) -> list[WorkspaceView]: ...

    def current_id(self) -> str: ...

    def get(self, workspace_id: str) -> WorkspaceView: ...

    def runtime_config(self, workspace_id: str) -> WorkspaceRuntimeConfigView: ...


class WorkspaceWriter(Protocol):
    def create(self, root_path: str, name: str | None) -> WorkspaceView: ...

    def update(self, workspace_id: str, name: str | None, a2ui_enabled: bool | None) -> WorkspaceView: ...

    def update_runtime_config(
        self,
        workspace_id: str,
        *,
        prompt: str | None,
        provider_id: str | None,
        provider_id_set: bool,
        model: str | None,
        thinking: bool | None,
        thinking_set: bool,
        reasoning_level: str | None,
        reasoning_level_set: bool,
        expected_revision: int | None,
    ) -> WorkspaceRuntimeConfigView: ...

    def activate(self, workspace_id: str) -> WorkspaceView: ...

    def archive(self, workspace_id: str) -> WorkspaceView: ...

    def unarchive(self, workspace_id: str) -> WorkspaceView: ...


class WorkspaceRuntimeBindings(Protocol):
    def validate_binding(self, provider_id: str | None, model_id: str | None) -> None: ...

    def validate_reasoning_level(self, provider_id: str, model_id: str, level: str | None) -> None: ...


class WorkspaceDirectory(Protocol):
    """宿主目录选择/显示；实现负责系统集成，不参与工作区规则。"""

    def choose(self) -> Path | None: ...

    def reveal(self, path: Path) -> None: ...


class WorkspaceDeletionStore(Protocol):
    def get(self, workspace_id: str) -> WorkspaceView: ...

    def current_id(self) -> str: ...

    def runtime_homes_for_workspace(self, workspace_id: str) -> list[RuntimeHomeSummary]: ...

    def conversation_ids_for_workspace(self, workspace_id: str) -> list[str]: ...

    def active_run_for_conversation(self, conversation_id: str) -> object | None: ...

    def delete_host(
        self,
        workspace_id: str,
        *,
        retain_agent_homes: bool,
        reason: str,
    ) -> list[HostHome]: ...

    def delete_agent_homes(self, homes: list[HostHome]) -> list[HomeFailure]: ...

    def record_retention(
        self,
        workspace: WorkspaceView,
        runtime_id: str,
        agent_home: Path,
        reason: str,
        detail: str,
    ) -> None: ...
