from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from conftest import make_provider_service
from sqlalchemy import select

from approval_actions import (
    ALLOWED_TOOL_NAMES,
    build_resume_decisions,
    normalize_hitl_event,
    security_policy,
    security_snapshot,
)
from config import Settings
from coordinator import RunCoordinator
from db_models import ApprovalRecord
from errors import WorkbenchError
from migrations_runner import downgrade_migrations, run_contract_migrations, run_migrations
from observability import DisabledObservability
from providers import ProviderModel, ProviderRecord
from runtime_adapter import OctopRuntime
from store import WorkbenchStore

APPROVAL_FIXTURE = Path(__file__).parent / "fixtures" / "octop" / "events.jsonl"


def fixture_event() -> dict:
    for line in APPROVAL_FIXTURE.read_text(encoding="utf-8").splitlines():
        item = json.loads(line)
        if item.get("scenario") == "hitl" and item.get("event", {}).get("type") == "hitl_required":
            return item["event"]
    raise AssertionError("fixture hitl_required not found")


def make_store(tmp_path: Path) -> WorkbenchStore:
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}", tmp_path / "agent")
    url = store.engine.url.render_as_string(hide_password=False)
    run_contract_migrations(url)
    run_migrations(url, "head")
    store.ensure_default("model-a", tmp_path / "workspace")
    return store


def waiting_run(store: WorkbenchStore, event: dict):
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, f"op-{run_event_suffix(event)}-12345678", "approve")
    store.create_pending_approval(run, event)
    return store.get_run(run.id)


def run_event_suffix(event: dict) -> str:
    return normalize_hitl_event(event)["approval_id"][:18].replace("_", "-")


def approval_event(tool: str = "write_file", args: dict | None = None, *, action_id: str = "hitl-1") -> dict:
    return {
        "type": "hitl_required",
        "approval_id": action_id,
        "action": tool,
        "title": "允许执行工具？",
        "description": "请审查工具操作。",
        "internal": {
            "type": "hitl_required",
            "request": {
                "id": action_id,
                "action_requests": [
                    {
                        "name": tool,
                        "args": args or {"file_path": "/notes.txt", "content": "approved body"},
                        "description": "write requested",
                    }
                ],
                "review_configs": [
                    {
                        "action_name": tool,
                        "allowed_decisions": ["respond"] if tool == "ask_user_question" else ["approve", "reject"],
                    }
                ],
            },
        },
    }


def test_real_octop_hitl_fixture_is_parsed_without_raw_public_leak():
    normalized = normalize_hitl_event(fixture_event())
    assert normalized["approval_id"] == "fixture-hitl"
    assert normalized["tool_name"] == "write_file"
    assert normalized["parameters"] == {"path": "fixture.txt"}
    assert normalized["paths"] == ["fixture.txt"]
    assert normalized["action"] == "write_file"
    assert normalized["risk"]["level"] == "high"
    assert normalized["allowed_decisions"] == ["approve", "reject"]
    assert "request" in normalized["internal"]


def test_public_approval_payload_redacts_secret_values_and_content():
    event = approval_event(
        "write_file",
        {
            "file_path": "/notes.txt",
            "content": "TOP-SECRET-CONTENT" * 50,
            "api_key": "sk-live-secret",
            "headers": {"Authorization": "Bearer abcdef"},
        },
        action_id="secret-hitl",
    )
    normalized = normalize_hitl_event(event)
    public = json.dumps(normalized["public"], ensure_ascii=False)
    assert "sk-live-secret" not in public
    assert "abcdef" not in public
    assert "TOP-SECRET-CONTENT" not in public
    assert normalized["public"]["parameters"]["api_key"] == "[redacted]"
    assert normalized["public"]["content_summary"]["chars"] == 900
    assert normalized["public"]["paths"] == ["/notes.txt"]
    persisted_snapshot = json.dumps(normalized["action_payload"], ensure_ascii=False)
    assert "TOP-SECRET-CONTENT" not in persisted_snapshot
    assert "sk-live-secret" not in persisted_snapshot
    assert "request" not in normalized["action_payload"]
    assert "content" not in normalized["action_payload"]["parameters"]


