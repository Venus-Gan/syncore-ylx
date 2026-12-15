from __future__ import annotations

import asyncio
import threading

import pytest
from sqlalchemy import text

from application.sqlite_write_worker import SQLiteWriteWorker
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
        worker.submit(lambda: "too-early")
    assert busy.value.code == "sqlite_write_worker_busy"

    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert worker.pending_count == 0
    assert await asyncio.wait_for(worker.run(lambda: "after-settle"), timeout=1) == "after-settle"
    await worker.close()


@pytest.mark.asyncio
async def test_run_commands_keeps_starting_after_commit_when_caller_cancelled():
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
    assert not task.done()
    admission.release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=1)
    assert admission.started == [("run-1", "hello")]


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
        original_submit = worker.submit

        def counting_submit(operation):
            nonlocal calls
            calls += 1
            return original_submit(operation)

        worker.submit = counting_submit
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
