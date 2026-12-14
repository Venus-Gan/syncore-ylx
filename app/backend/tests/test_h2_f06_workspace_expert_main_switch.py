from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, wait

import pytest
from conftest import authorized_client, create_test_app, operation_id
from sqlalchemy import select

from config import Settings
from contract_gate import initialize_empty_contract
from db_models import ExecutionSnapshotRecord, RunAttemptRecord
from errors import WorkbenchError
from migration_revisions import FUNCTIONAL_HEAD, REVISION_0025
from migrations_runner import current_migration_revision, downgrade_migrations, run_migrations
from runtime_fake import FakeRuntime
from runtime_request import runtime_memory_namespace

TERMINAL_EVENTS = {"run.completed", "run.failed", "run.cancelled", "run.interrupted"}


class CapturingFakeRuntime(FakeRuntime):
    """记录 Runtime 实际拿到的配置，验证执行不是只改了草稿。"""

    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.prepared_requests = []
        self.execution_requests = []

    async def prepare_request(self, expert):
        request = await super().prepare_request(expert)
        self.prepared_requests.append(request)
        return request

    async def stream(self, expert, conversation_id, run_id, message, resume_decision):
        self.execution_requests.append(expert)
        async for event in super().stream(expert, conversation_id, run_id, message, resume_decision):
            yield event


