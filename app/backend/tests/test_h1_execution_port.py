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

    async def close(self, *, grace_seconds: float = 0.1) -> None:
        pass


def test_execution_port_is_owned_by_application_and_satisfied_structurally():
    from application.runs.execution import ExecutionBackend, ExecutionHandle

    assert isinstance(_Backend(), ExecutionBackend)
    assert isinstance(_Handle(), ExecutionHandle)


async def test_close_forwards_zero_grace_to_active_fake(tmp_path):
    from test_h1_execution_fake import _request

    from application.runs.execution import ExecutionBackend
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    backend: ExecutionBackend = FakeExecutionBackend(FakeExecutionScenario(delay_seconds=5))
    handle = await backend.start(_request(tmp_path))
    assert (await anext(handle.events())).type == "started"
    await backend.close(grace_seconds=0.0)
    result = await handle.wait()
    assert result.cancelled and result.unknown_side_effects
    await backend.close()
