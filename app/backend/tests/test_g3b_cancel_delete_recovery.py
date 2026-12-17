from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import authorized_client, create_test_app, make_provider_service, runtime_sqlite
from sqlalchemy import select

from config import Settings
from coordinator import RunCoordinator
from db_models import ApprovalRecord, RunRecord, WorkspaceRecord, WorkspaceRetentionRecord
from errors import WorkbenchError
from migrations_runner import run_contract_migrations, run_migrations
from observability import DisabledObservability
from providers import ProviderModel, ProviderRecord
from runtime_adapter import FakeRuntime, OctopRuntime, _RuntimeEntry
from runtime_request import RuntimeRequest
from store import RUN_STATUSES, RUN_TRANSITIONS, WorkbenchStore


def make_store(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}")
    store.create_all()
    store.ensure_default("deepseek-chat", tmp_path)
    return store


def make_coordinator(tmp_path, runtime=None, cancel_timeout_seconds=0.05):
    store = make_store(tmp_path)
    runtime = runtime or FakeRuntime(Settings(data_dir=tmp_path, runtime="fake", stream_delay=0))
    return store, RunCoordinator(store, runtime, cancel_timeout_seconds=cancel_timeout_seconds)


def new_run(store, operation="g3b-12345678", message="hello"):
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, operation, message)
    return conversation, run


def test_transition_matrix_rejects_illegal_and_duplicate_terminal_is_idempotent(tmp_path):
    store = make_store(tmp_path)
    _, run = new_run(store)
    assert store.transition(run.id, "pending", "running").status == "running"
    assert store.transition(run.id, "running", "waiting_for_approval").status == "waiting_for_approval"
    assert store.transition(run.id, "waiting_for_approval", "running").status == "running"
    assert store.transition(run.id, "running", "succeeded").status == "succeeded"
    with pytest.raises(WorkbenchError) as terminal_overwrite:
        store.transition(run.id, "succeeded", "failed")
    assert terminal_overwrite.value.code == "run_status_conflict"
    assert store.transition(run.id, "failed", "succeeded").status == "succeeded"
    with pytest.raises(WorkbenchError):
        store.transition(run.id, "running", "cancelled")

    _, other = new_run(store, "illegal-12345678")
    with pytest.raises(WorkbenchError) as pending_to_success:
        store.transition(other.id, "pending", "succeeded")
    assert pending_to_success.value.code == "run_status_conflict"


@pytest.mark.parametrize("state", RUN_STATUSES)
def test_every_transition_pair_matches_declared_matrix(tmp_path, state):
    store = make_store(tmp_path / state)
    for target in RUN_STATUSES:
        conversation = store.create_conversation(None, f"{state}-{target}")
        run, _ = store.create_run(conversation.id, f"transition-{state}-{target}", "x")
        with store.sessions.begin() as session:
            session.get(RunRecord, run.id).status = state
        legal = target == state or target in RUN_TRANSITIONS[state]
        if legal:
            assert store.transition(run.id, state, target).status == target
        else:
            with pytest.raises(WorkbenchError) as rejected:
                store.transition(run.id, state, target)
            assert rejected.value.code == "run_status_conflict"
            assert store.get_run(run.id).status == state


def test_g3b_migration_creates_retention_table_and_is_repeatable(tmp_path):
    database = tmp_path / "g3b-migration.db"
    url = f"sqlite:///{database.as_posix()}"
    run_migrations(url, "0010_g2b_tools_artifacts")
    run_contract_migrations(url)
    run_contract_migrations(url)
    with runtime_sqlite(database) as connection:
        version = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        indexes = {row[1] for row in connection.execute("PRAGMA index_list('workspace_retention_records')")}
    assert version == "0018_h2_contract_cleanup"
    assert "ix_workspace_retention_records_workspace_id" in indexes


def test_two_executors_competing_for_terminal_have_one_winner(tmp_path):
    store = make_store(tmp_path)
    _, run = new_run(store)
    store.transition(run.id, "pending", "running")
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def finish(target: str) -> None:
        barrier.wait()
        try:
            store.transition(run.id, "running", target)
            outcomes.append(target)
        except WorkbenchError as exc:
            outcomes.append(exc.code)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(finish, ("succeeded", "failed")))

    assert len(outcomes) == 2 and outcomes.count("run_status_conflict") == 1
    winner = next(outcome for outcome in outcomes if outcome != "run_status_conflict")
    assert store.get_run(run.id).status == winner


