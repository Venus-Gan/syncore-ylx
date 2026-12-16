from __future__ import annotations

import asyncio
import threading

import pytest
from sqlalchemy import text

from application.sqlite_write_worker import SQLiteWriteSettledCancelled, SQLiteWriteWorker
from errors import WorkbenchError
from store import WorkbenchStore


def _store(tmp_path) -> WorkbenchStore:
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}", tmp_path)
    store.create_all()
    store.ensure_workspace(tmp_path / "workspace", "测试工作区")
    return store


def _rename_workspace(store: WorkbenchStore, workspace_id: str, name: str) -> None:
    with store.sessions.begin() as session:
        session.execute(text("UPDATE workspaces SET name = :name WHERE id = :id"), {"name": name, "id": workspace_id})


@pytest.mark.asyncio
async def test_sqlite_write_worker_runs_production_write_on_worker_thread(tmp_path):
    store = _store(tmp_path)
    workspace = store.list_workspaces()[0]
    worker = SQLiteWriteWorker(max_workers=1, max_pending=4)
    main_thread = threading.get_ident()
    observed: dict[str, int] = {}

    def write() -> str:
        observed["thread"] = threading.get_ident()
        _rename_workspace(store, workspace.id, "已改名")
        return "committed"

    assert await worker.run(write) == "committed"
    assert observed["thread"] != main_thread
    assert store.get_workspace(workspace.id).name == "已改名"
    assert worker.pending_count == 0
    await worker.close()


@pytest.mark.asyncio
async def test_sqlite_write_worker_rolls_back_and_reuses_after_failure(tmp_path):
    store = _store(tmp_path)
    workspace = store.list_workspaces()[0]
    worker = SQLiteWriteWorker(max_workers=1, max_pending=4)

    def failing() -> None:
        with store.sessions.begin() as session:
            session.execute(
                text("UPDATE workspaces SET name = :name WHERE id = :id"),
                {"name": "不应提交", "id": workspace.id},
            )
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        await worker.run(failing)
    assert store.get_workspace(workspace.id).name == "测试工作区"
    assert worker.pending_count == 0

    assert await worker.run(lambda: _rename_workspace(store, workspace.id, "回滚后提交")) is None
    assert store.get_workspace(workspace.id).name == "回滚后提交"
    assert worker.pending_count == 0
    await worker.close()


@pytest.mark.asyncio
async def test_sqlite_write_worker_busy_timeout_releases_capacity(tmp_path, monkeypatch):
    import sqlite3

    import sqlite_config

    monkeypatch.setattr(sqlite_config, "BUSY_TIMEOUT_MS", 50)
    store = _store(tmp_path)
    workspace = store.list_workspaces()[0]
    worker = SQLiteWriteWorker(max_workers=1, max_pending=4)
    blocker = sqlite3.connect(tmp_path / "workbench.db", timeout=0.05, isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(Exception, match="locked"):
            await worker.run(lambda: _rename_workspace(store, workspace.id, "不应成功"))
    finally:
        blocker.rollback()
        blocker.close()
    assert worker.pending_count == 0
    assert store.get_workspace(workspace.id).name == "测试工作区"

    await worker.run(lambda: _rename_workspace(store, workspace.id, "超时后可重试"))
    assert store.get_workspace(workspace.id).name == "超时后可重试"
    await worker.close()


@pytest.mark.asyncio
async def test_sqlite_write_worker_repeated_cancellation_waits_for_settlement_before_reentry():
    worker = SQLiteWriteWorker(max_workers=1, max_pending=1)
    started = threading.Event()
    release = threading.Event()

    def blocking():
        started.set()
        assert release.wait(5)
        return "settled"

    task = asyncio.create_task(worker.run(blocking))
    assert await asyncio.to_thread(started.wait, 1)
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    assert worker.pending_count == 1
    with pytest.raises(WorkbenchError) as busy:
        await worker.submit(lambda: "too-early")
    assert busy.value.code == "sqlite_write_worker_busy"

    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert worker.pending_count == 0
    assert await asyncio.wait_for(worker.run(lambda: "after-settle"), timeout=1) == "after-settle"
    await worker.close()


@pytest.mark.asyncio
async def test_sqlite_write_worker_submit_cancellation_waits_for_settlement_before_reentry():
    worker = SQLiteWriteWorker(max_workers=1, max_pending=1)
    started = threading.Event()
    release = threading.Event()

    def blocking():
        started.set()
        assert release.wait(5)
        return "settled"

    submission = worker.submit(blocking)
    assert isinstance(submission, asyncio.Task)
    assert await asyncio.to_thread(started.wait, 1)
    submission.cancel()
    await asyncio.sleep(0)
    assert not submission.done()
    assert worker.pending_count == 1
    with pytest.raises(WorkbenchError) as busy:
        await worker.run(lambda: "too-early")
    assert busy.value.code == "sqlite_write_worker_busy"

    release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(submission, timeout=1)
    assert worker.pending_count == 0
    await worker.close()


@pytest.mark.asyncio
async def test_run_commands_does_not_start_when_cancelled_while_waiting_for_admission():
    from types import SimpleNamespace

    from application.runs.api_use_cases import RunCommands

    class Admission:
        def __init__(self):
            self.entered = asyncio.Event()
            self.release = asyncio.Event()
            self.started: list[tuple[str, str]] = []

        async def admit(self, conversation_id, operation_id, message):
            self.entered.set()
            await self.release.wait()
            return SimpleNamespace(idempotent_replay=False, run=SimpleNamespace(id="run-1"))

        def start(self, run_id, message):
            self.started.append((run_id, message))

    admission = Admission()
    service = RunCommands(admission, object())
    task = asyncio.create_task(service.create("conversation-1", "operation-1", "hello"))
    await admission.entered.wait()
    task.cancel()
    await asyncio.sleep(0)
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=1)
    assert admission.started == []


