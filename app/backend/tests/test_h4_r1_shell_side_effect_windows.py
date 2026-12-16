"""#20 Shell 放行事务、崩溃窗口与启动恢复回归。"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest
from test_h3_shell_approval_persistence import _context, _request, _store_run

from application.runs.journal import EventJournal
from composition.host_shell import HostShellError, HostShellExecutor
from execution.fake import FakeExecutionBackend, FakeExecutionScenario


class _ToolchainFakeBackend(FakeExecutionBackend):
    """Fake 执行后端；只补 Host 复核所需的冻结 ToolchainGrant 摘要。"""

    def __init__(self, scenario: FakeExecutionScenario, manifest_hash: str):
        super().__init__(scenario)
        self.toolchain_manifest_hash = manifest_hash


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
    context = _context(store, run, tool_call_id="tool-standing")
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
    store.record_shell_side_effect_accepted(_request(accepted_context), accepted_context)
    started = store.record_shell_side_effect_accepted(_request(started_context), started_context)
    store.start_shell_side_effect(started["id"], evidence_ref="tool.started")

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
        record = store.record_shell_side_effect_accepted(_request(context), context)
        store.start_shell_side_effect(record["id"], evidence_ref="tool.started")
        store.finish_shell_side_effect(
            record["id"],
            status="unknown",
            result_summary={"exit_code": None},
            unknown_reason="cancelled_without_exit_code",
            evidence_ref="tool.failed",
        )
    store.transition(run.id, "pending", "cancelled")

    rows = store.side_effects_for_run(run.id)
    store.settle_side_effect(rows[0]["id"], run_id=run.id, actor="reviewer", result="no_effect")
    with pytest.raises(Exception) as caught:
        store.retry_run(run.id)
    assert getattr(caught.value, "code", "") == "run_unknown_side_effects"

    store.settle_side_effect(rows[1]["id"], run_id=run.id, actor="reviewer", result="handled", note="已复原")
    run_record, _message = store.retry_run(run.id)
    assert run_record.status in {"pending", "running"}


def test_result_saved_but_graph_not_saved_is_not_replayed(tmp_path):
    store, run, _journal, host, _backend = _host(tmp_path)
    context = _context(store, run, tool_call_id="tool-saved")
    record = store.record_shell_side_effect_accepted(_request(context), context)
    store.start_shell_side_effect(record["id"], evidence_ref="tool.started")
    store.finish_shell_side_effect(
        record["id"],
        status="completed",
        result_summary={"exit_code": 0},
        unknown_reason=None,
        evidence_ref="tool.completed",
    )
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
    record = store.record_shell_side_effect_accepted(_request(context), context)
    store.start_shell_side_effect(record["id"], evidence_ref="tool.started")
    store.finish_shell_side_effect(
        record["id"],
        status="unknown",
        result_summary={"exit_code": None},
        unknown_reason="cancelled_without_exit_code",
        evidence_ref="tool.failed",
    )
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
    assert not any(e.type == "tool.completed" for e in store.durable_events(run.id, 0))
    assert not any(e["type"] == "tool.completed" for e in journal.buffers[run.id])
    assert store.interrupt_active_runs() == 1
    assert store.interrupt_active_runs() == 0
    assert store.side_effects_for_run(run.id)[0]["status"] == "unknown"
    assert sum(e.type == "execution.started" for e in store.durable_events(run.id, 0)) == 1


def test_legacy_unknown_call_survives_settling_shell_in_same_attempt(tmp_path):
    store, run, _, host, _ = _host(tmp_path)
    context = _context(store, run)
    store.append_event(run.id, "tool.started", {"tool_call_id": "old-write"}, attempt_id=context.attempt_id)
    record = store.record_shell_side_effect_accepted(_request(context), context)
    store.start_shell_side_effect(record["id"])
    store.interrupt_active_runs()
    store.settle_side_effect(record["id"], run_id=run.id, actor="reviewer", result="handled")
    assert store.attempt_unknown_side_effects(context.attempt_id)
    store.settle_unknown_side_effects(run.id, actor="reviewer", result="handled")
    assert not store.attempt_unknown_side_effects(context.attempt_id)


def test_invocation_must_be_real_active_and_owned_by_the_attempt(tmp_path):
    from domain.shell import ShellApprovalError

    store, run, _journal, host, _ = _host(tmp_path)
    context = _context(store, run)
    missing = replace(context, invocation_id=run.id)
    with pytest.raises(ShellApprovalError):
        store.validate_shell_context(missing)
    child = store.create_invocation(
        run_id=run.id,
        attempt_id=context.attempt_id,
        invocation_thread_id="child-thread",
        status="running",
    )
    child_context = replace(context, invocation_id=child.id)
    row = store.record_shell_side_effect_accepted(_request(child_context), child_context)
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
    row = store.record_shell_side_effect_accepted(_request(next_context), next_context)
    first, second = store.side_effects_for_run(run.id)
    assert row["id"] == second["id"] != first["id"]
    assert first["status"] == "completed" and second["status"] == "accepted"
