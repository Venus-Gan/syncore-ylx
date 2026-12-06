from __future__ import annotations

import asyncio
import contextlib
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from config import Settings
from coordinator import RunCoordinator
from main import create_app
from runtime_adapter import FakeRuntime, OctopRuntime
from store import WorkbenchStore

FIXTURE = Path(__file__).parent / "fixtures" / "octop" / "events.jsonl"
FIXTURE_TYPES = {
    "token",
    "reasoning",
    "tool_call_chunk",
    "tool_result",
    "state_update",
    "state_snapshot",
    "custom",
    "hitl_required",
    "usage",
}


def fixture_records() -> list[dict]:
    return [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines() if line]


class SpyRuntime(FakeRuntime):
    """Record runtime lifecycle calls made by the API layer."""

    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.reset_calls = 0
        self.deleted_conversations: list[str] = []

    async def reset(self) -> None:
        self.reset_calls += 1

    async def delete_conversation(self, conversation_id: str) -> None:
        self.deleted_conversations.append(conversation_id)


class FixtureManager:
    def __init__(self, events: list[dict]):
        self.events = events

    async def stream(self, agent_id, request):
        for event in self.events:
            yield event


async def _collect(generator):
    events = []
    async for event in generator:
        events.append(event)
    return events


def make_store(tmp_path, delay: float = 0.0):
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}")
    store.create_all()
    store.ensure_default("deepseek-chat", tmp_path)
    runtime = FakeRuntime(Settings(data_dir=tmp_path, runtime="fake", stream_delay=delay))
    return store, RunCoordinator(store, runtime)


def test_octop_fixture_has_locked_version_and_all_event_types():
    raw = FIXTURE.read_text(encoding="utf-8")
    records = fixture_records()
    events = [record["event"] for record in records if record["kind"] == "event"]

    assert records
    assert {record["octop_version"] for record in records} == {"1.0.14"}
    assert {event["type"] for event in events} >= FIXTURE_TYPES
    assert any(record["kind"] == "exception" for record in records)
    assert "fixture response" in raw
    assert "sk-" not in raw
    assert not re.search(r"[A-Za-z]:\\|/home/|/Users/", raw)


@pytest.mark.asyncio
async def test_runtime_adapter_ignores_unknown_events(settings):
    records = fixture_records()
    fixture_events = [record["event"] for record in records if record["kind"] == "event"]
    runtime = OctopRuntime(settings)
    runtime.manager = FixtureManager(
        [
            *fixture_events,
            {"type": "vendor.unknown_future_event", "payload": {"safe": True}},
        ]
    )
    runtime.agent_id = "fixture-agent"
    profile = SimpleNamespace(id="fixture-profile", name="fixture", workspace=str(settings.workspace_dir))

    projected = []
    async for event in runtime.stream(profile, "fixture-conversation", "fixture-run", "fixture", None):
        projected.append(event)

    assert {event["type"] for event in projected} >= {"text", "reasoning", "hitl_required"}
    assert all(event["type"] != "vendor.unknown_future_event" for event in projected)


@pytest.mark.xfail(strict=True, reason="G1-3: Provider 变更仍调用全局 runtime.reset")
def test_provider_change_does_not_reset_unrelated_runtime(settings):
    runtime = SpyRuntime(settings)
    with TestClient(create_app(settings, runtime=runtime)) as client:
        created = client.post(
            "/api/workbench/providers",
            json={
                "id": "unused-provider",
                "name": "Unused",
                "protocol": "openai-chat",
                "base_url": "https://example.test/v1",
            },
        )
        assert created.status_code == 201, created.text
        assert runtime.reset_calls == 0


@pytest.mark.xfail(strict=True, reason="G3-4: Workspace 删除尚未清理 runtime conversation/checkpoint")
def test_workspace_delete_cleans_runtime_conversations(settings):
    runtime = SpyRuntime(settings)
    with TestClient(create_app(settings, runtime=runtime)) as client:
        initial_workspace = client.get("/api/workbench/bootstrap").json()["current_workspace_id"]
        workspace = client.post(
            "/api/workbench/workspaces",
            json={"name": "待删除", "root_path": str(settings.workspace_dir / "to-delete")},
        ).json()
        conversation = client.post(
            "/api/workbench/conversations",
            json={"title": "待删除会话", "workspace_id": workspace["id"]},
        ).json()
        client.post(f"/api/workbench/workspaces/{initial_workspace}/activate")

        deleted = client.delete(f"/api/workbench/workspaces/{workspace['id']}")
        assert deleted.status_code == 204, deleted.text
        assert runtime.deleted_conversations == [conversation["id"]]


@pytest.mark.xfail(strict=True, reason="G3-1: SSE 终态 buffered 回放后仍等待 live queue")
@pytest.mark.asyncio
async def test_terminal_run_event_replay_stops_after_terminal(tmp_path):
    store, coordinator = make_store(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "terminal-12345678", "terminal")
    coordinator.start_run(run.id, "terminal")
    await asyncio.gather(*list(coordinator.tasks.values()))

    generator = coordinator.events(run.id, 0)
    try:
        replay = await asyncio.wait_for(_collect(generator), timeout=0.5)
        assert replay[-1]["type"] == "run.completed"
    finally:
        with contextlib.suppress(Exception):
            await generator.aclose()
        await coordinator.close()


@pytest.mark.xfail(strict=True, reason="G3-1: 慢订阅者 QueueFull 会冒泡到 Run 执行")
@pytest.mark.asyncio
async def test_slow_subscriber_does_not_fail_the_run(tmp_path):
    store, coordinator = make_store(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "slow-12345678", "slow")
    slow_queue = asyncio.Queue(maxsize=1)
    slow_queue.put_nowait({"seq": 0})
    coordinator.subscribers[run.id].add(slow_queue)

    try:
        await coordinator.emit(run, "message.delta", {"text": "slow"})
        assert slow_queue not in coordinator.subscribers[run.id]
        assert store.get_run(run.id).status == "pending"
    finally:
        await coordinator.close()
