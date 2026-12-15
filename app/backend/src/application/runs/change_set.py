"""Run 级 ChangeSet 生命周期的 application port；实现位于 composition。"""

from __future__ import annotations

from typing import Protocol

from domain.execution import ExecutionRequest


class ChangeSetRun(Protocol):
    """归并 Attempt 和核对 Artifact 所属会话所需的 Run 字段。"""

    @property
    def id(self) -> str: ...

    @property
    def conversation_id(self) -> str: ...


class ChangeSetLifecycle(Protocol):
    async def ensure_baseline(self, request: ExecutionRequest) -> None: ...

    async def mark_execution_started(self, request: ExecutionRequest) -> None: ...

    async def reconcile_outcome(self, run: ChangeSetRun, attempt_id: str, outcome: str) -> None: ...

    async def discard_baseline(self, request: ExecutionRequest) -> None: ...

    async def finalize_run(self, run: ChangeSetRun, attempt_id: str, outcome: str) -> None: ...

    async def close(self) -> None: ...
