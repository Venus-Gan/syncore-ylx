"""#20 Shell 放行事务、崩溃窗口与启动恢复回归。"""

from __future__ import annotations

import asyncio
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from test_h3_shell_approval_persistence import _context, _request, _store_run

from application.runs.journal import EventJournal
from application.runs.record_execution import started_payload
from composition.host_shell import HostShellError, HostShellExecutor
from domain.side_effect import SideEffectSettlement
from execution.fake import FakeExecutionBackend, FakeExecutionScenario


class _ToolchainFakeBackend(FakeExecutionBackend):
    """Fake 执行后端；只补 Host 复核所需的冻结 ToolchainGrant 摘要。"""

    def __init__(self, scenario: FakeExecutionScenario, manifest_hash: str):
        super().__init__(scenario)
        self.toolchain_manifest_hash = manifest_hash


def _release_before_spawn(store, context, request=None):
    """通过生产放行事务布置提交后、进程启动前的崩溃窗口。"""
    request = request or _request(context)
    store.create_shell_approval(request, context)
    store.claim_shell_approval(request, context)
    journal = EventJournal(store, snapshot_provider=store.snapshot)
    host = HostShellExecutor(
        store, lambda grant: _ToolchainFakeBackend(FakeExecutionScenario(), grant.manifest_hash), journal
    )
    execution = host.build_execution_request(request, context)
    store.append_event(
        context.run_id,
        "tool.started",
        started_payload(execution),
        attempt_id=context.attempt_id,
        extra_append=lambda session: store.release_shell_side_effect(session, execution, request, context),
    )
    return execution


def _host(tmp_path: Path, scenario: FakeExecutionScenario | None = None):
    store, run, _grant = _store_run(tmp_path)
    journal = EventJournal(store, snapshot_provider=store.snapshot)
    host = HostShellExecutor(
        store,
        lambda frozen: _ToolchainFakeBackend(scenario or FakeExecutionScenario(), frozen.manifest_hash),
        journal,
    )
    return store, run, journal, host, scenario


@pytest.mark.asyncio
async def test_shell_release_accepts_same_canonical_workdir_after_request_resolution(tmp_path):
    store, run, _journal, host, _backend = _host(tmp_path, FakeExecutionScenario(stdout="ok"))
    context = _context(store, run, tool_call_id="tool-canonical-cwd")
    request = _request(context, command="printf ok")
    if sys.platform == "win32":
        # Windows resolve() 会把请求中的正斜杠规范化为反斜杠。
        workdir = context.scope.working_root.as_posix()
    else:
        alias = tmp_path / "workspace-alias"
        alias.symlink_to(context.scope.working_root, target_is_directory=True)
        workdir = str(alias)
    request = replace(request, workdir=workdir)

    approval = host.request_approval(request, context)
    host.approve(request, context)
    summary = await host.execute(request, context, expected_action_hash=approval["action_hash"])

    assert summary["exit_code"] == 0
    assert store.side_effects_for_run(run.id)[0]["status"] == "completed"


@pytest.mark.asyncio
async def test_release_commits_approval_consumption_ledger_and_started_placeholder_together(tmp_path):
    store, run, journal, host, _ = _host(tmp_path)
    context = _context(store, run, tool_call_id="tool-release")
    request = _request(context)
    approval = host.request_approval(request, context)
    host.approve(request, context)
    observations = []

    class Observer(_ToolchainFakeBackend):
        async def start(self, execution):
            observations.append(
                (
                    store.shell_approval(run.id, context.tool_call_id)["status"],
                    store.side_effects_for_run(run.id),
                    [event.type for event in store.durable_events(run.id, 0) if event.type.startswith("tool.")],
                    [event["type"] for event in journal.buffers[run.id]],
                )
            )
            return await super().start(execution)

    host.backend_factory = lambda grant: Observer(FakeExecutionScenario(exit_code=2), grant.manifest_hash)
    await host.execute(request, context, expected_action_hash=approval["action_hash"])
    [(status, [record], durable, published)] = observations
    assert status == "consumed"
    assert durable == published == ["tool.started"]
    assert record["status"] == "started"
    assert record["started_at"] and record["accepted_at"]
    assert record["run_id"] == run.id
    assert record["attempt_id"] == context.attempt_id
    assert record["tool_call_id"] == context.tool_call_id
    assert record["scope_kind"] == context.scope.kind
    assert record["scope_id"] == context.scope.id
    assert record["action_hash"] == approval["action_hash"]
    assert f"shell_approval:{approval['approval_id']}" in record["evidence_refs"]
    [finished] = store.side_effects_for_run(run.id)
    assert finished["status"] == "failed"
    assert finished["result_summary"]["exit_code"] == 2


