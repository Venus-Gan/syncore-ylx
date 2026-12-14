from __future__ import annotations

import asyncio
import contextlib
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from conftest import (
    LOCAL_BASE_URL,
    LOCAL_CLIENT,
    authorize_async_client,
    authorized_client,
    create_test_app,
    make_provider_service,
    operation_id,
)
from sqlalchemy import select

from config import Settings
from coordinator import RunCoordinator
from db_models import ConversationRecord, WorkspaceRuntimeConfigRecord
from errors import ValidationError
from migrations_runner import run_contract_migrations, run_migrations
from observability import DisabledObservability
from providers import ProviderModel, ProviderRecord
from runtime_adapter import FakeRuntime, OctopRuntime
from runtime_request import RuntimeRequest
from store import WorkbenchStore


class FakeCheckpointer:
    def __init__(self) -> None:
        self.deleted: list[str] = []

    async def adelete_thread(self, conversation_id: str) -> None:
        self.deleted.append(conversation_id)


class FakeAgent:
    def __init__(self) -> None:
        self.checkpointer = FakeCheckpointer()

    @contextlib.asynccontextmanager
    async def checkpoint_activity(self, _conversation_id: str):
        yield


class FakeEntry:
    def __init__(self) -> None:
        self.agent = FakeAgent()


class RecordingManager:
    instances: list[RecordingManager] = []

    def __init__(self, *args, **kwargs) -> None:
        del args, kwargs
        self.created: list[dict] = []
        self.requests: list[tuple[str, object]] = []
        self.cancelled: list[tuple[str, str]] = []
        self.removed: list[str] = []
        self.entries: dict[str, FakeEntry] = {}
        RecordingManager.instances.append(self)

    async def acreate_agent(self, config, *, agent_id=None, metadata=None, tags=None, init_workspace=True):
        del metadata, tags, init_workspace
        self.created.append({"agent_id": agent_id, "config": config})
        self.entries[agent_id] = FakeEntry()
        return SimpleNamespace(agent_id=agent_id, config=config)

    def get_agent(self, agent_id: str) -> FakeEntry:
        return self.entries[agent_id]

    def stream(self, agent_id: str, request):
        self.requests.append((agent_id, request))

        async def empty():
            if False:
                yield {}

        return empty()

    def resume_hitl(self, agent_id: str, thread_id: str, decisions):
        del agent_id, thread_id, decisions

        async def empty():
            if False:
                yield {}

        return empty()

    def cancel(self, agent_id: str, thread_id: str) -> None:
        self.cancelled.append((agent_id, thread_id))

    async def get_context_usage(self, agent_id: str, thread_id: str, **kwargs):
        del kwargs
        return SimpleNamespace(to_dict=lambda: {"agent_id": agent_id, "thread_id": thread_id})

    async def aremove_agent(self, agent_id: str) -> None:
        self.removed.append(agent_id)
        self.entries.pop(agent_id, None)

    async def aclose(self) -> None:
        self.entries.clear()


@pytest.fixture
def provider_service(tmp_path):
    service = make_provider_service(tmp_path)
    for suffix, secret in (("a", "secret-key-a"), ("b", "secret-key-b")):
        service.create(
            ProviderRecord(
                id=f"provider-{suffix}",
                name=f"Provider {suffix}",
                protocol="openai-chat",
                base_url=f"https://{suffix}.example.test/v1",
                models=[
                    ProviderModel(id="model-a", display_name="Model A"),
                    ProviderModel(id="model-b", display_name="Model B"),
                ],
            ),
            secret,
        )
    return service


def make_expert(tmp_path, suffix: str, provider_id: str, model: str):
    workspace = tmp_path / f"workspace-{suffix}"
    home = tmp_path / "agents" / f"expert-{suffix}"
    workspace.mkdir(parents=True)
    home.mkdir(parents=True)
    return SimpleNamespace(
        id=f"expert-{suffix}",
        workspace_id=f"workspace-{suffix}",
        kind="default",
        name=f"Expert {suffix}",
        model=model,
        provider_id=provider_id,
        thinking=False,
        prompt="测试提示词",
        workspace=str(workspace),
        agent_home=str(home),
    )


async def collect_events(runtime, expert, conversation_id: str = "conversation-1"):
    return [event async for event in runtime.stream(expert, conversation_id, "run-1", "hello", None)]


