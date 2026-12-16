from __future__ import annotations

import asyncio
import sqlite3

import pytest
from conftest import operation_id
from sqlalchemy import select

from config import Settings
from contract_gate import initialize_empty_contract
from coordinator import RunCoordinator
from db_models import (
    AgentInvocationRecord,
    ApprovalRecord,
    ArtifactRecord,
    ExecutionSnapshotRecord,
    RunAttemptRecord,
    RunEventRecord,
)
from migration_revisions import FUNCTIONAL_HEAD, REVISION_0020, REVISION_0036
from migrations_runner import current_migration_revision, downgrade_migrations, run_migrations
from runtime_adapter import FakeRuntime
from store import WorkbenchStore

NOW = "2026-12-10T00:00:00+00:00"


def make_coordinator(tmp_path) -> tuple[WorkbenchStore, RunCoordinator]:
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}")
    store.create_all()
    store.ensure_default("deepseek-chat", tmp_path)
    runtime = FakeRuntime(Settings(data_dir=tmp_path, runtime="fake", stream_delay=0.0))
    return store, RunCoordinator(store, runtime)


def _attempts(store: WorkbenchStore, run_id: str):
    with store.sessions() as session:
        return list(
            session.scalars(
                select(RunAttemptRecord).where(RunAttemptRecord.run_id == run_id).order_by(RunAttemptRecord.attempt_no)
            )
        )


def _snapshot(store: WorkbenchStore, snapshot_id: str):
    with store.sessions() as session:
        return session.get(ExecutionSnapshotRecord, snapshot_id)


def test_attempt_status_machine_is_explicit_and_single_active_by_contract():
    from domain.run_attempts import (
        ACTIVE_ATTEMPT_STATUSES,
        ATTEMPT_STATUSES,
        ATTEMPT_TRANSITIONS,
        TERMINAL_ATTEMPT_STATUSES,
        aggregate_run_status,
        attempt_transition_allowed,
    )

    assert set(ACTIVE_ATTEMPT_STATUSES) == {"pending", "running", "waiting_for_approval"}
    assert set(TERMINAL_ATTEMPT_STATUSES) == {"succeeded", "failed", "cancelled", "interrupted"}
    assert set(ACTIVE_ATTEMPT_STATUSES) | set(TERMINAL_ATTEMPT_STATUSES) == set(ATTEMPT_STATUSES)
    assert attempt_transition_allowed("pending", "running")
    assert attempt_transition_allowed("running", "waiting_for_approval")
    assert attempt_transition_allowed("waiting_for_approval", "running")
    assert attempt_transition_allowed("running", "cancelled")
    for terminal in TERMINAL_ATTEMPT_STATUSES:
        assert ATTEMPT_TRANSITIONS[terminal] == frozenset()
    assert aggregate_run_status(["succeeded"]) == "succeeded"
    assert aggregate_run_status(["succeeded", "running"]) == "running"
    assert aggregate_run_status([]) == "pending"

    from domain.run_attempts import RunAttempt

    attempt = RunAttempt(
        id="attempt-1",
        run_id="run-1",
        execution_snapshot_id="snapshot-1",
        attempt_no=1,
    )
    assert (attempt.status, attempt.parent_attempt_id) == ("pending", None)
    with pytest.raises(ValueError, match="attempt_no"):
        RunAttempt(id="a", run_id="r", execution_snapshot_id="s", attempt_no=0)


def test_admission_creates_attempt_with_one_immutable_snapshot_and_exposes_both_layers(tmp_path):
    store, _coordinator = make_coordinator(tmp_path)
    conversation = store.list_conversations()[0]
    run, replay = store.create_run(conversation.id, operation_id("attempt-admission"), "hello")
    assert replay is False

    attempts = _attempts(store, run.id)
    assert len(attempts) == 1
    attempt = attempts[0]
    assert (attempt.run_id, attempt.attempt_no, attempt.status) == (run.id, 1, "pending")
    assert attempt.parent_attempt_id is None
    assert attempt.execution_snapshot_id
    snapshot = _snapshot(store, attempt.execution_snapshot_id)
    assert snapshot is not None
    assert snapshot.run_id == run.id
    assert snapshot.scope_kind == run.scope_kind
    assert snapshot.scope_id == run.scope_id
    assert snapshot.model
    assert snapshot.runtime_revision == run.runtime_revision
    assert snapshot.config_hash == run.config_hash
    assert snapshot.policy_hash and len(snapshot.policy_hash) == 64
    assert snapshot.policy["mode"] == "workspace_write"

    detail = store.get_run_with_attempts(run.id)
    assert detail.id == run.id
    assert [item.attempt_no for item in detail._attempts] == [1]
    assert detail._active_attempt_id == attempt.id