def test_security_policy_is_explicit_tool_ceiling_and_effective_tool_guard():
    snapshot = security_snapshot()
    assert tuple(snapshot["allowed_tools"]) == ALLOWED_TOOL_NAMES
    assert "web_fetch" not in snapshot["allowed_tools"]
    assert "send_file_to_user" not in snapshot["allowed_tools"]
    assert set(snapshot["hitl_tools"]) == {"write_file", "edit_file", "delete"}
    assert snapshot["tool_guard_mode"] == "warn"
    assert snapshot["os_jail"] is False
    policy = security_policy()
    assert policy.tool_guard.enabled is True
    assert policy.tool_guard.mode == "warn"
    interrupt_on = policy.resolve_interrupt_on()
    assert interrupt_on is not None
    assert set(interrupt_on) == {"write_file", "edit_file", "delete"}
    denied = interrupt_on["write_file"]["when"]
    for path in ("/.env", "/.octop/config.json", "/workspace/.env.local"):
        request = type("Request", (), {"tool_call": {"args": {"file_path": path}}})()
        assert denied(request) is False, path
    allowed = type("Request", (), {"tool_call": {"args": {"file_path": "/notes.txt"}}})()
    assert denied(allowed) is True


def test_action_hash_binds_arguments_run_interrupt_config_and_revision(tmp_path):
    store = make_store(tmp_path)
    run = waiting_run(store, approval_event(action_id="hash-hitl"))
    with store.sessions() as session:
        record = session.scalar(select(ApprovalRecord).where(ApprovalRecord.run_id == run.id))
        original = record.action_hash
        assert record.action_payload["tool_name"] == "write_file"
        assert record.runtime_revision == run.runtime_revision
        assert record.expires_at
        assert (
            store.approval_action_hash(
                run.id,
                record.interrupt_id,
                record.action_payload,
                record.config_hash,
                record.runtime_revision,
            )
            == original
        )
    changed_args = store.approval_action_hash(
        run.id,
        "hash-hitl",
        {**record.action_payload, "parameters": {"file_path": "/other.txt"}},
        run.config_hash,
        run.runtime_revision,
    )
    changed_config = store.approval_action_hash(
        run.id, "hash-hitl", record.action_payload, "different-config", run.runtime_revision
    )
    changed_revision = store.approval_action_hash(run.id, "hash-hitl", record.action_payload, run.config_hash, 2)
    assert len({original, changed_args, changed_config, changed_revision}) == 4


def test_claim_rejects_tampered_hash_expired_and_revision_changes(tmp_path):
    store = make_store(tmp_path)
    event = approval_event(action_id="tamper-hitl")
    run = waiting_run(store, event)
    with store.sessions() as session:
        record = session.scalar(select(ApprovalRecord).where(ApprovalRecord.run_id == run.id))
        expected = record.action_hash
    with pytest.raises(Exception) as tampered:
        store.claim_approval(run.id, "approve", expected_action_hash="0" * 64)
    assert getattr(tampered.value, "code", None) == "approval_hash_mismatch"
    assert store.pending_approval_payload(run.id) is not None

    with store.sessions.begin() as session:
        record = session.scalar(select(ApprovalRecord).where(ApprovalRecord.run_id == run.id))
        record.runtime_revision += 1
    with pytest.raises(Exception) as revision:
        store.claim_approval(run.id, "approve", expected_action_hash=expected)
    assert getattr(revision.value, "code", None) == "approval_revision_changed"

    with store.sessions.begin() as session:
        record = session.scalar(select(ApprovalRecord).where(ApprovalRecord.run_id == run.id))
        record.runtime_revision = run.runtime_revision
        record.expires_at = "2000-01-01T00:00:00+00:00"
    with pytest.raises(Exception) as expired:
        store.claim_approval(run.id, "approve", expected_action_hash=expected)
    assert getattr(expired.value, "code", None) == "approval_expired"
    assert store.pending_approval_payload(run.id) is None