@pytest.fixture
def recording_manager(monkeypatch):
    RecordingManager.instances.clear()
    monkeypatch.setattr("octop_harness.HarnessAgentManager", RecordingManager)
    return RecordingManager


@pytest.mark.asyncio
async def test_experts_use_isolated_agents_roots_and_provider_keys(tmp_path, provider_service, recording_manager):
    runtime = OctopRuntime(
        Settings(data_dir=tmp_path / "data", runtime="octop"), provider_service, DisabledObservability()
    )
    first = make_expert(tmp_path, "a", "provider-a", "model-a")
    second = make_expert(tmp_path, "b", "provider-b", "model-b")

    await asyncio.gather(
        collect_events(runtime, first, "conversation-a"),
        collect_events(runtime, second, "conversation-b"),
    )

    assert len(RecordingManager.instances) == 1
    manager = RecordingManager.instances[0]
    assert sorted(item["agent_id"] for item in manager.created) == ["expert-a", "expert-b"]
    configs = {item["agent_id"]: item["config"] for item in manager.created}
    assert configs["expert-a"].workspace_dir == Path(first.agent_home)
    assert configs["expert-b"].workspace_dir == Path(second.agent_home)
    assert configs["expert-a"].system_files_path == ".octop"
    assert configs["expert-a"].backend.cwd == Path(first.workspace)
    assert configs["expert-b"].backend.cwd == Path(second.workspace)
    assert configs["expert-a"].memory_namespace.startswith("syncore_")
    assert configs["expert-b"].memory_namespace.startswith("syncore_")
    assert configs["expert-a"].memory_namespace != configs["expert-b"].memory_namespace
    keys = {
        agent_id: {provider.id: provider.api_key for provider in config.providers}
        for agent_id, config in configs.items()
    }
    assert keys["expert-a"] == {"provider-a": "secret-key-a"}
    assert keys["expert-b"] == {"provider-b": "secret-key-b"}
    assert sorted((agent_id, request.model) for agent_id, request in manager.requests) == [
        ("expert-a", "provider-a/model-a"),
        ("expert-b", "provider-b/model-b"),
    ]


@pytest.mark.asyncio
async def test_model_switch_is_request_level_and_does_not_rebuild_agent(tmp_path, provider_service, recording_manager):
    runtime = OctopRuntime(
        Settings(data_dir=tmp_path / "data", runtime="octop"), provider_service, DisabledObservability()
    )
    expert = make_expert(tmp_path, "a", "provider-a", "model-a")

    await collect_events(runtime, expert, "conversation-a")
    switched = SimpleNamespace(**vars(expert))
    switched.model = "model-b"
    await collect_events(runtime, switched, "conversation-a")

    manager = RecordingManager.instances[0]
    assert len(manager.created) == 1
    assert [request.model for _, request in manager.requests] == [
        "provider-a/model-a",
        "provider-a/model-b",
    ]
    provider = manager.created[0]["config"].providers[0]
    assert {model.id for model in provider.models} >= {"model-a", "model-b"}
    assert provider.get_model("model-a").thinking is False
    assert provider.get_model("model-b").thinking is False
    assert manager.requests[0][1].configurable is None
    assert manager.requests[1][1].configurable is None


@pytest.mark.asyncio
async def test_thinking_is_material_config_and_rebuilds_only_target_expert(
    tmp_path, provider_service, recording_manager
):
    runtime = OctopRuntime(
        Settings(data_dir=tmp_path / "data", runtime="octop"), provider_service, DisabledObservability()
    )
    first = make_expert(tmp_path, "a", "provider-a", "model-a")
    second = make_expert(tmp_path, "b", "provider-b", "model-b")
    await collect_events(runtime, first, "conversation-a")
    await collect_events(runtime, second, "conversation-b")
    manager = RecordingManager.instances[0]
    first_hash = runtime.entries["expert-a"].config_hash
    second_hash = runtime.entries["expert-b"].config_hash

    changed = SimpleNamespace(**vars(first))
    changed.thinking = True
    await collect_events(runtime, changed, "conversation-a")

    assert manager.removed == ["expert-a"]
    assert [item["agent_id"] for item in manager.created] == ["expert-a", "expert-b", "expert-a"]
    assert runtime.entries["expert-a"].config_hash != first_hash
    assert runtime.entries["expert-b"].config_hash == second_hash
    assert manager.created[-1]["config"].providers[0].get_model("model-a").thinking is True
    assert manager.created[1]["config"].providers[0].get_model("model-b").thinking is False


