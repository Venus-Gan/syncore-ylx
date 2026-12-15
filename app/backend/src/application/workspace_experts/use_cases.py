from __future__ import annotations

from typing import Any

from application.ports import RuntimeLocks
from application.sqlite_write_worker import SQLiteWriteWorker, run_sqlite_write
from application.views import WorkspaceExpertView
from application.workspace_experts.ports import WorkspaceExpertReader, WorkspaceExpertRuntime, WorkspaceExpertWriter
from errors import ValidationError

# 实例只能收紧 Expert 的执行配置，白名单之外的策略/预算字段一律拒绝。
_OVERRIDE_STRING_FIELDS = {"prompt", "model", "provider_id", "reasoning_level"}
_OVERRIDE_BOOL_FIELDS = {"thinking"}


def validate_config_overrides(value: dict[str, Any]) -> dict[str, Any]:
    """显式 null 取消覆盖，回退到实例固定的基线。只返回通过校验的非空字段。"""

    if not isinstance(value, dict):
        raise ValidationError("workspace_expert_config_invalid", "config_overrides 必须是对象")
    unknown = set(value) - _OVERRIDE_STRING_FIELDS - _OVERRIDE_BOOL_FIELDS
    if unknown:
        names = "、".join(sorted(unknown))
        raise ValidationError(
            "workspace_expert_config_invalid",
            f"config_overrides 包含不允许的字段：{names}",
        )
    clean: dict[str, Any] = {}
    for key, item in value.items():
        if item is None:
            continue
        if key in _OVERRIDE_STRING_FIELDS:
            if not isinstance(item, str) or not item.strip():
                raise ValidationError(
                    "workspace_expert_config_invalid",
                    f"config_overrides.{key} 必须是非空字符串",
                )
            clean[key] = item if key in {"prompt", "model"} else item.strip()
        else:
            if not isinstance(item, bool):
                raise ValidationError(
                    "workspace_expert_config_invalid",
                    f"config_overrides.{key} 必须是布尔值或 null",
                )
            clean[key] = item
    return clean


class WorkspaceExpertQueries:
    """WorkspaceExpert 读取；归档实例仍可读取历史，但默认列表只返回活跃实例。"""

    def __init__(self, store: WorkspaceExpertReader):
        self.store = store

    def list(self, workspace_id: str, archived: bool = False) -> list[WorkspaceExpertView]:
        return self.store.list(workspace_id, archived)

    def get(self, workspace_expert_id: str) -> WorkspaceExpertView:
        return self.store.get(workspace_expert_id)


class WorkspaceExpertCommands:
    """实例加入、配置覆盖、显式同步、归档与删除；活动 Run 由持久化边界阻止。"""

    def __init__(
        self,
        store: WorkspaceExpertWriter,
        runtime: WorkspaceExpertRuntime,
        locks: RuntimeLocks,
        write_worker: SQLiteWriteWorker | None = None,
    ):
        self.store = store
        self.runtime = runtime
        self.locks = locks
        self.write_worker = write_worker

    async def create(
        self,
        *,
        workspace_id: str,
        expert_id: str,
        config_overrides: dict[str, Any] | None = None,
    ) -> WorkspaceExpertView:
        async with self.locks.locked_runtimes({expert_id}):
            return await run_sqlite_write(
                self.write_worker,
                lambda: self.store.create(
                    workspace_id=workspace_id,
                    expert_id=expert_id,
                    config_overrides=validate_config_overrides({} if config_overrides is None else config_overrides),
                ),
            )

    @staticmethod
    def _instance_lock_ids(instance: WorkspaceExpertView) -> set[str]:
        """实例与其所属 Expert 共用同一组有序锁，覆盖定义变更与实例变更。"""
        return {instance.id, instance.expert_id}

    async def update_config(
        self,
        workspace_expert_id: str,
        config_overrides: dict[str, Any],
    ) -> WorkspaceExpertView:
        initial = self.store.get(workspace_expert_id)
        async with self.locks.locked_runtimes(self._instance_lock_ids(initial)):
            instance, changed = await run_sqlite_write(
                self.write_worker,
                lambda: self.store.update_config(
                    workspace_expert_id,
                    validate_config_overrides(config_overrides),
                ),
            )
            if changed:
                await self.runtime.close_runtime(workspace_expert_id)
            return instance

    async def sync(self, workspace_expert_id: str) -> WorkspaceExpertView:
        initial = self.store.get(workspace_expert_id)
        async with self.locks.locked_runtimes(self._instance_lock_ids(initial)):
            instance, changed = await run_sqlite_write(self.write_worker, lambda: self.store.sync(workspace_expert_id))
            if changed:
                await self.runtime.close_runtime(workspace_expert_id)
            return instance

    async def archive(self, workspace_expert_id: str) -> WorkspaceExpertView:
        initial = self.store.get(workspace_expert_id)
        async with self.locks.locked_runtimes(self._instance_lock_ids(initial)):
            instance, changed = await run_sqlite_write(
                self.write_worker, lambda: self.store.archive(workspace_expert_id)
            )
            if changed:
                await self.runtime.close_runtime(workspace_expert_id)
            return instance

    async def delete(self, workspace_expert_id: str) -> None:
        initial = self.store.get(workspace_expert_id)
        async with self.locks.locked_runtimes(self._instance_lock_ids(initial)):
            instance = self.store.get(workspace_expert_id)
            if instance.archived_at is not None:
                await self.runtime.close_runtime(workspace_expert_id)
            await run_sqlite_write(self.write_worker, lambda: self.store.delete(workspace_expert_id))