async def test_hitl_resume_keeps_the_same_attempt_and_every_fact_carries_attempt_id(tmp_path):
    store, coordinator = make_coordinator(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, operation_id("attempt-hitl"), "请求审批并写入报告")
    coordinator.start_run(run.id, "请求审批并写入报告")
    await asyncio.wait_for(asyncio.gather(*list(coordinator.tasks.values())), timeout=5)
    assert store.get_run(run.id).status == "waiting_for_approval"

    attempts = _attempts(store, run.id)
    assert len(attempts) == 1
    attempt_id = attempts[0].id
    with store.sessions() as session:
        approval = session.scalar(select(ApprovalRecord).where(ApprovalRecord.run_id == run.id))
        assert approval.attempt_id == attempt_id
        events = list(session.scalars(select(RunEventRecord).where(RunEventRecord.run_id == run.id)))
        assert events
        assert {event.attempt_id for event in events} == {attempt_id}
        assert all(event.payload.get("attempt_id") == attempt_id for event in events)
        assert [event.seq for event in events] == sorted(event.seq for event in events)

    await coordinator.approve(run.id, "approve")
    await asyncio.wait_for(asyncio.gather(*list(coordinator.tasks.values())), timeout=5)
    assert store.get_run(run.id).status == "succeeded"
    assert len(_attempts(store, run.id)) == 1
    assert store.side_effects_for_run(run.id)[0]["status"] == "completed"
    with store.sessions() as session:
        artifact = session.scalar(select(ArtifactRecord).where(ArtifactRecord.run_id == run.id))
        assert artifact is not None
        assert artifact.attempt_id == attempt_id
    sequences = [event.seq for event in store.durable_events(run.id, 0)]
    # 非 durable 的 delta 只占用 Run.seq，不写 run_events；持久事件仍严格单调。
    assert sequences == sorted(set(sequences))
    assert all(right > left for left, right in zip(sequences, sequences[1:], strict=False))


async def test_cancel_then_retry_creates_a_new_attempt_and_snapshot_without_replaying_unknown_side_effects(tmp_path):
    store, coordinator = make_coordinator(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, operation_id("attempt-retry"), "short")
    coordinator.start_run(run.id, "short")
    await asyncio.wait_for(asyncio.gather(*list(coordinator.tasks.values())), timeout=5)
    assert store.get_run(run.id).status == "succeeded"
    first = _attempts(store, run.id)[0]

    retried, message = store.retry_run(run.id)
    assert message == "short"
    assert retried.status == "pending"
    second = _attempts(store, run.id)[1]
    assert second.attempt_no == 2
    assert second.parent_attempt_id == first.id
    assert second.execution_snapshot_id != first.execution_snapshot_id
    assert (
        _snapshot(store, second.execution_snapshot_id).config_hash
        == _snapshot(store, first.execution_snapshot_id).config_hash
    )

    # 未知副作用必须显式拒绝自动重放，而不是把 interrupted 当成普通失败。
    store.transition(second.run_id, "pending", "interrupted", "工具结果未知", unknown_side_effects=True)
    with pytest.raises(Exception) as blocked:
        store.retry_run(run.id)
    assert getattr(blocked.value, "code", None) == "run_unknown_side_effects"


def test_agent_invocation_foundation_persists_attempt_tree_links(tmp_path):
    store, _coordinator = make_coordinator(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, operation_id("invocation"), "hello")
    attempt = _attempts(store, run.id)[0]

    invocation = store.create_invocation(
        run_id=run.id,
        attempt_id=attempt.id,
        workspace_expert_id=None,
        invocation_thread_id="thread-1",
        parent_invocation_id=None,
    )
    child = store.create_invocation(
        run_id=run.id,
        attempt_id=attempt.id,
        workspace_expert_id=None,
        invocation_thread_id="thread-2",
        parent_invocation_id=invocation.id,
    )
    assert child.parent_invocation_id == invocation.id
    with store.sessions() as session:
        rows = list(session.scalars(select(AgentInvocationRecord).where(AgentInvocationRecord.run_id == run.id)))
        assert {row.attempt_id for row in rows} == {attempt.id}