@pytest.mark.asyncio
async def test_release_rolls_back_every_fact_when_started_event_is_rejected(tmp_path):
    from sqlalchemy.exc import IntegrityError

    store, run, journal, host, _ = _host(tmp_path)
    context = _context(store, run, tool_call_id="tool-rollback")
    request = _request(context)
    host.request_approval(request, context)
    host.approve(request, context)
    with store.engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TRIGGER reject_release BEFORE INSERT ON run_events WHEN NEW.type = 'tool.started' "
            "BEGIN SELECT RAISE(ABORT, 'reject_release'); END"
        )
    with pytest.raises(IntegrityError, match="reject_release"):
        await host.execute(request, context)
    assert store.shell_approval(run.id, context.tool_call_id)["status"] == "claimed"
    assert [row["status"] for row in store.side_effects_for_run(run.id)] == ["accepted"]
    assert not any(e.type == "tool.started" for e in store.durable_events(run.id, 0))
    assert not journal.buffers[run.id]


@pytest.mark.asyncio
async def test_standing_shell_release_spawns_only_after_commit_and_records_completed(tmp_path):
    store, run, journal, host, _backend = _host(tmp_path, FakeExecutionScenario(stdout="ok"))
    context = host.context_for_run(run.id, "tool-standing")
    request = _request(context, command="printf ok")
    request = type(request)(
        command=request.command,
        description=request.description,
        workdir=request.workdir,
        timeout_ms=request.timeout_ms,
    )

    summary = await host.execute(request, context)
    assert summary["exit_code"] == 0

    [record] = store.side_effects_for_run(run.id)
    [main] = store.invocations_for_run(run.id)
    assert main.invocation_thread_id == run.conversation_id
    assert record["invocation_id"] == main.id
    with pytest.raises(HostShellError, match="Invocation"):
        await host.execute(request, replace(context, main_thread_id=None, tool_call_id="anonymous"))
    assert record["status"] == "completed"
    assert record["result_summary"]["exit_code"] == 0
    assert record["ended_at"]
    kinds = [event.type for event in store.durable_events(run.id, 0)]
    # 启动占位在真实执行前只出现一次，且终态事件在其后。
    assert kinds.count("tool.started") == 1
    assert kinds.index("tool.started") < kinds.index("tool.completed")


