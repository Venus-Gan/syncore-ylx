from __future__ import annotations

from pathlib import Path

import pytest

from domain.policy import ExecutionLimits, SandboxPolicy


def _policy(root: Path, *, limits: ExecutionLimits | None = None) -> SandboxPolicy:
    return SandboxPolicy(
        mode="workspace_write",
        readable_roots=(root,),
        writable_roots=(root,),
        network="disabled",
        env_allowlist=frozenset({"PATH"}),
        additional_toolchain_roots=(),
        limits=limits or ExecutionLimits(output_bytes=1024),
    )


def _request(tmp_path, *, limits: ExecutionLimits | None = None):
    from domain.execution import ExecutionRequest
    from domain.ownership import RuntimeScope

    root = tmp_path / "workspace"
    root.mkdir(exist_ok=True)
    home = tmp_path / "agent-home"
    home.mkdir(exist_ok=True)
    scope = RuntimeScope.workspace(
        workspace_id="ws-1",
        working_root=root,
        runtime_home=home,
        policy=_policy(root, limits=limits),
    )
    return ExecutionRequest(
        execution_id="exec-1",
        execution_snapshot_id="snapshot-1",
        scope=scope,
        command=("printf", "hello"),
        cwd=str(root),
        env={"PATH": "/usr/bin"},
        operation_id="op-1",
        run_id="run-1",
        attempt_id="attempt-1",
        tool_call_id="tool-call-1",
    )


async def test_fake_execution_backend_emits_ordered_output_and_settles_once(tmp_path):
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    scenario = FakeExecutionScenario(stdout="hello", stderr="warning", exit_code=0)
    backend = FakeExecutionBackend(scenario)
    handle = await backend.start(_request(tmp_path))

    events = [event async for event in handle.events()]
    result = await handle.wait()

    assert [event.type for event in events] == ["started", "stdout", "stderr", "exited"]
    assert [event.sequence for event in events] == [1, 2, 3, 4]
    assert events[1].data == "hello"
    assert events[2].data == "warning"
    assert events[3].exit_code == 0
    assert result.exit_code == 0
    assert result.duration_seconds >= 0
    assert result.timed_out is False
    assert result.cancelled is False
    assert result.unknown_side_effects is False
    assert "hello" in result.output_preview
    assert "warning" in result.output_preview
    assert await handle.wait() is result
    assert await handle.cancel(grace_seconds=1.0) is result
    assert backend.active_execution_count == 0


async def test_fake_execution_backend_cancels_running_process_and_releases_handle(tmp_path):
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    scenario = FakeExecutionScenario(stdout="tick", delay_seconds=30.0)
    backend = FakeExecutionBackend(scenario)
    handle = await backend.start(_request(tmp_path))
    events = handle.events()

    assert (await anext(events)).type == "started"
    assert (await anext(events)).data == "tick"

    result = await handle.cancel(grace_seconds=0.1)
    remaining = [event async for event in events]

    assert result.cancelled is True
    assert result.timed_out is False
    assert result.exit_code is None
    assert result.unknown_side_effects is False
    assert result.output_preview == "tick"
    assert [event.type for event in remaining] == ["exited"]
    assert remaining[0].cancelled is True
    assert await handle.wait() is result
    assert await handle.cancel(grace_seconds=0.1) is result
    assert backend.active_execution_count == 0


async def test_fake_execution_backend_times_out_from_scope_limits(tmp_path):
    from domain.policy import ExecutionLimits
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    scenario = FakeExecutionScenario(stdout="slow", delay_seconds=0.3)
    backend = FakeExecutionBackend(scenario)
    handle = await backend.start(_request(tmp_path, limits=ExecutionLimits(wall_seconds=0.01, output_bytes=1024)))
    events = handle.events()

    assert (await anext(events)).type == "started"
    assert (await anext(events)).type == "stdout"
    result = await handle.wait()
    remaining = [event async for event in events]

    assert result.timed_out is True
    assert result.cancelled is False
    assert result.exit_code is None
    assert result.unknown_side_effects is False
    assert [event.type for event in remaining] == ["exited"]
    assert remaining[0].timed_out is True
    assert backend.active_execution_count == 0