def test_thinking_true_false_and_none_enter_selected_model_config(tmp_path, provider_service):
    runtime = OctopRuntime(
        Settings(data_dir=tmp_path / "data", runtime="octop"), provider_service, DisabledObservability()
    )
    expert = make_expert(tmp_path, "a", "provider-a", "model-a")
    for thinking in (True, False, None):
        candidate = SimpleNamespace(**vars(expert))
        candidate.thinking = thinking
        provider, model_id = runtime._provider_spec(candidate)
        assert model_id == "model-a"
        assert provider.get_model(model_id).thinking is thinking


@pytest.mark.asyncio
async def test_cancel_delete_and_close_target_one_runtime(tmp_path, provider_service, recording_manager):
    runtime = OctopRuntime(
        Settings(data_dir=tmp_path / "data", runtime="octop"), provider_service, DisabledObservability()
    )
    first = make_expert(tmp_path, "a", "provider-a", "model-a")
    second = make_expert(tmp_path, "b", "provider-b", "model-b")
    await collect_events(runtime, first, "conversation-a")
    await collect_events(runtime, second, "conversation-b")
    manager = RecordingManager.instances[0]

    runtime.cancel(first, "conversation-a")
    assert manager.cancelled == [("expert-a", "conversation-a")]
    usage = await runtime.context_usage(first, "conversation-a")
    assert usage == {"agent_id": "expert-a", "thread_id": "conversation-a"}

    await runtime.delete_conversation(second, "conversation-b")
    assert manager.get_agent("expert-b").agent.checkpointer.deleted == ["conversation-b"]

    await runtime.close_runtime("expert-a")
    assert manager.removed == ["expert-a"]
    assert "expert-b" in manager.entries


def test_run_0006_backfills_existing_configuration_and_is_repeatable(tmp_path):
    database = tmp_path / "legacy-config.db"
    database_url = f"sqlite:///{database.as_posix()}"
    run_migrations(database_url, "0005_conversation_model")
    workspace = tmp_path / "legacy-workspace"
    workspace.mkdir()
    now = "2026-12-06T00:00:00+00:00"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
            "VALUES (?, ?, ?, 'user', ?, ?, ?)",
            ("workspace-legacy", "Legacy", str(workspace), now, now, now),
        )
        connection.execute(
            "INSERT INTO agent_profiles "
            "(id, workspace_id, kind, name, model, prompt, agent_home, provider_id, thinking, created_at, updated_at) "
            "VALUES (?, ?, 'default', ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "expert-legacy",
                "workspace-legacy",
                "Legacy",
                "expert-model",
                "prompt",
                str(tmp_path / "agents" / "expert-legacy"),
                "provider-legacy",
                1,
                now,
                now,
            ),
        )
        connection.execute(
            "INSERT INTO conversations "
            "(id, profile_id, title, title_source, provider_id, model, thinking, created_at, updated_at) "
            "VALUES (?, ?, ?, 'auto', ?, ?, ?, ?, ?)",
            (
                "conversation-legacy",
                "expert-legacy",
                "Legacy",
                "provider-legacy",
                "conversation-model",
                0,
                now,
                now,
            ),
        )
        connection.execute(
            "INSERT INTO runs (id, conversation_id, operation_id, status, seq, created_at, updated_at) "
            "VALUES (?, ?, ?, 'succeeded', 0, ?, ?)",
            ("run-legacy", "conversation-legacy", "legacy-operation", now, now),
        )

    run_contract_migrations(database_url)
    run_contract_migrations(database_url)
    store = WorkbenchStore(database_url, tmp_path / "data-root")
    run = store.get_run("run-legacy")
    assert run.workspace_id == "workspace-legacy"
    assert run.runtime_id == "expert-legacy"
    assert run.provider_id == "provider-legacy"
    assert run.model == "conversation-model"
    assert run.thinking is False
    assert run.runtime_revision == 1
    assert len(run.config_hash) == 64