def test_respond_is_allowed_only_for_question_and_maps_to_octop_decisions(tmp_path):
    store = make_store(tmp_path)
    event = approval_event(
        "ask_user_question",
        {"questions": [{"question": "选择方案？", "options": [{"label": "A"}, {"label": "B"}]}]},
        action_id="question-hitl",
    )
    run = waiting_run(store, event)
    dto = store.pending_approval_payload(run.id)
    assert dto is not None
    assert dto["allowed_decisions"] == ["respond"]
    assert dto["kind"] == "question"
    with pytest.raises(Exception) as invalid:
        store.claim_approval(run.id, "approve")
    assert getattr(invalid.value, "code", None) == "approval_decision_invalid"
    assert store.claim_approval(run.id, "respond", answer="A") == "question-hitl"
    decisions = build_resume_decisions({"decision": "respond", "answer": "A", "action_requests": 1})
    assert decisions == [{"type": "respond", "message": "A"}]
    with store.sessions() as session:
        record = session.scalar(select(ApprovalRecord).where(ApprovalRecord.run_id == run.id))
        assert record.response["decision"] == "respond"
        assert record.response["answer_chars"] == 1
        assert "A" not in json.dumps(record.response, ensure_ascii=False)


def test_approval_migration_upgrades_old_rows_and_downgrade_is_lossy(tmp_path):
    database = tmp_path / "legacy.db"
    url = f"sqlite:///{database.as_posix()}"
    run_migrations(url, "0007_approvals")
    now = "2026-01-01T00:00:00+00:00"
    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute(
            "INSERT INTO workspaces (id,name,root_path,kind,last_opened_at,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            ("w1", "W", str(tmp_path), "user", now, now, now),
        )
        connection.execute(
            "INSERT INTO agent_profiles (id,workspace_id,kind,name,model,prompt,agent_home,"
            "runtime_revision,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("p1", "w1", "default", "P", "m", "p", str(tmp_path), 1, now, now),
        )
        connection.execute(
            "INSERT INTO conversations (id,profile_id,title,title_source,created_at,updated_at) VALUES (?,?,?,?,?,?)",
            ("c1", "p1", "C", "auto", now, now),
        )
        connection.execute(
            "INSERT INTO runs (id,conversation_id,operation_id,status,seq,runtime_revision,"
            "config_hash,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ("r1", "c1", "op-12345678", "cancelled", 0, 1, "cfg", now, now),
        )
        connection.execute(
            "INSERT INTO approvals (id,run_id,conversation_id,interrupt_id,kind,status,title,"
            "description,action,action_hash,allowed_decisions,config_hash,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "a1",
                "r1",
                "c1",
                "old-hitl",
                "approval",
                "pending",
                "T",
                "D",
                "write_file",
                "h",
                '["approve","reject"]',
                "cfg",
                now,
                now,
            ),
        )
    run_migrations(url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        version = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        row = connection.execute(
            "SELECT decision_kind,runtime_revision,action_payload,risk FROM approvals WHERE id='a1'"
        ).fetchone()
    assert version == "0017_h2_rewrite_history_ownership"
    assert row[:2] == ("approval", 1)
    assert row[2] is None and row[3] is None
    downgrade_migrations(url, "0007_approvals")
    with sqlite3.connect(database) as connection:
        version = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        columns = {item[1] for item in connection.execute("PRAGMA table_info('approvals')")}
        count = connection.execute("SELECT COUNT(*) FROM approvals").fetchone()[0]
    assert version == "0007_approvals"
    assert "action_payload" not in columns
    assert count == 1


def test_redaction_migration_clears_prior_raw_payloads(tmp_path):
    database = tmp_path / "raw-0008.db"
    url = f"sqlite:///{database.as_posix()}"
    run_migrations(url, "0008_approval_action_payload")
    now = "2026-01-01T00:00:00+00:00"
    raw_payload = {
        "tool_name": "write_file",
        "parameters": {"file_path": "/notes.txt", "content": "sk-live-secret" + "LONG-BODY" * 200},
        "request": {"action_requests": [{"args": {"content": "sk-live-secret"}}]},
        "action_requests": [{"name": "write_file", "args": {"content": "sk-live-secret"}}],
    }
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO workspaces (id,name,root_path,kind,last_opened_at,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            ("w1", "W", str(tmp_path), "user", now, now, now),
        )
        connection.execute(
            "INSERT INTO agent_profiles (id,workspace_id,kind,name,model,prompt,agent_home,"
            "runtime_revision,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("p1", "w1", "default", "P", "m", "p", str(tmp_path), 1, now, now),
        )
        connection.execute(
            "INSERT INTO conversations (id,profile_id,title,title_source,created_at,updated_at) VALUES (?,?,?,?,?,?)",
            ("c1", "p1", "C", "auto", now, now),
        )
        connection.execute(
            "INSERT INTO runs (id,conversation_id,operation_id,status,seq,runtime_revision,"
            "config_hash,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ("r1", "c1", "raw-run-12345678", "cancelled", 0, 1, "cfg", now, now),
        )
        connection.execute(
            "INSERT INTO approvals (id,run_id,conversation_id,interrupt_id,kind,status,title,"
            "description,action,action_hash,action_payload,risk,decision_kind,runtime_revision,"
            "allowed_decisions,config_hash,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "a-raw",
                "r1",
                "c1",
                "raw-hitl",
                "approval",
                "pending",
                "T",
                "D",
                "write_file",
                "h",
                json.dumps(raw_payload, ensure_ascii=False),
                '{"level":"high"}',
                "approval",
                1,
                '["approve","reject"]',
                "cfg",
                now,
                now,
            ),
        )
    run_migrations(url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        version = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        row = connection.execute(
            "SELECT action_payload,risk,status,error_code,resolved_at FROM approvals WHERE id='a-raw'"
        ).fetchone()
    assert version == "0017_h2_rewrite_history_ownership"
    assert row[0] is None and row[1] is None
    assert row[2] == "cancelled"
    assert row[3] == "approval_payload_redacted"
    assert row[4] is not None
    downgrade_migrations(url, "0008_approval_action_payload")
    with sqlite3.connect(database) as connection:
        raw_after_rollback = connection.execute(
            "SELECT action_payload,status FROM approvals WHERE id='a-raw'"
        ).fetchone()
    assert raw_after_rollback == (None, "cancelled")


class MockOpenAI:
    """OpenAI Chat Completions 的本地确定性流式 Provider。"""

    def __init__(self, content: str = "approved body") -> None:
        self.requests: list[dict] = []
        self.content = content
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args) -> None:
                del format, args

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("content-length", "0"))
                payload = json.loads(self.rfile.read(length) or b"{}")
                owner.requests.append(payload)
                messages = payload.get("messages") or []
                last = messages[-1] if messages else {}
                user_text = "\n".join(
                    str(message.get("content") or "") for message in messages if message.get("role") == "user"
                )
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("cache-control", "no-cache")
                self.send_header("connection", "close")
                self.end_headers()
                if last.get("role") == "tool":
                    owner._stream_text(self.wfile, "已完成。")
                elif "ask" in user_text:
                    owner._stream_tool(
                        self.wfile,
                        "ask_user_question",
                        {
                            "questions": [
                                {
                                    "question": "选择哪个方案？",
                                    "options": [{"label": "A"}, {"label": "B"}],
                                }
                            ]
                        },
                    )
                else:
                    owner._stream_tool(
                        self.wfile,
                        "write_file",
                        {"file_path": "/approved.txt", "content": owner.content},
                    )

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self) -> str:
        host, port = self.server.server_address
        return f"http://{host}:{port}/v1"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    @staticmethod
    def _chunk(writer, delta: dict, finish: str | None = None) -> None:
        body = {
            "id": "chatcmpl-mock",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "mock-model",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        }
        writer.write(f"data: {json.dumps(body, ensure_ascii=False)}\n\n".encode())
        writer.flush()

    def _stream_text(self, writer, text: str) -> None:
        self._chunk(writer, {"role": "assistant", "content": text})
        self._chunk(writer, {}, "stop")
        writer.write(b"data: [DONE]\n\n")
        writer.flush()

    def _stream_tool(self, writer, name: str, args: dict) -> None:
        self._chunk(
            writer,
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "call-mock",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
                    }
                ],
            },
        )
        self._chunk(writer, {}, "tool_calls")
        writer.write(b"data: [DONE]\n\n")
        writer.flush()