@pytest.mark.asyncio
async def test_run_commands_starts_after_real_admission_commit_is_cancelled(tmp_path, settings):
    from application.runs.api_use_cases import RunCommands
    from composition.adapters import RunAdmissionAdapter
    from coordinator import RunCoordinator
    from runtime_fake import FakeRuntime

    store = _store(tmp_path)
    store.ensure_default("deepseek-chat", tmp_path / "workspace")
    worker = SQLiteWriteWorker(max_workers=1, max_pending=8)
    coordinator = RunCoordinator(store, FakeRuntime(settings), sqlite_write_worker=worker)
    commands = RunCommands(RunAdmissionAdapter(coordinator), object())
    conversation = store.list_conversations()[0]
    entered = threading.Event()
    release = threading.Event()
    admitted: list[str] = []
    original_create_run = store.create_run

    def blocked_create_run(*args, **kwargs):
        record, replay = original_create_run(*args, **kwargs)
        admitted.append(record.id)
        entered.set()
        assert release.wait(5)
        return record, replay

    store.create_run = blocked_create_run
    task = asyncio.create_task(commands.create(conversation.id, "h4-p2-real-admission-cancel-12345678", "hello"))
    try:
        assert await asyncio.to_thread(entered.wait, 1)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=5)
        assert len(admitted) == 1
        run_id = admitted[0]
        assert run_id in coordinator.tasks
        await asyncio.wait_for(coordinator.tasks[run_id], timeout=5)
        assert store.get_run(run_id).status == "succeeded"
    finally:
        release.set()
        await coordinator.close()


def test_admission_worker_result_is_immutable_snapshot(settings):
    from dataclasses import FrozenInstanceError, is_dataclass

    from conftest import authorized_client, create_test_app

    from db_models import RunRecord

    app = create_test_app(settings)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        admitted, replay = asyncio.run(
            app.state.coordinator.admission.admit_run(
                bootstrap["snapshot"]["conversation"]["id"], "h4-p2-immutable-12345678", "hello"
            )
        )
        assert replay is False
        assert not isinstance(admitted, RunRecord)
        assert is_dataclass(admitted) and type(admitted).__dataclass_params__.frozen
        with pytest.raises(FrozenInstanceError):
            admitted.status = "running"
        assert admitted.status == "pending"


def test_application_wires_one_shared_sqlite_write_worker(settings):
    from conftest import authorized_client, create_test_app

    app = create_test_app(settings)
    with authorized_client(app) as client:
        worker = app.state.sqlite_write_worker
        assert worker.max_workers == 1
        assert app.state.coordinator.journal.write_worker is worker
        assert app.state.coordinator.admission.write_worker is worker
        assert app.state.coordinator.loop.write_worker is worker
        assert app.state.coordinator.ask_expert.write_worker is worker
        assert app.state.services.workspace_expert_commands.write_worker is worker
        assert app.state.services.conversation_commands.write_worker is worker
        assert app.state.services.expert_commands.write_worker is worker
        assert app.state.services.provider_commands.write_worker is worker
        assert app.state.services.workspace_commands.write_worker is worker

        calls = 0
        original_run = worker.run

        async def counting_run(operation):
            nonlocal calls
            calls += 1
            return await original_run(operation)

        worker.run = counting_run
        bootstrap = client.get("/api/workbench/bootstrap").json()
        response = client.patch(
            f"/api/workbench/workspaces/{bootstrap['current_workspace_id']}/runtime-config",
            json={"prompt": "通过共享 worker 写入"},
        )
        assert response.status_code == 200, response.text
        assert calls > 0
    with pytest.raises(WorkbenchError) as closed:
        worker.submit(lambda: None)
    assert closed.value.code == "sqlite_write_worker_closed"