class EventBlockingRuntime(FakeRuntime):
    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.entered = asyncio.Event()

    async def stream(self, expert, conversation_id, run_id, message, resume_decision):
        if resume_decision:
            async for event in super().stream(expert, conversation_id, run_id, message, resume_decision):
                yield event
            return
        self.entered.set()
        await asyncio.Event().wait()

    async def close(self) -> None:
        self.pending.clear()


class AdmissionBlockingRuntime(FakeRuntime):
    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.admission_entered = asyncio.Event()
        self.admission_release = asyncio.Event()

    async def prepare_request(self, expert):
        self.admission_entered.set()
        await self.admission_release.wait()
        return await super().prepare_request(expert)

    async def stream(self, expert, conversation_id, run_id, message, resume_decision):
        if resume_decision:
            async for event in super().stream(expert, conversation_id, run_id, message, resume_decision):
                yield event
            return
        await asyncio.Event().wait()
        if False:
            yield {}


class InvalidationSpyRuntime(FakeRuntime):
    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.invalidated: list[set[str]] = []

    async def invalidate_runtimes(self, runtime_ids: set[str]) -> None:
        self.invalidated.append(set(runtime_ids))


@asynccontextmanager
async def async_client(settings, runtime):
    app = create_test_app(settings, runtime=runtime)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, client=LOCAL_CLIENT)
        async with httpx.AsyncClient(transport=transport, base_url=LOCAL_BASE_URL) as client:
            yield await authorize_async_client(client), app


def bootstrap(client):
    response = client.get("/api/workbench/bootstrap")
    assert response.status_code == 200, response.text
    return response.json()


def _provider_payload(provider_id: str) -> dict:
    return {
        "id": provider_id,
        "name": provider_id,
        "protocol": "openai-chat",
        "base_url": f"https://{provider_id}.example.test/v1",
        "credential": "sk-test-secret",
        "models": [{"id": "model-a", "display_name": "Model A"}],
    }


def create_bound_provider(client, provider_id: str = "active-provider"):
    created = client.post("/api/workbench/providers", json=_provider_payload(provider_id))
    assert created.status_code == 201, created.text
    return created.json()


async def create_bound_provider_async(client, provider_id: str = "active-provider"):
    created = await client.post("/api/workbench/providers", json=_provider_payload(provider_id))
    assert created.status_code == 201, created.text
    return created.json()


@pytest.mark.asyncio
async def test_provider_change_is_409_when_referenced_run_is_active(settings):
    runtime = EventBlockingRuntime(settings)
    async with async_client(settings, runtime) as (client, _app):
        provider = await create_bound_provider_async(client)
        bootstrap = (await client.get("/api/workbench/bootstrap")).json()
        conversation_id = bootstrap["snapshot"]["conversation"]["id"]
        bound = await client.patch(
            f"/api/workbench/workspaces/{bootstrap['current_workspace_id']}/runtime-config",
            json={"provider_id": provider["id"], "model": "model-a"},
        )
        assert bound.status_code == 200, bound.text

        run = await client.post(
            f"/api/workbench/conversations/{conversation_id}/runs",
            json={"message": "blocking", "operation_id": operation_id("provider-active")},
        )
        assert run.status_code == 202, run.text
        await asyncio.wait_for(runtime.entered.wait(), timeout=2)

        rejected = await client.patch(
            f"/api/workbench/providers/{provider['id']}",
            json={"name": "changed"},
        )
        assert rejected.status_code == 409, rejected.text
        assert rejected.json()["error"]["code"] == "provider_busy"

        unused = await client.post(
            "/api/workbench/providers",
            json={
                "id": "unrelated-provider",
                "name": "Unrelated",
                "protocol": "openai-chat",
                "base_url": "https://unrelated.example.test/v1",
            },
        )
        assert unused.status_code == 201, unused.text
        unrelated = await client.patch(
            "/api/workbench/providers/unrelated-provider",
            json={"name": "Still unrelated"},
        )
        assert unrelated.status_code == 200, unrelated.text

        cancelled = await client.post(f"/api/workbench/runs/{run.json()['run']['id']}/cancel")
        assert cancelled.status_code == 200, cancelled.text
        updated = await client.patch(
            f"/api/workbench/providers/{provider['id']}",
            json={"name": "changed after idle"},
        )
        assert updated.status_code == 200, updated.text