async def _run_to_approval(tmp_path: Path, prompt: str = "write a file", content: str = "approved body"):
    server = MockOpenAI(content)
    service = make_provider_service(tmp_path)
    service.create(
        ProviderRecord(
            id="local",
            name="Local Mock",
            protocol="openai-chat",
            base_url=server.base_url,
            models=[ProviderModel(id="mock-model", context_window=128000, max_output_tokens=8192)],
        ),
        "test-key",
    )
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "agent",
        workspace_dir=tmp_path / "workspace",
        runtime="octop",
        stream_delay=0,
    )
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'real.db').as_posix()}", settings.data_dir)
    url = store.engine.url.render_as_string(hide_password=False)
    run_contract_migrations(url)
    run_migrations(url, "head")
    runtime_config, conversation = store.ensure_default("mock-model", settings.workspace_dir)
    store.update_workspace_runtime_config(
        runtime_config.workspace_id,
        prompt=None,
        provider_id="local",
        provider_id_set=True,
        model="mock-model",
        thinking=None,
        thinking_set=False,
        reasoning_level=None,
        reasoning_level_set=False,
        expected_revision=None,
    )
    runtime = OctopRuntime(settings, service, DisabledObservability())
    coordinator = RunCoordinator(store, runtime)
    run, _ = await coordinator.admit_run(conversation.id, f"real-{prompt}-12345678", prompt)
    coordinator.start_run(run.id, prompt)
    await asyncio.gather(*list(coordinator.tasks.values()))
    assert store.get_run(run.id).status == "waiting_for_approval"
    agent_id = runtime.entries[runtime_config.runtime_id].agent_id
    effective = runtime._manager.get_agent(agent_id).agent.config
    assert effective.tool_guard_mode == "warn"
    assert effective.web_search_tools is False
    assert effective.team_enabled is False
    assert effective.permissions is not None
    assert {"write_file", "edit_file", "delete"}.issubset(set(effective.interrupt_on or {}))
    sent_tools = {
        tool["function"]["name"]
        for payload in server.requests
        for tool in payload.get("tools") or []
        if isinstance(tool, dict) and isinstance(tool.get("function"), dict)
    }
    assert sent_tools
    assert sent_tools.issubset(set(ALLOWED_TOOL_NAMES))
    assert "shell" not in sent_tools
    assert {"write_file", "ask_user_question"}.issubset(sent_tools)
    return server, store, coordinator, run


