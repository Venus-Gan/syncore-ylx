from __future__ import annotations

from typing import Protocol

from application.runs.ports import RuntimeExpertView
from application.views import ConversationParticipantView, ConversationView, SnapshotView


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

    def participants(self, conversation_id: str) -> list[ConversationParticipantView]: ...


class ConversationWriter(Protocol):
    def create(
        self,
        workspace_id: str | None,
        title: str,
        *,
        expert_owner_id: str | None = None,
    ) -> ConversationView: ...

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

    def attach_participant(
        self,
        conversation_id: str,
        workspace_expert_id: str,
    ) -> ConversationParticipantView: ...

    def detach_participant(self, conversation_id: str, workspace_expert_id: str) -> None: ...

    def update_next_composition(
        self,
        conversation_id: str,
        next_composition: dict | None,
    ) -> ConversationView: ...

    def ensure_deletable(self, conversation_id: str) -> None: ...

    def delete(self, conversation_id: str) -> None: ...


class ConversationExperts(Protocol):
    def effective_expert(self, conversation_id: str) -> RuntimeExpertView: ...


class ConversationRuntime(Protocol):
    async def context_usage(self, expert: RuntimeExpertView, conversation_id: str) -> dict | None: ...

    async def delete_conversation(self, expert: RuntimeExpertView, conversation_id: str) -> None: ...
