"""#21 文件审批、Invocation 身份与恢复证据。"""

import asyncio

import pytest
from conftest import create_test_app
from test_g2a_security_hitl import approval_event
from test_h3_shell_approval_persistence import _context, _request, _store_run
from test_h4_r1_shell_side_effect_windows import _release_before_spawn

from application.runs.journal import EventJournal
from application.runs.ports import file_release
from domain.side_effect import FileRelease, SideEffectError, SideEffectSettlement, file_arguments_hash
from errors import WorkbenchError
from runtime_fake import FakeRuntime


def _release(store, run, call_id="hitl-1", tool="write_file", args=None, interrupt="hitl-1"):
    args = args or {"file_path": "/notes.txt", "content": "approved body"}
    return store.append_event(
        run.id,
        "tool.started",
        {"name": tool, "tool_call_id": call_id, "status": "started"},
        attempt_id=store.current_attempt_id(run.id),
        extra_append=FileRelease(interrupt, file_arguments_hash(args)),
    )


@pytest.mark.asyncio
async def test_file_release_and_result_share_the_main_invocation(tmp_path):
    store, run, _ = _store_run(tmp_path)
    attempt = store.current_attempt_id(run.id)
    store.transition(run.id, "pending", "running")
    approval = store.create_pending_approval(run, approval_event(), attempt_id=attempt)
    [accepted] = store.side_effects_for_run(run.id)
    [main] = store.invocations_for_run(run.id)
    assert main.invocation_thread_id == run.conversation_id
    assert main.parent_invocation_id is None
    assert accepted["invocation_id"] == main.id
    assert accepted["status"] == "accepted"
    assert accepted["action_hash"] == approval["action_hash"]
    assert "approved body" not in str(accepted)
    store.claim_approval(run.id, "approve")
    assert store.side_effects_for_run(run.id) == [accepted]
    store.transition(run.id, "waiting_for_approval", "running")
    with pytest.raises(WorkbenchError) as changed:
        _release(store, run, args={"file_path": "/notes.txt", "content": "different"})
    assert changed.value.code == "approval_target_mismatch"
    _release(store, run)
    [started] = store.side_effects_for_run(run.id)
    assert started["status"] == "started"
    [released] = [event for event in store.durable_events(run.id, 0) if event.type == "tool.started"]
    assert released.type == "tool.started" and released.attempt_id == attempt
    assert released.payload["tool_call_id"] == accepted["tool_call_id"]
    journal = EventJournal(store, snapshot_provider=store.snapshot)
    payload = {"name": "write_file", "tool_call_id": "hitl-1"}
    await journal.emit(
        run,
        "tool.completed",
        payload,
        attempt_id=attempt,
        extra_append=store.file_side_effect_finisher(run.id, attempt, "tool.completed", payload),
    )
    [completed] = store.side_effects_for_run(run.id)
    assert completed["status"] == "completed"
    assert completed["id"] == started["id"] == accepted["id"]


@pytest.mark.parametrize(
    "tool, result, expected",
    [
        ("edit_file", "tool.failed", "failed"),
        ("delete", "tool.completed", "completed"),
        ("write_file", None, "unknown"),
        ("delete", "cancel", "unknown"),
    ],
)
async def test_file_result_or_missing_evidence_through_coordinator(settings, tool, result, expected):
    entered = asyncio.Event()

    class FileRuntime(FakeRuntime):
        async def stream(self, expert, conversation_id, run_id, message, resume_decision):
            if not resume_decision:
                event = approval_event(tool)
                event["internal"]["request"]["action_requests"][0]["tool_call_id"] = "file-call"
                yield event
                return
            release = file_release.get()
            await release(
                conversation_id,
                {"name": tool, "tool_call_id": "file-call", "status": "started"},
                file_arguments_hash({"file_path": "/notes.txt", "content": "approved body"}),
            )
            entered.set()
            if result == "cancel":
                await asyncio.Event().wait()
            elif result:
                yield {"type": result, "payload": {"name": tool, "tool_call_id": "file-call"}}

    app = create_test_app(settings, runtime=FileRuntime(settings))
    async with app.router.lifespan_context(app):
        store, coordinator = app.state.store, app.state.coordinator
        run, _ = await coordinator.admit_run(store.list_conversations()[0].id, "file-result-123456", "test")
        coordinator.start_run(run.id, "test")
        await asyncio.wait_for(coordinator.tasks[run.id], 5)
        [accepted] = store.side_effects_for_run(run.id)
        assert accepted["status"] == "accepted" and accepted["tool_call_id"] == "file-call"
        await coordinator.approve(run.id, "approve")
        await asyncio.wait_for(entered.wait(), 5)
        if result == "cancel":
            await coordinator.cancel(run.id)
        await asyncio.gather(*list(coordinator.tasks.values()))
        [effect] = store.side_effects_for_run(run.id)
        assert effect["status"] == expected and effect["started_at"]
        if expected == "unknown":
            assert store.get_run(run.id).status == "interrupted"
            assert store.attempt_unknown_side_effects(effect["attempt_id"])
            store.settle_side_effect(effect["id"], run_id=run.id, settlement=SideEffectSettlement("user", "handled"))
            assert not store.attempt_unknown_side_effects(effect["attempt_id"])


