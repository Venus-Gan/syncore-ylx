"""H4-R2-C2：停止、资源结算与迟到控制。"""

import asyncio
import contextlib
import threading

import pytest
from test_g3b_cancel_delete_recovery import make_coordinator, make_store, new_run
from test_h4_r1_side_effect_api import _request_entry
from test_h4_r2_persistent_queue import _active_run, _input
from test_host_logging import _logs

from runtime_fake import FakeRuntime


def test_interrupt_retains_queue_and_reports_known_outcome(client, settings):
    conversation, run = _active_run(client)
    path = f"/api/workbench/runs/{run['id']}"
    queue = f"/api/workbench/conversations/{conversation['id']}/inputs"
    assert client.post(queue, json=_input(run, "queued-before-stop")).status_code == 202
    target = {"attempt_id": run["active_attempt_id"]}
    response = client.post(f"{path}/interrupt", json=target)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "interrupted"
    store = client.app.state.store
    [attempt] = store.attempts_for_run(run["id"])
    assert not attempt.unknown_side_effects
    assert client.get(queue).json()[0]["status"] == "queued"
    assert client.post(queue, json=_input(run, "late-queue")).status_code == 409
    assert client.post(f"{path}/cancel", json=target).json()["status"] == "interrupted"
    [terminal] = [e for e in store.durable_events(run["id"], 0) if e.type == "run.interrupted"]
    assert terminal.payload["reason"] == "interrupt_requested"
    logs = _logs(settings, "queued-before-stop")
    assert _request_entry(logs, response)["attempt_id"] == attempt.id
    [requested] = [r for r in logs if r["event"] == "run.interrupt_requested"]
    assert requested["request_id"] == response.headers["x-request-id"]
    assert requested["attempt_id"] == attempt.id


class TailRuntime(FakeRuntime):
    def __init__(self, settings):
        super().__init__(settings)
        self.entered = asyncio.Event()
        self.stopping = asyncio.Event()
        self.release = asyncio.Event()
        self.closed = False
        self.starts = 0

    def cancel(self, expert, conversation_id):
        self.stopping.set()

    async def stream(self, expert, conversation_id, run_id, message, resume_decision):
        self.starts += 1
        try:
            yield {"type": "text", "content": "partial"}
            self.entered.set()
            await self.stopping.wait()
            await self.release.wait()
            yield {"type": "text", "content": "late"}
        finally:
            self.closed = True


@pytest.mark.asyncio
async def test_stop_at_text_tail_waits_for_cleanup_and_first_control_wins(tmp_path, settings):
    runtime = TailRuntime(settings)
    store, coordinator = make_coordinator(tmp_path, runtime, cancel_timeout_seconds=3)
    _, run = new_run(store)
    coordinator.start_run(run.id, "hello")
    await asyncio.wait_for(runtime.entered.wait(), 2)
    attempt = store.current_attempt_id(run.id)
    stop = asyncio.create_task(coordinator.interrupt(run.id, attempt))
    await asyncio.wait_for(runtime.stopping.wait(), 2)
    duplicate = asyncio.create_task(coordinator.cancel(run.id))
    await asyncio.sleep(0)
    try:
        assert store.get_run(run.id).status == "cancelling"
        assert not duplicate.done()
    finally:
        runtime.release.set()
        await asyncio.gather(stop, duplicate)
    assert runtime.closed
    assert store.get_run(run.id).status == "interrupted"
    assert not store.attempt_unknown_side_effects(attempt)
    assert [
        e.type for e in store.durable_events(run.id, 0) if e.type not in {"run.started", "run.composition_selected"}
    ] == ["run.interrupted"]
    assert run.id not in coordinator.drafts


@pytest.mark.asyncio
async def test_interrupt_mid_batch_blocks_next_model_and_tools_and_drains_running_tool(tmp_path, settings):
    from types import SimpleNamespace

    from runtime.octop.file_release import FileReleaseMiddleware

    calls = []
    middleware = FileReleaseMiddleware()

    async def handler(request):
        calls.append(request.tool_call["name"])
        if calls == ["first"]:
            runtime.entered.set()
            await runtime.release.wait()

    class Batch(TailRuntime):
        async def stream(self, expert, conversation_id, run_id, message, resume_decision):
            first = SimpleNamespace(tool_call={"name": "first"})
            self.first = asyncio.create_task(middleware.awrap_tool_call(first, handler))
            await self.stopping.wait()
            for name in ("next", "ask_expert", "model"):
                call = middleware.awrap_model_call if name == "model" else middleware.awrap_tool_call
                with contextlib.suppress(asyncio.CancelledError):
                    await call(SimpleNamespace(tool_call={"name": name}), handler)
            self.finished.set()
            yield {"type": "text", "content": "late"}

    runtime = Batch(settings)
    runtime.finished = asyncio.Event()
    store, coordinator = make_coordinator(tmp_path, runtime)
    _, run = new_run(store)
    coordinator.start_run(run.id, "hello")
    await asyncio.wait_for(runtime.entered.wait(), 2)
    stop = asyncio.create_task(coordinator.interrupt(run.id, store.current_attempt_id(run.id)))
    try:
        await asyncio.wait_for(runtime.finished.wait(), 2)
        assert calls == ["first"]
        assert store.get_run(run.id).status == "cancelling"
    finally:
        runtime.release.set()
        await asyncio.gather(stop, runtime.first)
    assert store.get_run(run.id).status == "interrupted"


