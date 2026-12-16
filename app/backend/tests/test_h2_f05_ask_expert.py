from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import closing

import pytest
from conftest import authorized_client, create_test_app, operation_id
from sqlalchemy import select

from application.runs.ports import AskExpertContext
from config import Settings
from db_models import AgentInvocationRecord, ConversationRecord
from errors import WorkbenchError
from migration_revisions import REVISION_0028
from migrations_runner import downgrade_migrations
from runtime_fake import FakeRuntime
from runtime_request import RuntimeRequest


class AskExpertRuntime(FakeRuntime):
    """Fake 主 Agent：收到触发语后按真实 Host seam 调用 ask_expert 后端。"""

    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.ask_expert_backend = None
        self.workspace_expert_id = ""
        self.parent_memory_namespace: str | None = None
        self.child_requests: list[RuntimeRequest] = []
        self.child_threads: list[str] = []
        self.child_started = threading.Event()
        self.child_sleep_seconds = 0.0
        self.child_error_after_tool_start = False
        self.child_unsettled_tool = False

    def bind_ask_expert_backend(self, backend) -> None:
        self.ask_expert_backend = backend

    async def stream(self, expert, conversation_id, run_id, message, resume_decision):
        if isinstance(expert, RuntimeRequest) and not expert.allow_ask_expert:
            self.child_requests.append(expert)
            self.child_threads.append(conversation_id)
            self.child_started.set()
            if self.child_sleep_seconds:
                import asyncio

                await asyncio.sleep(self.child_sleep_seconds)
            if self.child_error_after_tool_start:
                yield {
                    "type": "tool.started",
                    "payload": {
                        "tool_call_id": "child-call",
                        "name": "write_file",
                        "index": 0,
                        "status": "started",
                        "arguments": {},
                        "paths": [],
                        "content_summary": "写入",
                        "duration_ms": 0,
                    },
                }
                if self.child_error_after_tool_start == "incomplete":
                    yield {
                        "type": "tool.failed",
                        "payload": {
                            "tool_call_id": "child-call",
                            "name": "write_file",
                            "error_code": "tool_incomplete",
                        },
                    }
                    return
                raise RuntimeError("child tool result lost")
            if self.child_unsettled_tool:
                yield {
                    "type": "tool.started",
                    "payload": {
                        "tool_call_id": "child-call",
                        "name": "write_file",
                        "index": 0,
                        "status": "started",
                        "arguments": {},
                        "paths": [],
                        "content_summary": "写入",
                        "duration_ms": 0,
                    },
                }
                return
            yield {"type": "text", "content": f"专家处理：{message or ''}"}
            return
        if isinstance(expert, RuntimeRequest) and expert.allow_ask_expert and message == "ASK_EXPERT":
            self.parent_memory_namespace = expert.resolved_memory_namespace
            yield {
                "type": "tool.started",
                "payload": {
                    "tool_call_id": "call-ask-expert",
                    "name": "ask_expert",
                    "index": 0,
                    "status": "started",
                    "arguments": {"workspace_expert_id": self.workspace_expert_id, "task": "复核方案"},
                    "paths": [],
                    "content_summary": "复核方案",
                    "duration_ms": 0,
                },
            }
            context = AskExpertContext(
                run_id=run_id,
                attempt_id=expert.event_attempt_id,
                conversation_id=conversation_id,
                workspace_id=expert.workspace_id,
                operation_id=str((expert.run_context or {}).get("operation_id") or ""),
                memory_namespace=expert.resolved_memory_namespace,
                scope_kind="workspace",
                main_agent=True,
            )
            try:
                result = await self.ask_expert_backend.invoke(
                    context=context,
                    workspace_expert_id=self.workspace_expert_id,
                    task="复核方案",
                )
            except WorkbenchError as exc:
                yield {
                    "type": "tool.failed",
                    "payload": {
                        "tool_call_id": "call-ask-expert",
                        "name": "ask_expert",
                        "index": 0,
                        "status": "failed",
                        "error_code": exc.code,
                        "duration_ms": 0,
                    },
                }
                return
            yield {
                "type": "tool.completed",
                "payload": {
                    "tool_call_id": "call-ask-expert",
                    "name": "ask_expert",
                    "index": 0,
                    "status": "completed",
                    "duration_ms": 0,
                },
            }
            yield {"type": "text", "content": f"主 Agent 收到：{result}"}
            return
        async for event in super().stream(expert, conversation_id, run_id, message, resume_decision):
            yield event


