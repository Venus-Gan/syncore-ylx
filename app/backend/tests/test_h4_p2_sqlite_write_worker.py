from __future__ import annotations

import asyncio
import threading

import pytest
from sqlalchemy import text

from application.sqlite_write_worker import SQLiteWriteWorker
from store import WorkbenchStore


def _store(tmp_path) -> WorkbenchStore:
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}", tmp_path)
    store.create_all()
    store.ensure_workspace(tmp_path / "workspace", "测试工作区")
    return store


@pytest.mark.asyncio
async def test_sqlite_write_worker_runs_transaction_in_worker_thread(tmp_path):
    store = _store(tmp_path)
    workspace = store.list_workspaces()[0]
    worker = SQLiteWriteWorker(max_workers=1, max_pending=4)
    main_thread = threading.get_ident()
    observed: dict[str, int] = {}

    def operation(session):
        observed["thread"] = threading.get_ident()
        session.execute(
            text("UPDATE workspaces SET name = :name WHERE id = :id"), {"name": "已改名", "id": workspace.id}
        )
        return "committed"

    assert await worker.run_transaction(store.sessions, operation) == "committed"
    assert observed["thread"] != main_thread
    assert store.get_workspace(workspace.id).name == "已改名"
    await worker.close()


@pytest.mark.asyncio
async def test_sqlite_write_worker_rolls_back_and_reuses_after_failure(tmp_path):
    store = _store(tmp_path)
    workspace = store.list_workspaces()[0]
    worker = SQLiteWriteWorker(max_workers=1, max_pending=4)

    def failing(session):
        session.execute(
            text("UPDATE workspaces SET name = :name WHERE id = :id"), {"name": "不应提交", "id": workspace.id}
        )
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        await worker.run_transaction(store.sessions, failing)
    assert store.get_workspace(workspace.id).name == "测试工作区"
    assert worker.pending_count == 0

    def succeeding(session):
        session.execute(
            text("UPDATE workspaces SET name = :name WHERE id = :id"), {"name": "回滚后提交", "id": workspace.id}
        )
        return 42

    assert await worker.run_transaction(store.sessions, succeeding) == 42
    assert store.get_workspace(workspace.id).name == "回滚后提交"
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

        def operation(session):
            session.execute(
                text("UPDATE workspaces SET name = :name WHERE id = :id"), {"name": "不应成功", "id": workspace.id}
            )

        with pytest.raises(Exception, match="locked"):
            await worker.run_transaction(store.sessions, operation)
    finally:
        blocker.rollback()
        blocker.close()
    assert worker.pending_count == 0
    assert store.get_workspace(workspace.id).name == "测试工作区"

    def later(session):
        session.execute(
            text("UPDATE workspaces SET name = :name WHERE id = :id"), {"name": "超时后可重试", "id": workspace.id}
        )

    await worker.run_transaction(store.sessions, later)
    assert store.get_workspace(workspace.id).name == "超时后可重试"
    await worker.close()


@pytest.mark.asyncio
async def test_sqlite_write_worker_cancellation_waits_for_settlement_before_reentry():
    from errors import WorkbenchError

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
    await asyncio.sleep(0.01)
    assert not task.done()
    assert worker.pending_count == 1
    with pytest.raises(WorkbenchError) as busy:
        worker.submit(lambda: "too-early")
    assert busy.value.code == "sqlite_write_worker_busy"

    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await asyncio.wait_for(worker.run(lambda: "after-settle"), timeout=1) == "after-settle"
    assert worker.pending_count == 0
    await worker.close()


def test_application_wires_one_shared_sqlite_write_worker(settings):
    from conftest import authorized_client, create_test_app

    app = create_test_app(settings)
    with authorized_client(app):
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