async def test_fake_execution_backend_marks_unconfirmed_cleanup_as_unknown(tmp_path):
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    scenario = FakeExecutionScenario(delay_seconds=30.0, reports_unknown_side_effects=True)
    backend = FakeExecutionBackend(scenario)
    handle = await backend.start(_request(tmp_path))
    events = handle.events()
    assert (await anext(events)).type == "started"

    result = await handle.cancel(grace_seconds=0.1)

    assert result.cancelled is True
    assert result.unknown_side_effects is True
    assert (await anext(events)).type == "exited"
    assert backend.active_execution_count == 0


async def test_fake_execution_backend_marks_forced_cancel_as_unknown(tmp_path):
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    scenario = FakeExecutionScenario(delay_seconds=30.0, ignores_cancel=True)
    backend = FakeExecutionBackend(scenario)
    handle = await backend.start(_request(tmp_path))
    events = handle.events()
    assert (await anext(events)).type == "started"

    result = await handle.cancel(grace_seconds=0.01)
    remaining = [event async for event in events]

    assert result.cancelled is True
    assert result.timed_out is False
    assert result.exit_code is None
    assert result.unknown_side_effects is True
    assert [event.type for event in remaining] == ["exited"]
    assert remaining[0].cancelled is True
    assert await handle.wait() is result
    assert backend.active_execution_count == 0


async def test_fake_execution_backend_bounds_output_and_reports_truncation(tmp_path):
    from domain.policy import ExecutionLimits
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    scenario = FakeExecutionScenario(
        stdout="A" * 100,
        stderr="B" * 100,
        exit_code=7,
        spool_artifact="fake-spool-1",
    )
    backend = FakeExecutionBackend(scenario)
    handle = await backend.start(_request(tmp_path, limits=ExecutionLimits(output_bytes=24)))

    events = [event async for event in handle.events()]
    result = await handle.wait()
    output_events = [event for event in events if event.type in {"stdout", "stderr"}]
    truncated = [event for event in events if event.type == "truncated"]
    artifacts = [event for event in events if event.type == "artifact"]

    assert result.exit_code == 7
    assert result.output_truncated is True
    assert len(result.output_preview.encode("utf-8")) <= 24
    assert result.spool_artifact == "fake-spool-1"
    assert all(len(event.data.encode("utf-8")) <= 24 for event in output_events)
    assert len(truncated) == 2
    assert {event.data for event in truncated} == {"stdout", "stderr"}
    assert [event.artifact_id for event in artifacts] == ["fake-spool-1"]
    assert events[-1].type == "exited"
    assert events[-1].exit_code == 7


@pytest.mark.parametrize(
    ("scenario_kwargs", "limits", "expectation"),
    [
        (
            {"stdout": "hello", "stderr": "warning", "exit_code": 0},
            None,
            {"expected_stdout_prefix": "hello", "expected_stderr_prefix": "warning"},
        ),
        (
            {"stdout": "tick", "delay_seconds": 30.0},
            None,
            {
                "action": "cancel",
                "cancel_after": "stdout",
                "expected_stdout_prefix": "tick",
                "exit_code": None,
                "cancelled": True,
            },
        ),
        (
            {"stdout": "slow", "delay_seconds": 0.3},
            {"wall_seconds": 0.01},
            {"expected_stdout_prefix": "slow", "exit_code": None, "timed_out": True},
        ),
        (
            {"delay_seconds": 30.0, "ignores_cancel": True, "reports_unknown_side_effects": True},
            None,
            {"action": "cancel", "exit_code": None, "cancelled": True, "unknown_side_effects": True},
        ),
        (
            {"stdout": "A" * 100, "stderr": "B" * 100, "exit_code": 7, "spool_artifact": "fake-spool-1"},
            {"output_bytes": 24},
            {
                "expected_stdout_prefix": "A",
                "expected_stderr_prefix": "B",
                "exit_code": 7,
                "output_truncated": True,
                "output_limit_bytes": 24,
                "spool_artifact": "fake-spool-1",
                "truncated_streams": frozenset({"stdout", "stderr"}),
            },
        ),
    ],
)
async def test_fake_execution_backend_satisfies_shared_port_contract(tmp_path, scenario_kwargs, limits, expectation):
    from execution_contract import ExecutionContractExpectation, assert_execution_contract

    from domain.policy import ExecutionLimits
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    backend = FakeExecutionBackend(FakeExecutionScenario(**scenario_kwargs))
    request = _request(tmp_path, limits=ExecutionLimits(**(limits or {})))
    observed = await assert_execution_contract(
        backend,
        request,
        ExecutionContractExpectation(**expectation),
    )

    assert observed.result.exit_code == expectation.get("exit_code", 0)
    assert backend.active_execution_count == 0
