from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager

import httpx
from conftest import (
    LOCAL_BASE_URL,
    LOCAL_CLIENT,
    POSIX_ONLY,
    assert_private_mode,
    authorize_async_client,
    create_test_app,
    operation_id,
)
from fastapi.testclient import TestClient

from config import Settings
from db_models import ConversationRecord, RunRecord
from runtime_adapter import FakeRuntime
from runtime_request import runtime_memory_namespace


def _bootstrap(client) -> dict:
    response = client.get("/api/workbench/bootstrap")
    assert response.status_code == 200, response.text
    return response.json()


def _create_expert(client, **overrides):
    body = {
        "name": "调研专家",
        "description": "负责资料整理",
        "prompt": "你是调研专家，先查证再回答。",
        **overrides,
    }
    response = client.post("/api/workbench/experts", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _create_direct_conversation(client, expert_id: str, title: str = "专家直属会话"):
    response = client.post(
        f"/api/workbench/experts/{expert_id}/conversations",
        json={"title": title},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["workspace_id"] is None
    assert body["expert_owner_id"] == expert_id
    return body


def _create_provider(client, provider_id: str = "expert-crud-provider"):
    response = client.post(
        "/api/workbench/providers",
        json={
            "id": provider_id,
            "name": "Expert CRUD Provider",
            "protocol": "openai-chat",
            "base_url": "https://expert-crud.example.test/v1",
            "models": [
                {"id": "model-a", "display_name": "Model A"},
                {
                    "id": "model-b",
                    "display_name": "Model B",
                    "reasoning_levels": ["low", "high"],
                    "default_reasoning_level": "low",
                },
            ],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _read_events(client, run_id: str, after: int = 0, stop: str = "run.completed"):
    events = []
    with client.stream("GET", f"/api/workbench/runs/{run_id}/events?after={after}") as response:
        assert response.status_code == 200
        event_type = None
        for line in response.iter_lines():
            if line.startswith("event: "):
                event_type = line[7:]
            elif line.startswith("data: "):
                event = json.loads(line[6:])
                events.append(event)
                if event_type == stop:
                    break
    return events


def test_expert_create_and_archive_require_local_token(settings):
    app = create_test_app(settings)
    with TestClient(app, base_url=LOCAL_BASE_URL, client=LOCAL_CLIENT) as raw:
        created = raw.post("/api/workbench/experts", json={"name": "未授权", "prompt": "提示词"})
        assert created.status_code == 401
        archived = raw.post("/api/workbench/experts/any/archive")
        assert archived.status_code == 401


@POSIX_ONLY
def test_create_expert_uses_current_workspace_working_root_and_private_home(client):
    data = _bootstrap(client)
    workspace_id = data["current_workspace_id"]
    created = _create_expert(client, name="同名专家")

    assert created["kind"] == "custom"
    assert created["runtime_revision"] == 1
    assert created["description"] == "负责资料整理"
    assert created["archived_at"] is None
    # 默认模型来自 Settings（可被本机 app/backend/.env 覆盖），测试只断言
    # Expert 继承了该默认值，不能把某个开发环境的模型名写死。
    assert created["model"] == client.app.state.settings.openai_model
    home = os.fspath(created["agent_home"])
    assert home.endswith("/experts/" + created["id"])
    assert_private_mode(home)

    with client.app.state.store.sessions() as session:
        from db_models import ExpertRecord

        record = session.get(ExpertRecord, created["id"])
        assert record.source_workspace_id == workspace_id
        assert record.working_root == data["workspaces"][0]["root_path"]

    loaded = client.get(f"/api/workbench/experts/{created['id']}")
    assert loaded.status_code == 200, loaded.text
    listed = client.get("/api/workbench/experts").json()
    assert [item["id"] for item in listed] == [created["id"]]
    # default Workspace 运行配置不是 Expert，不进入 Expert API。
    assert data["snapshot"]["owner"]["scope_id"] not in {item["id"] for item in listed}

    duplicate_name = _create_expert(client, name="同名专家")
    assert duplicate_name["id"] != created["id"]


def test_create_expert_validates_source_workspace_and_provider_binding(client):
    blank_name = client.post(
        "/api/workbench/experts",
        json={"name": "   ", "prompt": "提示词"},
    )
    assert blank_name.status_code == 422
    assert blank_name.json()["error"]["code"] == "expert_name_invalid"
    blank_prompt = client.post(
        "/api/workbench/experts",
        json={"name": "空白提示词", "prompt": "   "},
    )
    assert blank_prompt.status_code == 422
    assert blank_prompt.json()["error"]["code"] == "expert_prompt_invalid"

    missing = client.post(
        "/api/workbench/experts",
        json={"name": "缺失来源", "prompt": "提示词", "source_workspace_id": "missing"},
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "workspace_not_found"

    archived_source_root = client.app.state.settings.workspace_dir.parent / "archived-source"
    created_workspace = client.post(
        "/api/workbench/workspaces",
        json={"name": "待归档来源", "root_path": os.fspath(archived_source_root)},
    )
    assert created_workspace.status_code == 201, created_workspace.text
    workspace_id = created_workspace.json()["id"]
    archived = client.post(f"/api/workbench/workspaces/{workspace_id}/archive")
    assert archived.status_code == 200, archived.text

    rejected = client.post(
        "/api/workbench/experts",
        json={"name": "归档来源", "prompt": "提示词", "source_workspace_id": workspace_id},
    )
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["error"]["code"] == "workspace_archived"

    bad_provider = client.post(
        "/api/workbench/experts",
        json={
            "name": "错误绑定",
            "prompt": "提示词",
            "provider_id": "missing-provider",
            "model": "model-a",
        },
    )
    assert bad_provider.status_code == 404


def test_expert_display_fields_do_not_bump_revision_and_material_changes_do(client):
    expert = _create_expert(client)
    initial = expert["runtime_revision"]
    renamed = client.patch(
        f"/api/workbench/experts/{expert['id']}",
        json={"name": "新名称", "description": "新描述"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["runtime_revision"] == initial
    assert renamed.json()["description"] == "新描述"

    provider = _create_provider(client)
    revision = initial
    for payload in (
        {"prompt": "新的执行提示词"},
        {"provider_id": provider["id"], "model": "model-a"},
        {"model": "model-b"},
        {"thinking": True},
        {"reasoning_level": "high"},
        {"description": "描述再次变化"},
    ):
        expected = revision if "description" in payload else revision + 1
        response = client.patch(f"/api/workbench/experts/{expert['id']}", json=payload)
        assert response.status_code == 200, (payload, response.text)
        assert response.json()["runtime_revision"] == expected, payload
        revision = expected


def test_active_expert_run_blocks_material_change_but_allows_display_change(client):
    store = client.app.state.store
    expert = _create_expert(client)
    conversation = _create_direct_conversation(client, expert["id"], "活动 Run 会话")
    run, _ = store.create_run(conversation["id"], operation_id("expert-material"), "hold")

    blocked = client.patch(f"/api/workbench/experts/{expert['id']}", json={"prompt": "活动中不能改"})
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "expert_busy"
    archived = client.post(f"/api/workbench/experts/{expert['id']}/archive")
    assert archived.status_code == 409
    assert archived.json()["error"]["code"] == "expert_busy"

    renamed = client.patch(
        f"/api/workbench/experts/{expert['id']}",
        json={"name": "活动 Run 中允许改名", "description": "展示字段"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "活动 Run 中允许改名"

    store.transition(run.id, "pending", "cancelled")
    allowed = client.patch(f"/api/workbench/experts/{expert['id']}", json={"prompt": "活动结束后可以改"})
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["prompt"] == "活动结束后可以改"


def test_archive_blocks_new_direct_conversations_but_keeps_history_readable(client):
    store = client.app.state.store
    expert = _create_expert(client)
    first = _create_direct_conversation(client, expert["id"], "归档前会话一")
    second = _create_direct_conversation(client, expert["id"], "归档前会话二")
    assert first["id"] != second["id"]

    direct = client.get(f"/api/workbench/conversations?expert_owner_id={expert['id']}")
    assert direct.status_code == 200, direct.text
    assert {item["id"] for item in direct.json()} == {first["id"], second["id"]}
    workspace_only = client.get(
        f"/api/workbench/conversations?workspace_id={_bootstrap(client)['current_workspace_id']}"
    )
    assert first["id"] not in {item["id"] for item in workspace_only.json()}

    archived = client.post(f"/api/workbench/experts/{expert['id']}/archive")
    assert archived.status_code == 200, archived.text
    assert archived.json()["archived_at"]
    assert client.post(f"/api/workbench/experts/{expert['id']}/archive").status_code == 200

    rejected = client.post(
        f"/api/workbench/experts/{expert['id']}/conversations",
        json={"title": "归档后不能建"},
    )
    assert rejected.status_code == 409
    assert rejected.json()["error"]["code"] == "expert_archived"

    history = client.get(f"/api/workbench/conversations/{first['id']}/snapshot")
    assert history.status_code == 200, history.text
    assert history.json()["conversation"]["expert_owner_id"] == expert["id"]
    listed = client.get(f"/api/workbench/conversations?expert_owner_id={expert['id']}")
    assert {item["id"] for item in listed.json()} == {first["id"], second["id"]}

    run_rejected = client.post(
        f"/api/workbench/conversations/{first['id']}/runs",
        json={"message": "归档后不能执行", "operation_id": operation_id("archived-expert")},
    )
    assert run_rejected.status_code == 409, run_rejected.text
    assert run_rejected.json()["error"]["code"] == "expert_archived"

    restored = client.post(f"/api/workbench/experts/{expert['id']}/unarchive")
    assert restored.status_code == 200, restored.text
    assert restored.json()["archived_at"] is None
    _create_direct_conversation(client, expert["id"], "恢复后新会话")
    assert store.get_expert(expert["id"]).archived_at is None


def test_expert_direct_conversation_runs_hitl_and_artifact_under_expert_identity(client):
    store = client.app.state.store
    expert = _create_expert(client)
    conversation = _create_direct_conversation(client, expert["id"], "专家 HITL 会话")

    created = client.post(
        f"/api/workbench/conversations/{conversation['id']}/runs",
        json={"message": "请求审批并写入报告", "operation_id": operation_id("expert-hitl")},
    )
    assert created.status_code == 202, created.text
    run_id = created.json()["run"]["id"]
    waiting = _read_events(client, run_id, stop="approval.required")
    assert waiting[-1]["type"] == "approval.required"
    assert client.get(f"/api/workbench/runs/{run_id}").json()["status"] == "waiting_for_approval"

    with store.sessions() as session:
        run = session.get(RunRecord, run_id)
        assert run.runtime_id == expert["id"]
        assert run.scope_kind == "expert"
        assert run.scope_id == expert["id"]
        assert run.workspace_id is not None
        identity = store.runtime_identity_for_conversation(session.get(ConversationRecord, conversation["id"]))
        assert identity.agent_home == expert["agent_home"]
        assert identity.workspace == store.get_workspace(run.workspace_id).root_path

    approved = client.post(f"/api/workbench/runs/{run_id}/approval", json={"decision": "approve"})
    assert approved.status_code == 200, approved.text
    completed = _read_events(client, run_id, after=waiting[-1]["seq"])
    assert completed[-1]["type"] == "run.completed"
    artifact_event = next(event for event in completed if event["type"] == "artifact.available")
    snapshot = client.get(f"/api/workbench/conversations/{conversation['id']}/snapshot").json()
    artifact = snapshot["artifacts"][0]
    assert artifact["expert_owner_id"] == expert["id"]
    assert artifact["workspace_id"] is None
    assert snapshot["owner"]["kind"] == "expert"
    assert snapshot["owner"]["scope_id"] == expert["id"]
    assert artifact_event["payload"]["id"] == artifact["id"]
    download = client.get(f"/api/workbench/artifacts/{artifact['id']}")
    assert download.status_code == 200, download.text


def test_experts_have_isolated_runtime_homes_and_memory_namespaces(client):
    store = client.app.state.store
    first = _create_expert(client, name="专家甲")
    second = _create_expert(client, name="专家乙")
    first_conversation = _create_direct_conversation(client, first["id"], "甲会话")
    second_conversation = _create_direct_conversation(client, second["id"], "乙会话")

    first_identity = store.runtime_identity_for_conversation(store.get_conversation(first_conversation["id"]))
    second_identity = store.runtime_identity_for_conversation(store.get_conversation(second_conversation["id"]))
    assert first_identity.runtime_id == first["id"]
    assert second_identity.runtime_id == second["id"]
    assert first_identity.agent_home == first["agent_home"]
    assert second_identity.agent_home == second["agent_home"]
    assert first_identity.agent_home != second_identity.agent_home
    assert runtime_memory_namespace(first_identity.runtime_id) != runtime_memory_namespace(second_identity.runtime_id)


class BlockingRuntime(FakeRuntime):
    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.entered = asyncio.Event()
        self.released = asyncio.Event()
        self.cancelled = asyncio.Event()

    async def stream(self, legacy_profile, conversation_id, run_id, message, resume_decision):
        if resume_decision:
            async for event in super().stream(legacy_profile, conversation_id, run_id, message, resume_decision):
                yield event
            return
        self.entered.set()
        try:
            await self.released.wait()
        except asyncio.CancelledError:
            self.cancelled.set()
            raise
        yield {"type": "text", "content": "阻塞流已释放"}


@asynccontextmanager
async def _async_client(settings: Settings, runtime):
    app = create_test_app(settings, runtime=runtime)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, client=LOCAL_CLIENT)
        async with httpx.AsyncClient(transport=transport, base_url=LOCAL_BASE_URL) as client:
            yield await authorize_async_client(client)


async def test_expert_direct_run_forced_stop_requires_reconciliation(settings):
    runtime = BlockingRuntime(settings)
    async with _async_client(settings, runtime) as client:
        expert = await client.post(
            "/api/workbench/experts",
            json={"name": "取消专家", "prompt": "提示词"},
        )
        assert expert.status_code == 201, expert.text
        expert_id = expert.json()["id"]
        conversation = await client.post(
            f"/api/workbench/experts/{expert_id}/conversations",
            json={"title": "取消会话"},
        )
        assert conversation.status_code == 200, conversation.text
        conversation_id = conversation.json()["id"]
        created = await client.post(
            f"/api/workbench/conversations/{conversation_id}/runs",
            json={"message": "长任务", "operation_id": operation_id("expert-cancel")},
        )
        assert created.status_code == 202, created.text
        run_id = created.json()["run"]["id"]
        await asyncio.wait_for(runtime.entered.wait(), timeout=2)
        cancelled = await client.post(f"/api/workbench/runs/{run_id}/cancel")
        assert cancelled.status_code == 200, cancelled.text
        await asyncio.wait_for(runtime.cancelled.wait(), timeout=2)
        final = await client.get(f"/api/workbench/runs/{run_id}")
        # 运行时一直阻塞到 Host 强制取消，未确认生成器的自然清理。
        assert final.json()["status"] == "interrupted"
        assert final.json()["attempts"][0]["unknown_side_effects"]
        assert cancelled.json()["control_receipt"]["error_code"] == "run_unknown_side_effects"