def _events(client, run_id: str, stop: str = "run.completed"):
    events = []
    with client.stream("GET", f"/api/workbench/runs/{run_id}/events?after=0") as response:
        assert response.status_code == 200
        event_type = ""
        for line in response.iter_lines():
            if line.startswith("event: "):
                event_type = line[7:]
            elif line.startswith("data: "):
                event = json.loads(line[6:])
                events.append(event)
                if event_type == stop:
                    return events
    return events


def test_workspace_main_agent_ask_expert_links_child_to_main_and_returns_result(settings):
    runtime = AskExpertRuntime(settings)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        conversation = bootstrap["snapshot"]["conversation"]
        workspace_id = bootstrap["current_workspace_id"]
        expert = client.post(
            "/api/workbench/experts",
            json={"name": "复核专家", "prompt": "你是复核专家。", "model": "fake-model"},
        ).json()
        instance = client.post(
            "/api/workbench/workspace-experts",
            json={"workspace_id": workspace_id, "expert_id": expert["id"]},
        ).json()
        runtime.workspace_expert_id = instance["id"]

        before = client.get(
            "/api/workbench/conversations",
            params={"workspace_id": workspace_id},
        ).json()
        created = client.post(
            f"/api/workbench/conversations/{conversation['id']}/runs",
            json={"message": "ASK_EXPERT", "operation_id": operation_id("f05-main")},
        )
        assert created.status_code == 202, created.text
        run = created.json()["run"]
        events = _events(client, run["id"])
        assert events[-1]["type"] == "run.completed"
        assert not any(event["type"] == "run.interrupted" for event in events)

        store = app.state.store
        with store.sessions() as session:
            invocations = list(
                session.scalars(select(AgentInvocationRecord).where(AgentInvocationRecord.run_id == run["id"]))
            )
            conversations = list(session.scalars(select(ConversationRecord)))
        [main] = [row for row in invocations if row.parent_invocation_id is None]
        [invocation] = [row for row in invocations if row.parent_invocation_id == main.id]
        assert main.invocation_thread_id == conversation["id"]
        assert main.attempt_id == invocation.attempt_id
        assert main.status == "succeeded" and main.ended_at
        attempt_id = run["active_attempt_id"]
        assert invocation.run_id == run["id"]
        assert invocation.attempt_id == attempt_id
        assert invocation.workspace_expert_id == instance["id"]
        assert invocation.parent_invocation_id == main.id
        assert invocation.status == "succeeded"
        assert invocation.invocation_thread_id != conversation["id"]
        assert len(runtime.child_requests) == 1
        child = runtime.child_requests[0]
        assert child.runtime_id == instance["id"]
        assert child.agent_home == instance["runtime_home"]
        assert child.allow_ask_expert is False
        assert child.resolved_memory_namespace == runtime.parent_memory_namespace
        assert runtime.child_threads[0] == invocation.invocation_thread_id
        assert len(conversations) == len(before)

        invocation_events = [event for event in events if event["type"].startswith("invocation.")]
        assert [event["type"] for event in invocation_events] == ["invocation.started", "invocation.completed"]
        for event in invocation_events:
            assert event["run_id"] == run["id"]
            assert event["attempt_id"] == attempt_id
            assert event["payload"]["invocation_id"] == invocation.id
            assert event["payload"]["parent_invocation_id"] == main.id
            assert event["payload"]["workspace_expert_id"] == instance["id"]

        trace = client.get(f"/api/workbench/runs/{run['id']}/trace").json()
        assert [item["id"] for item in trace["invocations"]] == [main.id, invocation.id]
        assert trace["invocations"][1]["parent_invocation_id"] == main.id
        assert trace["invocations"][0]["parent_invocation_id"] is None
        assert trace["invocations"][1]["workspace_expert_id"] == instance["id"]

        log_lines = (settings.data_dir / "logs" / "workbench.jsonl").read_text(encoding="utf-8").splitlines()
        completed_logs = [json.loads(line) for line in log_lines if '"event":"ask_expert.completed"' in line]
        assert completed_logs
        assert completed_logs[-1]["run_id"] == run["id"]
        assert completed_logs[-1]["attempt_id"] == attempt_id
        assert completed_logs[-1]["invocation_id"] == invocation.id
        assert completed_logs[-1]["context"]["workspace_expert_id"] == instance["id"]

        snapshot = client.get(f"/api/workbench/conversations/{conversation['id']}/snapshot").json()
        assistant = [message for message in snapshot["messages"] if message["role"] == "assistant"]
        assert assistant[-1]["content"] == "主 Agent 收到：专家处理：复核方案"