@pytest.mark.asyncio
async def test_cancelled_shell_call_keeps_unknown_instead_of_completed(tmp_path):
    store, run, journal, host, _backend = _host(tmp_path, FakeExecutionScenario(delay_seconds=30))
    context = _context(store, run, tool_call_id="tool-cancel")
    base = _request(context, command="sleep 30")
    request = type(base)(
        command=base.command,
        description=base.description,
        workdir=base.workdir,
        timeout_ms=base.timeout_ms,
    )

    started = asyncio.Event()

    class WaitingBackend(_ToolchainFakeBackend):
        async def start(self, execution):
            handle = await super().start(execution)
            started.set()
            return handle

    host.backend_factory = lambda grant: WaitingBackend(FakeExecutionScenario(delay_seconds=30), grant.manifest_hash)
    task = asyncio.create_task(host.execute(request, context))
    await asyncio.wait_for(started.wait(), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    [record] = store.side_effects_for_run(run.id)
    # 取消不等于副作用已停止：无退出码时保留 unknown 且带稳定证据原因。
    assert record["status"] == "unknown"
    assert record["unknown_reason"] == "execution_cancelled"
    assert record["settlement"] is None
    assert store.attempt_unknown_side_effects(context.attempt_id) is True


def test_startup_recovery_marks_started_side_effects_unknown_and_keeps_accepted(tmp_path):
    store, run, _journal, host, _backend = _host(tmp_path)
    started_context = _context(store, run, tool_call_id="tool-started")
    accepted_context = _context(store, run, tool_call_id="tool-accepted")
    host.request_approval(_request(accepted_context), accepted_context)
    _release_before_spawn(store, started_context)

    assert store.interrupt_active_runs() == 1

    rows = {row["tool_call_id"]: row for row in store.side_effects_for_run(run.id)}
    assert rows["tool-started"]["status"] == "unknown"
    assert rows["tool-started"]["unknown_reason"] == "host_restart_without_result"
    # 已受理未放行保持 accepted：从未放行的调用不能被改写成未知外部效果。
    assert rows["tool-accepted"]["status"] == "accepted"
    assert store.attempt_unknown_side_effects(started_context.attempt_id) is True


def test_retry_is_blocked_until_every_unknown_call_is_reconciled(tmp_path):
    store, run, _journal, host, _backend = _host(tmp_path)
    first = _context(store, run, tool_call_id="tool-a")
    second = _context(store, run, tool_call_id="tool-b")
    for context in (first, second):
        _release_before_spawn(store, context)
    store.transition(run.id, "pending", "cancelled")

    rows = store.side_effects_for_run(run.id)
    store.settle_side_effect(rows[0]["id"], run_id=run.id, settlement=SideEffectSettlement("reviewer", "no_effect"))
    with pytest.raises(Exception) as caught:
        store.retry_run(run.id)
    assert getattr(caught.value, "code", "") == "run_unknown_side_effects"

    store.settle_side_effect(
        rows[1]["id"], run_id=run.id, settlement=SideEffectSettlement("reviewer", "handled", "已复原")
    )
    run_record, _message = store.retry_run(run.id)
    assert run_record.status in {"pending", "running"}


@pytest.mark.asyncio
async def test_result_saved_but_graph_not_saved_is_not_replayed(tmp_path):
    store, run, _journal, host, _backend = _host(tmp_path)
    context = _context(store, run, tool_call_id="tool-saved")
    request = _request(context)
    host.request_approval(request, context)
    host.approve(request, context)
    await host.execute(request, context)
    # 图未保存（Run 仍非终态）时启动恢复把 Attempt 结算为 interrupted。
    store.interrupt_active_runs()
    [after] = store.side_effects_for_run(run.id)
    # 结果已持久保存：保持 completed，不因图未保存而改写成未知或自动重放。
    assert after["status"] == "completed"
    assert store.attempt_unknown_side_effects(context.attempt_id) is False
    assert store.get_run(run.id).status == "interrupted"


def test_unknown_side_effect_settlement_requires_per_call_ids_when_rows_exist(tmp_path):
    from errors import ConflictError

    store, run, _journal, host, _backend = _host(tmp_path)
    context = _context(store, run, tool_call_id="tool-guard")
    _release_before_spawn(store, context)
    store.transition(run.id, "pending", "interrupted", unknown_side_effects=True)

    with pytest.raises(ConflictError) as caught:
        store.settle_unknown_side_effects(run.id, actor="reviewer", result="no_effect", note=None)
    assert caught.value.code == "run_side_effect_settlement_required"


@pytest.mark.asyncio
async def test_terminal_ledger_failure_rolls_back_event_and_never_replays(tmp_path):
    from sqlalchemy.exc import IntegrityError

    store, run, journal, host, _ = _host(tmp_path)
    context = _context(store, run)
    request = _request(context)
    host.request_approval(request, context)
    host.approve(request, context)
    with store.engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TRIGGER reject_result BEFORE UPDATE ON side_effects WHEN NEW.status = 'completed' "
            "BEGIN SELECT RAISE(ABORT, 'reject_result'); END"
        )
    with pytest.raises(IntegrityError, match="reject_result"):
        await host.execute(request, context)
    assert store.side_effects_for_run(run.id)[0]["status"] == "started"
    assert not any(e.type in {"execution.exited", "tool.completed"} for e in store.durable_events(run.id, 0))
    assert not any(e["type"] == "tool.completed" for e in journal.buffers[run.id])
    assert store.interrupt_active_runs() == 1
    assert store.interrupt_active_runs() == 0
    assert store.side_effects_for_run(run.id)[0]["status"] == "unknown"
    assert sum(e.type == "execution.started" for e in store.durable_events(run.id, 0)) == 1