@pytest.mark.parametrize("incomplete", [False, True, "exception"])
async def test_missing_ordinary_tool_keeps_legacy_unknown_flag(settings, incomplete):
    class MissingRuntime(FakeRuntime):
        async def stream(self, *args):
            payload = {"name": "read_file", "tool_call_id": "read"}
            yield {"type": "tool.started", "payload": payload}
            if incomplete == "exception":
                raise RuntimeError("stream broke")
            if incomplete:
                yield {"type": "tool.failed", "payload": {**payload, "error_code": "tool_incomplete"}}

    app = create_test_app(settings, runtime=MissingRuntime(settings))
    async with app.router.lifespan_context(app):
        store, coordinator = app.state.store, app.state.coordinator
        run, _ = await coordinator.admit_run(store.list_conversations()[0].id, "ordinary-missing-123456", "test")
        coordinator.start_run(run.id, "test")
        await asyncio.wait_for(coordinator.tasks[run.id], 5)
        [attempt] = store.attempts_for_run(run.id)
        assert attempt.status == ("failed" if incomplete else "interrupted")
        assert attempt.unknown_side_effects
        assert store.durable_events(run.id, 0)[-1].payload["unknown_side_effects"] is True
        assert store.side_effects_for_run(run.id) == []
        with pytest.raises(WorkbenchError) as exc:
            store.retry_run(run.id)
        assert exc.value.code == "run_unknown_side_effects"


async def test_late_evidence_is_idempotent_and_cannot_settle_or_retarget_retry(tmp_path):
    store, run, _ = _store_run(tmp_path)
    old = store.current_attempt_id(run.id)
    store.create_pending_approval(run, approval_event(), attempt_id=old)
    store.claim_approval(run.id, "approve")
    store.transition(run.id, "waiting_for_approval", "running")
    _release(store, run)
    assert store.interrupt_active_runs() == 1
    [unknown] = store.side_effects_for_run(run.id)
    assert unknown["status"] == "unknown"
    assert store.approval_for_interrupt(run.id, "hitl-1").status == "cancelled"
    decision = SideEffectSettlement("user", "handled")
    settled = store.settle_side_effect(unknown["id"], run_id=run.id, settlement=decision)
    store.retry_run(run.id)
    current = store.current_attempt_id(run.id)
    # 新 Attempt 可以复用调用 ID，但普通审批不能重放已处理的原动作。
    next_args = {"file_path": "/next.txt", "content": "new body"}
    event = approval_event(args=next_args, action_id="next")
    event["internal"]["request"]["action_requests"][0]["tool_call_id"] = "hitl-1"
    store.create_pending_approval(store.get_run(run.id), event, attempt_id=current)
    with pytest.raises(WorkbenchError):
        store.claim_approval(run.id, "approve", expected_interrupt_id="hitl-1")
    store.claim_approval(run.id, "approve", expected_interrupt_id="next")
    store.transition(run.id, "waiting_for_approval", "running")
    _release(store, run, interrupt="next", args=next_args)
    journal = EventJournal(store, snapshot_provider=store.snapshot)
    seq = store.get_run(run.id).seq

    async def late(kind):
        payload = {"name": "write_file", "tool_call_id": "hitl-1", "duration_ms": 14}
        await journal.emit(
            run, kind, payload, attempt_id=old, extra_append=store.file_side_effect_finisher(run.id, old, kind, payload)
        )

    await late("tool.completed")
    history, active = store.side_effects_for_run(run.id)
    assert history["status"] == "unknown" and history["ended_at"] == unknown["ended_at"]
    assert history["settlement"] == settled["settlement"]
    assert history["result_summary"]["duration_ms"] == 14
    assert "tool.completed:hitl-1" in history["evidence_refs"]
    assert active["attempt_id"] == current and active["status"] == "started"
    await late("tool.completed")
    with pytest.raises(SideEffectError):
        await late("tool.failed")
    with pytest.raises((SideEffectError, WorkbenchError)):
        store.settle_side_effect(unknown["id"], run_id=run.id, settlement=decision)
    assert store.side_effects_for_run(run.id) == [history, active]
    assert [a.id for a in store.attempts_for_run(run.id)] == [old, current]
    assert store.get_run(run.id).seq == seq and not journal.buffers[run.id]


