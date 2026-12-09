from __future__ import annotations

import asyncio
import contextlib
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import authorized_client

from config import Settings
from coordinator import RunCoordinator
from main import create_app
from observability import DisabledObservability
from runtime_adapter import FakeRuntime, OctopRuntime, _RuntimeEntry
from runtime_request import RuntimeRequest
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

    async def delete_conversation(self, profile, conversation_id: str) -> None:
        del profile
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
    runtime = OctopRuntime(settings, object(), DisabledObservability())
    runtime._manager = FixtureManager(
        [
            *fixture_events,
            {"type": "vendor.unknown_future_event", "payload": {"safe": True}},
        ]
    )
    profile = SimpleNamespace(
        id="fixture-profile",
        name="fixture",
        workspace=str(settings.workspace_dir),
        agent_home=str(settings.workspace_dir / "agent-home"),
        workspace_id="fixture-workspace",
        prompt="fixture prompt",
        model="fixture-model",
        provider_id=None,
        thinking=None,
    )
    request = RuntimeRequest(
        runtime_id="fixture-profile",
        workspace_id="fixture-workspace",
        workspace_dir=str(settings.workspace_dir),
        agent_home=str(settings.workspace_dir / "agent-home"),
        system_prompt="fixture prompt",
        provider_id=None,
        model="fixture-model",
        thinking=None,
        runtime_revision=1,
        config_hash="0" * 64,
    )
    runtime._build_request = lambda _profile: (request, [], {})

    async def ensure_agent(_request, _providers, _fingerprints):
        return _RuntimeEntry(
            agent_id="fixture-agent",
            config_hash=_request.config_hash,
            runtime_revision=1,
            provider_fingerprints={},
        )

    runtime._ensure_agent = ensure_agent

    projected = []
    async for event in runtime.stream(profile, "fixture-conversation", "fixture-run", "fixture", None):
        projected.append(event)

    assert {event["type"] for event in projected} >= {"text", "reasoning", "hitl_required"}
    assert all(event["type"] != "vendor.unknown_future_event" for event in projected)


def test_provider_change_does_not_reset_unrelated_runtime(settings):
    runtime = SpyRuntime(settings)
    with authorized_client(create_app(settings, runtime=runtime)) as client:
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


def test_workspace_delete_does_not_require_loading_runtime(settings):
    runtime = SpyRuntime(settings)
    with authorized_client(create_app(settings, runtime=runtime)) as client:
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
        assert client.post(f"/api/workbench/workspaces/{workspace['id']}/archive").status_code == 200

        deleted = client.delete(f"/api/workbench/workspaces/{workspace['id']}")
        assert deleted.status_code == 204, deleted.text
        # 工作区删除直接移除 Agent Home；不需要 Provider 凭据或已加载的 runtime。
        assert runtime.deleted_conversations == []
        assert client.get(f"/api/workbench/conversations/{conversation['id']}/snapshot").status_code == 404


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