def _create_expert(client, *, name="主执行专家", prompt="你是主执行专家。", model="expert-model"):
    response = client.post(
        "/api/workbench/experts",
        json={"name": name, "prompt": prompt, "model": model},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _add_instance(client, workspace_id, expert_id, config_overrides=None):
    body = {"workspace_id": workspace_id, "expert_id": expert_id}
    if config_overrides is not None:
        body["config_overrides"] = config_overrides
    response = client.post("/api/workbench/workspace-experts", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _create_conversation(client, workspace_id):
    response = client.post(
        "/api/workbench/conversations",
        json={"title": "主执行者切换", "workspace_id": workspace_id},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _attach(client, conversation_id, workspace_expert_id):
    response = client.post(
        f"/api/workbench/conversations/{conversation_id}/participants",
        json={"workspace_expert_id": workspace_expert_id},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _composition(client, conversation_id, primary, participants):
    return client.patch(
        f"/api/workbench/conversations/{conversation_id}/next-composition",
        json={
            "primary_workspace_expert_id": primary,
            "participant_workspace_expert_ids": participants,
        },
    )


def _attempts(store, run_id):
    with store.sessions() as session:
        return list(
            session.scalars(
                select(RunAttemptRecord).where(RunAttemptRecord.run_id == run_id).order_by(RunAttemptRecord.attempt_no)
            )
        )


def _snapshot(store, snapshot_id):
    with store.sessions() as session:
        return session.get(ExecutionSnapshotRecord, snapshot_id)


def _snapshot_for_attempt(store, run_id, attempt_no=1):
    attempt = next(item for item in _attempts(store, run_id) if item.attempt_no == attempt_no)
    return _snapshot(store, attempt.execution_snapshot_id)


def _events(client, run_id: str, stop: set[str] = TERMINAL_EVENTS, after: int = 0):
    events = []
    with client.stream("GET", f"/api/workbench/runs/{run_id}/events?after={after}") as response:
        assert response.status_code == 200, response.text
        event_type = ""
        for line in response.iter_lines():
            if line.startswith("event: "):
                event_type = line[7:]
            elif line.startswith("data: "):
                event = json.loads(line[6:])
                events.append(event)
                if event_type in stop:
                    return events
    return events


def _start_run(client, coordinator, conversation_id, message):
    response = client.post(
        f"/api/workbench/conversations/{conversation_id}/runs",
        json={"message": message, "operation_id": operation_id(f"f06-{uuid.uuid4().hex[:8]}")},
    )
    assert response.status_code == 202, response.text
    run_id = response.json()["run"]["id"]
    _events(client, run_id)
    return run_id


def _snapshot_facts(record):
    assert record is not None
    return (
        record.scope_kind,
        record.scope_id,
        record.runtime_id,
        record.workspace_id,
        record.model,
        record.provider_id,
        record.thinking,
        record.reasoning_level,
        record.runtime_revision,
        record.config_hash,
        record.policy_hash,
        record.working_root,
        record.runtime_home,
        record.memory_namespace,
    )


def test_main_executor_uses_only_the_explicitly_synced_revision(settings):
    runtime = CapturingFakeRuntime(settings)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        data = client.get("/api/workbench/bootstrap").json()
        workspace_id = data["current_workspace_id"]
        conversation_id = data["snapshot"]["conversation"]["id"]
        expert = _create_expert(client, prompt="原始提示词")
        instance = _add_instance(client, workspace_id, expert["id"])
        _attach(client, conversation_id, instance["id"])
        assert _composition(client, conversation_id, instance["id"], [instance["id"]]).status_code == 200
        updated = client.patch(f"/api/workbench/experts/{expert['id']}", json={"prompt": "新版提示词"})
        assert updated.json()["runtime_revision"] == 2

        for revision, prompt in [(1, "原始提示词"), (2, "新版提示词")]:
            if revision == 2:
                sync = client.post(f"/api/workbench/workspace-experts/{instance['id']}/sync")
                assert sync.json()["expert_revision"] == 2
            _start_run(client, app.state.coordinator, conversation_id, "short")
            request = runtime.execution_requests[-1]
            assert (request.runtime_revision, request.system_prompt) == (revision, prompt)


def test_workspace_expert_sync_is_local_and_preserves_overrides_and_history(settings):
    runtime = CapturingFakeRuntime(settings)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        data = client.get("/api/workbench/bootstrap").json()
        other = client.post(
            "/api/workbench/workspaces",
            json={"name": "独立工作区", "root_path": str(settings.workspace_dir.parent / "other")},
        ).json()
        provider = client.post(
            "/api/workbench/providers",
            json={
                "id": "pin-provider",
                "name": "Pin",
                "protocol": "openai-chat",
                "base_url": "https://pin.example.test/v1",
                "models": [{"id": "model-v2", "display_name": "V2", "reasoning_levels": ["high"]}],
            },
        )
        assert provider.status_code == 201, provider.text
        expert = _create_expert(client, prompt="旧版", model="model-v1")
        instances = []
        for workspace_id in (data["current_workspace_id"], other["id"]):
            instance_id = _add_instance(client, workspace_id, expert["id"])["id"]
            conversation_id = _create_conversation(client, workspace_id)["id"]
            _attach(client, conversation_id, instance_id)
            assert _composition(client, conversation_id, instance_id, [instance_id]).status_code == 200
            instances.append((instance_id, conversation_id))
        (first, conversation), (_, other_conversation) = instances
        path = f"/api/workbench/workspace-experts/{first}"
        updated = client.patch(
            f"/api/workbench/experts/{expert['id']}",
            json={
                "prompt": "新版",
                "model": "model-v2",
                "provider_id": "pin-provider",
                "thinking": True,
                "reasoning_level": "high",
            },
        )
        assert updated.json()["runtime_revision"] == 2, updated.text

        def execute(target, expected):
            run_id = _start_run(client, app.state.coordinator, target, "short")
            req = runtime.execution_requests[-1]
            assert (
                req.runtime_revision,
                req.system_prompt,
                req.model,
                req.provider_id,
                req.thinking,
                req.reasoning_level,
            ) == expected
            return run_id

        old = (1, "旧版", "model-v1", None, None, None)
        run_id = execute(conversation, old)
        store = app.state.store
        attempt = _attempts(store, run_id)[0]
        snapshot = _snapshot_for_attempt(store, run_id)
        composition = store.get_run(run_id).composition_json
        overrides = {"thinking": False, "prompt": "覆盖"}
        patched = client.patch(
            path, json={"config_overrides": {**overrides, "provider_id": None, "reasoning_level": None}}
        )
        assert patched.status_code == 200, patched.text
        synced = client.post(path + "/sync").json()
        assert synced["expert_revision"] == 2
        assert client.post(path + "/sync").json() == synced
        execute(conversation, (2, "覆盖", "model-v2", "pin-provider", False, "high"))
        assert patched.json()["config_overrides"] == overrides
        assert synced["config_overrides"] == overrides
        # 旧客户端会把所有取消覆盖的字段显式发为 null，执行时应继承实例固定的版本。
        null_overrides = dict.fromkeys(("prompt", "model", "provider_id", "thinking", "reasoning_level"))
        cleared = client.patch(path, json={"config_overrides": null_overrides})
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["config_overrides"] == {}
        next_run = execute(conversation, (2, "新版", "model-v2", "pin-provider", True, "high"))
        assert store.get_run(next_run).composition_json["requested_revision"] == 2
        execute(other_conversation, old)
        assert _attempts(store, run_id)[0].execution_snapshot_id == attempt.execution_snapshot_id
        history = _snapshot_for_attempt(store, run_id)
        assert _snapshot_facts(history) == _snapshot_facts(snapshot)
        assert history.system_prompt == "旧版"
        assert history.prompt_hash == snapshot.prompt_hash
        assert composition["requested_revision"] == 1
        assert store.get_run(run_id).composition_json == composition


def test_workspace_expert_becomes_the_next_attempt_executor_with_shared_workspace_memory(settings):
    runtime = CapturingFakeRuntime(settings)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        conversation = _create_conversation(client, workspace_id)
        store = app.state.store
        coordinator = app.state.coordinator

        plain_run = _start_run(client, coordinator, conversation["id"], "short")
        assert store.get_run(plain_run).status == "succeeded"
        plain = _snapshot_for_attempt(store, plain_run, 1)
        assert plain.scope_kind == "workspace"
        assert runtime.execution_requests[-1].resolved_memory_namespace == plain.memory_namespace
        plain_facts = _snapshot_facts(plain)
        plain_memory = plain.memory_namespace

        expert = _create_expert(client, prompt="原始专家提示词")
        instance = _add_instance(
            client,
            workspace_id,
            expert["id"],
            config_overrides={
                "prompt": "实例覆盖提示词",
                "model": "override-model",
                "thinking": True,
            },
        )
        _attach(client, conversation["id"], instance["id"])
        switched = _composition(client, conversation["id"], instance["id"], [instance["id"]])
        assert switched.status_code == 200, switched.text
        assert switched.json()["next_composition"]["primary_workspace_expert_id"] == instance["id"]

        assert store.active_run_for_conversation(conversation["id"]) is None
        expert_run = _start_run(client, coordinator, conversation["id"], "short")
        expert_snapshot = _snapshot_for_attempt(store, expert_run, 1)
        assert expert_snapshot.scope_kind == "workspace_expert"
        assert expert_snapshot.scope_id == instance["id"]
        assert expert_snapshot.runtime_id == instance["id"]
        assert expert_snapshot.workspace_id == workspace_id
        assert expert_snapshot.runtime_home == instance["runtime_home"]
        assert expert_snapshot.working_root == store.get_workspace(workspace_id).root_path
        assert expert_snapshot.model == "override-model"
        assert expert_snapshot.thinking is True
        assert expert_snapshot.runtime_revision == instance["expert_revision"]
        assert expert_snapshot.memory_namespace == plain_memory
        assert expert_snapshot.config_hash and expert_snapshot.config_hash != plain.config_hash

        prepared = runtime.prepared_requests[-1]
        execution = runtime.execution_requests[-1]
        assert prepared.system_prompt == "实例覆盖提示词"
        assert prepared.model == "override-model"
        assert prepared.agent_home == instance["runtime_home"]
        assert prepared.resolved_memory_namespace == plain_memory
        assert prepared.config_hash == expert_snapshot.config_hash
        assert prepared.allow_ask_expert is False
        assert execution.system_prompt == "实例覆盖提示词"
        assert execution.model == "override-model"
        assert execution.agent_home == instance["runtime_home"]
        assert execution.workspace_dir == plain.working_root
        assert execution.resolved_memory_namespace == plain_memory
        assert execution.allow_ask_expert is False

        # 历史 Attempt/Snapshot 和 Conversation 所有权不因后续切换变化。
        assert _snapshot_facts(_snapshot_for_attempt(store, plain_run, 1)) == plain_facts
        current = store.get_conversation(conversation["id"])
        assert current.workspace_id == workspace_id
        assert current.expert_owner_id is None
        projected = client.get(f"/api/workbench/conversations/{conversation['id']}/snapshot").json()
        assert projected["owner"]["kind"] == "workspace"
        assert projected["owner"]["scope_id"] == workspace_id
        assert len(_attempts(store, plain_run)) == 1
        assert len(_attempts(store, expert_run)) == 1

        cleared = _composition(client, conversation["id"], None, [])
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["next_composition"] is None
        back_to_workspace = _start_run(client, coordinator, conversation["id"], "short")
        assert _snapshot_for_attempt(store, back_to_workspace, 1).scope_kind == "workspace"
        assert _snapshot_facts(_snapshot_for_attempt(store, expert_run, 1)) == _snapshot_facts(expert_snapshot)


def test_workspace_expert_shared_memory_is_isolated_from_expert_direct_memory(settings):
    runtime = CapturingFakeRuntime(settings)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        conversation = _create_conversation(client, workspace_id)
        expert = _create_expert(client, name="隔离专家", prompt="隔离测试")
        instance = _add_instance(client, workspace_id, expert["id"])
        _attach(client, conversation["id"], instance["id"])
        assert _composition(client, conversation["id"], instance["id"], [instance["id"]]).status_code == 200

        direct = client.post(f"/api/workbench/experts/{expert['id']}/conversations", json={"title": "直属"})
        assert direct.status_code == 200, direct.text
        coordinator = app.state.coordinator
        store = app.state.store

        workspace_run = _start_run(client, coordinator, conversation["id"], "short")
        workspace_snapshot = _snapshot_for_attempt(store, workspace_run, 1)
        direct_run = _start_run(client, coordinator, direct.json()["id"], "short")
        direct_snapshot = _snapshot_for_attempt(store, direct_run, 1)

        assert workspace_snapshot.scope_kind == "workspace_expert"
        assert direct_snapshot.scope_kind == "expert"
        assert workspace_snapshot.memory_namespace != direct_snapshot.memory_namespace
        assert (
            runtime.execution_requests[0].resolved_memory_namespace
            != runtime.execution_requests[-1].resolved_memory_namespace
        )
        assert runtime.execution_requests[-1].allow_ask_expert is False


@pytest.mark.parametrize("mutation", ["sync", "patch", "archive"])
def test_instance_mutations_wait_for_run_admission(settings, mutation):
    entered = threading.Event()
    release = threading.Event()

    class PausedRuntime(CapturingFakeRuntime):
        async def prepare_request(self, expert):
            request = await super().prepare_request(expert)
            entered.set()
            assert await asyncio.to_thread(release.wait, 5)
            return request

    runtime = PausedRuntime(settings)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client, ThreadPoolExecutor(max_workers=3) as pool:
        data = client.get("/api/workbench/bootstrap").json()
        conversation = data["snapshot"]["conversation"]["id"]
        expert = _create_expert(client, prompt="固定配置")
        instance = _add_instance(client, data["current_workspace_id"], expert["id"])["id"]
        path = f"/api/workbench/workspace-experts/{instance}"
        _attach(client, conversation, instance)
        assert _composition(client, conversation, instance, [instance]).status_code == 200
        assert client.patch(f"/api/workbench/experts/{expert['id']}", json={"prompt": "新配置"}).status_code == 200
        admission = pool.submit(
            client.post,
            f"/api/workbench/conversations/{conversation}/runs",
            json={"message": "请求审批并写入报告", "operation_id": operation_id("f06-admission")},
        )
        try:
            assert entered.wait(5)
            if mutation == "patch":
                change = pool.submit(client.patch, path, json={"config_overrides": {"thinking": False}})
            else:
                change = pool.submit(client.post, path + "/" + mutation)
            early, _ = wait([change], timeout=0.2)
        finally:
            release.set()
        created = admission.result(timeout=5)
        assert created.status_code == 202, created.text
        blocked = change.result(timeout=5)
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["error"]["code"] == "workspace_expert_busy"
        assert not early
        run_id = created.json()["run"]["id"]
        _events(client, run_id, {"approval.required", *TERMINAL_EVENTS})
        assert runtime.execution_requests[-1].system_prompt == "固定配置"
        assert client.post(f"/api/workbench/runs/{run_id}/cancel").status_code == 200
        if mutation == "sync":
            first = pool.submit(client.post, path + "/sync")
            update = pool.submit(client.patch, f"/api/workbench/experts/{expert['id']}", json={"prompt": "第三版"})
            second = pool.submit(client.post, path + "/sync")
            assert update.result(timeout=5).json()["runtime_revision"] == 3
            revisions = {sync.result(timeout=5).json()["expert_revision"] for sync in (first, second)}
            assert revisions <= {2, 3}
            latest = max(revisions)
            assert client.get(path).json()["expert_revision"] == latest
            _start_run(client, app.state.coordinator, conversation, "short")
            req = runtime.execution_requests[-1]
            assert (req.runtime_revision, req.system_prompt) == (latest, {2: "新配置", 3: "第三版"}[latest])


def test_switch_is_rejected_while_run_is_active_and_for_archived_expert(settings):
    runtime = CapturingFakeRuntime(settings)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        conversation = _create_conversation(client, workspace_id)
        expert = _create_expert(client, name="归档主执行", prompt="归档测试")
        instance = _add_instance(client, workspace_id, expert["id"])
        _attach(client, conversation["id"], instance["id"])
        assert _composition(client, conversation["id"], instance["id"], [instance["id"]]).status_code == 200
        store = app.state.store

        active = client.post(
            f"/api/workbench/conversations/{conversation['id']}/runs",
            json={
                "message": "请求审批并写入报告",
                "operation_id": operation_id(f"f06-active-{uuid.uuid4().hex[:8]}"),
            },
        )
        assert active.status_code == 202, active.text
        active_run = active.json()["run"]["id"]
        _events(client, active_run, {"approval.required", *TERMINAL_EVENTS})
        assert store.get_run(active_run).status == "waiting_for_approval"
        blocked = _composition(client, conversation["id"], instance["id"], [instance["id"]])
        assert blocked.status_code == 409
        assert blocked.json()["error"]["code"] == "conversation_busy"
        cancelled = client.post(f"/api/workbench/runs/{active_run}/cancel")
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["status"] == "cancelled"

        archived = client.post(f"/api/workbench/experts/{expert['id']}/archive")
        assert archived.status_code == 200, archived.text
        archived_switch = _composition(client, conversation["id"], instance["id"], [instance["id"]])
        assert archived_switch.status_code in (409, 422)
        assert archived_switch.json()["error"]["code"] in {"expert_archived", "next_composition_invalid"}

        rejected_run = client.post(
            f"/api/workbench/conversations/{conversation['id']}/runs",
            json={"message": "short", "operation_id": operation_id("f06-archived-run")},
        )
        assert rejected_run.status_code in (409, 422)
        assert rejected_run.json()["error"]["code"] in {"expert_archived", "next_composition_invalid"}


def test_workspace_expert_run_retry_resume_and_cancel_keep_attempt_snapshots(settings):
    runtime = CapturingFakeRuntime(settings)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        conversation = _create_conversation(client, workspace_id)
        expert = _create_expert(client, name="重试专家", prompt="重试测试")
        instance = _add_instance(client, workspace_id, expert["id"])
        _attach(client, conversation["id"], instance["id"])
        assert _composition(client, conversation["id"], instance["id"], [instance["id"]]).status_code == 200
        store = app.state.store

        first_run = _start_run(client, app.state.coordinator, conversation["id"], "short")
        first = _attempts(store, first_run)[0]
        first_snapshot = _snapshot(store, first.execution_snapshot_id)
        assert first_snapshot.scope_kind == "workspace_expert"
        assert first_snapshot.scope_id == instance["id"]

        retry_after = client.get(f"/api/workbench/runs/{first_run}").json()["seq"]
        retried = client.post(f"/api/workbench/runs/{first_run}/retry")
        assert retried.status_code == 202, retried.text
        _events(client, first_run, after=retry_after)
        second = _attempts(store, first_run)[1]
        second_snapshot = _snapshot(store, second.execution_snapshot_id)
        assert second_snapshot.scope_kind == "workspace_expert"
        assert second_snapshot.scope_id == instance["id"]
        assert second_snapshot.memory_namespace == first_snapshot.memory_namespace
        assert second_snapshot.config_hash == first_snapshot.config_hash
        assert second.execution_snapshot_id != first.execution_snapshot_id
        assert store.get_run(first_run).status == "succeeded"

        hitl = client.post(
            f"/api/workbench/conversations/{conversation['id']}/runs",
            json={
                "message": "请求审批并写入报告",
                "operation_id": operation_id(f"f06-resume-{uuid.uuid4().hex[:8]}"),
            },
        )
        assert hitl.status_code == 202, hitl.text
        hitl_run = hitl.json()["run"]["id"]
        waiting = _events(client, hitl_run, {"approval.required", *TERMINAL_EVENTS})
        assert store.get_run(hitl_run).status == "waiting_for_approval"
        approved = client.post(f"/api/workbench/runs/{hitl_run}/approval", json={"decision": "approve"})
        assert approved.status_code == 200, approved.text
        _events(client, hitl_run, after=waiting[-1]["seq"])
        assert store.get_run(hitl_run).status == "succeeded"
        assert len(_attempts(store, hitl_run)) == 1
        assert _snapshot_for_attempt(store, hitl_run, 1).scope_kind == "workspace_expert"

        cancel_target = client.post(
            f"/api/workbench/conversations/{conversation['id']}/runs",
            json={
                "message": "请求审批并写入报告",
                "operation_id": operation_id(f"f06-cancel-{uuid.uuid4().hex[:8]}"),
            },
        )
        assert cancel_target.status_code == 202, cancel_target.text
        cancel_run = cancel_target.json()["run"]["id"]
        _events(client, cancel_run, {"approval.required", *TERMINAL_EVENTS})
        cancelled = client.post(f"/api/workbench/runs/{cancel_run}/cancel")
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["status"] == "cancelled"
        cancelled_attempt = _attempts(store, cancel_run)[0]
        assert cancelled_attempt.status == "cancelled"
        assert cancelled_attempt.ended_at is not None
        assert _snapshot(store, cancelled_attempt.execution_snapshot_id).scope_kind == "workspace_expert"

        # 后续取消与重试不回头改写已结算 Attempt 的 Snapshot。
        assert _snapshot_facts(_snapshot(store, first.execution_snapshot_id)) == _snapshot_facts(first_snapshot)


def test_0026_allows_workspace_expert_run_and_guards_downgrade(tmp_path):
    data_dir = tmp_path / "agent"
    data_dir.mkdir()
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    initialize_empty_contract(database_url, data_dir)
    run_migrations(database_url, "head")
    assert current_migration_revision(database_url) == FUNCTIONAL_HEAD

    now = "2026-12-10T00:00:00+00:00"
    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(
            "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
            "VALUES ('workspace-f06', 'F06', ?, 'user', ?, ?, ?)",
            ((tmp_path / "workspace").as_posix(), now, now, now),
        )
        connection.execute(
            "INSERT INTO conversations (id, workspace_id, expert_owner_id, title, title_source, "
            "created_at, updated_at) VALUES ('conversation-f06', 'workspace-f06', NULL, 'F06', 'manual', ?, ?)",
            (now, now),
        )
        connection.execute(
            "INSERT INTO runs (id, conversation_id, operation_id, status, seq, scope_kind, scope_id, "
            "workspace_id, runtime_id, model, created_at, updated_at) "
            "VALUES ('run-f06', 'conversation-f06', 'operation-f06', 'succeeded', 1, "
            "'workspace_expert', 'instance-f06', 'workspace-f06', 'instance-f06', 'model-f06', ?, ?)",
            (now, now),
        )
        connection.commit()

    with pytest.raises(RuntimeError, match="0026_downgrade_requires_history_review"):
        downgrade_migrations(database_url, REVISION_0025)

    with sqlite3.connect(database) as connection:
        connection.execute("DELETE FROM runs WHERE id = 'run-f06'")
        connection.commit()
    downgrade_migrations(database_url, REVISION_0025)
    assert current_migration_revision(database_url) == REVISION_0025
    with sqlite3.connect(database) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO runs (id, conversation_id, operation_id, status, seq, scope_kind, scope_id, "
            "workspace_id, runtime_id, model, created_at, updated_at) "
            "VALUES ('run-f06-old', 'conversation-f06', 'operation-f06-old', 'succeeded', 1, "
            "'workspace_expert', 'instance-f06', 'workspace-f06', 'instance-f06', 'model-f06', ?, ?)",
            (now, now),
        )
    run_migrations(database_url, "head")
    assert current_migration_revision(database_url) == FUNCTIONAL_HEAD


def test_cross_workspace_and_archived_instances_are_ineligible_as_main_executor(settings):
    runtime = CapturingFakeRuntime(settings)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        other_root = settings.workspace_dir.parent / "f06-other-workspace"
        other_workspace = client.post(
            "/api/workbench/workspaces",
            json={"name": "另一工作区", "root_path": other_root.as_posix()},
        )
        assert other_workspace.status_code == 201, other_workspace.text
        expert = _create_expert(client, name="跨区专家", prompt="跨区测试")
        other_instance = _add_instance(client, other_workspace.json()["id"], expert["id"])
        own_instance = _add_instance(client, workspace_id, expert["id"])
        conversation = _create_conversation(client, workspace_id)
        _attach(client, conversation["id"], own_instance["id"])
        store = app.state.store

        with pytest.raises(WorkbenchError) as cross:
            store.require_workspace_expert_execution(other_instance["id"], workspace_id=workspace_id)
        assert cross.value.code == "workspace_expert_workspace_mismatch"

        cross_switch = _composition(client, conversation["id"], other_instance["id"], [other_instance["id"]])
        assert cross_switch.status_code == 422
        assert cross_switch.json()["error"]["code"] == "next_composition_invalid"

        assert client.post(f"/api/workbench/workspace-experts/{own_instance['id']}/archive").status_code == 200
        with pytest.raises(WorkbenchError) as archived:
            store.require_workspace_expert_execution(own_instance["id"], workspace_id=workspace_id)
        assert archived.value.code == "workspace_expert_archived"


def test_legacy_workspace_snapshot_label_does_not_change_retry_memory_namespace(settings):
    runtime = CapturingFakeRuntime(settings)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        conversation = _create_conversation(client, bootstrap["current_workspace_id"])
        store = app.state.store
        run_id = _start_run(client, app.state.coordinator, conversation["id"], "short")
        legacy_snapshot = _snapshot_for_attempt(store, run_id, 1)
        with store.sessions.begin() as session:
            session.get(ExecutionSnapshotRecord, legacy_snapshot.id).memory_namespace = "workspace:legacy-label"

        retry_after = client.get(f"/api/workbench/runs/{run_id}").json()["seq"]
        retried = client.post(f"/api/workbench/runs/{run_id}/retry")
        assert retried.status_code == 202, retried.text
        _events(client, run_id, after=retry_after)
        assert store.get_run(run_id).status == "succeeded"
        cloned = _snapshot_for_attempt(store, run_id, 2)
        assert cloned.memory_namespace == "workspace:legacy-label"
        assert runtime.execution_requests[-1].resolved_memory_namespace == runtime_memory_namespace(cloned.runtime_id)


def test_0025_database_with_history_upgrades_to_0026_and_preserves_rows(tmp_path):
    data_dir = tmp_path / "agent"
    data_dir.mkdir()
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    initialize_empty_contract(database_url, data_dir)
    run_migrations(database_url, REVISION_0025)
    assert current_migration_revision(database_url) == REVISION_0025

    now = "2026-12-10T00:00:00+00:00"
    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(
            "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
            "VALUES ('workspace-old', '旧库', ?, 'user', ?, ?, ?)",
            ((tmp_path / "old-workspace").as_posix(), now, now, now),
        )
        connection.execute(
            "INSERT INTO conversations (id, workspace_id, expert_owner_id, title, title_source, "
            "created_at, updated_at) VALUES ('conversation-old', 'workspace-old', NULL, '旧会话', 'manual', ?, ?)",
            (now, now),
        )
        connection.execute(
            "INSERT INTO runs (id, conversation_id, operation_id, status, seq, error, workspace_id, "
            "runtime_id, scope_kind, scope_id, provider_id, model, thinking, reasoning_level, a2ui_enabled, "
            "runtime_revision, config_hash, created_at, updated_at) "
            "VALUES ('run-old', 'conversation-old', 'operation-old', 'succeeded', 2, NULL, 'workspace-old', "
            "'runtime-old', 'workspace', 'workspace-old', NULL, 'history-model', NULL, NULL, 1, 3, "
            "'history-config', ?, ?)",
            (now, now),
        )
        connection.execute(
            "INSERT INTO execution_snapshots (id, run_id, scope_kind, scope_id, workspace_id, runtime_id, "
            "provider_id, model, thinking, reasoning_level, runtime_revision, config_hash, policy_hash, policy, "
            "resolved_capabilities, working_root, runtime_home, memory_namespace, a2ui_enabled, created_at) "
            "VALUES ('snapshot-old', 'run-old', 'workspace', 'workspace-old', 'workspace-old', 'runtime-old', "
            "NULL, 'history-model', NULL, NULL, 3, 'history-config', ?, '{}', '{}', ?, ?, 'syncore_history', "
            "1, ?)",
            ("a" * 64, (tmp_path / "old-workspace").as_posix(), (tmp_path / "old-runtime").as_posix(), now),
        )
        connection.execute(
            "INSERT INTO run_attempts (id, run_id, execution_snapshot_id, attempt_no, parent_attempt_id, status, "
            "error, usage, unknown_side_effects, created_at, started_at, ended_at, updated_at) "
            "VALUES ('attempt-old', 'run-old', 'snapshot-old', 1, NULL, 'succeeded', NULL, NULL, 0, ?, ?, ?, ?)",
            (now, now, now, now),
        )
        connection.commit()

    run_migrations(database_url, "head")
    assert current_migration_revision(database_url) == FUNCTIONAL_HEAD
    with sqlite3.connect(database) as connection:
        connection.row_factory = sqlite3.Row
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        run = connection.execute("SELECT * FROM runs WHERE id = 'run-old'").fetchone()
        snapshot = connection.execute("SELECT * FROM execution_snapshots WHERE id = 'snapshot-old'").fetchone()
        attempt = connection.execute("SELECT * FROM run_attempts WHERE id = 'attempt-old'").fetchone()
        indexes = {row[1] for row in connection.execute("PRAGMA index_list('runs')")}
        assert (run["scope_kind"], run["scope_id"], run["model"], run["config_hash"]) == (
            "workspace",
            "workspace-old",
            "history-model",
            "history-config",
        )
        assert (snapshot["scope_kind"], snapshot["memory_namespace"], snapshot["model"]) == (
            "workspace",
            "syncore_history",
            "history-model",
        )
        assert (attempt["attempt_no"], attempt["status"], attempt["execution_snapshot_id"]) == (
            1,
            "succeeded",
            "snapshot-old",
        )
        assert {
            "ix_runs_conversation_id",
            "ix_runs_provider_id",
            "ix_runs_scope",
            "ix_runs_status",
            "uq_active_run_per_conversation",
        } <= indexes

    downgrade_migrations(database_url, REVISION_0025)
    assert current_migration_revision(database_url) == REVISION_0025
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM runs WHERE id = 'run-old'").fetchone()[0] == 1
        assert (
            connection.execute("SELECT COUNT(*) FROM execution_snapshots WHERE id = 'snapshot-old'").fetchone()[0] == 1
        )
        assert connection.execute("SELECT COUNT(*) FROM run_attempts WHERE id = 'attempt-old'").fetchone()[0] == 1
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    run_migrations(database_url, "head")
    assert current_migration_revision(database_url) == FUNCTIONAL_HEAD