class ControlledRuntime(FakeRuntime):
    def __init__(self, settings, mode: str):
        super().__init__(settings)
        self.mode = mode
        self.entered = asyncio.Event()
        self.cancel_calls: list[str] = []
        self.stopped = asyncio.Event()

    async def stream(self, expert, conversation_id, run_id, message, resume_decision):
        if self.mode == "before_tool":
            self.entered.set()
            await self.stopped.wait()
        if self.mode == "streaming":
            yield {"type": "text", "content": "partial"}
            self.entered.set()
            await self.stopped.wait()
        if self.mode == "tool_unknown":
            yield {
                "type": "tool.started",
                "payload": {"tool_call_id": "call-unknown", "name": "write_file"},
            }
            self.entered.set()
            await self.stopped.wait()
        if self.mode == "tool_completed":
            yield {
                "type": "tool.started",
                "payload": {"tool_call_id": "call-done", "name": "write_file"},
            }
            yield {
                "type": "tool.completed",
                "payload": {"tool_call_id": "call-done", "name": "write_file"},
            }
            self.entered.set()
            await self.stopped.wait()
        if self.mode == "hitl":
            async for event in super().stream(expert, conversation_id, run_id, "请求审批", resume_decision):
                yield event

    def cancel(self, expert, conversation_id: str) -> None:
        self.cancel_calls.append(conversation_id)
        self.stopped.set()


async def _start_and_wait(coordinator, runtime, message):
    _, run = new_run(coordinator.store, f"cancel-{runtime.mode}-12345678", message)
    coordinator.start_run(run.id, message)
    if runtime.mode == "pending":
        return run
    await asyncio.wait_for(runtime.entered.wait(), timeout=2)
    return run


@pytest.mark.asyncio
async def test_cancel_before_execution_is_cancelled_and_idempotent(tmp_path):
    store, coordinator = make_coordinator(tmp_path)
    _, run = new_run(store, "pending-cancel-12345678", "hello")
    await coordinator.cancel(run.id)
    await coordinator.cancel(run.id)
    assert store.get_run(run.id).status == "cancelled"
    terminal = [event for event in store.durable_events(run.id, 0) if event.type == "run.cancelled"]
    assert len(terminal) == 1


@pytest.mark.asyncio
async def test_cancel_during_stream_and_before_tool_is_cancelled(tmp_path):
    for mode in ("streaming", "before_tool"):
        runtime = ControlledRuntime(Settings(data_dir=tmp_path / mode, runtime="fake", stream_delay=0), mode)
        store, coordinator = make_coordinator(tmp_path / mode, runtime)
        run = await _start_and_wait(coordinator, runtime, "hello")
        await coordinator.cancel(run.id)
        assert store.get_run(run.id).status == "cancelled", mode
        assert runtime.cancel_calls == [run.conversation_id]
        assert coordinator.tasks.get(run.id) is None
        await coordinator.close()


@pytest.mark.asyncio
async def test_cancel_with_accepted_unknown_tool_is_interrupted_not_cancelled(tmp_path):
    runtime = ControlledRuntime(Settings(data_dir=tmp_path, runtime="fake", stream_delay=0), "tool_unknown")
    store, coordinator = make_coordinator(tmp_path, runtime)
    run = await _start_and_wait(coordinator, runtime, "write")
    await coordinator.cancel(run.id)
    final = store.get_run(run.id)
    assert final.status == "interrupted"
    assert "结果未知" in (final.error or "")
    event = [event for event in store.durable_events(run.id, 0) if event.type == "run.interrupted"]
    assert event and event[-1].payload["unknown_side_effects"] is True
    await coordinator.close()


