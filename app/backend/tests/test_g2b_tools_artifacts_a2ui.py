from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import make_provider_service

from artifacts import build_artifact_events, resolve_artifact_path
from config import Settings
from coordinator import RunCoordinator
from migrations_runner import run_contract_migrations, run_migrations
from observability import DisabledObservability
from providers import ProviderModel, ProviderRecord
from runtime_adapter import FakeRuntime, OctopRuntime, ToolEventProjector, UsageEventProjector, _RuntimeEntry
from runtime_backend import RuntimeWorkspaceBackend
from store import WorkbenchStore

FIXTURE = Path(__file__).parent / "fixtures" / "octop" / "events.jsonl"


def fixture_events(event_type: str, scenario: str = "model_tool_custom_usage") -> list[dict]:
    found = []
    for line in FIXTURE.read_text(encoding="utf-8").splitlines():
        item = json.loads(line)
        if item.get("scenario") == scenario and item.get("event", {}).get("type") == event_type:
            found.append(item["event"])
    return found


def make_store(tmp_path: Path) -> WorkbenchStore:
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'g2b.db').as_posix()}", tmp_path / "agent")
    url = store.engine.url.render_as_string(hide_password=False)
    run_contract_migrations(url)
    run_migrations(url, "head")
    store.ensure_default("model-a", tmp_path / "workspace")
    return store


def make_runtime(tmp_path: Path) -> OctopRuntime:
    service = make_provider_service(tmp_path)
    service.create(
        ProviderRecord(
            id="local",
            name="Local",
            protocol="openai-chat",
            base_url="http://127.0.0.1:1/v1",
            models=[ProviderModel(id="model-a", context_window=128000, max_output_tokens=8192)],
        ),
        "test-key",
    )
    return OctopRuntime(
        Settings(_env_file=None, runtime="octop", data_dir=tmp_path / "agent"),
        service,
        DisabledObservability(),
    )


def expert(tmp_path: Path, *, a2ui_enabled: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        id="expert-a",
        workspace_id="workspace-a",
        workspace=str(tmp_path / "workspace"),
        agent_home=str(tmp_path / "agent-home"),
        prompt="基础提示词",
        provider_id="local",
        model="model-a",
        thinking=False,
        runtime_revision=1,
        a2ui_enabled=a2ui_enabled,
    )


def test_runtime_workspace_backend_uses_virtual_root(tmp_path):
    """文件工具必须看到虚拟根，不能把宿主 Agent Home 绝对路径带给模型。"""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    backend = RuntimeWorkspaceBackend(
        root_dir=workspace,
        virtual_mode=True,
        agent_home=tmp_path / "agent-home",
    )
    assert backend.sandbox_workspace_dir == "/"


def test_real_tool_chunks_aggregate_parallel_fragments_and_errors_without_secrets():
    projector = ToolEventProjector()
    first_args = '{"file_path":"/notes.txt","content":"TOP-SECRET-BODY","api_key":"sk-live-secret"}'
    split = len(first_args) // 2
    events = []
    events.extend(
        projector.feed_chunk(
            {
                "type": "tool_call_chunk",
                "id": "call-a",
                "name": "write_file",
                "args": first_args[:split],
                "index": 0,
            }
        )
    )
    events.extend(
        projector.feed_chunk({"type": "tool_call_chunk", "id": "", "name": "", "args": first_args[split:], "index": 0})
    )
    events.extend(
        projector.feed_chunk(
            {
                "type": "tool_call_chunk",
                "id": "call-b",
                "name": "read_file",
                "args": '{"file_path":"/other.txt"}',
                "index": 1,
            }
        )
    )
    starts = [event for event in events if event["type"] == "tool.started"]
    # 文件分片只提供审批身份和脱敏摘要，不能提前发布放行。
    assert [event["payload"]["tool_call_id"] for event in starts] == ["call-b"]
    assert starts[0]["payload"]["paths"] == ["/other.txt"]
    assert projector.approval_call_id({"name": "write_file", "args": json.loads(first_args)}) == "call-a"

    events = projector.finish_result(
        [
            {"tool_call_id": "call-a", "name": "write_file", "content": "written", "status": "success"},
            {"tool_call_id": "call-b", "name": "read_file", "content": "permission denied", "status": "error"},
        ]
    )
    completed = [event for event in events if event["type"] == "tool.completed"]
    failed = [event for event in events if event["type"] == "tool.failed"]
    assert [event["payload"]["tool_call_id"] for event in completed] == ["call-a"]
    assert failed[0]["payload"]["tool_call_id"] == "call-b"
    assert failed[0]["payload"]["error_code"] == "tool_error"
    assert not any(event["type"] == "tool.started" for event in events)
    assert completed[0]["payload"]["paths"] == ["/notes.txt"]
    assert completed[0]["payload"]["content_summary"] == {"chars": len("TOP-SECRET-BODY")}
    assert completed[0]["payload"]["result_summary"]["chars"] == len("written")
    serialized = json.dumps(events, ensure_ascii=False)
    assert "TOP-SECRET-BODY" not in serialized
    assert "sk-live-secret" not in serialized
    assert "content" not in completed[0]["payload"]["arguments"]