def test_new_run_persists_immutable_configuration_snapshot(client, monkeypatch):
    provider = create_bound_provider(client, "snapshot-provider")
    bootstrap = client.get("/api/workbench/bootstrap").json()
    conversation_id = bootstrap["snapshot"]["conversation"]["id"]
    selected = client.patch(
        f"/api/workbench/conversations/{conversation_id}/model",
        json={"provider_id": provider["id"], "model": "model-a", "thinking": True},
    )
    assert selected.status_code == 200, selected.text
    configured = client.patch(
        f"/api/workbench/workspaces/{bootstrap['current_workspace_id']}/runtime-config",
        json={"prompt": "更新后的运行时提示词"},
    )
    assert configured.status_code == 200, configured.text

    created = client.post(
        f"/api/workbench/conversations/{conversation_id}/runs",
        json={"message": "snapshot", "operation_id": operation_id("snapshot")},
    )
    assert created.status_code == 202, created.text
    run_id = created.json()["run"]["id"]
    run = client.app.state.store.get_run(run_id)
    assert run.workspace_id == bootstrap["current_workspace_id"]
    assert (
        run.runtime_id
        == client.app.state.store.get_workspace_runtime_config(bootstrap["current_workspace_id"]).runtime_id
    )
    assert run.provider_id == provider["id"]
    assert run.model == "model-a"
    assert run.thinking is True
    assert run.runtime_revision == 2
    assert len(run.config_hash) == 64

    async def unavailable(_expert):
        raise AssertionError("幂等 replay 不应重新准备当前 Provider")

    monkeypatch.setattr(client.app.state.coordinator.runtime, "prepare_request", unavailable)
    replay = client.post(
        f"/api/workbench/conversations/{conversation_id}/runs",
        json={"message": "snapshot", "operation_id": operation_id("snapshot")},
    )
    assert replay.status_code == 202, replay.text
    assert replay.json()["idempotent_replay"] is True
    replayed = client.app.state.store.get_run(run_id)
    assert replayed.model == run.model
    assert replayed.thinking == run.thinking
    assert replayed.runtime_revision == run.runtime_revision
    assert replayed.config_hash == run.config_hash


def test_provider_change_invalidates_only_referenced_idle_experts(settings):
    runtime = InvalidationSpyRuntime(settings)
    with authorized_client(create_test_app(settings, runtime=runtime)) as client:
        provider = create_bound_provider(client, "idle-provider")
        data = bootstrap(client)
        runtime_id = client.app.state.store.get_workspace_runtime_config(data["current_workspace_id"]).runtime_id
        bound = client.patch(
            f"/api/workbench/workspaces/{data['current_workspace_id']}/runtime-config",
            json={"provider_id": provider["id"], "model": "model-a"},
        )
        assert bound.status_code == 200, bound.text
        runtime.invalidated.clear()

        changed = client.patch(
            f"/api/workbench/providers/{provider['id']}",
            json={"name": "Idle changed"},
        )
        assert changed.status_code == 200, changed.text
        assert runtime.invalidated == [{runtime_id}]

        runtime.invalidated.clear()
        unrelated = client.post(
            "/api/workbench/providers",
            json={
                "id": "unrelated-idle",
                "name": "Unrelated",
                "protocol": "openai-chat",
                "base_url": "https://unrelated-idle.example.test/v1",
            },
        )
        assert unrelated.status_code == 201, unrelated.text
        patched = client.patch(
            "/api/workbench/providers/unrelated-idle",
            json={"name": "Unrelated changed"},
        )
        assert patched.status_code == 200, patched.text
        assert runtime.invalidated == []