def test_cancel_does_not_claim_success_with_unclosed_child_and_durable_tool(client):
    _, run = _active_run(client)
    store = client.app.state.store
    run_id, attempt = run["id"], run["active_attempt_id"]
    store.create_invocation(
        run_id=run_id,
        attempt_id=attempt,
        invocation_thread_id="unfinished-child",
        main_thread_id=run["conversation_id"],
        status="running",
    )
    store.append_event(run_id, "tool.started", {"name": "external", "tool_call_id": "open"}, attempt_id=attempt)
    path = f"/api/workbench/runs/{run_id}"
    response = client.post(path + "/cancel")
    assert response.json()["status"] == "interrupted"
    assert response.json()["attempts"][0]["unknown_side_effects"]
    assert {row.status for row in store.invocations_for_run(run_id)} == {"interrupted"}
    assert store.durable_events(run_id, 0)[-1].payload["unknown_side_effects"]
    assert client.post(path + "/resume").json()["error"]["code"] == "run_unknown_side_effects"
    assert client.post(path + "/retry").json()["error"]["code"] == "run_unknown_side_effects"
    assert len(store.attempts_for_run(run_id)) == 1


def test_interrupt_exactly_at_hitl_can_resume_but_late_controls_cannot_target_new_attempt(client):
    from test_h2_f04_run_api import _events

    store = client.app.state.store
    conversation = store.list_conversations()[0]
    response = client.post(
        f"/api/workbench/conversations/{conversation.id}/runs",
        json={"message": "请求写入审批", "operation_id": "interrupt-at-hitl"},
    )
    run_id = response.json()["run"]["id"]
    path = f"/api/workbench/runs/{run_id}"
    old = _events(client, run_id, stop="approval.required")[-1]
    target = {"attempt_id": old["attempt_id"]}
    assert client.post(path + "/interrupt", json=target).json()["status"] == "interrupted"
    resumed = client.post(path + "/resume", json=target)
    assert resumed.status_code == 202, resumed.text
    new = resumed.json()["active_attempt_id"]
    assert new != old["attempt_id"]
    assert client.post(path + "/cancel").status_code == 409
    for control in ("interrupt", "cancel", "retry"):
        assert client.post(f"{path}/{control}", json=target).status_code == 409
    stale = {"decision": "approve", "interrupt_id": old["payload"]["approval_id"]}
    assert client.post(path + "/approval", json=stale).status_code == 409
    assert store.pending_approval_payload(run_id)["attempt_id"] == new
    assert client.post(path + "/cancel", json={"attempt_id": new}).json()["status"] == "cancelled"
    assert client.post(path + "/retry", json=target).status_code == 409
    assert client.post(path + "/retry").status_code == 409
    assert len(store.attempts_for_run(run_id)) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("winner", ["interrupt", "cancel"])
async def test_simultaneous_question_response_and_stops_never_restart_executor(tmp_path, settings, winner):
    from test_g2a_security_hitl import approval_event

    from errors import WorkbenchError

    runtime = TailRuntime(settings)
    store, coordinator = make_coordinator(tmp_path, runtime)
    _, run = new_run(store)
    store.transition(run.id, "pending", "running")
    attempt = store.current_attempt_id(run.id)
    question = approval_event("ask_user_question", {"question": "继续？"})
    store.create_pending_approval(run, question, attempt_id=attempt)
    actions = {
        "interrupt": coordinator.interrupt(run.id, attempt),
        "cancel": coordinator.cancel(run.id, attempt),
    }
    response, *stops = await asyncio.gather(
        coordinator.approve(run.id, "respond", answer="yes", expected_interrupt_id="hitl-1"),
        actions.pop(winner),
        *actions.values(),
        return_exceptions=True,
    )
    assert isinstance(response, WorkbenchError) and response.status_code == 409
    assert stops == [None, None]
    assert runtime.starts == 0
    assert not coordinator.tasks
    assert not store.pending_approval_payload(run.id)
    assert len(store.attempts_for_run(run.id)) == 1
    expected = "cancelled" if winner == "cancel" else "interrupted"
    assert store.get_run(run.id).status == expected
    assert [e.type for e in store.durable_events(run.id, 0) if e.type.startswith("run.")][-1] == "run." + expected