def test_real_tool_projection_fails_incomplete_and_invalid_arguments():
    incomplete = ToolEventProjector()
    incomplete.feed_chunk(
        {"type": "tool_call_chunk", "id": "call-a", "name": "write_file", "args": '{"file_path":', "index": 0}
    )
    failed = incomplete.close()
    assert failed[0]["type"] == "tool.failed"
    assert failed[0]["payload"]["error_code"] == "tool_incomplete"

    invalid = ToolEventProjector()
    invalid.feed_chunk(
        {"type": "tool_call_chunk", "id": "call-a", "name": "write_file", "args": "not-json", "index": 0}
    )
    failed = invalid.finish_result(
        [{"tool_call_id": "call-a", "name": "write_file", "content": "not executed", "status": "error"}]
    )
    assert failed[0]["type"] == "tool.failed"
    assert failed[0]["payload"]["error_code"] == "tool_arguments_invalid"


def test_real_usage_chunks_are_normalized_and_deduped_by_call_id():
    usage = fixture_events("usage")[0]
    projector = UsageEventProjector()
    first = projector.add(usage)
    assert first is not None
    assert first["input_tokens"] == 7
    assert first["output_tokens"] == 4
    assert first["total_tokens"] == 11
    assert projector.add(usage) is None
    assert projector.add({"type": "usage", "usage": {}}) is None
    assert projector.add({"type": "usage", "usage": {"input_tokens": 1}, "call_id": "other"})["input_tokens"] == 1


def test_workspace_artifact_uses_relative_path_hash_and_legacy_agent_home(tmp_path):
    workspace = tmp_path / "workspace"
    agent_home = tmp_path / "agent-home"
    workspace.mkdir()
    agent_home.mkdir()
    events = build_artifact_events(
        workspace,
        agent_home,
        [
            {"path": "artifacts/report.md", "before": None, "after": "body"},
            {"path": "deleted.md", "before": "old", "after": None},
            {"path": ".env", "before": None, "after": "secret"},
            {"path": ".git/config", "before": None, "after": "secret"},
            {"path": str(agent_home / "legacy.txt"), "before": None, "after": "legacy"},
        ],
    )
    assert len(events) == 2
    first = events[0]
    assert first["type"] == "artifact"
    assert first["root_kind"] == "workspace"
    assert first["relative_path"] == "artifacts/report.md"
    assert first["content_hash"] == hashlib.sha256(b"body").hexdigest()
    assert first["size"] == 4
    assert events[1]["root_kind"] == "agent_home"
    assert events[1]["relative_path"] == "legacy.txt"


