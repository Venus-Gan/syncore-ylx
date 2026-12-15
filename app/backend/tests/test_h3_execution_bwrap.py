from __future__ import annotations

import logging
import platform
import shutil
from pathlib import Path

import pytest

from domain.execution import ExecutionRequest, ProcessEvent, ProcessIdentity
from domain.ownership import RuntimeScope
from domain.policy import ExecutionLimits, SandboxPolicy


def test_process_identity_rejects_invalid_fields_and_mismatched_events():
    from dataclasses import replace

    identity = ProcessIdentity("exec-1", 12, 12, 0, "boot", True)
    for invalid in (
        {"execution_id": " "},
        {"pid": 0},
        {"pid": True},
        {"pgid": -1},
        {"start_ticks": -1},
        {"start_ticks": 1.5},
        {"boot_id": ""},
        {"pidfd_available": 1},
    ):
        with pytest.raises(ValueError):
            replace(identity, **invalid)
    started = ProcessEvent.started(sequence=1, identity=identity)
    assert started.execution_id == identity.execution_id
    with pytest.raises(ValueError, match="execution_id"):
        replace(started, execution_id="exec-2")
    assert ProcessIdentity("exec-2", 22, None, None, None, False).boot_id is None


def _request(tmp_path: Path, *, command: str | tuple[str, ...] = ("/bin/sh", "-c", "printf hello")) -> ExecutionRequest:
    root = tmp_path / "workspace"
    root.mkdir(exist_ok=True)
    runtime_home = tmp_path / "runtime-home"
    runtime_home.mkdir(exist_ok=True)
    policy = SandboxPolicy(
        mode="workspace_write",
        readable_roots=(root,),
        writable_roots=(root,),
        network="disabled",
        env_allowlist=frozenset(),
        additional_toolchain_roots=(),
        limits=ExecutionLimits(wall_seconds=5.0, output_bytes=64 * 1024),
    )
    scope = RuntimeScope.workspace(
        workspace_id="ws-1",
        working_root=root,
        runtime_home=runtime_home,
        policy=policy,
    )
    return ExecutionRequest(
        execution_id="exec-1",
        execution_snapshot_id="snapshot-1",
        scope=scope,
        command=command,
        cwd=str(root),
        env={},
        operation_id="op-1",
        run_id="run-1",
        attempt_id="attempt-1",
        tool_call_id="tool-call-1",
    )


@pytest.mark.skipif(platform.system() != "Linux" or shutil.which("bwrap") is None, reason="需要 Linux bwrap")
async def test_bwrap_backend_executes_command_through_shared_execution_port(tmp_path):
    from execution.bwrap import BwrapExecutionBackend

    backend = BwrapExecutionBackend()
    handle = await backend.start(_request(tmp_path))

    events = [event async for event in handle.events()]
    result = await handle.wait()

    assert result.exit_code == 0
    assert result.output_preview == "hello"
    assert [event.type for event in events] == ["started", "stdout", "exited"]
    assert all(event.execution_id == "exec-1" for event in events)
    assert all(event.tool_call_id == "tool-call-1" for event in events)
    await backend.close()


@pytest.mark.skipif(platform.system() != "Linux" or shutil.which("bwrap") is None, reason="需要 Linux bwrap")
async def test_bwrap_backend_rejects_secret_env_before_launching(tmp_path, monkeypatch):
    from dataclasses import replace

    from execution.bwrap import BwrapExecutionBackend, SandboxExecutionError

    request = _request(tmp_path)
    scope = replace(
        request.scope,
        policy=replace(request.policy, env_allowlist=frozenset({"API_KEY"})),
    )
    request = replace(request, scope=scope, env={"API_KEY": "must-not-enter-jail"})

    async def forbidden_launch(*args, **kwargs):
        raise AssertionError("secret 准入失败前不得创建任何进程")

    monkeypatch.setattr("execution.bwrap.asyncio.create_subprocess_exec", forbidden_launch)
    with pytest.raises(SandboxExecutionError, match="敏感环境变量") as caught:
        await BwrapExecutionBackend().start(request)
    assert caught.value.code == "sandbox_unavailable"