@pytest.mark.asyncio
async def test_scheduled_old_executor_cannot_run_replacement_attempt(tmp_path, settings):
    runtime = TailRuntime(settings)
    runtime.stopping.set()
    runtime.release.set()
    store, coordinator = make_coordinator(tmp_path, runtime)
    _, run = new_run(store)
    old = store.current_attempt_id(run.id)
    coordinator.start_run(run.id, "old message")
    scheduled = coordinator.tasks[run.id]
    store.transition(run.id, "pending", "interrupted", expected_attempt_id=old)
    store.retry_run(run.id)
    await scheduled
    assert runtime.starts == 0
    assert store.get_run(run.id).status == "pending"
    assert store.current_attempt_id(run.id) != old


@pytest.mark.asyncio
@pytest.mark.parametrize("before_spawn", [True, False])
async def test_cancel_drains_shell_before_terminal_and_keeps_unknown_for_reconciliation(
    tmp_path, settings, before_spawn
):
    from test_h3_shell_approval_persistence import _context
    from test_h4_r1_shell_side_effect_windows import _host, _ToolchainFakeBackend

    from coordinator import RunCoordinator
    from domain.shell import ShellToolRequest
    from execution.fake import FakeExecutionScenario

    store, run, _, host, _ = _host(tmp_path)
    context = _context(store, run)
    spawned = []
    closing = asyncio.Event()
    allow_close = asyncio.Event()

    class Backend(_ToolchainFakeBackend):
        async def start(self, request):
            spawned.append(request.execution_id)
            handle = await super().start(request)
            runtime.entered.set()
            return handle

        async def close(self, **kwargs):
            closing.set()
            await allow_close.wait()
            await super().close(**kwargs)

    class Baseline:
        async def ensure_baseline(self, execution):
            pass

        async def mark_execution_started(self, execution):
            if before_spawn:
                runtime.entered.set()
                await runtime.stopping.wait()

    class ShellRuntime(TailRuntime):
        async def stream(self, expert, conversation_id, run_id, message, resume_decision):
            request = ShellToolRequest(
                command="sleep 30", description="等待", workdir=str(context.scope.working_root), timeout_ms=60000
            )
            await host.execute(request, context)
            yield {"type": "text", "content": "after shell"}

    runtime = ShellRuntime(settings)
    host.backend_factory = lambda grant: Backend(FakeExecutionScenario(delay_seconds=30), grant.manifest_hash)
    host.change_sets = Baseline()
    coordinator = RunCoordinator(store, runtime, cancel_timeout_seconds=0.05)
    coordinator.start_run(run.id, "hello")
    await asyncio.wait_for(runtime.entered.wait(), 2)
    stop = asyncio.create_task(coordinator.cancel(run.id))
    try:
        await asyncio.wait_for(closing.wait(), 2)
        assert not stop.done()
        assert store.get_run(run.id).status == "cancelling"
    finally:
        allow_close.set()
        await stop
    assert bool(spawned) is not before_spawn
    assert store.get_run(run.id).status == "interrupted"
    [effect] = store.side_effects_for_run(run.id)
    assert effect["status"] == "unknown" and effect["settlement"] is None
    assert store.attempt_unknown_side_effects(context.attempt_id)
    assert store.durable_events(run.id, 0)[-1].type == "run.interrupted"


def test_cancelling_blocks_fresh_tool_calls_and_text_but_keeps_inflight_evidence(tmp_path):
    from errors import WorkbenchError

    store, _ = make_coordinator(tmp_path)
    _, run = new_run(store)
    attempt = store.current_attempt_id(run.id)
    store.transition(run.id, "pending", "running")
    store.append_event(run.id, "tool.started", {"tool_call_id": "first"}, attempt_id=attempt)
    store.transition(run.id, "running", "cancelling", expected_attempt_id=attempt)
    with pytest.raises(WorkbenchError):
        store.append_event(run.id, "tool.started", {"tool_call_id": "second"}, attempt_id=attempt)
    with pytest.raises(WorkbenchError):
        store.complete_message(run, "late text", attempt_id=attempt)
    with pytest.raises(WorkbenchError):
        store.create_invocation(run_id=run.id, attempt_id=attempt, invocation_thread_id="late-child")
    store.append_event(run.id, "tool.completed", {"tool_call_id": "first"}, attempt_id=attempt)
    assert not store.has_unsettled_side_effects(run.id, attempt)


@pytest.mark.asyncio
async def test_cancel_at_hitl_waits_for_stream_finalizer(tmp_path, settings):
    from test_g2a_security_hitl import approval_event

    class Paused(TailRuntime):
        async def stream(self, expert, conversation_id, run_id, message, resume_decision):
            try:
                yield approval_event("ask_user_question", {"question": "继续？"})
            finally:
                self.entered.set()
                await self.release.wait()
                self.closed = True

    runtime = Paused(settings)
    store, coordinator = make_coordinator(tmp_path, runtime, cancel_timeout_seconds=0.02)
    _, run = new_run(store)
    coordinator.start_run(run.id, "hello")
    await asyncio.wait_for(runtime.entered.wait(), 2)
    stop = asyncio.create_task(coordinator.cancel(run.id))
    try:
        await asyncio.wait_for(runtime.stopping.wait(), 2)
        done, _ = await asyncio.wait({stop}, timeout=0.1)
        assert not done
        assert run.id in coordinator.tasks
        assert store.get_run(run.id).status == "cancelling"
    finally:
        runtime.release.set()
        await stop
    assert runtime.closed
    assert store.get_run(run.id).status == "cancelled"


