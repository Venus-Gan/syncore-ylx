from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from conftest import (
    LOCAL_BASE_URL,
    LOCAL_CLIENT,
    authorize_async_client,
    authorized_client,
    create_test_app,
    operation_id,
)
from fastapi.testclient import TestClient

from config import Settings
from runtime_adapter import FakeRuntime


def bootstrap(client):
    response = client.get("/api/workbench/bootstrap")
    assert response.status_code == 200
    return response.json()


def create_run(client, conversation_id: str, message: str, operation: str):
    response = client.post(
        f"/api/workbench/conversations/{conversation_id}/runs",
        json={"message": message, "operation_id": operation},
    )
    assert response.status_code == 202, response.text
    return response.json()


def read_events(client, run_id: str, after: int = 0, stop: str = "run.completed"):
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


def test_health_and_bootstrap(client):
    health = client.get("/api/health")
    assert health.json() == {"status": "ok"}
    assert health.headers["x-request-id"]
    assert health.headers["x-trace-id"]
    data = bootstrap(client)
    assert data["runtime"] == "fake"
    assert data["snapshot"]["conversation"]["title"] == "探索 Agent 工作台"
    assert data["snapshot"]["active_run_id"] is None
    assert len(data["workspaces"]) == 1
    assert data["current_workspace_id"] == data["workspaces"][0]["id"]
    assert data["snapshot"]["conversation"]["workspace_id"] == data["current_workspace_id"]
    assert data["snapshot"]["owner"]["kind"] == "workspace"
    assert data["snapshot"]["owner"]["workspace_id"] == data["current_workspace_id"]
    assert Path(data["workspaces"][0]["root_path"]).parts[-1] == "workspace"


def test_explicit_web_dist_serves_staged_frontend(settings, tmp_path):
    web_dist = tmp_path / "staged-web"
    web_dist.mkdir()
    (web_dist / "index.html").write_text("<html><body>portable staging</body></html>", encoding="utf-8")
    settings.web_dist = web_dist

    app = create_test_app(settings)
    with TestClient(app, base_url=LOCAL_BASE_URL, client=LOCAL_CLIENT) as test_client:
        response = test_client.get("/")

    assert response.status_code == 200
    assert "portable staging" in response.text