@pytest.mark.asyncio
async def test_cancel_after_tool_completed_is_cancelled_and_hitl_cancel_clears_approval(tmp_path):
    runtime = ControlledRuntime(Settings(data_dir=tmp_path / "done", runtime="fake", stream_delay=0), "tool_completed")
    store, coordinator = make_coordinator(tmp_path / "done", runtime)
    run = await _start_and_wait(coordinator, runtime, "write")
    await coordinator.cancel(run.id)
    assert store.get_run(run.id).status == "cancelled"
    await coordinator.close()

    hitl_runtime = ControlledRuntime(Settings(data_dir=tmp_path / "hitl", runtime="fake", stream_delay=0), "hitl")
    hitl_store, hitl_coordinator = make_coordinator(tmp_path / "hitl", hitl_runtime)
    _, hitl_run = new_run(hitl_store, "hitl-cancel-12345678", "请求审批")
    hitl_coordinator.start_run(hitl_run.id, "请求审批")
    await asyncio.gather(*list(hitl_coordinator.tasks.values()))
    assert hitl_store.get_run(hitl_run.id).status == "waiting_for_approval"
    from test_h3_shell_approval_persistence import _context, _request

    from db_models import ShellApprovalRecord

    shell_context = _context(hitl_store, hitl_run)
    hitl_store.create_shell_approval(_request(shell_context), shell_context)
    await hitl_coordinator.cancel(hitl_run.id)
    assert hitl_store.get_run(hitl_run.id).status == "cancelled"
    with hitl_store.sessions() as session:
        approval = session.scalar(select(ApprovalRecord).where(ApprovalRecord.run_id == hitl_run.id))
        shell_approval = session.scalar(select(ShellApprovalRecord).where(ShellApprovalRecord.run_id == hitl_run.id))
    assert approval is not None and approval.status == "cancelled"
    assert shell_approval is not None and shell_approval.status == "cancelled"
    await hitl_coordinator.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["failed", "interrupted"])
async def test_settle_terminal_cancels_shell_approval(tmp_path, target):
    from test_h3_shell_approval_persistence import _context, _request

    from db_models import ShellApprovalRecord

    store, coordinator = make_coordinator(tmp_path)
    _, run = new_run(store, f"terminal-shell-{target}-12345678", "hello")
    context = _context(store, run)
    store.create_shell_approval(_request(context), context)

    payload = {"status": target}
    if target == "interrupted":
        payload["unknown_side_effects"] = True
    assert await coordinator.loop._settle_terminal(run, target, None, payload)
    with store.sessions() as session:
        approval = session.scalar(select(ShellApprovalRecord).where(ShellApprovalRecord.run_id == run.id))
    assert approval is not None and approval.status == "cancelled"
    await coordinator.close()


@pytest.mark.asyncio
async def test_host_close_interrupts_blocked_run_without_hanging_task(tmp_path):
    runtime = ControlledRuntime(Settings(data_dir=tmp_path, runtime="fake", stream_delay=0), "streaming")
    store, coordinator = make_coordinator(tmp_path, runtime)
    run = await _start_and_wait(coordinator, runtime, "hello")
    await asyncio.wait_for(coordinator.close(), timeout=3)
    assert store.get_run(run.id).status == "interrupted"
    assert coordinator.tasks == {}


class DeleteRuntime(ControlledRuntime):
    def __init__(self, settings):
        super().__init__(settings, "idle")
        self.deleted: list[str] = []
        self.fail_ids: set[str] = set()

    async def delete_conversation(self, expert, conversation_id: str) -> None:
        del expert
        if conversation_id in self.fail_ids:
            raise WorkbenchError("runtime_checkpoint_delete_failed", "checkpoint 删除失败", 409)
        self.deleted.append(conversation_id)


def test_conversation_delete_failure_keeps_host_row_and_retry_succeeds(tmp_path):
    settings = Settings(
        data_dir=tmp_path / "agent", workspace_dir=tmp_path / "workspace", runtime="fake", stream_delay=0
    )
    runtime = DeleteRuntime(settings)
    with authorized_client(create_test_app(settings, runtime=runtime)) as client:
        conversation = client.get("/api/workbench/bootstrap").json()["snapshot"]["conversation"]
        assert client.post(f"/api/workbench/conversations/{conversation['id']}/archive").status_code == 200
        runtime.fail_ids.add(conversation["id"])
        failed = client.delete(f"/api/workbench/conversations/{conversation['id']}")
        assert failed.status_code == 409
        assert failed.json()["error"]["code"] == "runtime_checkpoint_delete_failed"
        assert client.get(f"/api/workbench/conversations/{conversation['id']}/snapshot").status_code == 200

        runtime.fail_ids.clear()
        assert client.delete(f"/api/workbench/conversations/{conversation['id']}").status_code == 204
        assert runtime.deleted == [conversation["id"]]
        assert client.delete(f"/api/workbench/conversations/{conversation['id']}").status_code == 404