@pytest.mark.asyncio
async def test_run_retry_cancelled_while_waiting_for_admission_does_not_start():
    from types import SimpleNamespace

    from coordinator import RunCoordinator

    class Admission:
        def __init__(self):
            self.entered = asyncio.Event()
            self.release = asyncio.Event()

        async def retry_run(self, run_id):
            self.entered.set()
            await self.release.wait()
            return SimpleNamespace(id=run_id), "hello"

    class Loop:
        tasks: dict = {}

        def __init__(self):
            self.started = []

        def start_run(self, run_id, message, resume_decision=None):
            self.started.append((run_id, message))

    coordinator = RunCoordinator.__new__(RunCoordinator)
    coordinator.admission = Admission()
    coordinator.loop = Loop()
    task = asyncio.create_task(coordinator.retry("run-1"))
    await coordinator.admission.entered.wait()
    task.cancel()
    await asyncio.sleep(0)
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=1)
    assert coordinator.loop.started == []


@pytest.mark.asyncio
async def test_retry_after_succeeded_waits_for_terminal_cleanup_and_starts_new_attempt(tmp_path, settings):
    from coordinator import RunCoordinator
    from runtime_fake import FakeRuntime

    store = _store(tmp_path)
    store.ensure_default("deepseek-chat", tmp_path / "workspace")
    worker = SQLiteWriteWorker(max_workers=1, max_pending=8)
    coordinator = RunCoordinator(store, FakeRuntime(settings), sqlite_write_worker=worker)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "h4-p2-retry-cleanup-12345678", "hello")
    # 授权回收已合入状态事务。在同一提交后窗口阻塞终态事件写入。
    original_append = store.append_event
    entered = threading.Event()
    release = threading.Event()

    def blocked_terminal(run_id, event_type, *args, **kwargs):
        if event_type == "run.completed":
            entered.set()
            assert release.wait(5)
        return original_append(run_id, event_type, *args, **kwargs)

    store.append_event = blocked_terminal
    coordinator.start_run(run.id, "hello")
    execution = coordinator.tasks[run.id]
    try:
        assert await asyncio.to_thread(entered.wait, 1)
        assert store.get_run(run.id).status == "succeeded"
        retry = asyncio.create_task(coordinator.retry(run.id))
        await asyncio.sleep(0)
        assert not retry.done()
        assert len(store.attempts_for_run(run.id)) == 1
        release.set()
        await asyncio.wait_for(retry, timeout=5)
        await asyncio.wait_for(execution, timeout=1)
        assert len(store.attempts_for_run(run.id)) == 2
        await asyncio.wait_for(coordinator.tasks[run.id], timeout=5)
        assert store.get_run(run.id).status == "succeeded"
    finally:
        release.set()
        await coordinator.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("queued", [False, True])
async def test_retry_queued_before_terminal_commit_waits_for_old_task(tmp_path, settings, queued):
    from coordinator import RunCoordinator
    from domain.conversation_inputs import ConversationInputCommand
    from runtime_fake import FakeRuntime

    store = _store(tmp_path)
    store.ensure_default("deepseek-chat", tmp_path / "workspace")
    worker = SQLiteWriteWorker(max_workers=1, max_pending=8)
    coordinator = RunCoordinator(store, FakeRuntime(settings), sqlite_write_worker=worker)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "h4-p2-retry-before-commit-12345678", "hello")
    if queued:
        await coordinator.submit_input(
            conversation.id,
            ConversationInputCommand(
                operation_id="h4-p2-before-commit-queue",
                kind="queue",
                message="queued",
                target_run_id=run.id,
                target_attempt_id=store.current_attempt_id(run.id),
                expected_run_seq=run.seq,
                source="web",
            ),
        )
    original_transition = store.transition
    entered = threading.Event()
    release = threading.Event()
    blocked = False

    def blocked_transition(*args, **kwargs):
        nonlocal blocked
        target = args[2] if len(args) > 2 else kwargs.get("target")
        if target == "succeeded" and not blocked:
            blocked = True
            entered.set()
            assert release.wait(5)
        return original_transition(*args, **kwargs)

    store.transition = blocked_transition
    try:
        coordinator.start_run(run.id, "hello")
        execution = coordinator.tasks[run.id]
        assert await asyncio.to_thread(entered.wait, 1)
        retry = asyncio.create_task(coordinator.retry(run.id))
        # 成功提交与队首领取共用会话锁，Retry 在准入前等待，不占第二个写槽。
        await asyncio.sleep(0)
        assert not retry.done()
        assert worker.pending_count == 1
        assert len(store.attempts_for_run(run.id)) == 1
        release.set()
        if queued:
            with pytest.raises(WorkbenchError) as conflict:
                await asyncio.wait_for(retry, timeout=5)
            assert conflict.value.code == "run_retry_active"
            await asyncio.wait_for(execution, timeout=5)
            assert len(store.attempts_for_run(run.id)) == 1
            [receipt] = coordinator.inputs(conversation.id)
            assert receipt["status"] == "consumed"
            assert receipt["consumed_run_id"] != run.id
            await asyncio.gather(*coordinator.tasks.values())
            return
        await asyncio.wait_for(retry, timeout=5)
        await asyncio.wait_for(execution, timeout=5)
        next_task = coordinator.tasks.get(run.id)
        assert next_task is not None and next_task is not execution
        await asyncio.wait_for(next_task, timeout=5)
        assert len(store.attempts_for_run(run.id)) == 2
        assert store.get_run(run.id).status == "succeeded"
    finally:
        release.set()
        await coordinator.close()