def test_octop_agent_mounts_ask_expert_only_when_request_is_workspace_main(tmp_path):
    from dataclasses import replace

    from octop_harness import ModelConfig, ProviderConfig

    from runtime.octop.agent_factory import AgentFactory
    from runtime.octop.ask_expert import ASK_EXPERT_TOOL_NAME
    from runtime_request import RuntimeRequest

    factory = AgentFactory(observability=None)
    factory.bind_ask_expert_backend(object())
    providers = [
        ProviderConfig(
            id="provider-test",
            name="Provider Test",
            base_url="https://example.invalid/v1",
            api_key="test-key",
            protocol="openai",
            models=[ModelConfig(id="model-test")],
        )
    ]
    main_request = RuntimeRequest(
        runtime_id="runtime-main",
        workspace_id="workspace-main",
        workspace_dir=str(tmp_path / "workspace"),
        agent_home=str(tmp_path / "home"),
        system_prompt="main",
        provider_id="provider-test",
        model="model-test",
        thinking=None,
        runtime_revision=1,
        config_hash="hash",
        allow_ask_expert=True,
    )
    main_config = factory.agent_config(main_request, providers)
    assert [tool.name for tool in main_config.tools] == [ASK_EXPERT_TOOL_NAME]
    assert set(main_config.tools[0].args) == {"workspace_expert_id", "task"}

    child_config = factory.agent_config(replace(main_request, allow_ask_expert=False), providers)
    assert child_config.tools is None