class NaturalTailRuntime(TailRuntime):
    def __init__(self, settings, outcome):
        super().__init__(settings)
        self.outcome = outcome
        self.cancel_calls = 0

    def cancel(self, expert, conversation_id):
        self.cancel_calls += 1
        super().cancel(expert, conversation_id)

    async def stream(self, expert, conversation_id, run_id, message, resume_decision):
        try:
            yield {"type": "text", "content": "tail"}
        finally:
            self.entered.set()
            await self.release.wait()
            if self.outcome == "error":
                raise RuntimeError("stream cleanup failed")
            self.closed = True


@pytest.mark.asyncio
@pytest.mark.parametrize("control", ["cancel", "interrupt"])
@pytest.mark.parametrize("outcome", ["closed", "timeout", "error"])
async def test_stop_during_natural_text_finalizer(tmp_path, settings, control, outcome):
    from domain.conversation_inputs import RunControlCommand
    from errors import WorkbenchError

    runtime = NaturalTailRuntime(settings, outcome)
    grace = 0.02 if outcome == "timeout" else 2
    store, coordinator = make_coordinator(tmp_path, runtime, cancel_timeout_seconds=grace)
    conversation, run = new_run(store)
    attempt = store.current_attempt_id(run.id)
    coordinator.start_run(run.id, "hello")
    await asyncio.wait_for(runtime.entered.wait(), 2)
    command = RunControlCommand("stop-at-tail", control, run.id, attempt, None, "web")
    stop = asyncio.create_task(coordinator.apply_control(command))
    try:
        await asyncio.wait_for(runtime.stopping.wait(), 2)
        assert store.get_run(run.id).status == "cancelling"
        if outcome != "timeout":
            runtime.release.set()
        receipt = await asyncio.wait_for(stop, 2)
    finally:
        runtime.release.set()
    unknown = outcome != "closed"
    status = "interrupted" if unknown or control == "interrupt" else "cancelled"
    assert runtime.closed == (not unknown)
    assert receipt["error_code"] == ("run_unknown_side_effects" if unknown else None)
    assert receipt["status"] == store.get_run(run.id).status == status
    assert store.inputs_for_conversation(conversation.id) == [receipt]
    assert store.attempt_unknown_side_effects(attempt) is unknown
    terminal = store.durable_events(run.id, 0)[-1]
    assert terminal.type == "run." + status
    assert terminal.payload.get("unknown_side_effects", False) is unknown
    if unknown:
        with pytest.raises(WorkbenchError) as exc:
            await coordinator.resume(run.id, attempt)
        assert exc.value.code == "run_unknown_side_effects"