@pytest.mark.asyncio
async def test_approve_cancelled_after_claim_commit_still_resumes_run(tmp_path, settings):
    from coordinator import RunCoordinator
    from runtime_fake import FakeRuntime

    store = _store(tmp_path)
    store.ensure_default("deepseek-chat", tmp_path / "workspace")
    worker = SQLiteWriteWorker(max_workers=1, max_pending=8)
    coordinator = RunCoordinator(store, FakeRuntime(settings), sqlite_write_worker=worker)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "h4-p2-approve-cancel-12345678", "请求审批并写入报告")
    coordinator.start_run(run.id, "请求审批并写入报告")
    await asyncio.wait_for(asyncio.gather(*list(coordinator.tasks.values())), timeout=5)
    assert store.get_run(run.id).status == "waiting_for_approval"

    original_claim = store.claim_approval
    entered = threading.Event()
    release = threading.Event()

    def blocked_claim(*args, **kwargs):
        result = original_claim(*args, **kwargs)
        entered.set()
        assert release.wait(5)
        return result

    store.claim_approval = blocked_claim
    approval = asyncio.create_task(coordinator.approve(run.id, "approve"))
    try:
        assert await asyncio.to_thread(entered.wait, 1)
        approval.cancel()
        await asyncio.sleep(0)
        assert not approval.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(approval, timeout=5)
        await asyncio.wait_for(asyncio.gather(*list(coordinator.tasks.values())), timeout=5)
        assert store.get_run(run.id).status == "succeeded"
    finally:
        release.set()
        await coordinator.close()


@pytest.fixture
async def expert_call(tmp_path):
    from types import SimpleNamespace

    from application.runs.admission import RunAdmission
    from application.runs.ask_expert import AskExpertService
    from application.runs.ports import AskExpertContext
    from domain.ownership import WorkspaceExpertExecution
    from runtime_request import RuntimeRequest

    runtime_home = tmp_path / "expert-home"
    runtime_home.mkdir()
    execution = WorkspaceExpertExecution(
        workspace_expert_id="we-1",
        workspace_id="ws-1",
        expert_id="ex-1",
        runtime_home=str(runtime_home),
        workspace_root=str(tmp_path),
        prompt="你是复核专家。",
        model="fake-model",
        provider_id=None,
        thinking=None,
        reasoning_level=None,
        runtime_revision=1,
        a2ui_enabled=False,
        workspace_expert_archived=False,
        expert_archived=False,
        workspace_archived=False,
    )
    run = SimpleNamespace(id="run-ask", conversation_id="conv-1", operation_id="op-1", status="running")
    invocation = SimpleNamespace(id="inv-1", parent_invocation_id=None, workspace_expert_id="we-1")
    admission_entered = threading.Event()
    admission_release = threading.Event()
    settlement_entered = threading.Event()
    settlement_release = threading.Event()
    statuses: list[str] = []
    emitted_runs: list[object] = []
    settlement = {}

    class Store:
        def get_run(self, run_id):
            return run

        def current_attempt_id(self, run_id):
            return "attempt-1"

        def workspace_expert_execution(self, workspace_expert_id):
            return execution

        def has_active_execution_for_workspace_expert(self, workspace_expert_id):
            return False

        def create_invocation(self, **kwargs):
            return invocation

        def update_invocation(self, invocation_id, **kwargs):
            if kwargs.get("status"):
                statuses.append(kwargs["status"])
            if kwargs.get("started"):
                admission_entered.set()
                assert admission_release.wait(5)
            if kwargs.get("ended"):
                settlement.update(kwargs)
                settlement_entered.set()
                assert settlement_release.wait(5)
            return invocation

        def invocations_for_run(self, run_id):
            return [SimpleNamespace(status=statuses[-1] if statuses else "pending", attempt_id="attempt-1")]

    class Runtime:
        prepare_calls = 0
        stream_calls = 0
        prepare_entered = asyncio.Event()
        prepare_release = asyncio.Event()
        stream_entered = asyncio.Event()
        pending_tool = False
        cancel_calls = 0

        async def prepare_request(self, expert):
            self.prepare_calls += 1
            self.prepare_entered.set()
            await self.prepare_release.wait()
            return RuntimeRequest(
                runtime_id="we-1",
                workspace_id="ws-1",
                workspace_dir=str(tmp_path),
                agent_home=str(runtime_home),
                system_prompt="你是复核专家。",
                provider_id=None,
                model="fake-model",
                thinking=None,
                runtime_revision=1,
                config_hash="",
            )

        async def stream(self, request, conversation_id, run_id, message, resume_decision):
            self.stream_calls += 1
            yield {"type": "usage", "payload": {"total_tokens": 7}}
            if self.pending_tool:
                yield {"type": "tool.started", "payload": {"tool_call_id": "tool-1"}}
            self.stream_entered.set()
            await asyncio.Event().wait()

        def cancel(self, request, thread_id):
            self.cancel_calls += 1

    event_types: list[str] = []
    payloads: list[dict] = []

    async def emit(run, event_type, payload, *, attempt_id=None):
        emitted_runs.append(run)
        payloads.append(payload)
        event_types.append(event_type)
        return {"type": event_type}

    worker = SQLiteWriteWorker(max_workers=1, max_pending=8)
    runtime = Runtime()
    store = Store()
    service = AskExpertService(
        store,
        runtime,
        emit,
        locks=RunAdmission(store, None),
        write_worker=worker,
    )
    context = AskExpertContext(
        run_id="run-ask",
        attempt_id="attempt-1",
        conversation_id="conv-1",
        workspace_id="ws-1",
        operation_id="op-1",
        memory_namespace="workspace:ws-1",
        scope_kind="workspace",
        main_agent=True,
    )
    task = asyncio.create_task(service.invoke(context=context, workspace_expert_id="we-1", task="复核"))
    try:
        yield SimpleNamespace(
            task=task,
            runtime=runtime,
            admission_entered=admission_entered,
            admission_release=admission_release,
            settlement_entered=settlement_entered,
            settlement_release=settlement_release,
            statuses=statuses,
            settlement=settlement,
            event_types=event_types,
            emitted_runs=emitted_runs,
            payloads=payloads,
        )
    finally:
        admission_release.set()
        settlement_release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await worker.close()


