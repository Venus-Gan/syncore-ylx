from __future__ import annotations

from collections.abc import AsyncIterator

from domain.execution import ExecutionRequest, ProcessEvent, ProcessResult


class _Handle:
    def events(self) -> AsyncIterator[ProcessEvent]:
        async def _events():
            if False:
                yield ProcessEvent.started(sequence=1)

        return _events()

    async def wait(self) -> ProcessResult:
        return ProcessResult(exit_code=0, duration_seconds=0)

    async def cancel(self, *, grace_seconds: float) -> ProcessResult:
        return ProcessResult(exit_code=None, duration_seconds=0, cancelled=True)


class _Backend:
    async def start(self, request: ExecutionRequest) -> _Handle:
        return _Handle()

    async def close(self) -> None:
        pass


def test_execution_port_is_owned_by_application_and_satisfied_structurally():
    from application.runs.execution import ExecutionBackend, ExecutionHandle

    assert isinstance(_Backend(), ExecutionBackend)
    assert isinstance(_Handle(), ExecutionHandle)