@pytest.mark.asyncio
@pytest.mark.parametrize("control", ["cancel", "interrupt"])
@pytest.mark.parametrize("outcome", ["error", "closed"])
async def test_stop_replay_after_busy_terminal_write(tmp_path, settings, control, outcome):
    from application.sqlite_write_worker import SQLiteWriteWorker
    from coordinator import RunCoordinator
    from domain.conversation_inputs import RunControlCommand
    from errors import WorkbenchError

    runtime = NaturalTailRuntime(settings, outcome)
    store = make_store(tmp_path)
    worker = SQLiteWriteWorker(max_pending=1)
    coordinator = RunCoordinator(store, runtime, sqlite_write_worker=worker, cancel_timeout_seconds=2)
    conversation, run = new_run(store)
    attempt = store.current_attempt_id(run.id)
    command = RunControlCommand("stop-full-worker", control, run.id, attempt, None, "web")
    occupied, release = threading.Event(), threading.Event()

    def occupy_slot():
        occupied.set()
        assert release.wait(5)

    try:
        coordinator.start_run(run.id, "hello")
        await asyncio.wait_for(runtime.entered.wait(), 2)
        stop = asyncio.create_task(coordinator.apply_control(command))
        await asyncio.wait_for(runtime.stopping.wait(), 2)
        busy = worker.submit(occupy_slot)
        try:
            assert await asyncio.to_thread(occupied.wait, 2)
            runtime.release.set()
            with pytest.raises(WorkbenchError) as exc:
                await asyncio.wait_for(stop, 2)
            assert (exc.value.status_code, exc.value.code) == (503, "sqlite_write_worker_busy")
            assert store.get_run(run.id).status == "cancelling"
            assert store.inputs_for_conversation(conversation.id)[0]["status"] == "cancelling"
        finally:
            release.set()
            await busy

        unknown = outcome == "error"
        status = "interrupted" if unknown or control == "interrupt" else "cancelled"
        if not unknown:
            # 另一种停止命令也只能接续首次停止，不能改写原意。
            opposite = "interrupt" if control == "cancel" else "cancel"
            other = RunControlCommand("another-stop", opposite, run.id, attempt, None, "web")
            assert (await coordinator.apply_control(other))["status"] == status
        replay = await coordinator.apply_control(command)
        assert replay["idempotent_replay"] is True
        assert replay["error_code"] == ("run_unknown_side_effects" if unknown else None)
        assert replay["status"] == store.get_run(run.id).status == status
        assert store.attempt_unknown_side_effects(attempt) is unknown
        assert store.inputs_for_conversation(conversation.id)[0] == {**replay, "idempotent_replay": False}
        assert await coordinator.apply_control(command) == replay
        assert runtime.cancel_calls == 1
        if unknown:
            with pytest.raises(WorkbenchError) as exc:
                await coordinator.resume(run.id, attempt)
            assert exc.value.code == "run_unknown_side_effects"
        [terminal] = [e for e in store.durable_events(run.id, 0) if e.type in {"run.interrupted", "run.cancelled"}]
        assert terminal.type == "run." + status
        assert terminal.payload["reason"] == control + "_requested"
        assert terminal.payload.get("unknown_side_effects", False) is unknown
    finally:
        runtime.release.set()
        await coordinator.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("control", "status", "event_type"),
    [
        ("cancel", "cancelled", "run.cancelled"),
        ("interrupt", "interrupted", "run.interrupted"),
        (None, "succeeded", "run.completed"),
        (None, "failed", "run.failed"),
    ],
)
async def test_terminal_publication_with_busy_worker(tmp_path, settings, control, status, event_type):
    from application.sqlite_write_worker import SQLiteWriteWorker
    from coordinator import RunCoordinator
    from domain.conversation_inputs import RunControlCommand

    committed, publish = asyncio.Event(), asyncio.Event()
    occupied, release = threading.Event(), threading.Event()

    class Evidence:
        async def finalize_run(self, run, attempt_id, outcome):
            pass

        async def reconcile_outcome(self, run, attempt_id, outcome):
            committed.set()
            await publish.wait()

        async def close(self):
            pass

    def occupy_slot():
        occupied.set()
        assert release.wait(5)

    runtime = NaturalTailRuntime(settings, "error" if status == "failed" else "closed")
    store = make_store(tmp_path)
    worker = SQLiteWriteWorker(max_pending=1)
    coordinator = RunCoordinator(store, runtime, sqlite_write_worker=worker, cancel_timeout_seconds=2)
    coordinator.attach_change_sets(Evidence())
    conversation, run = new_run(store)
    attempt = store.current_attempt_id(run.id)
    try:
        coordinator.start_run(run.id, "hello")
        await asyncio.wait_for(runtime.entered.wait(), 2)
        after = store.get_run(run.id).seq
        assert coordinator.buffers[run.id][-1]["type"] == "message.delta"
        events = coordinator.events(run.id, after)
        live = asyncio.create_task(anext(events))
        await asyncio.sleep(0)
        task = coordinator.tasks[run.id]
        if control:
            command = RunControlCommand("stop-before-publish", control, run.id, attempt, None, "web")
            task = asyncio.create_task(coordinator.apply_control(command))
            await asyncio.wait_for(runtime.stopping.wait(), 2)
        runtime.release.set()
        await asyncio.wait_for(committed.wait(), 2)
        current = store.get_run(run.id)
        assert current.status == status
        durable = store.durable_events(run.id, after)
        busy = worker.submit(occupy_slot)
        try:
            assert await asyncio.to_thread(occupied.wait, 2)
            publish.set()
            receipt = await asyncio.wait_for(task, 2)
            first = await asyncio.wait_for(live, 2)
            streamed = [first, *[event async for event in events]]
        finally:
            release.set()
            await busy
        assert durable[-1].type == event_type
        assert durable[-1].seq == current.seq
        assert [event["seq"] for event in streamed] == list(range(after + 1, current.seq + 1))
        terminal = streamed[-1]
        assert terminal["type"] == event_type
        assert terminal["payload"] == durable[-1].payload
        assert terminal["attempt_id"] == attempt
        assert coordinator.buffers[run.id][-1] == terminal
        if control:
            assert terminal["payload"]["reason"] == control + "_requested"
            assert receipt["status"] == status
            assert store.inputs_for_conversation(conversation.id) == [receipt]
            assert await coordinator.apply_control(command) == {**receipt, "idempotent_replay": True}
            assert runtime.cancel_calls == 1
        coordinator.buffers[run.id].clear()
        assert [event async for event in coordinator.events(run.id, after)] == streamed
        assert [event.type for event in store.durable_events(run.id, after)].count(event_type) == 1
    finally:
        publish.set()
        runtime.release.set()
        await coordinator.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("control", ["cancel", "interrupt"])