def test_legacy_unknown_call_survives_settling_shell_in_same_attempt(tmp_path):
    store, run, _, host, _ = _host(tmp_path)
    context = _context(store, run)
    store.append_event(run.id, "tool.started", {"tool_call_id": "old-write"}, attempt_id=context.attempt_id)
    _release_before_spawn(store, context)
    [record] = store.side_effects_for_run(run.id)
    store.interrupt_active_runs()
    store.settle_side_effect(record["id"], run_id=run.id, settlement=SideEffectSettlement("reviewer", "handled"))
    assert store.attempt_unknown_side_effects(context.attempt_id)
    store.settle_unknown_side_effects(run.id, actor="reviewer", result="handled")
    assert not store.attempt_unknown_side_effects(context.attempt_id)


def test_invocation_must_be_real_active_and_owned_by_the_attempt(tmp_path):
    from domain.shell import ShellApprovalError

    store, run, _journal, host, _ = _host(tmp_path)
    context = _context(store, run)
    missing = replace(context, main_thread_id=None, invocation_id=run.id)
    with pytest.raises(ShellApprovalError):
        store.validate_shell_context(missing)
    child = store.create_invocation(
        run_id=run.id,
        attempt_id=context.attempt_id,
        invocation_thread_id="child-thread",
        status="running",
    )
    child_context = replace(context, main_thread_id=None, invocation_id=child.id)
    store.create_shell_approval(_request(child_context), child_context)
    [row] = store.side_effects_for_run(run.id)
    assert row["invocation_id"] == child.id
    store.update_invocation(child.id, status="succeeded", ended=True)
    with pytest.raises(ShellApprovalError):
        store.validate_shell_context(child_context)


@pytest.mark.asyncio
async def test_consumed_before_spawn_restarts_unknown_without_replay(tmp_path):
    store, run, journal, host, _ = _host(tmp_path)
    context = _context(store, run)
    request = _request(context)
    host.request_approval(request, context)
    host.approve(request, context)

    class CrashBeforeSpawn:
        async def ensure_baseline(self, execution):
            pass

        async def mark_execution_started(self, execution):
            raise RuntimeError("host stopped before spawn")

    host.change_sets = CrashBeforeSpawn()
    with pytest.raises(RuntimeError, match="before spawn"):
        await host.execute(request, context)
    assert store.shell_approval(run.id, context.tool_call_id)["status"] == "consumed"
    assert store.interrupt_active_runs() == 1
    assert store.side_effects_for_run(run.id)[0]["status"] == "unknown"
    with pytest.raises(HostShellError):
        await host.execute(request, context)
    assert not any(e.type == "execution.started" for e in store.durable_events(run.id, 0))


@pytest.mark.asyncio
async def test_retry_may_reuse_tool_call_id_but_never_previous_result(tmp_path):
    store, run, journal, host, _ = _host(tmp_path)
    context = _context(store, run)
    base = _request(context, command="true")
    request = type(base)(command="true", description="check", workdir=base.workdir, timeout_ms=base.timeout_ms)
    await host.execute(request, context)
    with pytest.raises(HostShellError):
        await host.execute(request, context)
    assert store.interrupt_active_runs() == 1
    assert store.side_effects_for_run(run.id)[0]["status"] == "completed"
    assert sum(e.type == "execution.started" for e in store.durable_events(run.id, 0)) == 1
    store.retry_run(run.id)
    next_context = _context(store, run, tool_call_id=context.tool_call_id)
    store.create_shell_approval(_request(next_context), next_context)
    first, second = store.side_effects_for_run(run.id)
    assert second["attempt_id"] == next_context.attempt_id
    assert second["id"] != first["id"]
    assert first["status"] == "completed" and second["status"] == "accepted"


def test_pending_shell_has_no_runtime_start_or_result():
    from runtime_events import ToolEventProjector

    projector = ToolEventProjector()
    call = {"id": "pending", "name": "shell", "args": '{"command":"echo hi"}'}
    assert projector.feed_chunk(call) == []
    assert projector.finish_result([{"tool_call_id": "pending", "name": "shell"}]) == []