def test_create_conversation_uses_current_workspace_or_explicit_workspace(client):
    data = bootstrap(client)
    workspace_id = data["current_workspace_id"]
    implicit = client.post("/api/workbench/conversations", json={"title": "默认归属"})
    assert implicit.status_code == 200, implicit.text
    assert implicit.json()["workspace_id"] == workspace_id

    explicit = client.post(
        "/api/workbench/conversations",
        json={"title": "显式归属", "workspace_id": workspace_id},
    )
    assert explicit.status_code == 200, explicit.text
    assert explicit.json()["workspace_id"] == workspace_id

    missing = client.post(
        "/api/workbench/conversations",
        json={"title": "不存在", "workspace_id": "missing-workspace"},
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "workspace_not_found"


def test_streaming_run_is_idempotent_and_restored(client):
    conversation_id = bootstrap(client)["snapshot"]["conversation"]["id"]
    created = create_run(client, conversation_id, "你好，工作台", operation_id())
    run_id = created["run"]["id"]
    replay = create_run(client, conversation_id, "你好，工作台", operation_id())
    assert replay["idempotent_replay"] is True
    assert replay["run"]["id"] == run_id

    events = read_events(client, run_id)
    assert events[0]["type"] == "run.composition_selected"
    assert events[1]["type"] == "run.started"
    assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
    assert events[-1]["type"] == "run.completed"
    text = "".join(event["payload"]["text"] for event in events if event["type"] == "message.delta")
    assert "工作台已连接" in text

    snapshot = client.get(f"/api/workbench/conversations/{conversation_id}/snapshot").json()
    assert snapshot["runs"][0]["status"] == "succeeded"
    assert snapshot["messages"][-1]["content"] == text
    assert snapshot["last_seq"] == events[-1]["seq"]


def test_a2ui_table_is_validated_and_persisted(client):
    conversation_id = bootstrap(client)["snapshot"]["conversation"]["id"]
    run_id = create_run(client, conversation_id, "展示运行指标表格", operation_id("table"))["run"]["id"]
    events = read_events(client, run_id)
    table = next(event for event in events if event["type"] == "a2ui.message")
    components = table["payload"]["message"]["createSurface"]["components"]
    assert any(component["component"] == "WorkbenchTable" for component in components)

    snapshot = client.get(f"/api/workbench/conversations/{conversation_id}/snapshot").json()
    assert len(snapshot["a2ui_messages"]) == 1
    assert snapshot["a2ui_messages"][0]["payload"]["version"] == "1.0"


def test_hitl_approval_continues_same_run_and_creates_artifact(client):
    conversation_id = bootstrap(client)["snapshot"]["conversation"]["id"]
    run_id = create_run(client, conversation_id, "请求审批并写入报告", operation_id("hitl"))["run"]["id"]
    waiting = read_events(client, run_id, stop="approval.required")
    approval = waiting[-1]
    assert approval["type"] == "approval.required"
    assert client.get(f"/api/workbench/runs/{run_id}").json()["status"] == "waiting_for_approval"
    pending_snapshot = client.get(f"/api/workbench/conversations/{conversation_id}/snapshot").json()
    assert pending_snapshot["approval"]["approval_id"] == approval["payload"]["approval_id"]

    response = client.post(f"/api/workbench/runs/{run_id}/approval", json={"decision": "approve"})
    assert response.status_code == 200, response.text
    completed = read_events(client, run_id, after=approval["seq"])
    assert completed[-1]["type"] == "run.completed"
    assert any(event["type"] == "artifact.available" for event in completed)
    assert completed[-1]["run_id"] == run_id
    duplicate = client.post(f"/api/workbench/runs/{run_id}/approval", json={"decision": "approve"})
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "approval_not_pending"

    snapshot = client.get(f"/api/workbench/conversations/{conversation_id}/snapshot").json()
    artifact = snapshot["artifacts"][0]
    download = client.get(f"/api/workbench/artifacts/{artifact['id']}")
    assert download.status_code == 200
    assert "获批" in download.text


class EventBlockingRuntime(FakeRuntime):
    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.cancelled = asyncio.Event()

    async def stream(self, legacy_profile, conversation_id, run_id, message, resume_decision):
        if resume_decision:
            async for event in super().stream(legacy_profile, conversation_id, run_id, message, resume_decision):
                yield event
            return
        self.entered.set()
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            self.cancelled.set()
            raise
        yield {"type": "text", "content": "阻塞流已释放"}


@asynccontextmanager
async def async_client(settings: Settings, runtime):
    app = create_test_app(settings, runtime=runtime)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, client=LOCAL_CLIENT)
        async with httpx.AsyncClient(transport=transport, base_url=LOCAL_BASE_URL) as client:
            yield await authorize_async_client(client), app


async def test_second_active_run_is_rejected(settings):
    runtime = EventBlockingRuntime(settings)
    async with async_client(settings, runtime) as (client, app):
        bootstrap_data = (await client.get("/api/workbench/bootstrap")).json()
        conversation_id = bootstrap_data["snapshot"]["conversation"]["id"]
        first_response = await client.post(
            f"/api/workbench/conversations/{conversation_id}/runs",
            json={"message": "第一段消息", "operation_id": operation_id("first")},
        )
        assert first_response.status_code == 202, first_response.text
        first = first_response.json()["run"]

        await asyncio.wait_for(runtime.entered.wait(), timeout=2)
        running = await client.get(f"/api/workbench/runs/{first['id']}")
        assert running.json()["status"] == "running"

        second = await client.post(
            f"/api/workbench/conversations/{conversation_id}/runs",
            json={"message": "并发消息", "operation_id": operation_id("second")},
        )
        assert second.status_code == 409, second.text
        assert second.json()["error"]["code"] == "run_already_active"

        cancelled = await client.post(f"/api/workbench/runs/{first['id']}/cancel")
        assert cancelled.status_code == 200, cancelled.text
        await asyncio.wait_for(runtime.cancelled.wait(), timeout=2)
        final = await client.get(f"/api/workbench/runs/{first['id']}")
        # 运行时一直阻塞到 Host 强制取消，未确认生成器的自然清理。
        assert final.json()["status"] == "interrupted"
        assert final.json()["attempts"][0]["unknown_side_effects"]
        assert cancelled.json()["control_receipt"]["error_code"] == "run_unknown_side_effects"
        assert first["id"] not in app.state.coordinator.tasks