async def test_terminal_event_insert_failure_rolls_back_stop(tmp_path, control):
    from sqlalchemy.exc import IntegrityError

    from domain.conversation_inputs import RunControlCommand

    store, coordinator = make_coordinator(tmp_path)
    conversation, run = new_run(store)
    attempt = store.current_attempt_id(run.id)
    command = RunControlCommand("stop-insert-failed", control, run.id, attempt, None, "web")
    with store.engine.begin() as db:
        db.exec_driver_sql(
            "CREATE TRIGGER reject_terminal BEFORE INSERT ON run_events "
            "WHEN NEW.type IN ('run.cancelled', 'run.interrupted') "
            "BEGIN SELECT RAISE(ABORT, 'terminal insert failed'); END"
        )
    with pytest.raises(IntegrityError, match="terminal insert failed"):
        await coordinator.apply_control(command)
    assert store.get_run(run.id).status == "cancelling"
    assert store.get_run(run.id).seq == run.seq
    assert store.attempts_for_run(run.id)[0].status == "pending"
    assert store.inputs_for_conversation(conversation.id)[0]["status"] == "cancelling"
    assert not coordinator.buffers[run.id]
    with store.engine.begin() as db:
        db.exec_driver_sql("DROP TRIGGER reject_terminal")
    receipt = await coordinator.apply_control(command)
    assert receipt["idempotent_replay"]
    [event] = store.durable_events(run.id, run.seq)
    assert event.type == "run." + receipt["status"]
    assert event.seq == run.seq + 1


def test_stop_rechecks_durable_evidence_in_terminal_transaction(tmp_path):
    store, _ = make_coordinator(tmp_path)
    _, run = new_run(store)
    attempt = store.current_attempt_id(run.id)
    store.transition(run.id, "pending", "running")
    store.append_event(run.id, "tool.started", {"tool_call_id": "inflight"}, attempt_id=attempt)
    store.transition(run.id, "running", "cancelling", expected_attempt_id=attempt)
    store.append_event(
        run.id, "tool.failed", {"tool_call_id": "inflight", "unknown_side_effects": True}, attempt_id=attempt
    )
    settled = store.transition(run.id, "cancelling", "cancelled", expected_attempt_id=attempt)
    assert settled.status == "interrupted"
    assert store.attempt_unknown_side_effects(attempt)
    assert {row.status for row in store.invocations_for_run(run.id)} == {"interrupted"}


@pytest.mark.asyncio
@pytest.mark.parametrize("forced", [False, True])
async def test_stop_after_hitl_executor_return_drains_inflight_call(tmp_path, settings, forced):
    from test_g2a_security_hitl import approval_event

    from application.runs.call_scope import track_call

    class Paused(TailRuntime):
        async def call(self):
            with track_call():
                self.entered.set()
                await self.release.wait()

        async def stream(self, expert, conversation_id, run_id, message, resume_decision):
            self.inflight = asyncio.create_task(self.call())
            await self.entered.wait()
            yield approval_event("ask_user_question", {"question": "继续？"})

    runtime = Paused(settings)
    store, coordinator = make_coordinator(tmp_path, runtime, cancel_timeout_seconds=0.02 if forced else 2)
    _, run = new_run(store)
    coordinator.start_run(run.id, "hello")
    await asyncio.wait_for(coordinator.tasks[run.id], 2)
    assert store.get_run(run.id).status == "waiting_for_approval"
    if forced:
        await asyncio.wait_for(coordinator.cancel(run.id), 2)
        assert runtime.inflight.cancelled()
        assert store.get_run(run.id).status == "interrupted"
        assert store.attempt_unknown_side_effects(store.current_attempt_id(run.id))
        return
    stop = asyncio.create_task(coordinator.cancel(run.id))
    try:
        await asyncio.wait_for(runtime.stopping.wait(), 2)
        done, _ = await asyncio.wait({stop}, timeout=0.1)
        assert not done and store.get_run(run.id).status == "cancelling"
    finally:
        runtime.release.set()
        await asyncio.gather(stop, runtime.inflight)
    assert store.get_run(run.id).status == "cancelled"


@pytest.mark.asyncio
@pytest.mark.parametrize("control", ["interrupt", "cancel"])
async def test_failed_stream_finalizer_blocks_resume(tmp_path, settings, control):
    from test_g2a_security_hitl import approval_event

    from errors import WorkbenchError

    class Broken(TailRuntime):
        async def stream(self, expert, conversation_id, run_id, message, resume_decision):
            try:
                yield approval_event("ask_user_question", {"question": "继续？"})
            finally:
                self.entered.set()
                await self.stopping.wait()
                raise RuntimeError("close failed")

    runtime = Broken(settings)
    store, coordinator = make_coordinator(tmp_path, runtime)
    _, run = new_run(store)
    coordinator.start_run(run.id, "hello")
    await asyncio.wait_for(runtime.entered.wait(), 2)
    attempt = store.current_attempt_id(run.id)
    await getattr(coordinator, control)(run.id, attempt)
    assert store.get_run(run.id).status == "interrupted"
    assert store.attempt_unknown_side_effects(attempt)
    assert store.durable_events(run.id, 0)[-1].payload["unknown_side_effects"]
    with pytest.raises(WorkbenchError) as exc:
        await coordinator.resume(run.id, attempt)
    assert exc.value.code == "run_unknown_side_effects"