@pytest.mark.asyncio
async def test_ask_expert_cancelled_after_invocation_admission_still_settles(expert_call):
    call = expert_call
    task = call.task
    call.settlement_release.set()
    assert await asyncio.to_thread(call.admission_entered.wait, 1)
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    call.admission_release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=5)
    assert call.statuses[-1] == "cancelled"
    assert call.runtime.prepare_calls == 0
    assert call.runtime.stream_calls == 0
    assert call.event_types[-1] == "invocation.cancelled"
    assert "invocation.started" not in call.event_types
    assert call.emitted_runs and not hasattr(call.emitted_runs[0], "status")
    assert type(call.emitted_runs[0]).__dataclass_params__.frozen


@pytest.mark.asyncio
async def test_ask_expert_repeated_cancel_during_admission_settlement_still_emits_cancelled(expert_call):
    call = expert_call
    task = call.task
    assert await asyncio.to_thread(call.admission_entered.wait, 1)
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    call.admission_release.set()
    assert await asyncio.to_thread(call.settlement_entered.wait, 1)
    assert call.statuses[-1] == "cancelled"
    assert "invocation.cancelled" not in call.event_types
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    call.settlement_release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=5)
    assert call.event_types.count("invocation.cancelled") == 1
    assert call.runtime.prepare_calls == 0
    assert call.runtime.stream_calls == 0


@pytest.mark.asyncio
async def test_ask_expert_repeated_cancel_during_request_preparation_emits_cancelled(expert_call):
    call = expert_call
    call.admission_release.set()
    await asyncio.wait_for(call.runtime.prepare_entered.wait(), timeout=1)
    call.task.cancel()
    assert await asyncio.to_thread(call.settlement_entered.wait, 1)
    assert call.statuses == ["running", "cancelled"]
    assert call.event_types == ["invocation.started"]
    call.task.cancel()
    await asyncio.sleep(0)
    assert not call.task.done()
    call.settlement_release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(call.task, timeout=5)
    assert call.event_types == ["invocation.started", "invocation.cancelled"]
    assert call.payloads[-1]["invocation_id"] == "inv-1"
    assert call.payloads[-1]["error_code"] == "ask_expert_cancelled"
    assert call.runtime.stream_calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("pending_tool", [False, True])
async def test_ask_expert_repeated_cancel_during_stream_settlement_emits_cancelled(expert_call, pending_tool):
    call = expert_call
    call.runtime.pending_tool = pending_tool
    call.runtime.prepare_release.set()
    call.admission_release.set()
    await asyncio.wait_for(call.runtime.stream_entered.wait(), timeout=1)
    call.task.cancel()
    assert await asyncio.to_thread(call.settlement_entered.wait, 1)
    status = "interrupted" if pending_tool else "cancelled"
    error = "ask_expert_unknown_side_effects" if pending_tool else "ask_expert_cancelled"
    assert call.statuses == ["running", status]
    assert call.settlement["error"] == error
    assert call.settlement["usage"]["total_tokens"] == 7
    assert call.runtime.cancel_calls == 1
    assert "invocation.cancelled" not in call.event_types
    call.task.cancel()
    await asyncio.sleep(0)
    assert not call.task.done()
    call.settlement_release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(call.task, timeout=5)
    assert call.event_types.count("invocation.cancelled") == 1
    assert call.event_types[-1] == "invocation.cancelled"
    assert call.payloads[-1]["error_code"] == error
    assert call.payloads[-1]["unknown_side_effects"] is pending_tool