def test_artifact_download_resolves_run_workspace_and_rejects_escape_symlink_and_missing(tmp_path):
    store = make_store(tmp_path)
    conversation = store.list_conversations()[0]
    config = store.runtime_config_for_workspace(conversation.workspace_id)
    run, _ = store.create_run(conversation.id, "artifact-path-12345678", "artifact")
    workspace = Path(store.get_workspace(conversation.workspace_id).root_path)
    target = workspace / "artifacts" / "report.md"
    target.parent.mkdir(parents=True)
    target.write_text("body", encoding="utf-8")
    digest = hashlib.sha256(b"body").hexdigest()
    artifact = store.save_artifact(
        run,
        config.runtime_id,
        "report.md",
        "artifacts/report.md",
        "text/markdown",
        4,
        root_kind="workspace",
        content_hash=digest,
    )
    assert resolve_artifact_path(store, artifact) == target

    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    traversal = store.save_artifact(
        run, config.runtime_id, "outside.txt", "../outside.txt", "text/plain", 7, root_kind="workspace"
    )
    with pytest.raises(Exception) as escaped:
        resolve_artifact_path(store, traversal)
    assert getattr(escaped.value, "status_code", None) == 403

    unc = store.save_artifact(
        run, config.runtime_id, "unc.txt", r"\\server\share\unc.txt", "text/plain", 1, root_kind="workspace"
    )
    with pytest.raises(Exception) as unc_error:
        resolve_artifact_path(store, unc)
    assert getattr(unc_error.value, "status_code", None) == 403

    link = workspace / "artifacts" / "link.md"
    try:
        link.symlink_to(outside)
    except OSError:
        link = None
    if link is not None:
        symlink = store.save_artifact(
            run, config.runtime_id, "link.md", "artifacts/link.md", "text/plain", 7, root_kind="workspace"
        )
        with pytest.raises(Exception) as symlink_error:
            resolve_artifact_path(store, symlink)
        assert getattr(symlink_error.value, "status_code", None) == 403

    missing = store.save_artifact(
        run, config.runtime_id, "missing.md", "artifacts/missing.md", "text/plain", 0, root_kind="workspace"
    )
    with pytest.raises(Exception) as missing_error:
        resolve_artifact_path(store, missing)
    assert getattr(missing_error.value, "status_code", None) == 404


def test_migration_backfills_old_runs_and_legacy_artifacts_without_fake_usage(tmp_path):
    import sqlite3

    database = tmp_path / "legacy-g2b.db"
    url = f"sqlite:///{database.as_posix()}"
    run_migrations(url, "0009_approval_redaction")
    now = "2026-01-01T00:00:00+00:00"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO workspaces (id,name,root_path,kind,last_opened_at,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            ("w1", "W", str(tmp_path / "workspace"), "user", now, now, now),
        )
        connection.execute(
            "INSERT INTO agent_profiles (id,workspace_id,kind,name,model,prompt,agent_home,"
            "runtime_revision,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("p1", "w1", "default", "P", "m", "p", str(tmp_path / "home"), 1, now, now),
        )
        connection.execute(
            "INSERT INTO conversations (id,profile_id,title,title_source,created_at,updated_at) VALUES (?,?,?,?,?,?)",
            ("c1", "p1", "C", "auto", now, now),
        )
        connection.execute(
            "INSERT INTO runs (id,conversation_id,operation_id,status,seq,runtime_revision,"
            "config_hash,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ("r1", "c1", "old-run-12345678", "succeeded", 0, 1, "cfg", now, now),
        )
        connection.execute(
            "INSERT INTO artifacts (id,profile_id,run_id,name,relative_path,content_type,size,created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("a1", "p1", "r1", "old.txt", "old.txt", "text/plain", 3, now),
        )
    run_migrations(url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        version = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        workspace = connection.execute("SELECT a2ui_enabled FROM workspaces WHERE id='w1'").fetchone()
        run = connection.execute("SELECT usage,a2ui_enabled FROM runs WHERE id='r1'").fetchone()
        artifact = connection.execute("SELECT root_kind,content_hash FROM artifacts WHERE id='a1'").fetchone()
    assert version == "0017_h2_rewrite_history_ownership"
    assert workspace == (1,)
    assert run == (None, 1)
    assert artifact == ("agent_home", None)


def test_legacy_agent_home_artifact_download_is_explicit(tmp_path):
    store = make_store(tmp_path)
    conversation = store.list_conversations()[0]
    config = store.runtime_config_for_workspace(conversation.workspace_id)
    run, _ = store.create_run(conversation.id, "legacy-artifact-12345678", "legacy")
    home = Path(config.runtime_home)
    home.mkdir(parents=True, exist_ok=True)
    target = home / "old.txt"
    target.write_text("old", encoding="utf-8")
    artifact = store.save_artifact(run, config.runtime_id, "old.txt", "old.txt", "text/plain", 3)
    assert artifact.root_kind == "agent_home"
    assert resolve_artifact_path(store, artifact) == target


def test_home_spool_names_only_reserve_the_managed_layout(client):
    store = client.app.state.store
    conversation = store.list_conversations()[0]
    config = store.runtime_config_for_workspace(conversation.workspace_id)
    run, _ = store.create_run(conversation.id, "ordinary-home-12345678", "legacy")
    home = Path(config.runtime_home)
    workspace = store.get_workspace(conversation.workspace_id).root_path
    reserved = f"execution_spool/{'a' * 64}/{'b' * 32}"
    ordinary = ["execution_spool/summary.txt", "reports/execution_spool/summary.txt", f"reports/{reserved}"]
    changes = [{"path": str(home / relative), "after": "body"} for relative in [*ordinary, reserved]]
    assert [event["relative_path"] for event in build_artifact_events(workspace, home, changes)] == ordinary
    for relative in ordinary:
        target = home / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"body")
        item = store.save_artifact(run, config.runtime_id, target.name, relative, "text/markdown", 4)
        url = f"/api/workbench/artifacts/{item.id}"
        response = client.get(url)
        assert response.status_code == 200 and response.content == b"body"
        assert response.headers["content-type"].split(";")[0] == "text/markdown"
        partial = client.get(url, headers={"Range": "bytes=1-2"})
        assert partial.status_code == 206 and partial.content == b"od"
        assert partial.headers["content-range"] == "bytes 1-2/4"