@pytest.mark.asyncio
async def test_stop_with_failed_change_set_evidence_requires_reconciliation(tmp_path):
    class BrokenEvidence:
        async def finalize_run(self, run, attempt_id, outcome):
            raise RuntimeError("missing evidence")

    store, coordinator = make_coordinator(tmp_path)
    coordinator.attach_change_sets(BrokenEvidence())
    _, run = new_run(store)
    await coordinator.cancel(run.id)
    assert store.get_run(run.id).status == "interrupted"
    assert store.attempt_unknown_side_effects(store.current_attempt_id(run.id))


@pytest.fixture
async def paused_stop(tmp_path, settings):
    entered, release = asyncio.Event(), asyncio.Event()

    class Evidence:
        async def finalize_run(self, run, attempt_id, outcome):
            pass

        async def reconcile_outcome(self, run, attempt_id, outcome):
            entered.set()
            await release.wait()

    class Replacement(TailRuntime):
        async def stream(self, expert, conversation_id, run_id, message, resume_decision):
            yield {"type": "text", "content": "partial"}
            self.entered.set()
            await self.release.wait()
            yield {"type": "text", "content": "late"}

    runtime = Replacement(settings)
    store, coordinator = make_coordinator(tmp_path, runtime)
    coordinator.attach_change_sets(Evidence())
    _, run = new_run(store)
    old = store.current_attempt_id(run.id)
    stop = asyncio.create_task(coordinator.cancel(run.id, old))
    await asyncio.wait_for(entered.wait(), 2)
    try:
        yield store, coordinator, runtime, run, old, stop, release
    finally:
        release.set()
        runtime.release.set()
        await asyncio.wait_for(stop, 2)


@pytest.mark.asyncio
async def test_retry_waits_for_independent_stop_publication(paused_stop):
    store, coordinator, runtime, run, old, stop, release = paused_stop
    retry = asyncio.create_task(coordinator.retry(run.id, old))
    try:
        done, _ = await asyncio.wait({retry}, timeout=0.1)
        assert not done
        assert store.current_attempt_id(run.id) == old
    finally:
        release.set()
        await asyncio.gather(stop, retry)
        await asyncio.wait_for(runtime.entered.wait(), 2)
        runtime.release.set()
        await asyncio.wait_for(coordinator.tasks[run.id], 2)
    events = store.durable_events(run.id, 0)
    assert [e.type for e in events if e.type in {"run.cancelled", "run.started"}] == ["run.cancelled", "run.started"]
    assert next(e for e in events if e.type == "message.completed").payload["content"] == "partiallate"


@pytest.mark.asyncio
async def test_late_stop_callback_cannot_clear_replacement_draft_or_publish(paused_stop):
    store, coordinator, runtime, run, old, stop, release = paused_stop
    [terminal] = [e for e in store.durable_events(run.id, 0) if e.type == "run.cancelled"]
    assert terminal.attempt_id == old
    store.retry_run(run.id, expected_attempt_id=old)
    coordinator.start_run(run.id, "hello")
    # 新执行的 run.started 在同一发布锁后排队，旧回调不能清除新草稿或迟到广播。
    coordinator.drafts[run.id] = "replacement-"
    release.set()
    await stop
    await asyncio.wait_for(runtime.entered.wait(), 2)
    runtime.release.set()
    await asyncio.wait_for(coordinator.tasks[run.id], 2)
    events = store.durable_events(run.id, 0)
    assert [e.seq for e in events if e.type == "run.cancelled"] == [terminal.seq]
    assert not any(e["type"] == "run.cancelled" for e in coordinator.buffers[run.id])
    assert next(e for e in events if e.type == "message.completed").payload["content"] == "replacement-partiallate"


@pytest.mark.asyncio
async def test_fake_and_octop_early_stream_close_releases_inner_stream(settings):
    from test_langfuse_observability import FakeManager, RecordingObservability, make_request, make_runtime

    class Manager(FakeManager):
        async def stream(self, agent_id, request):
            try:
                yield {"type": "token", "content": "ok"}
            finally:
                self.closed = True

    manager = Manager()
    runtime = make_runtime(RecordingObservability())
    runtime._manager_instance = lambda: manager
    for adapter in (FakeRuntime(settings), runtime):
        stream = adapter.stream(make_request(), "conversation-a", "run-a", "hi", None)
        assert (await anext(stream))["type"] == "text"
        await stream.aclose()
        with pytest.raises(StopAsyncIteration):
            await anext(stream)
    assert manager.closed


