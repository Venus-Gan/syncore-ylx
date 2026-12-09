from __future__ import annotations

from typing import Protocol

from application.runs.ports import RuntimeProfileView
from application.views import ConversationView, SnapshotView


class ConversationReader(Protocol):
    def list(
        self,
        workspace_id: str | None = None,
        expert_owner_id: str | None = None,
        *,
        archived: bool = False,
    ) -> list[ConversationView]: ...

    def get(self, conversation_id: str) -> ConversationView: ...

    def snapshot(self, conversation_id: str) -> SnapshotView: ...


class ConversationWriter(Protocol):
    def create(self, workspace_id: str | None, title: str) -> ConversationView: ...

    def rename(self, conversation_id: str, title: str) -> ConversationView: ...

    def archive(self, conversation_id: str) -> ConversationView: ...

    def unarchive(self, conversation_id: str) -> ConversationView: ...

    def update_model(
        self,
        conversation_id: str,
        provider_id: str,
        model: str,
        thinking: bool | None,
        reasoning_level: str | None,
        reasoning_level_set: bool,
    ) -> ConversationView: ...

    def ensure_deletable(self, conversation_id: str) -> None: ...

    def delete(self, conversation_id: str) -> None: ...


class ConversationProfiles(Protocol):
    def effective_profile(self, conversation_id: str) -> RuntimeProfileView: ...


class ConversationRuntime(Protocol):
    async def context_usage(self, profile: RuntimeProfileView, conversation_id: str) -> dict | None: ...

    async def delete_conversation(self, profile: RuntimeProfileView, conversation_id: str) -> None: ...


class ProviderBindings(Protocol):
    def validate_binding(self, provider_id: str | None, model_id: str | None) -> None: ...

    def validate_reasoning_level(self, provider_id: str, model_id: str, level: str | None) -> None: ...