def test_ask_expert_rejects_nested_missing_cross_workspace_and_archived(settings):
    from dataclasses import replace

    import pytest

    from application.runs.ports import AskExpertContext

    runtime = AskExpertRuntime(settings)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        conversation = bootstrap["snapshot"]["conversation"]
        store = app.state.store

        expert = client.post(
            "/api/workbench/experts",
            json={"name": "权限专家", "prompt": "你是权限测试专家。", "model": "fake-model"},
        ).json()
        second_workspace = client.post(
            "/api/workbench/workspaces",
            json={"name": "另一工作区", "root_path": str(settings.workspace_dir.parent / "other")},
        ).json()
        cross_instance = client.post(
            "/api/workbench/workspace-experts",
            json={"workspace_id": second_workspace["id"], "expert_id": expert["id"]},
        ).json()

        archived_expert = client.post(
            "/api/workbench/experts",
            json={"name": "归档实例专家", "prompt": "归档测试。", "model": "fake-model"},
        ).json()
        archived_instance = client.post(
            "/api/workbench/workspace-experts",
            json={"workspace_id": workspace_id, "expert_id": archived_expert["id"]},
        ).json()
        archived = client.post(f"/api/workbench/workspace-experts/{archived_instance['id']}/archive")
        assert archived.status_code == 200, archived.text

        owner_archived = client.post(
            "/api/workbench/experts",
            json={"name": "归档 Expert", "prompt": "归档 Expert 测试。", "model": "fake-model"},
        ).json()
        owner_instance = client.post(
            "/api/workbench/workspace-experts",
            json={"workspace_id": workspace_id, "expert_id": owner_archived["id"]},
        ).json()
        owner_archived_response = client.post(f"/api/workbench/experts/{owner_archived['id']}/archive")
        assert owner_archived_response.status_code == 200, owner_archived_response.text

        run, _ = store.create_run(conversation["id"], operation_id("f05-permissions"), "short")
        context = AskExpertContext(
            run_id=run.id,
            attempt_id=store.current_attempt_id(run.id) or "",
            conversation_id=conversation["id"],
            workspace_id=workspace_id,
            operation_id=run.operation_id,
            memory_namespace="workspace:test",
            scope_kind="workspace",
            main_agent=True,
        )
        service = app.state.coordinator.ask_expert
        invocations_before = store.invocations_for_run(run.id)

        async def expect_code(coroutine, code):
            with pytest.raises(WorkbenchError) as blocked:
                await coroutine
            assert blocked.value.code == code

        import asyncio

        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(
                expect_code(
                    service.invoke(
                        context=replace(context, main_agent=False),
                        workspace_expert_id=archived_instance["id"],
                        task="不应执行",
                    ),
                    "ask_expert_not_allowed",
                )
            )
            loop.run_until_complete(
                expect_code(
                    service.invoke(
                        context=context,
                        workspace_expert_id="missing-workspace-expert",
                        task="不应执行",
                    ),
                    "workspace_expert_not_found",
                )
            )
            loop.run_until_complete(
                expect_code(
                    service.invoke(
                        context=context,
                        workspace_expert_id=cross_instance["id"],
                        task="不应执行",
                    ),
                    "workspace_expert_cross_workspace",
                )
            )
            loop.run_until_complete(
                expect_code(
                    service.invoke(
                        context=context,
                        workspace_expert_id=archived_instance["id"],
                        task="不应执行",
                    ),
                    "workspace_expert_archived",
                )
            )
            loop.run_until_complete(
                expect_code(
                    service.invoke(
                        context=context,
                        workspace_expert_id=owner_instance["id"],
                        task="不应执行",
                    ),
                    "expert_archived",
                )
            )
        finally:
            loop.close()
        assert store.invocations_for_run(run.id) == invocations_before
        assert runtime.child_requests == []


