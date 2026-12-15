from __future__ import annotations

from application.artifacts.ports import ArtifactSpoolCleanup
from application.conversations.ports import (
    ConversationExperts,
    ConversationReader,
    ConversationRuntime,
    ConversationWriter,
)
from application.ports import RuntimeLocks
from application.providers.ports import ProviderBindings
from application.sqlite_write_worker import SQLiteWriteWorker, run_sqlite_write
from application.views import (
    ContextUsageView,
    ConversationParticipantView,
    ConversationView,
    SnapshotView,
)
from domain.conversation_composition import normalize_next_composition
from errors import WorkbenchError


class ConversationQueries:
    """Conversation 列表、快照与上下文占用读取。"""

    def __init__(
        self,
        conversations: ConversationReader,
        experts: ConversationExperts,
        runtime: ConversationRuntime,
    ):
        self.conversations = conversations
        self.experts = experts
        self.runtime = runtime

    def list(
        self,
        workspace_id: str | None = None,
        expert_owner_id: str | None = None,
        archived: bool = False,
    ) -> list[ConversationView]:
        if workspace_id and expert_owner_id:
            raise WorkbenchError(
                "conversation_owner_conflict",
                "不能同时按 Workspace 与 Expert 过滤会话",
                422,
            )
        return self.conversations.list(workspace_id, expert_owner_id, archived=archived)

    def snapshot(self, conversation_id: str) -> SnapshotView:
        return self.conversations.snapshot(conversation_id)

    def participants(self, conversation_id: str) -> list[ConversationParticipantView]:
        return self.conversations.participants(conversation_id)

    async def context_usage(self, conversation_id: str) -> ContextUsageView:
        expert = self.experts.effective_expert(conversation_id)
        try:
            usage = await self.runtime.context_usage(expert, conversation_id)
        except Exception:
            usage = None
        if not usage:
            return ContextUsageView()
        return ContextUsageView(
            available=True,
            max_tokens=int(usage.get("max_tokens") or 0),
            used_tokens=int(usage.get("used_tokens") or 0),
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            reasoning_tokens=int(usage.get("reasoning_tokens") or 0),
            source=str(usage.get("source") or "empty"),
        )


class ConversationCommands:
    """Conversation 创建、归档、模型切换与永久删除。"""

    def __init__(
        self,
        conversations: ConversationReader,
        writer: ConversationWriter,
        experts: ConversationExperts,
        runtime: ConversationRuntime,
        providers: ProviderBindings,
        spools: ArtifactSpoolCleanup,
        locks: RuntimeLocks,
        write_worker: SQLiteWriteWorker | None = None,
    ):
        self.conversations = conversations
        self.writer = writer
        self.experts = experts
        self.runtime = runtime
        self.providers = providers
        self.spools = spools
        self.locks = locks
        self.write_worker = write_worker

    async def create(
        self,
        workspace_id: str | None,
        title: str,
        *,
        expert_owner_id: str | None = None,
    ) -> ConversationView:
        if expert_owner_id is None:
            return await run_sqlite_write(self.write_worker, lambda: self.writer.create(workspace_id, title))
        # 与 Expert 归档共用同一运行身份锁，避免归档检查与新建会话交错。
        async with self.locks.locked_runtimes({expert_owner_id}):
            return await run_sqlite_write(
                self.write_worker, lambda: self.writer.create(workspace_id, title, expert_owner_id=expert_owner_id)
            )

    def rename(self, conversation_id: str, title: str) -> ConversationView:
        return self.writer.rename(conversation_id, title)

    async def archive(self, conversation_id: str) -> ConversationView:
        expert = self.experts.effective_expert(conversation_id)
        async with self.locks.locked_runtimes({expert.id}):
            return await run_sqlite_write(self.write_worker, lambda: self.writer.archive(conversation_id))

    def unarchive(self, conversation_id: str) -> ConversationView:
        return self.writer.unarchive(conversation_id)

    async def update_model(
        self,
        conversation_id: str,
        provider_id: str | None,
        model: str | None,
        thinking: bool | None,
        reasoning_level: str | None,
        reasoning_level_set: bool,
    ) -> ConversationView:
        if provider_id is None or model is None:
            raise WorkbenchError("model_selection_required", "必须同时选择 Provider 和模型", 422)
        conversation = self.conversations.get(conversation_id)
        expert = self.experts.effective_expert(conversation_id)
        async with self.locks.locked_runtimes({expert.id}):
            self.providers.validate_binding(provider_id, model)
            next_level = (
                reasoning_level
                if reasoning_level_set
                else conversation.reasoning_level
                if conversation.provider_id == provider_id and conversation.model == model
                else None
            )
            self.providers.validate_reasoning_level(provider_id, model, next_level)
            return await run_sqlite_write(
                self.write_worker,
                lambda: self.writer.update_model(
                    conversation_id,
                    provider_id,
                    model,
                    thinking,
                    next_level,
                    reasoning_level_set,
                ),
            )

    async def attach_participant(
        self,
        conversation_id: str,
        workspace_expert_id: str,
    ) -> ConversationParticipantView:
        async with self.locks.locked_conversations({conversation_id}):
            return await run_sqlite_write(
                self.write_worker, lambda: self.writer.attach_participant(conversation_id, workspace_expert_id)
            )

    async def detach_participant(self, conversation_id: str, workspace_expert_id: str) -> None:
        async with self.locks.locked_conversations({conversation_id}):
            await run_sqlite_write(
                self.write_worker, lambda: self.writer.detach_participant(conversation_id, workspace_expert_id)
            )

    async def update_next_composition(
        self,
        conversation_id: str,
        primary_workspace_expert_id: str | None,
        participant_workspace_expert_ids: list[str],
    ) -> ConversationView:
        try:
            next_composition = normalize_next_composition(
                primary_workspace_expert_id,
                participant_workspace_expert_ids,
            )
        except ValueError as exc:
            raise WorkbenchError("next_composition_invalid", str(exc), 422) from exc
        async with self.locks.locked_conversations({conversation_id}):
            return await run_sqlite_write(
                self.write_worker, lambda: self.writer.update_next_composition(conversation_id, next_composition)
            )

    async def delete(self, conversation_id: str) -> None:
        expert = self.experts.effective_expert(conversation_id)
        async with self.locks.locked_runtimes({expert.id}):
            self.writer.ensure_deletable(conversation_id)
            # 先完成受管 spool 清理；失败时 checkpoint 与 DB 均保留供重试。
            self.spools.delete_conversation(conversation_id)
            await self.runtime.delete_conversation(expert, conversation_id)
            await run_sqlite_write(self.write_worker, lambda: self.writer.delete(conversation_id))
