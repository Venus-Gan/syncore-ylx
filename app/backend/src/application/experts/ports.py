from __future__ import annotations

from typing import Protocol

from application.views import ExpertView


class ExpertReader(Protocol):
    def list(self) -> list[ExpertView]: ...

    def get(self, expert_id: str) -> ExpertView: ...


class ExpertWriter(Protocol):
    def update(
        self,
        expert_id: str,
        name: str | None,
        prompt: str | None,
        provider_id: str | None,
        model: str | None,
        provider_id_set: bool,
        thinking: bool | None,
        thinking_set: bool,
        reasoning_level: str | None,
        reasoning_level_set: bool,
    ) -> ExpertView: ...


class ExpertRuntime(Protocol):
    async def reconfigure(self, expert_id: str) -> None: ...