def _wait_for_child(runtime: AskExpertRuntime, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if runtime.child_started.is_set():
            return
        time.sleep(0.02)
    raise AssertionError("专家子调用未启动")


def _create_ask_expert_instance(client, runtime: AskExpertRuntime, workspace_id: str, name: str) -> dict:
    expert = client.post(
        "/api/workbench/experts",
        json={"name": name, "prompt": f"你是{name}。", "model": "fake-model"},
    ).json()
    instance = client.post(
        "/api/workbench/workspace-experts",
        json={"workspace_id": workspace_id, "expert_id": expert["id"]},
    ).json()
    runtime.workspace_expert_id = instance["id"]
    return instance


def test_ask_expert_uses_only_the_explicitly_synced_revision(settings):
    runtime = AskExpertRuntime(settings)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        data = client.get("/api/workbench/bootstrap").json()
        conversation_id = data["snapshot"]["conversation"]["id"]
        instance = _create_ask_expert_instance(client, runtime, data["current_workspace_id"], "复核专家")
        updated = client.patch(f"/api/workbench/experts/{instance['expert_id']}", json={"prompt": "新版提示词"})
        assert updated.json()["runtime_revision"] == 2

        for revision, prompt in [(1, "你是复核专家。"), (2, "新版提示词")]:
            if revision == 2:
                sync = client.post(f"/api/workbench/workspace-experts/{instance['id']}/sync")
                assert sync.json()["expert_revision"] == 2
            response = client.post(
                f"/api/workbench/conversations/{conversation_id}/runs",
                json={"message": "ASK_EXPERT", "operation_id": operation_id(f"f05-sync-{revision}")},
            )
            assert response.status_code == 202, response.text
            assert _events(client, response.json()["run"]["id"])[-1]["type"] == "run.completed"
            child = runtime.child_requests[-1]
            assert (child.runtime_revision, child.system_prompt) == (revision, prompt)


def test_0028_outdated_instance_requires_sync_but_preserves_replay_and_history(settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        data = client.get("/api/workbench/bootstrap").json()
        workspace = data["current_workspace_id"]
        parent = data["snapshot"]["conversation"]["id"]
        runtime = AskExpertRuntime(settings)
        current = _create_ask_expert_instance(client, runtime, workspace, "同版专家")
        stale = _create_ask_expert_instance(client, runtime, workspace, "落后专家")
        path = f"/api/workbench/workspace-experts/{stale['id']}"
        stale = client.patch(path, json={"config_overrides": {"thinking": False}}).json()
        conversation = client.post(
            "/api/workbench/conversations", json={"title": "历史主执行", "workspace_id": workspace}
        ).json()
        url = f"/api/workbench/conversations/{conversation['id']}"
        assert client.post(url + "/participants", json={"workspace_expert_id": stale["id"]}).status_code == 200
        assert (
            client.patch(
                url + "/next-composition",
                json={"primary_workspace_expert_id": stale["id"], "participant_workspace_expert_ids": [stale["id"]]},
            ).status_code
            == 200
        )
        original = {"message": "short", "operation_id": operation_id("legacy-original")}
        run_id = client.post(url + "/runs", json=original).json()["run"]["id"]
        _events(client, run_id)
        history = client.get(f"/api/workbench/runs/{run_id}").json()["attempts"]

    # 在隔离的 0028 库上构造仅有一个定义已更新的旧现场。
    downgrade_migrations(settings.resolved_database_url, REVISION_0028)
    with closing(sqlite3.connect(settings.resolved_database_url.removeprefix("sqlite:///"))) as db:
        db.execute(
            "UPDATE experts SET runtime_revision = 2, prompt = '新版', model = 'new-model', "
            "thinking = 1, provider_id = 'new-provider', reasoning_level = 'high' WHERE id = ?",
            (stale["expert_id"],),
        )
        db.commit()

    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        assert client.get(path).json() == stale
        assert client.get(f"/api/workbench/runs/{run_id}").json()["attempts"] == history
        replay = client.post(url + "/runs", json=original).json()
        assert replay["idempotent_replay"] is True
        assert replay["run"]["id"] == run_id
        rejected = client.post(url + "/runs", json={"message": "short", "operation_id": operation_id("legacy-reject")})
        assert rejected.status_code == 409
        assert rejected.json()["error"]["code"] == "workspace_expert_config_invalid"

        def ask(instance, operation):
            runtime.workspace_expert_id = instance["id"]
            response = client.post(
                f"/api/workbench/conversations/{parent}/runs",
                json={"message": "ASK_EXPERT", "operation_id": operation_id(operation)},
            )
            return _events(client, response.json()["run"]["id"])

        events = ask(stale, "legacy-child")
        failed = next(event for event in events if event["type"] == "tool.failed")
        assert failed["payload"]["error_code"] == "workspace_expert_config_invalid"
        assert not runtime.child_requests
        assert (
            client.patch(f"/api/workbench/experts/{current['expert_id']}", json={"prompt": "同版更新"}).status_code
            == 200
        )
        ask(current, "legacy-backfill")
        assert runtime.child_requests[-1].system_prompt == "你是同版专家。"
        assert client.post(path + "/sync").json()["expert_revision"] == 2
        ask(stale, "legacy-repaired")
        child = runtime.child_requests[-1]
        assert (child.runtime_revision, child.system_prompt, child.thinking) == (2, "新版", False)
        assert (child.model, child.provider_id, child.reasoning_level) == ("new-model", "new-provider", "high")
        accepted = client.post(url + "/runs", json={"message": "short", "operation_id": operation_id("legacy-main")})
        assert accepted.status_code == 202, accepted.text
        _events(client, accepted.json()["run"]["id"])
        assert client.get(f"/api/workbench/runs/{run_id}").json()["attempts"] == history


def test_cancelling_parent_run_settles_the_invocation_tree(settings):
    settings.ask_expert_timeout_seconds = 10
    runtime = AskExpertRuntime(settings)
    runtime.child_sleep_seconds = 10
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        conversation = bootstrap["snapshot"]["conversation"]
        instance = _create_ask_expert_instance(client, runtime, bootstrap["current_workspace_id"], "取消专家")
        run = client.post(
            f"/api/workbench/conversations/{conversation['id']}/runs",
            json={"message": "ASK_EXPERT", "operation_id": operation_id("f05-cancel")},
        ).json()["run"]
        _wait_for_child(runtime)
        cancelled = client.post(f"/api/workbench/runs/{run['id']}/cancel")
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["status"] == "interrupted"

        events = _events(client, run["id"], stop="run.interrupted")
        invocation_events = [event for event in events if event["type"].startswith("invocation.")]
        assert [event["type"] for event in invocation_events] == [
            "invocation.started",
            "invocation.cancelled",
        ]
        main, invocation = app.state.store.invocations_for_run(run["id"])
        assert invocation.parent_invocation_id == main.id
        assert invocation.workspace_expert_id == instance["id"]
        assert invocation.status == "cancelled"
        assert invocation.ended_at is not None


def test_ask_expert_timeout_is_explicit_and_does_not_mask_parent_result(settings):
    settings.ask_expert_timeout_seconds = 0.05
    runtime = AskExpertRuntime(settings)
    runtime.child_sleep_seconds = 5
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        conversation = bootstrap["snapshot"]["conversation"]
        _create_ask_expert_instance(client, runtime, bootstrap["current_workspace_id"], "超时专家")
        run = client.post(
            f"/api/workbench/conversations/{conversation['id']}/runs",
            json={"message": "ASK_EXPERT", "operation_id": operation_id("f05-timeout")},
        ).json()["run"]
        events = _events(client, run["id"])
        assert any(event["type"] == "invocation.timed_out" for event in events)
        assert any(event["type"] == "tool.failed" and event["payload"].get("name") == "ask_expert" for event in events)
        main, invocation = app.state.store.invocations_for_run(run["id"])
        assert invocation.parent_invocation_id == main.id
        assert invocation.status == "timed_out"
        assert invocation.error == "ask_expert_timeout"
        assert invocation.ended_at is not None
        assert client.get(f"/api/workbench/runs/{run['id']}").json()["status"] == "succeeded"


@pytest.mark.parametrize("failure", [True, "incomplete"])
def test_ask_expert_unknown_child_side_effect_interrupts_parent_run(settings, failure):
    runtime = AskExpertRuntime(settings)
    runtime.child_error_after_tool_start = failure
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        conversation = bootstrap["snapshot"]["conversation"]
        _create_ask_expert_instance(client, runtime, bootstrap["current_workspace_id"], "未知副作用专家")
        run = client.post(
            f"/api/workbench/conversations/{conversation['id']}/runs",
            json={"message": "ASK_EXPERT", "operation_id": operation_id("f05-unknown")},
        ).json()["run"]
        events = _events(client, run["id"], stop="run.interrupted")
        failed = [event for event in events if event["type"] == "invocation.failed"]
        assert failed
        assert failed[-1]["payload"]["error_code"] == "ask_expert_unknown_side_effects"
        assert failed[-1]["payload"]["unknown_side_effects"] is True
        main, invocation = app.state.store.invocations_for_run(run["id"])
        assert invocation.parent_invocation_id == main.id
        assert invocation.status == "interrupted"
        assert invocation.error == "ask_expert_unknown_side_effects"
        final_run = client.get(f"/api/workbench/runs/{run['id']}").json()
        assert final_run["status"] == "interrupted"
        assert final_run["attempts"][0]["unknown_side_effects"] is True


async def test_ask_expert_tool_reads_only_host_context_and_rejects_missing_context():
    import pytest
    from langchain.tools import ToolRuntime
    from langchain_core.tools import ToolException

    from runtime.octop.ask_expert import build_ask_expert_tool

    class Backend:
        def __init__(self):
            self.context = None

        async def invoke(self, *, context, workspace_expert_id, task):
            self.context = context
            return f"expert:{workspace_expert_id}:{task}"

    backend = Backend()
    ask_expert = build_ask_expert_tool(backend)
    host_context = {
        "run_id": "run-1",
        "attempt_id": "attempt-1",
        "conversation_id": "conversation-1",
        "workspace_id": "workspace-1",
        "operation_id": "operation-1",
        "memory_namespace": "workspace:workspace-1",
        "scope_kind": "workspace",
        "main_agent": True,
    }
    runtime = ToolRuntime(
        state={},
        context=None,
        config={"configurable": {"host_ask_expert": host_context}},
        stream_writer=lambda _value: None,
        tool_call_id="call-1",
        store=None,
    )
    result = await ask_expert.coroutine(
        workspace_expert_id="workspace-expert-1",
        task="检查方案",
        runtime=runtime,
    )
    assert result == "expert:workspace-expert-1:检查方案"
    assert backend.context is not None
    assert backend.context.memory_namespace == "workspace:workspace-1"
    assert backend.context.main_agent is True

    missing = ToolRuntime(
        state={},
        context=None,
        config={"configurable": {}},
        stream_writer=lambda _value: None,
        tool_call_id="call-2",
        store=None,
    )
    with pytest.raises(ToolException) as rejected:
        await ask_expert.coroutine(
            workspace_expert_id="workspace-expert-1",
            task="检查方案",
            runtime=missing,
        )
    assert "ask_expert_not_allowed" in str(rejected.value)


def test_ask_expert_child_tool_started_without_result_interrupts_invocation_and_run(settings):
    runtime = AskExpertRuntime(settings)
    runtime.child_unsettled_tool = True
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        conversation = bootstrap["snapshot"]["conversation"]
        _create_ask_expert_instance(client, runtime, bootstrap["current_workspace_id"], "未结算子工具专家")
        run = client.post(
            f"/api/workbench/conversations/{conversation['id']}/runs",
            json={"message": "ASK_EXPERT", "operation_id": operation_id("f05-unsettled-child-tool")},
        ).json()["run"]
        events = _events(client, run["id"], stop="run.interrupted")
        assert not any(event["type"] == "run.completed" for event in events)
        assert not any(event["type"] == "invocation.completed" for event in events)
        assert any(event["type"] == "invocation.tool.started" for event in events)
        failed = [event for event in events if event["type"] == "invocation.failed"]
        assert failed
        assert failed[-1]["payload"]["error_code"] == "ask_expert_unknown_side_effects"
        assert failed[-1]["payload"]["unknown_side_effects"] is True

        main, invocation = app.state.store.invocations_for_run(run["id"])
        assert invocation.parent_invocation_id == main.id
        assert invocation.status == "interrupted"
        assert invocation.error == "ask_expert_unknown_side_effects"
        final_run = client.get(f"/api/workbench/runs/{run['id']}").json()
        assert final_run["status"] == "interrupted"
        assert final_run["attempts"][0]["unknown_side_effects"] is True
