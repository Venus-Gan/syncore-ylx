"""ExecutionBackend/ExecutionHandle 的共享契约测试。

只通过 application port 与 domain 值对象观察行为，不读取 Fake 私有状态；H3 的真实
adapter 用同一 harness 传入自己的 backend/request 即可复用。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Literal

from application.runs.execution import ExecutionBackend
from domain.execution import ExecutionRequest, ProcessEvent, ProcessResult


@dataclass(frozen=True, slots=True)
class ExecutionContractExpectation:
    action: Literal["wait", "cancel"] = "wait"
    cancel_after: Literal["started", "stdout", "stderr"] = "started"
    expected_stdout_prefix: str | None = None
    expected_stderr_prefix: str | None = None
    exit_code: int | None = 0
    timed_out: bool = False
    cancelled: bool = False
    unknown_side_effects: bool = False
    output_truncated: bool = False
    output_limit_reached: bool = False
    output_limit_bytes: int | None = None
    spool_artifact: str | None = None
    truncated_streams: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class ExecutionContractObservation:
    events: tuple[ProcessEvent, ...]
    result: ProcessResult


async def _wait_until_event(
    events: list[ProcessEvent],
    event_signal: asyncio.Event,
    event_type: str,
    *,
    timeout_seconds: float = 2.0,
) -> None:
    async with asyncio.timeout(timeout_seconds):
        while not any(event.type == event_type for event in events):
            event_signal.clear()
            if any(event.type == event_type for event in events):
                break
            await event_signal.wait()


async def assert_execution_contract(
    backend: ExecutionBackend,
    request: ExecutionRequest,
    expectation: ExecutionContractExpectation,
) -> ExecutionContractObservation:
    handle = await backend.start(request)
    events: list[ProcessEvent] = []
    event_signal = asyncio.Event()

    async def collect_events() -> None:
        async for event in handle.events():
            events.append(event)
            event_signal.set()

    collector = asyncio.create_task(collect_events())
    if expectation.action == "cancel":
        await _wait_until_event(events, event_signal, expectation.cancel_after)
        result = await handle.cancel(grace_seconds=0.1)
    else:
        result = await handle.wait()
    await asyncio.wait_for(collector, timeout=2.0)

    assert events, "handle 必须产生事件"
    assert events[0].type == "started"
    assert [event.sequence for event in events] == list(range(1, len(events) + 1))
    assert events[-1].type == "exited"
    assert events[-1].exit_code == result.exit_code
    assert events[-1].timed_out is result.timed_out
    assert events[-1].cancelled is result.cancelled
    assert await handle.wait() is result
    assert await handle.cancel(grace_seconds=0.0) is result
    assert all(event.execution_id == request.execution_id for event in events)
    assert all(event.tool_call_id == request.tool_call_id for event in events)
    await backend.close(grace_seconds=0.0)
    await backend.close()
    try:
        await backend.start(request)
    except RuntimeError:
        pass
    else:
        raise AssertionError("关闭后的 ExecutionBackend 必须拒绝新执行")

    stdout_events = [event for event in events if event.type == "stdout"]
    stderr_events = [event for event in events if event.type == "stderr"]
    truncated_events = [event for event in events if event.type == "truncated"]
    artifact_events = [event for event in events if event.type == "artifact"]

    if expectation.expected_stdout_prefix is not None:
        assert stdout_events
        assert stdout_events[0].data.startswith(expectation.expected_stdout_prefix)
    if expectation.expected_stderr_prefix is not None:
        assert stderr_events
        assert stderr_events[0].data.startswith(expectation.expected_stderr_prefix)
    assert {event.data for event in truncated_events} == set(expectation.truncated_streams)
    if expectation.spool_artifact is not None:
        assert [event.artifact_id for event in artifact_events] == [expectation.spool_artifact]

    assert result.exit_code == expectation.exit_code
    assert result.timed_out is expectation.timed_out
    assert result.cancelled is expectation.cancelled
    assert result.unknown_side_effects is expectation.unknown_side_effects
    assert result.output_truncated is expectation.output_truncated
    assert result.output_limit_reached is expectation.output_limit_reached
    assert result.spool_artifact == expectation.spool_artifact
    assert result.duration_seconds >= 0
    if expectation.output_limit_bytes is not None:
        for event in (*stdout_events, *stderr_events):
            assert len(event.data.encode("utf-8")) <= expectation.output_limit_bytes
        assert len(result.output_preview.encode("utf-8")) <= expectation.output_limit_bytes
    return ExecutionContractObservation(events=tuple(events), result=result)