@pytest.mark.asyncio
async def test_shell_approval_cancelled_after_decision_commit_still_resumes():
    from application.runs.api_use_cases import RunCommands

    class ShellDecisions:
        def pending(self, run_id):
            return {"tool_call_id": "tool-call-1", "approval_id": "approval-1"}

        async def decide(self, run_id, tool_call_id, decision, expected_action_hash):
            raise SQLiteWriteSettledCancelled({"status": "claimed"})

    class Control:
        def __init__(self):
            self.calls: list[tuple] = []

        async def approve(self, run_id, decision, *, answer, expected_action_hash, expected_interrupt_id):
            self.calls.append((run_id, decision, answer, expected_action_hash, expected_interrupt_id))

    control = Control()
    service = RunCommands(object(), control, ShellDecisions())
    with pytest.raises(asyncio.CancelledError):
        await service.approve(
            "run-1",
            "approve",
            answer=None,
            expected_action_hash="hash-1",
            expected_interrupt_id=None,
        )
    assert control.calls == [("run-1", "approve", None, None, "approval-1")]


@pytest.mark.asyncio
async def test_cancel_waiting_for_approval_after_transition_commit_still_cleans_up(tmp_path, settings):
    from coordinator import RunCoordinator
    from runtime_fake import FakeRuntime

    store = _store(tmp_path)
    store.ensure_default("deepseek-chat", tmp_path / "workspace")
    worker = SQLiteWriteWorker(max_workers=1, max_pending=8)
    runtime = FakeRuntime(settings)
    coordinator = RunCoordinator(store, runtime, sqlite_write_worker=worker)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "h4-p2-cancel-approval-12345678", "请求审批并写入报告")
    coordinator.start_run(run.id, "请求审批并写入报告")
    await asyncio.wait_for(asyncio.gather(*list(coordinator.tasks.values())), timeout=5)
    assert store.get_run(run.id).status == "waiting_for_approval"
    assert store.pending_approval_payload(run.id) is not None
    assert run.id not in coordinator.tasks

    original_transition = store.transition
    entered = threading.Event()
    release = threading.Event()
    blocked = False

    def blocked_transition(*args, **kwargs):
        nonlocal blocked
        result = original_transition(*args, **kwargs)
        target = args[2] if len(args) > 2 else kwargs.get("target")
        if target == "cancelling" and not blocked:
            blocked = True
            entered.set()
            assert release.wait(5)
        return result

    store.transition = blocked_transition
    cancel_calls: list[str] = []
    original_cancel = runtime.cancel

    def recording_cancel(expert, conversation_id):
        cancel_calls.append(conversation_id)
        original_cancel(expert, conversation_id)

    runtime.cancel = recording_cancel
    try:
        request = asyncio.create_task(coordinator.cancel(run.id))
        assert await asyncio.to_thread(entered.wait, 1)
        request.cancel()
        await asyncio.sleep(0)
        assert not request.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(request, timeout=5)
        assert store.get_run(run.id).status == "cancelled"
        assert store.pending_approval_payload(run.id) is None
        assert cancel_calls == [conversation.id]
    finally:
        release.set()
        await coordinator.close()


@pytest.fixture
async def waiting_retry(monkeypatch):
    from types import SimpleNamespace

    import coordinator as coordinator_module
    from coordinator import RunCoordinator

    old_started = asyncio.Event()
    old_release = asyncio.Event()

    async def failing_old_task():
        old_started.set()
        await old_release.wait()
        raise RuntimeError("old task failed")

    previous = asyncio.create_task(failing_old_task())
    await old_started.wait()
    settled_wait = asyncio.Event()
    original_await_settled_task = coordinator_module.await_settled_task

    async def marked_await_settled_task(task):
        settled_wait.set()
        return await original_await_settled_task(task)

    monkeypatch.setattr(coordinator_module, "await_settled_task", marked_await_settled_task)

    class Admission:
        def __init__(self):
            self.retry_calls: list[str] = []

        async def retry_run(self, run_id):
            self.retry_calls.append(run_id)
            return SimpleNamespace(id=run_id), "hello"

    class Loop:
        def __init__(self):
            self.tasks = {"run-1": previous}
            self.started: list[tuple[str, str]] = []

        def start_run(self, run_id, message, resume_decision=None):
            self.started.append((run_id, message))

    coordinator = RunCoordinator.__new__(RunCoordinator)
    coordinator.store = SimpleNamespace(get_run=lambda run_id: SimpleNamespace(status="succeeded"))
    coordinator.admission = Admission()
    coordinator.loop = Loop()
    retry = asyncio.create_task(coordinator.retry("run-1"))
    try:
        await asyncio.wait_for(settled_wait.wait(), timeout=1)
        assert not retry.done()
        yield retry, previous, old_release, coordinator
    finally:
        old_release.set()
        if not previous.done():
            previous.cancel()
        if not retry.done():
            retry.cancel()
        await asyncio.gather(previous, retry, return_exceptions=True)