def test_ordinary_hard_link_without_managed_target_is_downloadable(client):
    store = client.app.state.store
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "ordinary-link-12345678", "ordinary")
    target = Path(store.get_workspace(conversation.workspace_id).root_path) / "report.txt"
    target.write_bytes(b"body")
    alias = target.with_name("report-link.txt")
    try:
        os.link(target, alias)
    except OSError:
        pytest.skip("当前文件系统不支持硬链接")
    item = store.save_artifact(run, run.runtime_id, alias.name, alias.name, "text/plain", 4, root_kind="workspace")
    response = client.get(f"/api/workbench/artifacts/{item.id}")
    assert response.status_code == 200 and response.content == b"body"


def test_ordinary_file_replaced_just_before_open_is_denied(client, monkeypatch):
    store = client.app.state.store
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "ordinary-race-12345678", "ordinary")
    target = Path(store.get_workspace(conversation.workspace_id).root_path) / "report.txt"
    target.write_bytes(b"body")
    replacement = target.with_name("replacement.txt")
    replacement.write_bytes(b"leak")
    item = store.save_artifact(run, run.runtime_id, target.name, target.name, "text/plain", 4, root_kind="workspace")
    real_open = os.open

    def race(path, flags, *args, **kwargs):
        if path == target and replacement.exists():
            if hasattr(os, "O_NOFOLLOW"):
                assert flags & os.O_NOFOLLOW
            replacement.replace(target)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", race)
    denied = client.get(f"/api/workbench/artifacts/{item.id}")
    assert not replacement.exists()
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "artifact_forbidden"
    assert "leak" not in denied.text and str(target) not in denied.text


