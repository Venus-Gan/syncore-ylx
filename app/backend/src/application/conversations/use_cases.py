from __future__ import annotations

from application.conversations.ports import (
    ConversationProfiles,
    ConversationReader,
    ConversationRuntime,
    ConversationWriter,
    ProviderBindings,
)
from application.ports import ProfileLocks
from application.views import ContextUsageView, ConversationView, SnapshotView
from errors import WorkbenchError


class ConversationQueries:
    """Conversation 列表、快照与上下文占用读取。"""

    def __init__(
        self,
        conversations: ConversationReader,
        profiles: ConversationProfiles,
        runtime: ConversationRuntime,
    ):
        self.conversations = conversations
        self.profiles = profiles
        self.runtime = runtime

    def list(
        self,
        workspace_id: str | None = None,
        expert_owner_id: str | None = None,
        archived: bool = False,
    ) -> list[ConversationView]:
        return self.conversations.list(workspace_id, expert_owner_id, archived=archived)

    def snapshot(self, conversation_id: str) -> SnapshotView:
        return self.conversations.snapshot(conversation_id)

    async def context_usage(self, conversation_id: str) -> ContextUsageView:
        profile = self.profiles.effective_profile(conversation_id)
        try:
            usage = await self.runtime.context_usage(profile, conversation_id)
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
        profiles: ConversationProfiles,
        runtime: ConversationRuntime,
        providers: ProviderBindings,
        locks: ProfileLocks,
    ):
        self.conversations = conversations
        self.writer = writer
        self.profiles = profiles
        self.runtime = runtime
        self.providers = providers
        self.locks = locks

    def create(self, workspace_id: str | None, title: str) -> ConversationView:
        return self.writer.create(workspace_id, title)

    def rename(self, conversation_id: str, title: str) -> ConversationView:
        return self.writer.rename(conversation_id, title)

    async def archive(self, conversation_id: str) -> ConversationView:
        profile = self.profiles.effective_profile(conversation_id)
        async with self.locks.locked_profiles({profile.id}):
            return self.writer.archive(conversation_id)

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
        profile = self.profiles.effective_profile(conversation_id)
        async with self.locks.locked_profiles({profile.id}):
            self.providers.validate_binding(provider_id, model)
            next_level = (
                reasoning_level
                if reasoning_level_set
                else conversation.reasoning_level
                if conversation.provider_id == provider_id and conversation.model == model
                else None
            )
            self.providers.validate_reasoning_level(provider_id, model, next_level)
            return self.writer.update_model(
                conversation_id,
                provider_id,
                model,
                thinking,
                next_level,
                reasoning_level_set,
            )

    async def delete(self, conversation_id: str) -> None:
        profile = self.profiles.effective_profile(conversation_id)
        async with self.locks.locked_profiles({profile.id}):
            self.writer.ensure_deletable(conversation_id)
            await self.runtime.delete_conversation(profile, conversation_id)
            self.writer.delete(conversation_id)