def test_0020_to_functional_head_backfills_historical_runs_and_association_columns(tmp_path):
    data_dir = tmp_path / "agent"
    data_dir.mkdir()
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    initialize_empty_contract(database_url, data_dir)
    run_migrations(database_url, REVISION_0020)
    assert current_migration_revision(database_url) == REVISION_0020
    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(
            "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
            "VALUES ('workspace-f04', 'F04', ?, 'user', ?, ?, ?)",
            ((tmp_path / "workspace").as_posix(), NOW, NOW, NOW),
        )
        connection.execute(
            "INSERT INTO conversations (id, workspace_id, expert_owner_id, title, title_source, "
            "provider_id, model, thinking, reasoning_level, archived_at, created_at, updated_at) "
            "VALUES ('conversation-f04', 'workspace-f04', NULL, '历史会话', 'manual', NULL, NULL, "
            "NULL, NULL, NULL, ?, ?)",
            (NOW, NOW),
        )
        connection.execute(
            "INSERT INTO runs (id, conversation_id, operation_id, status, seq, error, workspace_id, "
            "runtime_id, scope_kind, scope_id, provider_id, model, thinking, reasoning_level, "
            "a2ui_enabled, usage, runtime_revision, config_hash, created_at, updated_at) "
            "VALUES ('run-f04', 'conversation-f04', 'operation-f04-12345678', 'failed', 3, '旧错误', "
            "'workspace-f04', 'runtime-f04', 'workspace', 'workspace-f04', NULL, 'model-f04', NULL, "
            "NULL, 1, NULL, 2, 'config-f04', ?, ?)",
            (NOW, NOW),
        )
        connection.execute(
            "INSERT INTO approvals (id, run_id, conversation_id, interrupt_id, kind, status, title, "
            "description, action, action_hash, action_payload, risk, decision_kind, runtime_revision, "
            "allowed_decisions, config_hash, response, created_at, updated_at, expires_at, resolved_at, error_code) "
            "VALUES ('approval-f04', 'run-f04', 'conversation-f04', 'interrupt-f04', 'approval', 'pending', "
            "'旧审批', '', 'tool_call', ?, '{}', NULL, 'approval', 2, '[]', 'config-f04', "
            "NULL, ?, ?, NULL, NULL, NULL)",
            ("a" * 64, NOW, NOW),
        )
        connection.execute(
            "INSERT INTO artifacts (id, workspace_id, expert_owner_id, run_id, name, root_kind, "
            "relative_path, content_type, size, content_hash, created_at) "
            "VALUES ('artifact-f04', 'workspace-f04', NULL, 'run-f04', 'old.md', 'workspace', "
            "'old.md', 'text/markdown', 3, NULL, ?)",
            (NOW,),
        )
        connection.execute(
            "INSERT INTO run_events (run_id, seq, conversation_id, operation_id, type, payload, created_at) "
            "VALUES ('run-f04', 1, 'conversation-f04', 'operation-f04-12345678', "
            "'run.failed', '{\"status\": \"failed\"}', ?)",
            (NOW,),
        )
        connection.commit()

    run_migrations(database_url, "head")
    assert current_migration_revision(database_url) == FUNCTIONAL_HEAD
    assert FUNCTIONAL_HEAD == REVISION_0036
    with sqlite3.connect(database) as connection:
        connection.row_factory = sqlite3.Row
        attempt = connection.execute("SELECT * FROM run_attempts WHERE run_id = 'run-f04'").fetchone()
        snapshot = connection.execute(
            "SELECT * FROM execution_snapshots WHERE id = ?", (attempt["execution_snapshot_id"],)
        ).fetchone()
        assert attempt["attempt_no"] == 1
        assert attempt["status"] == "failed"
        assert attempt["error"] == "旧错误"
        assert snapshot["scope_kind"] == "workspace"
        assert snapshot["model"] == "model-f04"
        assert snapshot["config_hash"] == "config-f04"
        assert (
            connection.execute("SELECT attempt_id FROM approvals WHERE id = 'approval-f04'").fetchone()[0]
            == attempt["id"]
        )
        assert (
            connection.execute("SELECT attempt_id FROM artifacts WHERE id = 'artifact-f04'").fetchone()[0]
            == attempt["id"]
        )
        assert (
            connection.execute("SELECT attempt_id FROM run_events WHERE run_id = 'run-f04'").fetchone()[0]
            == attempt["id"]
        )

    downgrade_migrations(database_url, REVISION_0020)
    assert current_migration_revision(database_url) == REVISION_0020
    with sqlite3.connect(database) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert {"execution_snapshots", "run_attempts", "agent_invocations"}.isdisjoint(tables)
        assert "attempt_id" not in {row[1] for row in connection.execute("PRAGMA table_info(approvals)")}
    run_migrations(database_url, "head")
    assert current_migration_revision(database_url) == FUNCTIONAL_HEAD
    assert FUNCTIONAL_HEAD == REVISION_0036
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM run_attempts").fetchone()[0] == 1


