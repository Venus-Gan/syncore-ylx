"""真实 OS 进程崩溃、HITL 重启和多进程删除竞争。"""

from __future__ import annotations

import multiprocessing
import os
import sqlite3
import sys
from pathlib import Path

import pytest
from conftest import authorized_client
from sqlalchemy import select

from config import Settings
from db_models import RunRecord, WorkspaceRecord, iso_now
from main import create_app
from migrations_runner import run_contract_migrations, run_migrations
from store import WorkbenchStore
from workspaces import WorkspaceService

# 用例依赖 fork 出的子进程崩溃后共享同一份 SQLite 状态，Windows 无 fork 启动方式。
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Windows 不支持 fork 启动方式，无法复现进程崩溃场景")

# 模块级构造不能留到用例内：Windows 在收集阶段 import 时就会执行，
# 若直接 get_context("fork") 会先抛 ValueError，skip 标记来不及生效。
CTX = multiprocessing.get_context("fork") if sys.platform != "win32" else None


def _crash_with_running_run(database_url: str, conversation_id: str) -> None:
    store = WorkbenchStore(database_url)
    run, _ = store.create_run(conversation_id, "os-crash-running-12345678", "crash")
    store.transition(run.id, "pending", "running")
    os._exit(17)


def _crash_with_pending_approval(database_url: str, conversation_id: str) -> None:
    store = WorkbenchStore(database_url)
    run, _ = store.create_run(conversation_id, "os-crash-hitl-12345678", "approve")
    store.create_pending_approval(
        run,
        {
            "type": "hitl_required",
            "approval_id": "hitl-process-crash",
            "request": {
                "id": "hitl-process-crash",
                "action_requests": [{"name": "write_file", "args": {"file_path": "approved.txt", "content": "x"}}],
            },
        },
    )
    os._exit(18)


def _delete_workspace(database_url: str, data_dir: str, workspace_id: str, queue) -> None:
    try:
        store = WorkbenchStore(database_url)
        with store.sessions.begin() as session:
            workspace = session.get(WorkspaceRecord, workspace_id)
            if workspace is not None:
                workspace.archived_at = iso_now()
        service = WorkspaceService(store.sessions, Path(data_dir), "model-a")
        service.delete_host(workspace_id, retain_agent_homes=True)
        queue.put("ok")
    except Exception as exc:  # noqa: BLE001 - child reports only a code
        # 并发删除时另一个进程可能已提交；只要目标 Workspace 已不存在，就按幂等 404 处理。
        try:
            check = WorkbenchStore(database_url)
            try:
                with check.sessions() as session:
                    gone = session.get(WorkspaceRecord, workspace_id) is None
            finally:
                check.engine.dispose()
        except Exception:  # noqa: BLE001 - 原错误优先
            gone = False
        queue.put("workspace_not_found" if gone else (getattr(exc, "code", None) or type(exc).__name__))


def _database(tmp_path: Path, url: str, workspace: Path) -> WorkbenchStore:
    run_contract_migrations(url)
    run_migrations(url, "head")
    store = WorkbenchStore(url, tmp_path)
    _, conversation = store.ensure_default("model-a", workspace)
    config = store.runtime_config_for_workspace(conversation.workspace_id)
    octop = Path(config.runtime_home) / ".octop"
    octop.mkdir(mode=0o700, parents=True, exist_ok=True)
    # 显式 close：Windows 上 with sqlite3.connect 不关闭连接，会阻塞后续删除 runtime Home。
    connection = sqlite3.connect(octop / "memory.sqlite")
    try:
        connection.execute(
            "CREATE TABLE checkpoints ("
            "thread_id TEXT NOT NULL, checkpoint_ns TEXT NOT NULL DEFAULT '', "
            "checkpoint_id TEXT NOT NULL, parent_checkpoint_id TEXT, type TEXT, "
            "checkpoint BLOB, metadata BLOB, PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id))"
        )
        connection.execute(
            "INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id, metadata) "
            "VALUES (?, '', 'checkpoint-1', ?)",
            (conversation.id, b"{}"),
        )
        connection.commit()
    finally:
        connection.close()
    return store


def _join(process, timeout: float = 10.0) -> int:
    process.join(timeout)
    assert not process.is_alive(), "child process did not exit"
    return int(process.exitcode or 0)


def test_os_process_crash_leaves_running_run_and_startup_interrupts(tmp_path):
    workspace = tmp_path / "workspace"
    url = f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}"
    store = _database(tmp_path, url, workspace)
    conversation = store.list_conversations()[0]
    store.engine.dispose()

    child = CTX.Process(target=_crash_with_running_run, args=(url, conversation.id))
    child.start()
    assert _join(child) == 17

    store = WorkbenchStore(url)
    with store.sessions() as session:
        crashed = session.scalar(select(RunRecord).where(RunRecord.status == "running"))
    assert crashed is not None
    run_id = crashed.id
    store.engine.dispose()

    settings = Settings(
        data_dir=tmp_path,
        workspace_dir=workspace,
        runtime="fake",
        secret_store="file",
        stream_delay=0,
    )
    with authorized_client(create_app(settings)) as client:
        recovered = client.get(f"/api/workbench/runs/{run_id}")
        assert recovered.status_code == 200
        assert recovered.json()["status"] == "interrupted"
        assert "重启" in (recovered.json().get("error") or "")


def test_os_process_crash_cancels_pending_approval_on_restart(tmp_path):
    workspace = tmp_path / "workspace"
    url = f"sqlite:///{(tmp_path / 'hitl.db').as_posix()}"
    store = _database(tmp_path, url, workspace)
    conversation = store.list_conversations()[0]
    store.engine.dispose()

    child = CTX.Process(target=_crash_with_pending_approval, args=(url, conversation.id))
    child.start()
    assert _join(child) == 18

    settings = Settings(
        data_dir=tmp_path,
        workspace_dir=workspace,
        database_url=url,
        runtime="fake",
        secret_store="file",
        stream_delay=0,
    )
    app = create_app(settings)
    with authorized_client(app) as client:
        runs = client.get(f"/api/workbench/conversations/{conversation.id}/snapshot").json()["runs"]
        assert runs and runs[0]["status"] == "interrupted"
        assert app.state.store.pending_approval_payload(runs[0]["id"]) is None


def test_two_os_processes_delete_same_workspace_is_idempotent(tmp_path):
    workspace = tmp_path / "workspace"
    url = f"sqlite:///{(tmp_path / 'delete.db').as_posix()}"
    store = _database(tmp_path, url, workspace)
    service = WorkspaceService(store.sessions, tmp_path, "model-a")
    current_id = service.current_id()
    target_dir = tmp_path.with_name(tmp_path.name + "-target-workspace")
    target_dir.mkdir(exist_ok=True)
    target = service.create(str(target_dir), "target")
    service.activate(current_id)

    queue = CTX.Queue()
    children = [CTX.Process(target=_delete_workspace, args=(url, str(tmp_path), target.id, queue)) for _ in range(2)]
    for child in children:
        child.start()
    for child in children:
        _join(child)
    outcomes = [queue.get(timeout=2) for _ in children]
    assert outcomes.count("ok") >= 1, outcomes
    assert set(outcomes) <= {"ok", "workspace_not_found"}, outcomes
    with store.sessions() as session:
        assert session.get(WorkspaceRecord, target.id) is None
    store.engine.dispose()
