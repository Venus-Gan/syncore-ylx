from __future__ import annotations

import logging
from pathlib import Path

from application.ports import ProfileLocks
from application.views import WorkspaceView
from application.workspaces.ports import (
    WorkspaceDeletionStore,
    WorkspaceDirectory,
    WorkspaceReader,
    WorkspaceWriter,
)
from errors import ConflictError, WorkbenchError

logger = logging.getLogger("syncore.workbench.workspaces")


class WorkspaceQueries:
    """Workspace 读取与当前工作区选择。"""

    def __init__(self, workspaces: WorkspaceReader):
        self.workspaces = workspaces

    def list(self, archived: bool = False) -> list[WorkspaceView]:
        return self.workspaces.list(archived)

    def current_id(self) -> str:
        return self.workspaces.current_id()

    def get(self, workspace_id: str) -> WorkspaceView:
        return self.workspaces.get(workspace_id)


class WorkspaceCommands:
    """Workspace 生命周期；删除与本地目录操作也属于资源用例。"""

    def __init__(
        self,
        reader: WorkspaceReader,
        writer: WorkspaceWriter,
        directory: WorkspaceDirectory,
        deletion: WorkspaceDeletionStore,
        locks: ProfileLocks,
    ):
        self.reader = reader
        self.writer = writer
        self.directory = directory
        self.deletion = deletion
        self.locks = locks

    def create(self, root_path: str, name: str | None) -> WorkspaceView:
        return self.writer.create(root_path, name)

    def pick_directory(self) -> WorkspaceView | None:
        try:
            path = self.directory.choose()
        except OSError as exc:
            logger.warning(
                "workspace directory picker failed",
                extra={"event": "workspace.directory_picker_failed", "context": {"error": type(exc).__name__}},
            )
            raise WorkbenchError(
                "workspace_picker_failed",
                "无法打开系统文件管理器，请检查桌面会话或手动使用工作区接口",
                409,
            ) from exc
        if path is None:
            return None
        return self.writer.create(str(path), None)

    def reveal(self, workspace_id: str) -> None:
        workspace = self.reader.get(workspace_id)
        path = Path(workspace.root_path)
        if not path.is_dir():
            raise WorkbenchError("workspace_path_missing", "工作区目录不存在", 404)
        try:
            self.directory.reveal(path)
        except OSError as exc:
            raise WorkbenchError("workspace_reveal_failed", "无法打开系统文件管理器", 409) from exc

    def update(self, workspace_id: str, name: str | None, a2ui_enabled: bool | None) -> WorkspaceView:
        return self.writer.update(workspace_id, name, a2ui_enabled)

    async def archive(self, workspace_id: str) -> WorkspaceView:
        profiles = self.deletion.profiles_for_workspace(workspace_id)
        async with self.locks.locked_profiles({profile.id for profile in profiles}):
            return self.writer.archive(workspace_id)

    def unarchive(self, workspace_id: str) -> WorkspaceView:
        return self.writer.unarchive(workspace_id)

    def activate(self, workspace_id: str) -> WorkspaceView:
        return self.writer.activate(workspace_id)

    async def delete(self, workspace_id: str) -> None:
        """永久删除必须经过归档；用户工作区目录始终保留。"""
        store = self.deletion
        workspace = store.get(workspace_id)
        if workspace.archived_at is None:
            raise ConflictError("workspace_not_archived", "工作区必须先归档，才能永久删除")
        if workspace_id == store.current_id():
            raise ConflictError("workspace_active", "当前工作区不能永久删除")
        profiles = store.profiles_for_workspace(workspace_id)
        conversation_ids = store.conversation_ids_for_workspace(workspace_id)

        async with self.locks.locked_profiles({profile.id for profile in profiles}):
            # 归档时已阻止活动 Run；这里仍做一次防御性检查。
            for conversation_id in conversation_ids:
                if store.active_run_for_conversation(conversation_id) is not None:
                    raise ConflictError("workspace_busy", "该工作区仍有未结算 Run，删除已中止")
            # 工作区永久删除会移除整个 Agent Home，checkpoint 无需逐个加载 runtime；
            # 这也避免在 Provider 凭据缺失时把删除错误地依赖为模型可用。
            homes = store.delete_host(
                workspace_id,
                retain_agent_homes=False,
                reason="workspace_permanent_delete",
            )
            failed = store.delete_agent_homes(homes)
            profiles_by_id = {profile.id: profile for profile in profiles}
            for failure in failed:
                profile = profiles_by_id.get(failure.profile_id)
                if profile is not None:
                    store.record_retention(
                        workspace,
                        failure.profile_id,
                        failure.path,
                        "agent_home_delete_failed",
                        failure.detail,
                    )
                logger.warning(
                    "agent home deletion failed and was retained",
                    extra={
                        "event": "workspace.agent_home_retain",
                        "context": {
                            "workspace_id": workspace_id,
                            "profile_id": failure.profile_id,
                            "path": str(failure.path),
                        },
                    },
                )