async def test_cancel_settles_current_attempt_and_restart_recovery_opens_a_new_one(tmp_path):
    store, coordinator = make_coordinator(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, operation_id("attempt-cancel"), "请求审批并写入报告")
    coordinator.start_run(run.id, "请求审批并写入报告")
    await asyncio.wait_for(asyncio.gather(*list(coordinator.tasks.values())), timeout=5)
    await coordinator.cancel(run.id)

    assert store.get_run(run.id).status == "cancelled"
    first = _attempts(store, run.id)[0]
    assert (first.status, first.ended_at) == ("cancelled", first.ended_at)
    assert first.ended_at is not None
    assert len(_attempts(store, run.id)) == 1

    restart_dir = tmp_path / "restart"
    restart_dir.mkdir()
    store, _coordinator = make_coordinator(restart_dir)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, operation_id("attempt-restart"), "short")
    store.transition(run.id, "pending", "running")
    assert store.interrupt_active_runs() == 1
    interrupted = _attempts(store, run.id)[0]
    assert interrupted.status == "interrupted"
    recovered, message = store.retry_run(run.id)
    assert message == "short"
    assert recovered.status == "pending"
    assert [item.attempt_no for item in _attempts(store, run.id)] == [1, 2]


async def test_restart_detects_unsettled_tool_and_requires_manual_settlement(tmp_path):
    store, coordinator = make_coordinator(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, operation_id("attempt-unsettled"), "short")
    store.transition(run.id, "pending", "running")
    attempt = _attempts(store, run.id)[0]
    store.append_event(
        run.id,
        "tool.started",
        {"tool_call_id": "call-pending", "name": "write_file", "status": "started"},
        attempt_id=attempt.id,
    )

    assert store.interrupt_active_runs() == 1
    interrupted = store.get_run(run.id)
    unsettled = _attempts(store, run.id)[0]
    assert interrupted.status == "interrupted"
    assert unsettled.status == "interrupted"
    assert unsettled.unknown_side_effects is True
    assert "unsettled_tool_calls" in (interrupted.error or "")
    assert "call-pending" in (unsettled.error or "")
    with pytest.raises(Exception) as blocked:
        store.retry_run(run.id)
    assert getattr(blocked.value, "code", None) == "run_unknown_side_effects"

    store.settle_unknown_side_effects(
        run.id,
        actor="reviewer-a",
        result="no_effect",
        note="checked persisted tool args; no write reached workspace",
    )
    settled = _attempts(store, run.id)[0]
    assert settled.unknown_side_effects is False
    with store.sessions() as session:
        event = session.scalar(
            select(RunEventRecord).where(
                RunEventRecord.run_id == run.id,
                RunEventRecord.type == "run.unknown_side_effects_settled",
            )
        )
        assert event is not None
        assert event.attempt_id == attempt.id
        assert event.payload["actor"] == "reviewer-a"
        assert event.payload["result"] == "no_effect"
        assert event.payload["note"]

    retried, message = store.retry_run(run.id)
    assert message == "short"
    assert retried.status == "pending"
    second = _attempts(store, run.id)[1]
    assert second.attempt_no == 2
    assert second.unknown_side_effects is False
    coordinator.start_run(retried.id, message)
    await asyncio.wait_for(asyncio.gather(*list(coordinator.tasks.values())), timeout=5)
    assert store.get_run(run.id).status == "succeeded"
    with store.sessions() as session:
        new_events = list(
            session.scalars(
                select(RunEventRecord).where(
                    RunEventRecord.run_id == run.id,
                    RunEventRecord.attempt_id == second.id,
                )
            )
        )
        assert new_events
        assert all(event.payload.get("tool_call_id") != "call-pending" for event in new_events)
        assert all(event.type != "tool.started" for event in new_events)