@pytest.mark.asyncio
async def test_run_admission_and_provider_change_share_one_runtime_lock(settings):
    runtime = AdmissionBlockingRuntime(settings)
    async with async_client(settings, runtime) as (client, app):
        provider = await create_bound_provider_async(client, "locked-provider")
        bootstrap = (await client.get("/api/workbench/bootstrap")).json()
        conversation_id = bootstrap["snapshot"]["conversation"]["id"]
        bound = await client.patch(
            f"/api/workbench/workspaces/{bootstrap['current_workspace_id']}/runtime-config",
            json={"provider_id": provider["id"], "model": "model-a"},
        )
        assert bound.status_code == 200, bound.text

        admission = asyncio.create_task(
            client.post(
                f"/api/workbench/conversations/{conversation_id}/runs",
                json={"message": "blocked admission", "operation_id": operation_id("locked-admission")},
            )
        )
        await asyncio.wait_for(runtime.admission_entered.wait(), timeout=2)
        store = app.state.store
        provider_checked = asyncio.Event()
        original_lookup = store.runtime_ids_for_provider

        def tracked_lookup(provider_id: str) -> set[str]:
            provider_checked.set()
            return original_lookup(provider_id)

        store.runtime_ids_for_provider = tracked_lookup
        provider_change = asyncio.create_task(
            client.patch(
                f"/api/workbench/providers/{provider['id']}",
                json={"name": "must wait"},
            )
        )
        await asyncio.wait_for(provider_checked.wait(), timeout=2)
        assert not provider_change.done(), "Provider 变更必须在 Run 准入临界区外等待"

        runtime.admission_release.set()
        admitted = await admission
        assert admitted.status_code == 202, admitted.text
        rejected = await provider_change
        assert rejected.status_code == 409, rejected.text
        assert rejected.json()["error"]["code"] == "provider_busy"

        cancelled = await client.post(f"/api/workbench/runs/{admitted.json()['run']['id']}/cancel")
        assert cancelled.status_code == 200, cancelled.text


class SnapshotExecutionRuntime(OctopRuntime):
    def __init__(self, settings: Settings):
        super().__init__(settings, object(), DisabledObservability())
        self.execution_started = asyncio.Event()
        self.execution_release = asyncio.Event()
        self.executed_requests: list[RuntimeRequest] = []

    async def stream(self, expert, conversation_id, run_id, message, resume_decision):
        assert isinstance(expert, RuntimeRequest)
        self.executed_requests.append(expert)
        self.execution_started.set()
        await self.execution_release.wait()
        async for event in super().stream(expert, conversation_id, run_id, message, resume_decision):
            yield event


class SnapshotResumeRuntime(FakeRuntime):
    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.captured_requests: list[RuntimeRequest] = []

    async def stream(self, expert, conversation_id, run_id, message, resume_decision):
        assert isinstance(expert, RuntimeRequest)
        self.captured_requests.append(expert)
        async for event in super().stream(expert, conversation_id, run_id, message, resume_decision):
            yield event


def mutate_current_selection(app, *, conversation_id: str, workspace_id: str, model: str, thinking: bool) -> None:
    """绕过在线更新守卫，模拟准入后当前选择已变化。"""
    with app.state.store.sessions.begin() as session:
        conversation = session.get(ConversationRecord, conversation_id)
        config = session.scalar(
            select(WorkspaceRuntimeConfigRecord).where(WorkspaceRuntimeConfigRecord.workspace_id == workspace_id)
        )
        assert conversation is not None and config is not None
        conversation.model = model
        conversation.thinking = thinking
        config.model = model
        config.thinking = thinking
        config.runtime_revision = (config.runtime_revision or 1) + 1


def persisted_snapshot(run) -> tuple:
    return (
        run.workspace_id,
        run.runtime_id,
        run.provider_id,
        run.model,
        run.thinking,
        run.runtime_revision,
        run.config_hash,
    )


@pytest.mark.asyncio
async def test_execution_uses_persisted_snapshot_after_current_selection_changes(settings, recording_manager):
    runtime = SnapshotExecutionRuntime(settings)
    async with async_client(settings, runtime) as (client, app):
        runtime.providers = app.state.providers
        provider = await create_bound_provider_async(client, "snapshot-execution")
        bootstrap = (await client.get("/api/workbench/bootstrap")).json()
        conversation_id = bootstrap["snapshot"]["conversation"]["id"]
        selected = await client.patch(
            f"/api/workbench/conversations/{conversation_id}/model",
            json={"provider_id": provider["id"], "model": "model-a", "thinking": True},
        )
        assert selected.status_code == 200, selected.text

        run, replay = await app.state.coordinator.admit_run(
            conversation_id, operation_id("snapshot-execution"), "hello"
        )
        assert replay is False
        before = app.state.store.get_run(run.id)
        mutate_current_selection(
            app,
            conversation_id=conversation_id,
            workspace_id=bootstrap["current_workspace_id"],
            model="model-b",
            thinking=False,
        )

        app.state.coordinator.start_run(run.id, "hello")
        await asyncio.wait_for(runtime.execution_started.wait(), timeout=2)
        task = app.state.coordinator.tasks[run.id]
        runtime.execution_release.set()
        await asyncio.wait_for(task, timeout=2)

        executed = runtime.executed_requests[0]
        assert executed.provider_id == provider["id"]
        assert executed.model == "model-a"
        assert executed.thinking is True
        assert executed.runtime_revision == before.runtime_revision
        assert executed.config_hash == before.config_hash
        assert len(RecordingManager.instances[0].created) == 1
        chat_request = RecordingManager.instances[0].requests[0][1]
        assert chat_request.model == f"{provider['id']}/model-a"
        host_ask_expert = chat_request.configurable["host_ask_expert"]
        assert host_ask_expert["run_id"] == run.id
        assert host_ask_expert["workspace_id"] == bootstrap["current_workspace_id"]
        assert host_ask_expert["main_agent"] is True
        after = app.state.store.get_run(run.id)
        assert persisted_snapshot(after) == persisted_snapshot(before)