def test_one_approval_covers_each_file_call_and_settles_independently(tmp_path):
    store, run, _ = _store_run(tmp_path)
    event = approval_event()
    actions = event["internal"]["request"]["action_requests"]
    actions[0]["tool_call_id"] = "write-A"
    actions.append({"name": "delete", "tool_call_id": "delete-B", "args": {"file_path": "/old"}})
    store.create_pending_approval(run, event)
    store.claim_approval(run.id, "approve")
    store.transition(run.id, "waiting_for_approval", "running")
    _release(store, run, "write-A")
    assert [r["status"] for r in store.side_effects_for_run(run.id)] == ["started", "accepted"]
    _release(store, run, "delete-B", "delete", {"file_path": "/old"})
    first, second = store.side_effects_for_run(run.id)
    assert (first["tool"], second["tool"]) == ("write_file", "delete")
    assert first["status"] == second["status"] == "started"
    assert store.interrupt_active_runs() == 1
    for row, pending in [(first, True), (second, False)]:
        store.settle_side_effect(row["id"], run_id=run.id, settlement=SideEffectSettlement("user", "handled"))
        assert store.attempt_unknown_side_effects(first["attempt_id"]) is pending


def test_restart_isolates_unclosed_child_from_the_new_attempt(tmp_path):
    store, run, _ = _store_run(tmp_path)
    store.transition(run.id, "pending", "running")
    old = store.current_attempt_id(run.id)
    child = store.create_invocation(
        run_id=run.id,
        attempt_id=old,
        main_thread_id=run.conversation_id,
        invocation_thread_id="child",
        status="running",
    )
    store.transition(run.id, "running", "cancelled")
    store.retry_run(run.id)
    store.transition(run.id, "pending", "running")
    current = store.current_attempt_id(run.id)
    with pytest.raises(WorkbenchError):
        store.create_invocation(
            run_id=run.id,
            attempt_id=current,
            parent_invocation_id=child.parent_invocation_id,
            invocation_thread_id="wrong-parent",
        )
    assert store.interrupt_active_runs() == 1
    main, recovered, new_main = store.invocations_for_run(run.id)
    assert recovered.parent_invocation_id == main.id and recovered.status == "interrupted"
    assert main.status == "cancelled" and new_main.status == "interrupted"
    assert new_main.attempt_id == current and new_main.id != main.id
    assert not store.attempt_unknown_side_effects(current)
    assert store.attempt_unknown_side_effects(old)
    assert store.interrupt_active_runs() == 0


@pytest.mark.parametrize("legacy", [False, True])
async def test_delayed_claimed_resume_cannot_run_inside_retry(tmp_path, settings, legacy):
    from coordinator import RunCoordinator

    store, run, _ = _store_run(tmp_path)
    store.create_pending_approval(run, approval_event())
    store.claim_approval(run.id, "approve")
    resume = store.claimed_resume(run.id)
    store.transition(run.id, "waiting_for_approval", "running")
    _release(store, run)
    store.interrupt_active_runs()
    [row] = store.side_effects_for_run(run.id)
    store.settle_side_effect(row["id"], run_id=run.id, settlement=SideEffectSettlement("user", "handled"))
    store.retry_run(run.id)
    coordinator = RunCoordinator(store, FakeRuntime(settings))
    try:
        coordinator.start_run(run.id, None, "approve" if legacy else resume)
        await asyncio.wait_for(coordinator.tasks[run.id], 5)
        assert store.get_run(run.id).status == "pending"
        assert len(store.invocations_for_run(run.id)) == 1
        assert len(store.attempts_for_run(run.id)) == 2
    finally:
        await coordinator.close()


async def test_file_event_rejection_rolls_back_ledger_and_publication(tmp_path):
    from sqlalchemy.exc import IntegrityError

    store, run, _ = _store_run(tmp_path)
    attempt = store.current_attempt_id(run.id)
    store.create_pending_approval(run, approval_event())
    store.claim_approval(run.id, "approve")
    store.transition(run.id, "waiting_for_approval", "running")
    _release(store, run)
    with store.engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TRIGGER reject_result BEFORE INSERT ON run_events WHEN NEW.type = 'tool.completed' "
            "BEGIN SELECT RAISE(ABORT, 'reject_result'); END"
        )
    journal = EventJournal(store, snapshot_provider=store.snapshot)
    payload = {"name": "write_file", "tool_call_id": "hitl-1"}
    with pytest.raises(IntegrityError, match="reject_result"):
        await journal.emit(
            run,
            "tool.completed",
            payload,
            attempt_id=attempt,
            extra_append=store.file_side_effect_finisher(run.id, attempt, "tool.completed", payload),
        )
    assert store.side_effects_for_run(run.id)[0]["status"] == "started"
    assert not journal.buffers[run.id]
    assert store.interrupt_active_runs() == 1
    assert store.side_effects_for_run(run.id)[0]["status"] == "unknown"