@pytest.mark.asyncio
async def test_retry_cancelled_while_old_task_fails_propagates_cancel(waiting_retry):
    retry, previous, old_release, coordinator = waiting_retry
    retry.cancel()
    await asyncio.sleep(0)
    assert not retry.done()
    old_release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(retry, timeout=5)
    assert isinstance(previous.exception(), RuntimeError)
    assert coordinator.admission.retry_calls == []
    assert coordinator.loop.started == []


@pytest.mark.asyncio
async def test_retry_caller_cancelled_while_old_task_is_cancelled_propagates(waiting_retry):
    retry, previous, _, coordinator = waiting_retry
    retry.cancel()
    await asyncio.sleep(0)
    assert not retry.done()
    previous.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(retry, timeout=5)
    assert previous.cancelled()
    assert coordinator.admission.retry_calls == []
    assert coordinator.loop.started == []


@pytest.mark.asyncio
async def test_retry_starts_when_only_old_task_is_cancelled(waiting_retry):
    retry, previous, _, coordinator = waiting_retry
    previous.cancel()
    await asyncio.wait_for(retry, timeout=5)
    assert previous.cancelled()
    assert coordinator.admission.retry_calls == ["run-1"]
    assert coordinator.loop.started == [("run-1", "hello")]


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["update", "set_credential", "delete_credential", "delete"])
async def test_provider_change_cancelled_after_write_commit_still_updates_runtime(action):
    from contextlib import asynccontextmanager

    from application.providers.use_cases import ProviderCommands

    worker = SQLiteWriteWorker(max_workers=1, max_pending=8)
    entered = threading.Event()
    release = threading.Event()
    bumps: list[set[str]] = []
    invalidations: list[set[str]] = []

    class Writer:
        def update(self, provider_id, patch, models):
            entered.set()
            assert release.wait(5)
            return "record"

        def set_credential(self, provider_id, secret):
            entered.set()
            assert release.wait(5)

        def delete_credential(self, provider_id):
            entered.set()
            assert release.wait(5)

        def delete(self, provider_id):
            entered.set()
            assert release.wait(5)
            return {"rt-1"}

    class References:
        def runtime_ids_for_provider(self, provider_id):
            return {"rt-1"}

        def active_runtime_ids(self, runtime_ids=None):
            return set()

        def bump_runtime_revisions(self, runtime_ids):
            bumps.append(set(runtime_ids))

    class Runtime:
        async def invalidate_runtimes(self, runtime_ids):
            invalidations.append(set(runtime_ids))

    class Locks:
        @asynccontextmanager
        async def locked_runtimes(self, runtime_ids):
            yield

    class Catalog:
        def get(self, provider_id):
            return object()

    service = ProviderCommands(Catalog(), Writer(), References(), Runtime(), Locks(), write_worker=worker)
    try:
        if action == "update":
            task = asyncio.create_task(service.update("provider-1", {"name": "新名字"}, None, False))
        elif action == "set_credential":
            task = asyncio.create_task(service.set_credential("provider-1", "sk-test"))
        elif action == "delete_credential":
            task = asyncio.create_task(service.delete_credential("provider-1"))
        else:
            task = asyncio.create_task(service.delete("provider-1"))
        assert await asyncio.to_thread(entered.wait, 1)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=5)
        if action == "delete":
            assert bumps == []
        else:
            assert bumps == [{"rt-1"}]
        assert invalidations == [{"rt-1"}]
    finally:
        release.set()
        await worker.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("name, model, revision", [("新名字", None, 1), (None, "new-model", 2)])