@pytest.mark.skipif(platform.system() != "Linux" or shutil.which("bwrap") is None, reason="需要 Linux bwrap")
async def test_bwrap_masks_sensitive_files_and_host_environment(tmp_path, monkeypatch):
    from execution.bwrap import BwrapExecutionBackend

    request = _request(
        tmp_path,
        command=(
            "/bin/sh",
            "-c",
            "[ ! -s .env ] && [ ! -s .env.local ] && [ ! -e .octop/private ] "
            "&& [ ! -s nested/.env ] && [ ! -e nested/.ssh/id_rsa ] && [ ! -e SecretStore/fixture ] "
            "&& ! printenv HOST_SECRET && ! printenv HTTPS_PROXY",
        ),
    )
    root = request.scope.working_root
    (root / ".env").write_text("HOST_SECRET=from-dotenv", encoding="utf-8")
    (root / ".env.local").write_text("HOST_SECRET=from-dotenv-local", encoding="utf-8")
    (root / "SecretStore").mkdir()
    (root / "SecretStore" / "fixture").write_text("test-only", encoding="utf-8")
    (root / ".octop").mkdir()
    (root / ".octop" / "private").write_text("runtime-private", encoding="utf-8")
    (root / "nested" / ".ssh").mkdir(parents=True)
    (root / "nested" / ".env").write_text("HOST_SECRET=nested-dotenv", encoding="utf-8")
    (root / "nested" / ".ssh" / "id_rsa").write_text("private-key", encoding="utf-8")
    monkeypatch.setenv("HOST_SECRET", "host-value")
    monkeypatch.setenv("HTTPS_PROXY", "http://user:password@proxy.invalid")

    backend = BwrapExecutionBackend()
    handle = await backend.start(request)
    result = await handle.wait()
    await backend.close()

    assert result.exit_code == 0, result.output_preview
    assert "host-value" not in result.output_preview
    assert "from-dotenv" not in result.output_preview


@pytest.mark.skipif(platform.system() != "Linux" or shutil.which("bwrap") is None, reason="需要 Linux bwrap")
async def test_bwrap_reuses_s1_contract_for_bounded_output(tmp_path):
    from dataclasses import replace

    from execution_contract import ExecutionContractExpectation, assert_execution_contract

    from execution.bwrap import BwrapExecutionBackend

    request = _request(
        tmp_path,
        command=("/bin/sh", "-c", "printf %100s | tr ' ' A; printf %100s | tr ' ' B >&2"),
    )
    scope = replace(
        request.scope,
        policy=replace(request.policy, limits=replace(request.policy.limits, output_bytes=24)),
    )
    request = replace(request, scope=scope)
    observation = await assert_execution_contract(
        BwrapExecutionBackend(),
        request,
        ExecutionContractExpectation(
            exit_code=0,
            output_truncated=True,
            output_limit_bytes=24,
            truncated_streams=frozenset({"stdout", "stderr"}),
        ),
    )
    assert observation.result.stdout_omitted_bytes > 0
    assert observation.result.stderr_omitted_bytes > 0


@pytest.mark.skipif(platform.system() != "Linux" or shutil.which("bwrap") is None, reason="需要 Linux bwrap")
async def test_bwrap_reuses_s1_contract_for_cancel_and_close(tmp_path):
    from execution_contract import ExecutionContractExpectation, assert_execution_contract

    from execution.bwrap import BwrapExecutionBackend

    request = _request(tmp_path, command=("/bin/sh", "-c", "printf tick; sleep 30"))
    observation = await assert_execution_contract(
        BwrapExecutionBackend(),
        request,
        ExecutionContractExpectation(
            action="cancel",
            cancel_after="stdout",
            expected_stdout_prefix="tick",
            exit_code=None,
            cancelled=True,
        ),
    )
    assert observation.result.unknown_side_effects is False