def test_restart_ignores_legacy_start_projection_for_accepted_shell(tmp_path):
    store, run, _, host, _ = _host(tmp_path)
    context = host.context_for_run(run.id, "pending")
    host.request_approval(_request(context), context)
    store.append_event(run.id, "tool.started", {"tool_call_id": "pending"}, attempt_id=context.attempt_id)
    assert store.interrupt_active_runs() == 1
    assert store.side_effects_for_run(run.id)[0]["status"] == "accepted"
    assert not store.attempt_unknown_side_effects(context.attempt_id)
    assert store.retry_run(run.id)[0].status == "pending"


@pytest.mark.asyncio
@pytest.mark.parametrize(("code", "status"), [(0, "completed"), (7, "failed")])
async def test_restart_after_verified_exit_before_tool_event(tmp_path, code, status):
    from sqlalchemy.exc import IntegrityError

    store, run, _, host, _ = _host(tmp_path, FakeExecutionScenario(exit_code=code))
    context = host.context_for_run(run.id, "verified")
    request = _request(context)
    host.request_approval(request, context)
    host.approve(request, context)
    with store.engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TRIGGER reject_tool_result BEFORE INSERT ON run_events "
            "WHEN NEW.type IN ('tool.completed', 'tool.failed') BEGIN SELECT RAISE(ABORT, 'stop_after_exit'); END"
        )
    with pytest.raises(IntegrityError, match="stop_after_exit"):
        await host.execute(request, context)
    assert store.durable_events(run.id, 0)[-1].type == "execution.exited"
    assert store.interrupt_active_runs() == 1
    [row] = store.side_effects_for_run(run.id)
    assert row["status"] == status
    assert row["result_summary"]["exit_code"] == code
    assert not store.attempt_unknown_side_effects(context.attempt_id)


@pytest.mark.asyncio
async def test_caller_cancel_after_normal_exit_keeps_matched_result(tmp_path):
    from domain.execution import ProcessEvent, ProcessResult

    store, run, _, host, _ = _host(tmp_path)
    context = host.context_for_run(run.id, "finished-before-cancel")
    request = _request(context)
    host.request_approval(request, context)
    host.approve(request, context)
    waiting = asyncio.Event()

    class Finished(_ToolchainFakeBackend):
        async def start(self, execution):
            self.execution = execution
            return self

        async def events(self):
            ids = {"execution_id": self.execution.execution_id, "tool_call_id": context.tool_call_id}
            yield ProcessEvent(1, "started", **ids)
            yield ProcessEvent(2, "exited", exit_code=0, **ids)

        async def wait(self):
            waiting.set()
            await asyncio.Future()

        async def cancel(self, *, grace_seconds):
            return ProcessResult(0, 1)

    host.backend_factory = lambda grant: Finished(FakeExecutionScenario(), grant.manifest_hash)
    task = asyncio.create_task(host.execute(request, context))
    await asyncio.wait_for(waiting.wait(), timeout=3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert store.side_effects_for_run(run.id)[0]["status"] == "completed"
    assert store.durable_events(run.id, 0)[-1].type == "tool.completed"


@pytest.mark.asyncio
async def test_expired_claim_commits_only_expiry_without_release(tmp_path):
    from datetime import UTC, datetime, timedelta

    store, run, journal, host, _ = _host(tmp_path)
    context = host.context_for_run(run.id, "expired")
    request = _request(context)
    past = datetime(2000, 1, 1, tzinfo=UTC)
    host.request_approval(request, context, now=past)
    store.claim_shell_approval(request, context, now=past + timedelta(seconds=5))
    before = [event.seq for event in store.durable_events(run.id, 0)]
    with pytest.raises(HostShellError) as caught:
        await host.execute(request, context)
    assert caught.value.code == "shell_approval_expired"
    assert store.shell_approval(run.id, context.tool_call_id)["status"] == "expired"
    assert store.side_effects_for_run(run.id)[0]["status"] == "accepted"
    assert [event.seq for event in store.durable_events(run.id, 0)] == before
    assert not journal.buffers[run.id]