@pytest.mark.parametrize("control", ["interrupt", "cancel", "retry"])
def test_control_worker_full_returns_documented_503(client, control):
    _, run = _active_run(client)
    if control == "retry":
        client.app.state.store.transition(run["id"], "running", "failed")
    worker = client.app.state.coordinator.sqlite_write_worker
    release = threading.Event()

    async def saturate():
        return [worker.submit(lambda: release.wait(5)) for _ in range(worker.max_pending)]

    tasks = client.portal.call(saturate)
    try:
        response = client.post(
            f"/api/workbench/runs/{run['id']}/{control}", json={"attempt_id": run["active_attempt_id"]}
        )
    finally:
        release.set()
        client.portal.call(asyncio.gather, *tasks)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "sqlite_write_worker_busy"
    path = "/api/workbench/runs/{run_id}/" + control
    responses = client.app.openapi()["paths"][path]["post"]["responses"]
    assert responses["503"]["content"]["application/json"]["schema"]["$ref"].endswith("/WorkbenchErrorResponse")


@pytest.mark.parametrize("control", ["interrupt", "cancel"])
def test_stop_receipt_survives_new_attempt_and_rejects_changed_target(client, settings, control):
    from test_host_logging import OPERATION

    conversation, run = _active_run(client)
    path = f"/api/workbench/runs/{run['id']}"
    inputs = f"/api/workbench/conversations/{conversation['id']}/inputs"
    body = {"operation_id": OPERATION, "attempt_id": run["active_attempt_id"], "source": "web"}
    response = client.post(f"{path}/{control}", json=body)
    assert response.status_code == 200, response.text
    receipt = response.json()["control_receipt"]
    assert receipt["status"] == response.json()["status"]
    assert receipt["operation_id"] == OPERATION != run["operation_id"]
    assert receipt["expected_run_seq"] == run["seq"]
    assert receipt["target_attempt_id"] == run["active_attempt_id"]
    assert receipt["sequence"] == 1 and not receipt["idempotent_replay"]
    assert client.get(inputs).json() == [receipt]
    assert _request_entry(_logs(settings, "unused"), response)["operation_id"] == OPERATION
    store = client.app.state.store
    store.retry_run(run["id"])
    new = store.current_attempt_id(run["id"])
    replay = client.post(f"{path}/{control}", json=body)
    assert replay.json()["control_receipt"] == {**receipt, "idempotent_replay": True}
    for changed in ({"attempt_id": new}, {"source": "desktop"}, {"expected_run_seq": 999}):
        conflict = client.post(f"{path}/{control}", json={**body, **changed})
        assert conflict.json()["error"]["code"] == "operation_id_conflict"
    assert client.post(inputs, json=_input(run, OPERATION)).json()["error"]["code"] == "operation_id_conflict"
    assert store.get_run(run["id"]).status == "pending"


def test_retry_receipt_replays_original_attempt_after_restart(settings):
    from conftest import authorized_client, create_test_app
    from test_h2_ticket04_runtime_data import _wait_terminal

    with authorized_client(create_test_app(settings)) as client:
        conversation, run = _active_run(client)
        path = f"/api/workbench/runs/{run['id']}"
        inputs = f"/api/workbench/conversations/{conversation['id']}/inputs"
        stopped = client.post(path + "/cancel").json()
        body = {
            "attempt_id": run["active_attempt_id"],
            "operation_id": "retry-independent",
            "expected_run_seq": stopped["seq"],
        }
        response = client.post(path + "/retry", json=body)
        assert response.status_code == 202, response.text
        receipt = response.json()["control_receipt"]
        assert receipt["result_attempt_id"] == response.json()["active_attempt_id"]
        assert receipt["sequence"] == 2 and receipt["status"] == "accepted"
        _wait_terminal(client, run["id"])
    with authorized_client(create_test_app(settings)) as client:
        replay = client.post(path + "/retry", json=body)
        assert replay.status_code == 202
        assert replay.json()["control_receipt"] == {**receipt, "idempotent_replay": True}
        assert len(replay.json()["attempts"]) == 2
        assert client.get(inputs).json()[-1] == receipt
        assert client.post(path + "/cancel", json=body).json()["error"]["code"] == "operation_id_conflict"


def test_restart_during_stop_finalizes_receipt_as_unknown(tmp_path):
    from domain.conversation_inputs import RunControlCommand

    store, _ = make_coordinator(tmp_path)
    conversation, run = new_run(store)
    attempt = store.current_attempt_id(run.id)
    command = RunControlCommand("cancel-on-crash", "cancel", run.id, attempt, None, "web")
    assert store.begin_stop(command)["status"] == "cancelling"
    assert store.interrupt_active_runs() == 1
    [receipt] = store.inputs_for_conversation(conversation.id)
    assert receipt["status"] == "interrupted"
    assert receipt["error_code"] == "run_unknown_side_effects"
    assert store.attempt_unknown_side_effects(attempt)
    [terminal] = store.durable_events(run.id, run.seq)
    assert terminal.type == "run.interrupted"
    assert terminal.payload == {
        "status": "interrupted",
        "reason": "backend_restart",
        "unknown_side_effects": True,
        "attempt_id": attempt,
    }
