from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Protocol

from runtime_request import RuntimeRequest


class RuntimeAdapter(Protocol):
    async def prepare_request(self, profile) -> RuntimeRequest: ...

    def request_from_run(self, run, profile) -> RuntimeRequest: ...

    async def stream(
        self,
        profile,
        conversation_id: str,
        run_id: str,
        message: str | None,
        resume_decision: str | None,
    ) -> AsyncIterator[dict[str, Any]]: ...

    def cancel(self, profile, conversation_id: str) -> None: ...

    async def delete_conversation(self, profile, conversation_id: str) -> None: ...

    async def reconfigure(self, profile) -> None: ...

    async def invalidate_profiles(self, profile_ids: set[str]) -> None: ...

    async def close_profile(self, profile_id: str) -> None: ...

    async def close(self) -> None: ...