async def test_expert_update_cancelled_after_write_commit_still_reconfigures(name, model, revision):
    from types import SimpleNamespace

    from application.experts.use_cases import ExpertCommands
    from application.runs.admission import RunAdmission

    worker = SQLiteWriteWorker(max_workers=1, max_pending=8)
    entered = threading.Event()
    release = threading.Event()
    reconfigured: list[str] = []
    current = SimpleNamespace(
        provider_id=None,
        model="test-model",
        reasoning_level=None,
        runtime_revision=1,
    )
    updated = SimpleNamespace(runtime_revision=revision)

    class Reader:
        def get(self, expert_id):
            return current

    class Writer:
        def update(self, *args):
            entered.set()
            assert release.wait(5)
            return updated

    class Runtime:
        async def reconfigure(self, expert_id):
            assert locks.runtime_locks[expert_id].locked()
            reconfigured.append(expert_id)

    reader = Reader()
    runtime = Runtime()
    locks = RunAdmission(reader, runtime)
    service = ExpertCommands(reader, Writer(), runtime, object(), locks, "test-model", write_worker=worker)
    task = asyncio.create_task(
        service.update(
            "expert-1",
            name=name,
            description=None,
            description_set=False,
            prompt=None,
            provider_id=None,
            provider_set=False,
            model=model,
            thinking=None,
            thinking_set=False,
            reasoning_level=None,
            reasoning_level_set=False,
        )
    )
    try:
        assert await asyncio.to_thread(entered.wait, 1)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=5)
        assert reconfigured == ["expert-1"]
        assert not locks.runtime_locks["expert-1"].locked()
    finally:
        release.set()
        await worker.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["update_config", "sync", "archive"])
@pytest.mark.parametrize("changed", [True, False])
async def test_workspace_expert_change_cancelled_after_write_commit_still_closes_runtime(action, changed):
    from types import SimpleNamespace

    from application.runs.admission import RunAdmission
    from application.workspace_experts.use_cases import WorkspaceExpertCommands

    worker = SQLiteWriteWorker(max_workers=1, max_pending=8)
    entered = threading.Event()
    release = threading.Event()
    closed: list[str] = []
    instance = SimpleNamespace(id="we-1", expert_id="ex-1")

    class Store:
        def get(self, workspace_expert_id):
            return instance

        def _written(self):
            entered.set()
            assert release.wait(5)
            return instance, changed

        def update_config(self, workspace_expert_id, config_overrides):
            return self._written()

        def sync(self, workspace_expert_id):
            return self._written()

        def archive(self, workspace_expert_id):
            return self._written()

    class Runtime:
        async def close_runtime(self, workspace_expert_id):
            assert locks.runtime_locks[workspace_expert_id].locked()
            assert locks.runtime_locks[instance.expert_id].locked()
            closed.append(workspace_expert_id)

    store = Store()
    runtime = Runtime()
    locks = RunAdmission(store, runtime)
    service = WorkspaceExpertCommands(store, runtime, locks, write_worker=worker)
    if action == "update_config":
        task = asyncio.create_task(service.update_config("we-1", {}))
    elif action == "sync":
        task = asyncio.create_task(service.sync("we-1"))
    else:
        task = asyncio.create_task(service.archive("we-1"))
    try:
        assert await asyncio.to_thread(entered.wait, 1)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=5)
        assert closed == (["we-1"] if changed else [])
        assert not any(lock.locked() for lock in locks.runtime_locks.values())
    finally:
        release.set()
        await worker.close()


@pytest.mark.asyncio
async def test_workspace_delete_cancelled_after_host_delete_commit_still_cleans_homes(tmp_path):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from application.workspaces.use_cases import WorkspaceCommands

    worker = SQLiteWriteWorker(max_workers=1, max_pending=8)
    entered = threading.Event()
    release = threading.Event()
    host = SimpleNamespace(runtime_id="rt-1", path=tmp_path / "agent-home")
    failure = SimpleNamespace(runtime_id="rt-1", path=host.path, detail="permission denied")
    workspace = SimpleNamespace(archived_at="2026-12-16T00:00:00Z")
    record: dict[str, object] = {"spool": 0, "deleted": None, "retained": []}

    class Deletion:
        def get(self, workspace_id):
            return workspace

        def current_id(self):
            return "other-workspace"

        def runtime_homes_for_workspace(self, workspace_id):
            return [host]

        def conversation_ids_for_workspace(self, workspace_id):
            return ["conv-1"]

        def active_run_for_conversation(self, conversation_id):
            return None

        def delete_host(self, workspace_id, *, retain_agent_homes, reason):
            entered.set()
            assert release.wait(5)
            return [host]

        def delete_agent_homes(self, homes):
            record["deleted"] = list(homes)
            return [failure]

        def record_retention(self, workspace, runtime_id, agent_home, reason, detail):
            record["retained"].append((runtime_id, agent_home, reason, detail))

    class Spools:
        def delete_workspace(self, workspace_id):
            record["spool"] = int(record["spool"]) + 1

    class Locks:
        @asynccontextmanager
        async def locked_runtimes(self, runtime_ids):
            yield

    service = WorkspaceCommands(
        None,
        None,
        None,
        Deletion(),
        Spools(),
        Locks(),
        None,
        "",
        write_worker=worker,
    )
    try:
        task = asyncio.create_task(service.delete("workspace-1"))
        assert await asyncio.to_thread(entered.wait, 1)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=5)
        assert record["spool"] == 1
        assert record["deleted"] == [host]
        assert record["retained"] == [("rt-1", host.path, "agent_home_delete_failed", "permission denied")]
    finally:
        release.set()
        await worker.close()