def test_sse_disconnect_resumes_from_last_sequence(client):
    conversation_id = bootstrap(client)["snapshot"]["conversation"]["id"]
    run_id = create_run(client, conversation_id, "你好，工作台", operation_id("resume"))["run"]["id"]

    first_events = []
    with client.stream("GET", f"/api/workbench/runs/{run_id}/events?after=0") as response:
        assert response.status_code == 200
        event_type = None
        for line in response.iter_lines():
            if line.startswith("event: "):
                event_type = line[7:]
            elif line.startswith("data: "):
                event = json.loads(line[6:])
                first_events.append(event)
                if event_type == "run.started":
                    break

    assert first_events[-1]["type"] == "run.started"
    resumed = read_events(client, run_id, after=first_events[-1]["seq"])
    assert resumed[0]["seq"] == first_events[-1]["seq"] + 1
    assert [event["seq"] for event in resumed] == list(range(resumed[0]["seq"], resumed[-1]["seq"] + 1))
    assert resumed[-1]["type"] == "run.completed"
    text = "".join(event["payload"]["text"] for event in resumed if event["type"] == "message.delta")
    assert "工作台已连接" in text


class ToolFailureRuntime(FakeRuntime):
    def __init__(self, settings: Settings, *, include_call_id: bool = True):
        super().__init__(settings)
        self.include_call_id = include_call_id

    async def stream(self, expert, conversation_id, run_id, message, resume_decision):
        yield {"type": "text", "content": "准备执行工具。"}
        call = {"tool_call_id": "call-failed"} if self.include_call_id else {}
        yield {"type": "tool.started", "payload": {**call, "name": "shell"}}
        yield {
            "type": "tool.failed",
            "payload": {
                **call,
                "name": "shell",
                "error_code": "execution_artifact_failed",
                "unknown_side_effects": True,
            },
        }


def test_tool_failure_terminates_run_failed_without_completed(settings):
    runtime = ToolFailureRuntime(settings)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        conversation_id = bootstrap(client)["snapshot"]["conversation"]["id"]
        run_id = create_run(client, conversation_id, "工具失败终态", operation_id("tool-failure"))["run"]["id"]
        events = read_events(client, run_id, stop="run.failed")
        assert events[-1]["type"] == "run.failed"
        assert not any(event["type"] == "message.completed" for event in events)
        assert not any(event["type"] == "run.completed" for event in events)
        payload = events[-1]["payload"]
        assert payload["status"] == "failed"
        assert payload["error_code"] == "tool_execution_failed"
        assert payload["unknown_side_effects"] is True
        assert payload["tool_call_ids"] == ["call-failed"]

        detail = client.get(f"/api/workbench/runs/{run_id}").json()
        assert detail["status"] == "failed"
        assert detail["attempts"][-1]["status"] == "failed"
        assert detail["attempts"][-1]["unknown_side_effects"] is True


def test_tool_failure_without_call_id_terminates_run_failed(settings):
    runtime = ToolFailureRuntime(settings, include_call_id=False)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        conversation_id = bootstrap(client)["snapshot"]["conversation"]["id"]
        run_id = create_run(client, conversation_id, "无 call id 工具失败", operation_id("tool-failure-no-id"))["run"][
            "id"
        ]
        events = read_events(client, run_id, stop="run.failed")
        assert events[-1]["type"] == "run.failed"
        assert not any(event["type"] == "message.completed" for event in events)
        assert not any(event["type"] == "run.completed" for event in events)
        payload = events[-1]["payload"]
        assert payload["status"] == "failed"
        assert payload["error_code"] == "tool_execution_failed"
        assert payload["tool_call_ids"] == []
        assert client.get(f"/api/workbench/runs/{run_id}").json()["status"] == "failed"
