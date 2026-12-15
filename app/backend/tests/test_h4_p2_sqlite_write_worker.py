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
    task = asyncio.create_task(
        commands.create(conversation.id, "h4-p2-real-admission-cancel-12345678", "hello")
    )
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
    original_cancel_shell = store.cancel_shell_approvals
    entered = threading.Event()
    release = threading.Event()

    def blocked_cancel_shell(run_id):
        entered.set()
        assert release.wait(5)
        return original_cancel_shell(run_id)

    store.cancel_shell_approvals = blocked_cancel_shell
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
async def test_retry_queued_before_terminal_commit_waits_for_old_task(tmp_path, settings):
    from coordinator import RunCoordinator
    from runtime_fake import FakeRuntime

    store = _store(tmp_path)
    store.ensure_default("deepseek-chat", tmp_path / "workspace")
    worker = SQLiteWriteWorker(max_workers=1, max_pending=8)
    coordinator = RunCoordinator(store, FakeRuntime(settings), sqlite_write_worker=worker)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "h4-p2-retry-before-commit-12345678", "hello")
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
        for _ in range(200):
            if worker.pending_count >= 2:
                break
            await asyncio.sleep(0.005)
        assert worker.pending_count == 2
        assert not retry.done()
        release.set()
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


@pytest.mark.asyncio
async def test_ask_expert_cancelled_after_invocation_admission_still_settles(tmp_path):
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
    entered = threading.Event()
    release = threading.Event()
    statuses: list[str] = []
    emitted_runs: list[object] = []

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
                entered.set()
                assert release.wait(5)
            return invocation

        def invocations_for_run(self, run_id):
            return [SimpleNamespace(status=statuses[-1] if statuses else "pending", attempt_id="attempt-1")]

    class Runtime:
        prepare_calls = 0
        stream_calls = 0

        async def prepare_request(self, expert):
            self.prepare_calls += 1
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
            yield {"type": "text", "content": "复核完成"}

    event_types: list[str] = []

    async def emit(run, event_type, payload, *, attempt_id=None):
        emitted_runs.append(run)
        event_types.append(event_type)
        return {"type": event_type}

    runtime = Runtime()
    service = AskExpertService(
        Store(),
        runtime,
        emit,
        locks=RunAdmission(Store(), None),
        write_worker=SQLiteWriteWorker(max_workers=1, max_pending=8),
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
        assert await asyncio.to_thread(entered.wait, 1)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=5)
        assert statuses[-1] == "cancelled"
        assert runtime.prepare_calls == 0
        assert runtime.stream_calls == 0
        assert event_types[-1] == "invocation.cancelled"
        assert "invocation.started" not in event_types
        assert emitted_runs and not hasattr(emitted_runs[0], "status")
        assert type(emitted_runs[0]).__dataclass_params__.frozen
    finally:
        release.set()
        await service.write_worker.close()


@pytest.mark.asyncio
async def test_shell_approval_cancelled_after_decision_commit_still_resumes():
    from application.runs.api_use_cases import RunCommands

    class ShellDecisions:
        def pending(self, run_id):
            return {"tool_call_id": "tool-call-1"}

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
    assert control.calls == [("run-1", "approve", None, None, None)]