async def test_late_verified_shell_exit_only_supplements_original_unknown(tmp_path):
    store, run, _ = _store_run(tmp_path)
    execution = _release_before_spawn(store, _context(store, run))
    assert store.interrupt_active_runs() == 1
    journal = EventJournal(store, snapshot_provider=store.snapshot)
    payload = {
        "execution_id": execution.execution_id,
        "tool_call_id": execution.tool_call_id,
        "exit_code": 0,
        "duration_ms": 25,
        "cancelled": False,
        "timed_out": False,
        "output_truncated": False,
        "output_limit_reached": False,
        "unknown_side_effects": False,
        "artifact_ids": [],
    }
    for _ in range(2):
        await journal.emit(
            run,
            "execution.exited",
            payload,
            attempt_id=execution.attempt_id,
            extra_append=store.side_effect_finisher(execution, payload),
        )
    [row] = store.side_effects_for_run(run.id)
    assert row["status"] == "unknown" and row["settlement"] is None
    assert row["result_summary"]["exit_code"] == 0
    assert store.attempt_unknown_side_effects(execution.attempt_id)
    assert not journal.buffers[run.id]


@pytest.mark.parametrize("event_only", [False, True])
def test_restart_preserves_unknown_child_after_parent_tool_closes(tmp_path, event_only):
    store, run, _ = _store_run(tmp_path)
    store.transition(run.id, "pending", "running")
    attempt = store.current_attempt_id(run.id)
    parent = {"name": "ask_expert", "tool_call_id": "parent"}
    store.append_event(run.id, "tool.started", parent, attempt_id=attempt)
    child = store.create_invocation(
        run_id=run.id,
        attempt_id=attempt,
        main_thread_id=run.conversation_id,
        invocation_thread_id="child",
        status="running",
    )
    if event_only:
        store.append_event(
            run.id,
            "invocation.tool.failed",
            {"tool_call_id": "parent", "invocation_id": child.id, "error_code": "tool_incomplete"},
            attempt_id=attempt,
        )
    store.update_invocation(child.id, status="succeeded" if event_only else "interrupted", ended=True)
    store.append_event(run.id, "tool.failed", parent, attempt_id=attempt)
    assert store.interrupt_active_runs() == 1
    assert store.attempt_unknown_side_effects(attempt)
    with pytest.raises(WorkbenchError) as exc:
        store.retry_run(run.id)
    assert exc.value.code == "run_unknown_side_effects"


@pytest.mark.parametrize("claimed", [False, True])
def test_restart_cancels_shell_approval_even_after_terminal_commit(tmp_path, claimed):
    store, run, _ = _store_run(tmp_path)
    context = _context(store, run)
    request = _request(context)
    store.create_shell_approval(request, context)
    if claimed:
        store.claim_shell_approval(request, context)
    store.transition(run.id, "pending", "failed")
    assert store.interrupt_active_runs() == 0
    assert store.shell_approval(run.id, context.tool_call_id)["status"] == "cancelled"


@pytest.mark.parametrize("retry", [False, True])
def test_untargeted_decision_cannot_claim_another_approval(tmp_path, retry):
    store, run, _ = _store_run(tmp_path)
    store.create_pending_approval(run, approval_event())
    store.claim_approval(run.id, "reject")
    if retry:
        store.interrupt_active_runs()
        store.retry_run(run.id)
    else:
        store.transition(run.id, "waiting_for_approval", "running")
    current = store.get_run(run.id)
    fresh = store.create_pending_approval(current, approval_event(action_id="fresh"))
    with pytest.raises(WorkbenchError) as exc:
        store.claim_approval(run.id, "approve")
    assert exc.value.code == "approval_target_mismatch"
    assert store.pending_approval_payload(run.id) == fresh
    assert store.claim_approval(run.id, "approve", expected_action_hash=fresh["action_hash"]) == "fresh"


def test_crash_after_claim_before_handler_does_not_require_settlement(tmp_path):
    store, run, _ = _store_run(tmp_path)
    store.create_pending_approval(run, approval_event())
    store.claim_approval(run.id, "approve")
    assert store.interrupt_active_runs() == 1
    [effect] = store.side_effects_for_run(run.id)
    assert effect["status"] == "accepted" and effect["started_at"] is None
    assert not store.attempt_unknown_side_effects(effect["attempt_id"])
    store.retry_run(run.id)
    assert effect["attempt_id"] != store.current_attempt_id(run.id)
