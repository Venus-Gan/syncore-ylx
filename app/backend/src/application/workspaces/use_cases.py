from __future__ import annotations

import logging
from pathlib import Path

from application.artifacts.ports import ArtifactSpoolCleanup
from application.ports import RuntimeLocks
from application.providers.ports import ProviderBindings
from application.sqlite_write_worker import SQLiteWriteWorker, continue_after_settled_write, run_sqlite_write
from application.views import WorkspaceRuntimeConfigView, WorkspaceView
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

    def runtime_config(self, workspace_id: str) -> WorkspaceRuntimeConfigView:
        return self.workspaces.runtime_config(workspace_id)


class WorkspaceCommands:
    """Workspace 生命周期；删除与本地目录操作也属于资源用例。"""

    def __init__(
        self,
        reader: WorkspaceReader,
        writer: WorkspaceWriter,
        directory: WorkspaceDirectory,
        deletion: WorkspaceDeletionStore,
        spools: ArtifactSpoolCleanup,
        locks: RuntimeLocks,
        bindings: ProviderBindings,
        default_model: str,
        write_worker: SQLiteWriteWorker | None = None,
    ):
        self.reader = reader
        self.writer = writer
        self.directory = directory
        self.deletion = deletion
        self.spools = spools
        self.locks = locks
        self.bindings = bindings
        self.default_model = default_model
        self.write_worker = write_worker

    def create(self, root_path: str, name: str | None) -> WorkspaceView:
        return self.writer.create(root_path, name)

    def pick_directory(self) -> WorkspaceView | None:
        try:
            path = self.directory.choose()
        except OSError as exc:
            logger.warning(
                "workspace directory picker failed",
                extra={"event": "workspace.directory_picker_failed", "context": {"error_type": type(exc).__name__}},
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

    async def update_runtime_config(
        self,
        workspace_id: str,
        *,
        prompt: str | None,
        provider_id: str | None,
        provider_set: bool,
        model: str | None,
        thinking: bool | None,
        thinking_set: bool,
        reasoning_level: str | None,
        reasoning_level_set: bool,
        expected_revision: int | None,
    ) -> WorkspaceRuntimeConfigView:
        initial = self.reader.runtime_config(workspace_id)
        async with self.locks.locked_runtimes({initial.runtime_id}):
            current = self.reader.runtime_config(workspace_id)
            next_provider = provider_id if provider_set else current.provider_id
            next_model = model if model is not None else current.model
            if provider_set and provider_id is None:
                next_model = model or self.default_model
            next_thinking = thinking if thinking_set else current.thinking
            next_reasoning = reasoning_level if reasoning_level_set else current.reasoning_level

            provider_or_model_changed = (provider_set and provider_id != current.provider_id) or (
                model is not None and next_model != current.model
            )
            reasoning_changed = reasoning_level_set and next_reasoning != current.reasoning_level
            if provider_or_model_changed:
                self.bindings.validate_binding(next_provider, next_model)
            if next_provider is not None and (provider_or_model_changed or reasoning_changed):
                self.bindings.validate_reasoning_level(next_provider, next_model, next_reasoning)

            return await run_sqlite_write(
                self.write_worker,
                lambda: self.writer.update_runtime_config(
                    workspace_id,
                    prompt=prompt,
                    provider_id=provider_id,
                    provider_id_set=provider_set,
                    model=next_model,
                    thinking=next_thinking,
                    thinking_set=thinking_set,
                    reasoning_level=next_reasoning,
                    reasoning_level_set=reasoning_level_set,
                    expected_revision=expected_revision,
                ),
            )

    async def archive(self, workspace_id: str) -> WorkspaceView:
        runtime_homes = self.deletion.runtime_homes_for_workspace(workspace_id)
        async with self.locks.locked_runtimes({home.runtime_id for home in runtime_homes}):
            return await run_sqlite_write(self.write_worker, lambda: self.writer.archive(workspace_id))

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
        runtime_homes = store.runtime_homes_for_workspace(workspace_id)
        conversation_ids = store.conversation_ids_for_workspace(workspace_id)

        async with self.locks.locked_runtimes({home.runtime_id for home in runtime_homes}):
            # 归档时已阻止活动 Run；这里仍做一次防御性检查。
            for conversation_id in conversation_ids:
                if store.active_run_for_conversation(conversation_id) is not None:
                    raise ConflictError("workspace_busy", "该工作区仍有未结算 Run，删除已中止")
            # 先按 Run/Attempt 清理受管 spool；失败时保留 DB 与 Home，允许幂等重试。
            self.spools.delete_workspace(workspace_id)

            # 工作区永久删除会移除整个 Agent Home，checkpoint 无需逐个加载 runtime；
            # 这也避免在 Provider 凭据缺失时把删除错误地依赖为模型可用。
            async def finish_host_delete(homes) -> None:
                failed = store.delete_agent_homes(homes)
                for failure in failed:
                    await run_sqlite_write(
                        self.write_worker,
                        lambda failure=failure: store.record_retention(
                            workspace,
                            failure.runtime_id,
                            failure.path,
                            "agent_home_delete_failed",
                            failure.detail,
                        ),
                    )
                    logger.warning(
                        "agent home deletion failed and was retained",
                        extra={
                            "event": "workspace.agent_home_retain",
                            "context": {
                                "workspace_id": workspace_id,
                                "runtime_id": failure.runtime_id,
                                "path": str(failure.path),
                            },
                        },
                    )

            await continue_after_settled_write(
                run_sqlite_write(
                    self.write_worker,
                    lambda: store.delete_host(
                        workspace_id,
                        retain_agent_homes=False,
                        reason="workspace_permanent_delete",
                    ),
                ),
                finish_host_delete,
            )
