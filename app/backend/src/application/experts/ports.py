from __future__ import annotations

from typing import Protocol

from application.views import ExpertView


class ExpertReader(Protocol):
    def list(self) -> list[ExpertView]: ...

    def get(self, expert_id: str) -> ExpertView: ...


class ExpertWriter(Protocol):
    def create(
        self,
        *,
        name: str,
        description: str | None,
        prompt: str,
        provider_id: str | None,
        model: str,
        thinking: bool | None,
        reasoning_level: str | None,
        source_workspace_id: str | None,
    ) -> ExpertView: ...

    def update(
        self,
        expert_id: str,
        name: str | None,
        description: str | None,
        description_set: bool,
        prompt: str | None,
        provider_id: str | None,
        model: str | None,
        provider_id_set: bool,
        thinking: bool | None,
        thinking_set: bool,
        reasoning_level: str | None,
        reasoning_level_set: bool,
    ) -> ExpertView: ...

    def archive(self, expert_id: str) -> ExpertView: ...

    def unarchive(self, expert_id: str) -> ExpertView: ...

    def delete(self, expert_id: str, *, confirm: bool) -> None: ...


class ExpertRuntime(Protocol):
    async def reconfigure(self, expert_id: str) -> None: ...

    async def close_runtime(self, expert_id: str) -> None: ...