def test_workspace_artifact_http_download_streams_large_file(tmp_path):
    from conftest import authorized_client, create_test_app

    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "agent",
        workspace_dir=tmp_path / "workspace",
        runtime="fake",
        stream_delay=0,
    )
    with authorized_client(create_test_app(settings)) as client:
        data = client.get("/api/workbench/bootstrap").json()
        store = client.app.state.store
        conversation = store.get_conversation(data["snapshot"]["conversation"]["id"])
        config = store.runtime_config_for_workspace(conversation.workspace_id)
        run, _ = store.create_run(conversation.id, "large-artifact-12345678", "large")
        body = "x" * (1024 * 1024)
        target = Path(store.get_workspace(conversation.workspace_id).root_path) / "large.txt"
        target.write_bytes(body.encode())
        artifact = store.save_artifact(
            run,
            config.runtime_id,
            "large.txt",
            "large.txt",
            "text/plain",
            len(body),
            root_kind="workspace",
            content_hash=hashlib.sha256(body.encode()).hexdigest(),
        )
        response = client.get(f"/api/workbench/artifacts/{artifact.id}")
        assert response.status_code == 200
        assert len(response.content) == len(body)


def test_run_usage_is_null_until_real_usage_then_accumulates_and_survives_snapshot(tmp_path):
    store = make_store(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "usage-store-12345678", "usage")
    assert store.get_run(run.id).usage is None
    store.record_usage(
        run.id,
        {"input_tokens": 7, "output_tokens": 4, "total_tokens": 11},
        call_id="call-a",
    )
    store.record_usage(
        run.id,
        {"input_tokens": 7, "output_tokens": 4, "total_tokens": 11},
        call_id="call-a",
    )
    store.record_usage(
        run.id,
        {"input_tokens": 3, "output_tokens": 2, "total_tokens": 5},
        call_id="call-b",
    )
    usage = store.get_run(run.id).usage
    assert usage["input_tokens"] == 10
    assert usage["output_tokens"] == 6
    assert usage["calls"] == 2
    snapshot = store.snapshot(conversation.id)
    assert snapshot["runs"][0].usage["input_tokens"] == 10


async def test_coordinator_persists_real_usage_event_into_run_and_snapshot(tmp_path):
    store = make_store(tmp_path)
    conversation = store.list_conversations()[0]

    class UsageRuntime(FakeRuntime):
        async def stream(self, expert, conversation_id, run_id, message, resume_decision):
            yield {
                "type": "usage",
                "payload": {
                    "input_tokens": 7,
                    "output_tokens": 4,
                    "total_tokens": 11,
                    "call_id": "call-a",
                    "model": "model-a",
                },
            }
            yield {"type": "text", "content": "done"}

    coordinator = RunCoordinator(store, UsageRuntime(Settings(_env_file=None, runtime="fake", stream_delay=0)))
    run, _ = store.create_run(conversation.id, "usage-coordinator-12345678", "usage")
    coordinator.start_run(run.id, "usage")
    await __import__("asyncio").gather(*list(coordinator.tasks.values()))
    assert store.get_run(run.id).usage["input_tokens"] == 7
    assert store.get_run(run.id).usage["calls"] == 1
    snapshot = store.snapshot(conversation.id)
    assert snapshot["runs"][0].usage["total_tokens"] == 11
    public = coordinator.public_snapshot(conversation.id)
    assert public["runs"][0]["usage"]["total_tokens"] == 11
    assert public["runs"][0]["usage"]["calls"] == 1
    await coordinator.close()


async def test_octop_stream_with_a2ui_disabled_does_not_run_parser(tmp_path):
    runtime = make_runtime(tmp_path)
    request = runtime._build_request(expert(tmp_path, a2ui_enabled=False))[0]
    payload = '{"version":"1.0","createSurface":{"surfaceId":"raw","catalogId":"trusted","components":[]}}'

    class Agent:
        def pop_file_changes(self, thread_id):
            return []

        def discard_file_changes(self, thread_id):
            return None

    class Manager:
        def stream(self, agent_id, chat_request):
            async def chunks():
                yield {"type": "token", "content": payload}

            return chunks()

        def get_agent(self, agent_id):
            return SimpleNamespace(agent=Agent())

    async def ensure_agent(*args, **kwargs):
        return _RuntimeEntry(
            agent_id="agent-a",
            config_hash=request.config_hash,
            runtime_revision=1,
            provider_fingerprints={},
        )

    runtime._ensure_agent = ensure_agent
    runtime._manager_instance = lambda: Manager()
    events = [event async for event in runtime.stream(request, "conversation-a", "run-a", "hi", None)]
    assert events == [{"type": "text", "content": payload}]
    assert not any(event["type"] in {"a2ui", "a2ui_error"} for event in events)


