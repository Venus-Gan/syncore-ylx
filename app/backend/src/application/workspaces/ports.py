from __future__ import annotations

from pathlib import Path
from typing import Protocol

from application.views import HomeFailure, HostHome, ProfileSummary, WorkspaceView


class WorkspaceReader(Protocol):
    def list(self, archived: bool = False) -> list[WorkspaceView]: ...

    def current_id(self) -> str: ...

    def get(self, workspace_id: str) -> WorkspaceView: ...


class WorkspaceWriter(Protocol):
    def create(self, root_path: str, name: str | None) -> WorkspaceView: ...

    def update(self, workspace_id: str, name: str | None, a2ui_enabled: bool | None) -> WorkspaceView: ...

    def activate(self, workspace_id: str) -> WorkspaceView: ...

    def archive(self, workspace_id: str) -> WorkspaceView: ...

    def unarchive(self, workspace_id: str) -> WorkspaceView: ...


class WorkspaceDirectory(Protocol):
    """宿主目录选择/显示；实现负责系统集成，不参与工作区规则。"""

    def choose(self) -> Path | None: ...

    def reveal(self, path: Path) -> None: ...


class WorkspaceDeletionStore(Protocol):
    def get(self, workspace_id: str) -> WorkspaceView: ...

    def current_id(self) -> str: ...

    def profiles_for_workspace(self, workspace_id: str) -> list[ProfileSummary]: ...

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
        profile_id: str,
        agent_home: Path,
        reason: str,
        detail: str,
    ) -> None: ...