@pytest.mark.asyncio
async def test_hitl_resume_uses_persisted_snapshot_after_current_selection_changes(settings):
    runtime = SnapshotResumeRuntime(settings)
    async with async_client(settings, runtime) as (client, app):
        provider = await create_bound_provider_async(client, "snapshot-resume")
        bootstrap = (await client.get("/api/workbench/bootstrap")).json()
        conversation_id = bootstrap["snapshot"]["conversation"]["id"]
        selected = await client.patch(
            f"/api/workbench/conversations/{conversation_id}/model",
            json={"provider_id": provider["id"], "model": "model-a", "thinking": True},
        )
        assert selected.status_code == 200, selected.text

        run, replay = await app.state.coordinator.admit_run(
            conversation_id, operation_id("snapshot-resume"), "写入运行报告"
        )
        assert replay is False
        before = app.state.store.get_run(run.id)
        app.state.coordinator.start_run(run.id, "写入运行报告")
        first_task = app.state.coordinator.tasks[run.id]
        await asyncio.wait_for(first_task, timeout=2)
        assert app.state.store.get_run(run.id).status == "waiting_for_approval"

        mutate_current_selection(
            app,
            conversation_id=conversation_id,
            workspace_id=bootstrap["current_workspace_id"],
            model="model-b",
            thinking=False,
        )
        app.state.coordinator.start_run(run.id, None, "approve")
        resume_task = app.state.coordinator.tasks[run.id]
        await asyncio.wait_for(resume_task, timeout=2)

        assert len(runtime.captured_requests) == 2
        for request in runtime.captured_requests:
            assert request.provider_id == provider["id"]
            assert request.model == "model-a"
            assert request.thinking is True
            assert request.runtime_revision == before.runtime_revision
            assert request.config_hash == before.config_hash
        after = app.state.store.get_run(run.id)
        assert persisted_snapshot(after) == persisted_snapshot(before)


@pytest.mark.asyncio
async def test_environment_provider_snapshot_executes_without_repository_record(tmp_path, recording_manager):
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "env-data",
        workspace_dir=tmp_path / "env-workspace",
        runtime="octop",
        OPENAI_API_KEY="placeholder-env-key",
        OPENAI_BASE_URL="https://env.example.test/v1",
        OPENAI_MODEL_NAME="env-model",
        stream_delay=0,
    )
    runtime = OctopRuntime(settings, object(), DisabledObservability())
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'env.db').as_posix()}", settings.data_dir)
    store.create_all()
    expert, conversation = store.ensure_default("env-model", settings.workspace_dir)
    coordinator = RunCoordinator(store, runtime)
    try:
        run, replay = await coordinator.admit_run(conversation.id, operation_id("env-provider"), "hello")
        assert replay is False
        before = store.get_run(run.id)
        assert before.provider_id is None
        assert before.model == "env-model"
        assert before.runtime_revision == 1
        assert len(before.config_hash) == 64

        identity = store.get_runtime_identity(
            expert.runtime_id,
            scope_kind="workspace",
            scope_id=expert.workspace_id,
        )
        request = runtime.request_from_run(before, identity)
        assert request.provider_id is None
        assert request.model_ref is None
        assert request.model == "env-model"
        assert request.config_hash == before.config_hash

        coordinator.start_run(run.id, "hello")
        await asyncio.wait_for(coordinator.tasks[run.id], timeout=2)

        manager = RecordingManager.instances[0]
        config = manager.created[0]["config"]
        assert config.default_model == "openai-compatible/env-model"
        assert [provider.id for provider in config.providers] == ["openai-compatible"]
        assert config.providers[0].api_key == "placeholder-env-key"
        chat_request = manager.requests[0][1]
        assert chat_request.model is None
        host_ask_expert = chat_request.configurable["host_ask_expert"]
        assert host_ask_expert["run_id"] == run.id
        assert host_ask_expert["workspace_id"] == expert.workspace_id
        assert host_ask_expert["main_agent"] is True
        after = store.get_run(run.id)
        assert persisted_snapshot(after) == persisted_snapshot(before)
    finally:
        await coordinator.close()