def test_conversation_delete_leaves_unmanaged_artifact_file_and_returns_404(tmp_path):
    settings = Settings(
        data_dir=tmp_path / "agent", workspace_dir=tmp_path / "workspace", runtime="fake", stream_delay=0
    )
    runtime = DeleteRuntime(settings)
    file_path = tmp_path / "workspace" / "kept.txt"
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text("retained", encoding="utf-8")
    with authorized_client(create_test_app(settings, runtime=runtime)) as client:
        store = client.app.state.store
        conversation = store.list_conversations()[0]
        run, _ = store.create_run(conversation.id, "artifact-delete-12345678", "artifact")
        store.transition(run.id, "pending", "cancelled")
        config = store.runtime_config_for_workspace(conversation.workspace_id)
        artifact = store.save_artifact(
            store.get_run(run.id),
            config.runtime_id,
            "kept.txt",
            "kept.txt",
            "text/plain",
            8,
            root_kind="workspace",
        )
        assert client.post(f"/api/workbench/conversations/{conversation.id}/archive").status_code == 200
        assert client.delete(f"/api/workbench/conversations/{conversation.id}").status_code == 204
        assert file_path.read_text(encoding="utf-8") == "retained"
        response = client.get(f"/api/workbench/artifacts/{artifact.id}")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "artifact_not_found"


def _create_second_workspace(client, tmp_path):
    initial = client.get("/api/workbench/bootstrap").json()["current_workspace_id"]
    workspace = client.post(
        "/api/workbench/workspaces",
        json={"name": "待删除", "root_path": str(tmp_path / "to-delete")},
    ).json()
    conversations = [
        client.post(
            "/api/workbench/conversations",
            json={"title": f"session-{index}", "workspace_id": workspace["id"]},
        ).json()
        for index in range(2)
    ]
    client.post(f"/api/workbench/workspaces/{initial}/activate")
    return workspace, conversations


def test_workspace_delete_removes_agent_homes_without_loading_runtime(tmp_path):
    settings = Settings(
        data_dir=tmp_path / "agent", workspace_dir=tmp_path / "workspace", runtime="fake", stream_delay=0
    )
    runtime = DeleteRuntime(settings)
    with authorized_client(create_test_app(settings, runtime=runtime)) as client:
        workspace, _conversations = _create_second_workspace(client, tmp_path)
        store = client.app.state.store
        homes = [Path(store.runtime_config_for_workspace(workspace["id"]).runtime_home)]
        assert homes and all(path.is_dir() for path in homes)
        assert client.post(f"/api/workbench/workspaces/{workspace['id']}/archive").status_code == 200
        assert client.delete(f"/api/workbench/workspaces/{workspace['id']}").status_code == 204
        # 删除整个 Agent Home 即覆盖 checkpoint；不依赖 runtime 是否加载。
        assert runtime.deleted == []
        assert all(not path.exists() for path in homes)
        with store.sessions() as session:
            assert session.get(WorkspaceRecord, workspace["id"]) is None
            assert list(session.scalars(select(WorkspaceRetentionRecord))) == []


def test_workspace_delete_with_agent_home_removes_only_agent_home(tmp_path):
    settings = Settings(
        data_dir=tmp_path / "agent", workspace_dir=tmp_path / "workspace", runtime="fake", stream_delay=0
    )
    runtime = DeleteRuntime(settings)
    with authorized_client(create_test_app(settings, runtime=runtime)) as client:
        workspace, _ = _create_second_workspace(client, tmp_path)
        store = client.app.state.store
        homes = [Path(store.runtime_config_for_workspace(workspace["id"]).runtime_home)]
        assert homes and all(path.is_dir() for path in homes)
        assert client.post(f"/api/workbench/workspaces/{workspace['id']}/archive").status_code == 200
        assert client.delete(f"/api/workbench/workspaces/{workspace['id']}").status_code == 204
        assert all(not path.exists() for path in homes)
        assert Path(workspace["root_path"]).is_dir()
        with store.sessions() as session:
            assert list(session.scalars(select(WorkspaceRetentionRecord))) == []