@pytest.mark.skipif(platform.system() != "Linux" or shutil.which("bwrap") is None, reason="需要 Linux bwrap")
async def test_bwrap_reuses_s1_contract_for_timeout_and_output_terminate(tmp_path):
    from dataclasses import replace

    from execution_contract import ExecutionContractExpectation, assert_execution_contract

    from domain.execution import OutputPolicy
    from execution.bwrap import BwrapExecutionBackend

    request = _request(tmp_path, command=("sleep", "5"))
    scope = replace(
        request.scope,
        policy=replace(request.policy, limits=replace(request.policy.limits, wall_seconds=0.05)),
    )
    await assert_execution_contract(
        BwrapExecutionBackend(),
        replace(request, scope=scope),
        ExecutionContractExpectation(exit_code=None, timed_out=True),
    )

    request = _request(
        tmp_path,
        command=("/bin/sh", "-c", "printf %100s | tr ' ' A; sleep 5"),
    )
    policy = OutputPolicy(
        preview_bytes_per_stream=16,
        preview_bytes_total=16,
        spool_bytes_per_stream=8,
        spool_bytes_total_per_attempt=16,
        on_spool_limit="terminate",
    )
    observation = await assert_execution_contract(
        BwrapExecutionBackend(output_policy=policy),
        request,
        ExecutionContractExpectation(
            exit_code=None,
            cancelled=True,
            output_truncated=True,
            output_limit_reached=True,
            output_limit_bytes=16,
            truncated_streams=frozenset({"stdout"}),
        ),
    )
    assert observation.result.stdout_spool.observed_bytes >= 100


@pytest.mark.skipif(platform.system() != "Linux" or shutil.which("bwrap") is None, reason="需要 Linux bwrap")
async def test_bwrap_logs_lifecycle_with_correlation_and_no_sensitive_payload(tmp_path, caplog, monkeypatch):
    from dataclasses import replace

    from execution.bwrap import BwrapExecutionBackend

    logger = logging.getLogger("syncore.workbench.execution")
    monkeypatch.setattr(logger, "handlers", [caplog.handler])
    monkeypatch.setattr(logger, "propagate", False)
    caplog.set_level("INFO", logger=logger.name)
    normal = BwrapExecutionBackend()
    handle = await normal.start(_request(tmp_path, command=("printf", "finished")))
    await handle.wait()
    await normal.close()

    failed = BwrapExecutionBackend()
    handle = await failed.start(_request(tmp_path, command=("/bin/sh", "-c", "exit 7")))
    await handle.wait()
    await failed.close()

    cancelled = BwrapExecutionBackend()
    handle = await cancelled.start(_request(tmp_path, command=("sleep", "5")))
    await handle.cancel(grace_seconds=0.1)
    await cancelled.close()

    request = _request(tmp_path, command=("sleep", "5"))
    scope = replace(
        request.scope,
        policy=replace(request.policy, limits=replace(request.policy.limits, wall_seconds=0.05)),
    )
    timed_out = BwrapExecutionBackend()
    handle = await timed_out.start(replace(request, scope=scope))
    await handle.wait()
    await timed_out.close()

    messages = [record.getMessage() for record in caplog.records]
    assert "execution.bwrap.completed" in messages
    assert "execution.bwrap.failed" in messages
    assert "execution.bwrap.cancelled" in messages
    assert "execution.bwrap.timed_out" in messages
    for record in caplog.records:
        assert record.operation_id == "op-1"
        assert record.run_id == "run-1"
        assert record.attempt_id == "attempt-1"
        assert record.context["execution_id"] == "exec-1"
        assert record.context["tool_call_id"] == "tool-call-1"
    assert "finished" not in caplog.text