def test_reasoning_level_changes_snapshot_and_is_rebuilt_from_run(tmp_path, provider_service):
    provider_service.create(
        ProviderRecord(
            id="reasoning-provider",
            name="Reasoning Provider",
            protocol="openai-chat",
            base_url="https://reasoning.example.test/v1",
            models=[
                ProviderModel(
                    id="model-a",
                    display_name="Model A",
                    reasoning_levels=["low", "high"],
                    default_reasoning_level="low",
                )
            ],
        ),
        "secret-key-a",
    )
    runtime = OctopRuntime(
        Settings(data_dir=tmp_path / "data", runtime="octop"), provider_service, DisabledObservability()
    )
    expert = make_expert(tmp_path, "a", "reasoning-provider", "model-a")

    expert.reasoning_level = "high"
    high, _configs, _fingerprints = runtime._build_request(expert)
    expert.reasoning_level = "low"
    low, _configs, _fingerprints = runtime._build_request(expert)

    assert high.reasoning_level == "high"
    assert low.reasoning_level == "low"
    assert high.config_hash != low.config_hash
    assert high.run_snapshot()["reasoning_level"] == "high"

    run = SimpleNamespace(
        id="run-reasoning",
        conversation_id="conversation-reasoning",
        operation_id="operation-reasoning",
        runtime_id=expert.id,
        workspace_id=expert.workspace_id,
        provider_id=expert.provider_id,
        model=expert.model,
        thinking=expert.thinking,
        runtime_revision=1,
        config_hash=high.config_hash,
        a2ui_enabled=True,
        reasoning_level="high",
    )
    rebuilt = runtime.request_from_run(run, expert)
    assert rebuilt.reasoning_level == "high"
    assert rebuilt.config_hash == high.config_hash


def test_reasoning_level_must_be_supported_by_selected_model(tmp_path, provider_service):
    provider_service.create(
        ProviderRecord(
            id="reasoning-provider",
            name="Reasoning Provider",
            protocol="openai-chat",
            base_url="https://reasoning.example.test/v1",
            models=[ProviderModel(id="model-a", reasoning_levels=["low"], default_reasoning_level="low")],
        ),
        "secret-key-a",
    )
    runtime = OctopRuntime(
        Settings(data_dir=tmp_path / "data", runtime="octop"), provider_service, DisabledObservability()
    )
    expert = make_expert(tmp_path, "a", "reasoning-provider", "model-a")
    expert.reasoning_level = "max"

    with pytest.raises(ValidationError, match="reasoning_level"):
        runtime._build_request(expert)


@pytest.mark.parametrize(
    ("base_url", "expected"),
    [
        ("https://env.example.test", "https://env.example.test/v1"),
        ("https://env.example.test/", "https://env.example.test/v1"),
        ("https://env.example.test/v1", "https://env.example.test/v1"),
        ("https://env.example.test/custom", "https://env.example.test/custom"),
    ],
)
def test_environment_provider_normalizes_root_base_url(tmp_path, base_url, expected):
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "env-data",
        OPENAI_API_KEY="placeholder-env-key",
        OPENAI_BASE_URL=base_url,
        OPENAI_MODEL_NAME="env-model",
    )
    runtime = OctopRuntime(settings, providers=object(), observability=DisabledObservability())
    expert = SimpleNamespace(provider_id=None, model="env-model", thinking=None)

    configs, _fingerprints, provider_id, model = runtime._provider_configs(expert)

    assert configs[0].base_url == expected
    assert provider_id is None
    assert model == "env-model"