@pytest.mark.asyncio
async def test_real_octop_manager_deletes_actual_thread_checkpoint_and_is_repeatable(tmp_path):
    from langchain_core.messages import HumanMessage

    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "agent",
        workspace_dir=tmp_path / "workspace",
        runtime="octop",
        stream_delay=0,
    )
    service = make_provider_service(tmp_path)
    service.create(
        ProviderRecord(
            id="local-checkpoint",
            name="Local Checkpoint",
            protocol="openai-chat",
            base_url="https://example.test/v1",
            models=[ProviderModel(id="checkpoint-model", context_window=128000, max_output_tokens=8192)],
        ),
        "test-key",
    )
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'real-delete.db').as_posix()}", settings.data_dir)
    store.create_all()
    expert, _conversation = store.ensure_default("checkpoint-model", settings.workspace_dir)
    store.update_workspace_runtime_config(
        expert.workspace_id,
        prompt=None,
        provider_id="local-checkpoint",
        provider_id_set=True,
        model="checkpoint-model",
        thinking=None,
        thinking_set=False,
        reasoning_level=None,
        reasoning_level_set=False,
        expected_revision=None,
    )
    expert = store.get_runtime_identity(
        expert.runtime_id,
        scope_kind="workspace",
        scope_id=expert.workspace_id,
    )
    runtime = OctopRuntime(settings, service, DisabledObservability())
    try:
        await runtime.prepare_request(expert)
        entry = runtime.entries[expert.id]
        assert entry.agent_id == expert.id
        agent = runtime._manager.get_agent(entry.agent_id).agent
        assert agent.checkpointer
        thread_id = "real-manager-thread"
        config = {"configurable": {"thread_id": thread_id}}
        await agent.graph.aupdate_state(config, {"messages": [HumanMessage(content="checkpoint body")]})
        before = await agent.graph.aget_state(config)
        assert before.values.get("messages")
        await runtime.delete_conversation(expert, thread_id)
        after = await agent.graph.aget_state(config)
        assert not after.values.get("messages")
        await runtime.delete_conversation(expert, thread_id)
    finally:
        await runtime.close()


def test_offline_checkpoint_delete_without_provider(tmp_path):
    from langgraph.checkpoint.sqlite import SqliteSaver

    agent_home = tmp_path / "agent-home"
    system_dir = agent_home / ".octop"
    system_dir.mkdir(parents=True)
    database = system_dir / "checkpoints.sqlite"
    with runtime_sqlite(database) as connection:
        SqliteSaver(connection).setup()
        connection.execute(
            "INSERT INTO checkpoints "
            "(thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, type, checkpoint, metadata) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("thread-offline", "", "1", None, "", b"", b""),
        )
        connection.commit()

    runtime = OctopRuntime(
        Settings(data_dir=tmp_path / "agent", runtime="octop"),
        providers=object(),
        observability=DisabledObservability(),
    )
    request = RuntimeRequest(
        runtime_id="expert-offline",
        workspace_id="workspace-offline",
        workspace_dir=str(tmp_path / "workspace"),
        agent_home=str(agent_home),
        system_prompt="x",
        provider_id=None,
        model="m",
        thinking=None,
        runtime_revision=1,
        config_hash="0" * 64,
    )
    asyncio.run(runtime.delete_conversation(request, "thread-offline"))

    with runtime_sqlite(database) as connection:
        assert (
            connection.execute("SELECT COUNT(*) FROM checkpoints WHERE thread_id = ?", ("thread-offline",)).fetchone()[
                0
            ]
            == 0
        )


def test_runtime_checkpoint_delete_unsupported_raises_instead_of_success(tmp_path):
    request = RuntimeRequest(
        runtime_id="expert-x",
        workspace_id="workspace-x",
        workspace_dir=str(tmp_path / "workspace"),
        agent_home=str(tmp_path / "home"),
        system_prompt="x",
        provider_id=None,
        model="m",
        thinking=None,
        runtime_revision=1,
        config_hash="0" * 64,
    )
    runtime = OctopRuntime(Settings(data_dir=tmp_path, runtime="octop"), object(), DisabledObservability())
    runtime.entries[request.runtime_id] = _RuntimeEntry(
        agent_id="agent-x", config_hash=request.config_hash, runtime_revision=1, provider_fingerprints={}
    )

    class Manager:
        def get_agent(self, agent_id):
            assert agent_id == "agent-x"
            return SimpleNamespace(agent=SimpleNamespace(checkpointer=None))

    runtime._manager = Manager()
    with pytest.raises(WorkbenchError) as exc:
        asyncio.run(runtime.delete_conversation(request, "thread-x"))
    assert exc.value.code == "runtime_checkpoint_delete_unsupported"