async def test_real_octop_manager_approve_executes_write_once(tmp_path, caplog):
    secret_body = "sk-live-secret " + "LONG-SECRET-BODY-" * 300
    server, store, coordinator, run = await _run_to_approval(tmp_path, content=secret_body)
    target = tmp_path / "workspace" / "approved.txt"
    try:
        assert not target.exists()
        dto = store.pending_approval_payload(run.id)
        assert dto["tool_name"] == "write_file"
        assert dto["paths"] == ["/approved.txt"]
        assert dto["content_summary"] == {"chars": min(len(secret_body), 4000)}
        assert dto["risk"]["level"] == "high"
        assert "sk-live-secret" not in json.dumps(dto, ensure_ascii=False)
        with sqlite3.connect(tmp_path / "real.db") as connection:
            raw_payload = connection.execute(
                "SELECT action_payload FROM approvals WHERE run_id=?", (run.id,)
            ).fetchone()[0]
        assert raw_payload
        persisted = json.loads(raw_payload)
        assert "sk-live-secret" not in raw_payload
        assert "LONG-SECRET-BODY" not in raw_payload
        assert "request" not in persisted and "action_requests" not in persisted
        assert "content" not in persisted["parameters"]
        assert persisted["action_request_count"] == 1
        assert persisted["content_summary"] == {"chars": 4000}
        assert (
            store.approval_action_hash(
                run.id,
                dto["approval_id"],
                persisted,
                run.config_hash,
                run.runtime_revision,
            )
            == dto["action_hash"]
        )
        approval_events = [
            event.payload for event in store.durable_events(run.id, 0) if event.type == "approval.required"
        ]
        assert "sk-live-secret" not in json.dumps(approval_events, ensure_ascii=False)
        await coordinator.approve(run.id, "approve", expected_action_hash=dto["action_hash"])
        await asyncio.gather(*list(coordinator.tasks.values()))
        assert store.get_run(run.id).status == "succeeded"
        [effect] = store.side_effects_for_run(run.id)
        assert effect["status"] == "completed"
        assert effect["tool_call_id"] == "call-mock"
        events = store.durable_events(run.id, 0)
        [start] = [e for e in events if e.type == "tool.started"]
        [approved] = [e for e in events if e.type == "approval.required"]
        [result] = [e for e in events if e.type == "tool.completed"]
        assert approved.seq < start.seq < result.seq
        assert start.attempt_id == effect["attempt_id"] and start.payload["tool_call_id"] == "call-mock"
        assert start.payload["paths"] == ["/approved.txt"]
        assert start.payload["content_summary"] == {"chars": 4000}
        assert "sk-live-secret" not in str(start.payload)
        assert "sk-live-secret" not in str(effect)
        assert target.read_text(encoding="utf-8") == secret_body
        assert "sk-live-secret" not in caplog.text
        assert (
            sum(
                1
                for payload in server.requests
                for message in payload.get("messages") or []
                if message.get("role") == "tool"
            )
            == 1
        )
        with pytest.raises(WorkbenchError):
            await coordinator.approve(run.id, "approve")
        assert target.read_text(encoding="utf-8") == secret_body
    finally:
        await coordinator.close()
        server.close()


