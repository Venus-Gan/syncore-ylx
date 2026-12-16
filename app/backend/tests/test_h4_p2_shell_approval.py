"""#19 首次 Shell 升级审批与其他 Run 的 SSE 共用真实 SQLite。"""

import asyncio
import sqlite3
import threading
from contextlib import aclosing, asynccontextmanager, closing

import pytest
from langchain_core.tools import ToolException
from sqlalchemy import event
from test_h3_shell_approval_persistence import _store_run

from application.runs.journal import EventJournal
from application.sqlite_write_worker import SQLiteWriteWorker
from composition.host_shell import HostShellExecutor
from runtime.octop.shell import run_shell_arguments


@pytest.fixture
async def shell(tmp_path, monkeypatch):
    import sqlite_config

    monkeypatch.setattr(sqlite_config, "BUSY_TIMEOUT_MS", 2000)
    store, run, _ = _store_run(tmp_path)
    worker = SQLiteWriteWorker(max_pending=1)
    journal = EventJournal(store, heartbeat_seconds=0, snapshot_provider=store.snapshot, write_worker=worker)
    host = HostShellExecutor(store, lambda _: pytest.fail("未经领取不得执行"), journal, write_worker=worker)
    context = host.context_for_run(run.id, "shell-escalation")
    arguments = {
        "command": "git add tracked.txt",
        "description": "暂存文件",
        "sandbox_permissions": "git_write",
        "justification": "写入 Git 索引",
    }
    try:
        yield host, context, arguments
    finally:
        await worker.close()
        store.engine.dispose()


@asynccontextmanager
async def _blocked_approval(shell, tmp_path):
    host, context, arguments = shell
    store = host.store
    worker = host.journal.write_worker
    worker_thread = await worker.run(threading.get_ident)
    approval_threads = set()
    inserting = threading.Event()
    interrupts = []

    @event.listens_for(store.engine, "before_cursor_execute")
    def observe_sql(conn, cursor, statement, parameters, context, executemany):
        if not inserting.is_set():
            approval_threads.add(threading.get_ident())
            if statement.startswith("INSERT INTO shell_approvals"):
                inserting.set()

    def interrupt(payload):
        interrupts.append((payload, store.pending_shell_approval(context.run_id)))
        return {"decisions": [{"type": "reject"}]}

    with closing(sqlite3.connect(tmp_path / "workbench.db")) as blocker:
        blocker.execute("BEGIN IMMEDIATE")
        task = asyncio.create_task(run_shell_arguments(host, arguments, context, interrupt_fn=interrupt))
        try:
            assert await asyncio.to_thread(inserting.wait, 1)
            assert approval_threads == {worker_thread}
            assert worker.pending_count == 1
            yield task, blocker, interrupts
        finally:
            blocker.rollback()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_shell_approval_lock_keeps_other_run_streaming_until_commit(shell, tmp_path):
    host, _, arguments = shell
    other = host.store.create_conversation(None, "另一个会话")
    run, _ = host.store.create_run(other.id, "h4-p2-shell-stream-12345678", "等待心跳")
    async with (
        aclosing(host.journal.events(run.id, 0)) as stream,
        _blocked_approval(shell, tmp_path) as (task, blocker, interrupts),
    ):
        assert (await asyncio.wait_for(anext(stream), 1))["type"] == "run.composition_selected"
        assert await asyncio.wait_for(anext(stream), 1) == {"type": "heartbeat"}
        assert not task.done()
        assert not interrupts
        # 等待写锁期间调用方复用参数字典，审批展示仍须绑定原请求。
        arguments["command"] = "git add other.txt"
        blocker.rollback()
        with pytest.raises(ToolException, match="shell_approval_rejected"):
            await asyncio.wait_for(task, 1)
        [(payload, committed)] = interrupts
        assert payload["action_requests"][0]["args"]["command"] == "git add tracked.txt"
        assert committed["approval_id"] == payload["id"]
        assert committed["status"] == "pending"


@pytest.mark.asyncio
async def test_cancelled_shell_approval_waits_for_commit_without_interrupt_or_reentry(shell, tmp_path):
    host, context, arguments = shell
    async with _blocked_approval(shell, tmp_path) as (task, blocker, interrupts):
        for _ in range(2):
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
        with pytest.raises(ToolException, match="sqlite_write_worker_busy"):
            await run_shell_arguments(host, arguments, context, interrupt_fn=interrupts.append)
        blocker.rollback()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)
        assert host.write_worker.pending_count == 0
        assert host.store.pending_shell_approval(context.run_id)["status"] == "pending"
        changed = {**arguments, "command": "git add other.txt"}
        with pytest.raises(ToolException, match="shell_approval_context_changed"):
            await run_shell_arguments(host, changed, context, interrupt_fn=interrupts.append)
        assert not interrupts


@pytest.mark.asyncio
async def test_failed_shell_approval_rolls_back_before_retry_without_interrupt(shell):
    host, context, arguments = shell
    interrupts = []

    @event.listens_for(host.store.engine, "after_cursor_execute")
    def fail_after_insert(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO shell_approvals"):
            raise RuntimeError("审批写入后失败")

    with pytest.raises(ToolException, match="shell_failed"):
        await run_shell_arguments(host, arguments, context, interrupt_fn=interrupts.append)
    assert not interrupts
    assert host.store.shell_approval(context.run_id, context.tool_call_id) is None
    event.remove(host.store.engine, "after_cursor_execute", fail_after_insert)
    with pytest.raises(ToolException, match="shell_approval_rejected"):
        await run_shell_arguments(host, arguments, context, interrupt_fn=interrupts.append)
    assert interrupts[0]["id"] == host.store.pending_shell_approval(context.run_id)["approval_id"]
