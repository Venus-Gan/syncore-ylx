from __future__ import annotations

from typing import Protocol

from application.runs.ports import RuntimeProfileView
from application.views import ProfileView


class ProfileReader(Protocol):
    def list(self) -> list[ProfileView]: ...

    def get(self, profile_id: str) -> ProfileView: ...


class ProfileWriter(Protocol):
    def update(
        self,
        profile_id: str,
        name: str | None,
        prompt: str | None,
        provider_id: str | None,
        model: str | None,
        provider_id_set: bool,
        thinking: bool | None,
        thinking_set: bool,
        reasoning_level: str | None,
        reasoning_level_set: bool,
    ) -> ProfileView: ...


class ProfileRuntime(Protocol):
    async def reconfigure(self, profile: RuntimeProfileView) -> None: ...


class ProfileBindings(Protocol):
    def validate_binding(self, provider_id: str | None, model_id: str | None) -> None: ...

    def validate_reasoning_level(self, provider_id: str, model_id: str, level: str | None) -> None: ...
