from __future__ import annotations

from application.experts.ports import ExpertReader, ExpertRuntime, ExpertWriter
from application.ports import RuntimeLocks
from application.providers.ports import ProviderBindings
from application.sqlite_write_worker import SQLiteWriteWorker, continue_after_settled_write, run_sqlite_write
from application.views import ExpertView
from errors import WorkbenchError


class ExpertQueries:
    """用户 Expert 的列表与读取；default Workspace 配置不属于本资源。"""

    def __init__(self, experts: ExpertReader):
        self.experts = experts

    def list(self) -> list[ExpertView]:
        return self.experts.list()

    def get(self, expert_id: str) -> ExpertView:
        return self.experts.get(expert_id)


class ExpertCommands:
    """Expert 创建、更新与归档；活动 Run 只阻止执行配置变更。"""

    def __init__(
        self,
        experts: ExpertReader,
        writer: ExpertWriter,
        runtime: ExpertRuntime,
        bindings: ProviderBindings,
        locks: RuntimeLocks,
        default_model: str,
        write_worker: SQLiteWriteWorker | None = None,
    ):
        self.experts = experts
        self.writer = writer
        self.runtime = runtime
        self.bindings = bindings
        self.locks = locks
        self.default_model = default_model
        self.write_worker = write_worker

    def create(
        self,
        *,
        name: str,
        description: str | None,
        prompt: str,
        provider_id: str | None,
        model: str | None,
        thinking: bool | None,
        reasoning_level: str | None,
        source_workspace_id: str | None,
    ) -> ExpertView:
        clean_name = name.strip()
        if not clean_name:
            raise WorkbenchError("expert_name_invalid", "Expert 名称不能为空", 422)
        if not prompt.strip():
            raise WorkbenchError("expert_prompt_invalid", "Expert 提示词不能为空", 422)
        effective_model = (model or self.default_model).strip()
        if provider_id is not None:
            self.bindings.validate_binding(provider_id, effective_model)
            self.bindings.validate_reasoning_level(provider_id, effective_model, reasoning_level)
        return self.writer.create(
            name=clean_name,
            description=description,
            prompt=prompt,
            provider_id=provider_id,
            model=effective_model,
            thinking=thinking,
            reasoning_level=reasoning_level,
            source_workspace_id=source_workspace_id,
        )

    async def update(
        self,
        expert_id: str,
        *,
        name: str | None,
        description: str | None,
        description_set: bool,
        prompt: str | None,
        provider_id: str | None,
        provider_set: bool,
        model: str | None,
        thinking: bool | None,
        thinking_set: bool,
        reasoning_level: str | None,
        reasoning_level_set: bool,
    ) -> ExpertView:
        self.experts.get(expert_id)
        clean_name = name.strip() if name is not None else None
        if name is not None and not clean_name:
            raise WorkbenchError("expert_name_invalid", "Expert 名称不能为空", 422)
        if prompt is not None and not prompt.strip():
            raise WorkbenchError("expert_prompt_invalid", "Expert 提示词不能为空", 422)
        next_model = model
        async with self.locks.locked_runtimes({expert_id}):
            # 锁外到锁内的等待窗口里其他更新可能已提交；进入临界区后重新读取当前值。
            current = self.experts.get(expert_id)
            if provider_set:
                if provider_id is None:
                    next_model = model or self.default_model
                self.bindings.validate_binding(provider_id, next_model)
            next_provider = provider_id if provider_set else current.provider_id
            effective_model = next_model or current.model
            next_level = reasoning_level if reasoning_level_set else current.reasoning_level
            if next_provider is not None:
                self.bindings.validate_reasoning_level(next_provider, effective_model, next_level)

            async def reconfigure_if_needed(expert: ExpertView) -> None:
                # 名称/提示词会进入 Runtime 装配；模型与推理档位按请求级快照解析。
                if name is not None or prompt is not None or expert.runtime_revision != current.runtime_revision:
                    await self.runtime.reconfigure(expert_id)

            write = run_sqlite_write(
                self.write_worker,
                lambda: self.writer.update(
                    expert_id,
                    clean_name,
                    description,
                    description_set,
                    prompt,
                    provider_id,
                    next_model,
                    provider_set,
                    thinking,
                    thinking_set,
                    next_level,
                    reasoning_level_set,
                ),
            )
            return await continue_after_settled_write(write, reconfigure_if_needed)

    async def archive(self, expert_id: str) -> ExpertView:
        async with self.locks.locked_runtimes({expert_id}):
            return await run_sqlite_write(self.write_worker, lambda: self.writer.archive(expert_id))

    async def unarchive(self, expert_id: str) -> ExpertView:
        async with self.locks.locked_runtimes({expert_id}):
            return await run_sqlite_write(self.write_worker, lambda: self.writer.unarchive(expert_id))

    async def delete(self, expert_id: str, *, confirm: bool) -> None:
        if not confirm:
            raise WorkbenchError(
                "expert_delete_confirmation_required",
                "删除 Expert 需要显式 confirm=true",
                422,
            )
        async with self.locks.locked_runtimes({expert_id}):
            current = self.experts.get(expert_id)
            if current.archived_at is not None:
                await self.runtime.close_runtime(expert_id)
            await run_sqlite_write(self.write_worker, lambda: self.writer.delete(expert_id, confirm=True))