async def test_real_octop_manager_reject_does_not_write(tmp_path):
    server, store, coordinator, run = await _run_to_approval(tmp_path, "write please reject")
    target = tmp_path / "workspace" / "approved.txt"
    try:
        assert store.pending_approval_payload(run.id)["tool_name"] == "write_file"
        await coordinator.approve(run.id, "reject")
        await asyncio.gather(*list(coordinator.tasks.values()))
        assert store.get_run(run.id).status == "failed"
        assert store.side_effects_for_run(run.id)[0]["status"] == "accepted"
        assert not target.exists()
    finally:
        await coordinator.close()
        server.close()


async def test_real_octop_approval_restart_reconciliation_has_no_pending_ui(tmp_path):
    server, store, coordinator, run = await _run_to_approval(tmp_path, "write then restart")
    try:
        assert store.pending_approval_payload(run.id) is not None
        await coordinator.close()
        assert store.interrupt_active_runs() == 1
        assert store.get_run(run.id).status == "interrupted"
        assert store.pending_approval_payload(run.id) is None
        snapshot = coordinator.apply_snapshot(store.snapshot(run.conversation_id))
        assert snapshot["approval"] is None
    finally:
        await coordinator.close()
        server.close()


async def test_real_octop_manager_ask_user_respond_reaches_next_model_turn(tmp_path):
    server, store, coordinator, run = await _run_to_approval(tmp_path, "ask me a question")
    try:
        dto = store.pending_approval_payload(run.id)
        assert dto["tool_name"] == "ask_user_question"
        assert dto["allowed_decisions"] == ["respond"]
        await coordinator.approve(run.id, "respond", answer="A")
        await asyncio.gather(*list(coordinator.tasks.values()))
        assert store.get_run(run.id).status == "succeeded"
        last = server.requests[-1]
        tool_messages = [message for message in last.get("messages") or [] if message.get("role") == "tool"]
        assert tool_messages and "A" in json.dumps(tool_messages[-1], ensure_ascii=False)
    finally:
        await coordinator.close()
        server.close()


async def test_real_file_release_rejected_by_event_store_never_calls_handler(tmp_path):
    server, store, coordinator, run = await _run_to_approval(tmp_path)
    try:
        with store.engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TRIGGER reject_start BEFORE INSERT ON run_events WHEN NEW.type = 'tool.started' "
                "BEGIN SELECT RAISE(ABORT, 'reject_start'); END"
            )
        await coordinator.approve(run.id, "approve")
        await asyncio.gather(*list(coordinator.tasks.values()))
        assert not (tmp_path / "workspace" / "approved.txt").exists()
        [effect] = store.side_effects_for_run(run.id)
        assert effect["status"] == "accepted" and effect["started_at"] is None
        assert store.get_run(run.id).status == "failed"
        assert not store.attempt_unknown_side_effects(effect["attempt_id"])
        assert all(e.type != "tool.started" for e in store.durable_events(run.id, 0))
        assert all(e["type"] != "tool.started" for e in coordinator.journal.buffers[run.id])
    finally:
        await coordinator.close()
        server.close()