def test_workspace_a2ui_setting_persists_and_disables_prompt_parser_and_run_snapshot(tmp_path):
    runtime = make_runtime(tmp_path)
    enabled = runtime._build_request(expert(tmp_path, a2ui_enabled=True))[0]
    disabled = runtime._build_request(expert(tmp_path, a2ui_enabled=False))[0]
    assert enabled.a2ui_enabled is True
    assert runtime.projector.prompt_snippet in enabled.system_prompt
    assert disabled.a2ui_enabled is False
    assert runtime.projector.prompt_snippet not in disabled.system_prompt
    assert disabled.run_snapshot()["a2ui_enabled"] is False


async def test_workspace_http_toggle_is_persisted_and_fake_run_has_no_a2ui_when_off(client):
    data = client.get("/api/workbench/bootstrap").json()
    workspace_id = data["current_workspace_id"]
    assert data["workspaces"][0]["a2ui_enabled"] is True
    updated = client.patch(f"/api/workbench/workspaces/{workspace_id}", json={"a2ui_enabled": False})
    assert updated.status_code == 200, updated.text
    assert updated.json()["a2ui_enabled"] is False
    assert client.get("/api/workbench/bootstrap").json()["workspaces"][0]["a2ui_enabled"] is False

    conversation_id = data["snapshot"]["conversation"]["id"]
    created = client.post(
        f"/api/workbench/conversations/{conversation_id}/runs",
        json={"message": "展示运行指标表格", "operation_id": "a2ui-off-12345678"},
    )
    assert created.status_code == 202, created.text
    run_id = created.json()["run"]["id"]
    events = []
    with client.stream("GET", f"/api/workbench/runs/{run_id}/events") as response:
        event_type = None
        for line in response.iter_lines():
            if line.startswith("event: "):
                event_type = line[7:]
            elif line.startswith("data: "):
                events.append(json.loads(line[6:]))
                if event_type == "run.completed":
                    break
    assert not any(event["type"] == "a2ui.message" for event in events)
    text = "".join(event["payload"]["text"] for event in events if event["type"] == "message.delta")
    assert text
    snapshot = client.get(f"/api/workbench/conversations/{conversation_id}/snapshot").json()
    assert snapshot["runs"][0]["a2ui_enabled"] is False
    assert snapshot["a2ui_messages"] == []


async def test_real_octop_tool_and_file_change_create_workspace_artifact(tmp_path):
    from test_g2a_security_hitl import _run_to_approval

    server, store, coordinator, run = await _run_to_approval(tmp_path, content="真实产物内容")
    try:
        await coordinator.approve(run.id, "approve")
        await __import__("asyncio").gather(*list(coordinator.tasks.values()))
        snapshot = store.snapshot(run.conversation_id)
        artifacts = [item for item in snapshot["artifacts"] if item.run_id == run.id]
        assert len(artifacts) == 1
        artifact = artifacts[0]
        assert artifact.root_kind == "workspace"
        assert artifact.relative_path == "approved.txt"
        assert artifact.content_hash == hashlib.sha256("真实产物内容".encode()).hexdigest()
        durable = list(store.durable_events(run.id, 0))
        tool_events = [event for event in durable if event.type.startswith("tool.")]
        assert {event.type for event in tool_events} >= {"tool.completed"}
        artifact_events = [event for event in durable if event.type == "artifact.available"]
        assert artifact_events and artifact_events[-1].payload["root_kind"] == "workspace"
        public = coordinator.public_snapshot(run.conversation_id)
        public_artifact = next(item for item in public["artifacts"] if item["run_id"] == run.id)
        assert public_artifact["root_kind"] == "workspace"
        assert public_artifact["content_hash"] == artifact.content_hash
    finally:
        await coordinator.close()
        server.close()
