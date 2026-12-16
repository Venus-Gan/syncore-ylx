"""H4-R2-C2：停止、资源结算与迟到控制。"""

import asyncio
import contextlib

import pytest
from test_g3b_cancel_delete_recovery import make_coordinator, new_run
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
    for control in ("interrupt", "cancel", "retry"):
        assert client.post(f"{path}/{control}", json=target).status_code == 409
    stale = {"decision": "approve", "interrupt_id": old["payload"]["approval_id"]}
    assert client.post(path + "/approval", json=stale).status_code == 409
    assert store.pending_approval_payload(run_id)["attempt_id"] == new
    assert client.post(path + "/cancel", json={"attempt_id": new}).json()["status"] == "cancelled"
    assert client.post(path + "/retry", json=target).status_code == 409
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
    store, coordinator = make_coordinator(tmp_path, runtime, cancel_timeout_seconds=2)
    _, run = new_run(store)
    coordinator.start_run(run.id, "hello")
    await asyncio.wait_for(runtime.entered.wait(), 2)
    stop = asyncio.create_task(coordinator.cancel(run.id))
    try:
        await asyncio.wait_for(runtime.stopping.wait(), 2)
        assert run.id in coordinator.tasks
        assert store.get_run(run.id).status == "cancelling"
    finally:
        runtime.release.set()
        await stop
    assert runtime.closed
    assert store.get_run(run.id).status == "cancelled"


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
