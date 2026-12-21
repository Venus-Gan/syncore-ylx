"""显式恢复以 Host 的 Attempt、审批和持久水位为准。"""

import asyncio
import contextlib
import json
import os
import shutil
import subprocess
import sys
from dataclasses import replace

import pytest
from conftest import authorized_client, create_test_app, make_provider_service, operation_id
from test_g2a_security_hitl import MockOpenAI, _run_to_approval, approval_event
from test_h2_f04_run_api import _events
from test_h3_host_shell import _grant
from test_h3_shell_approval_persistence import _context, _request, _store_run
from test_h3_shell_approval_persistence import _grant as _portable_grant
from test_h3_toolchain_snapshot import _Resolver, _store
from test_h4_r1_s2_file_and_invocation_side_effects import _release
from test_h4_r1_shell_side_effect_windows import _host
from test_h4_r1_side_effect_api import _request_entry
from test_host_logging import OPERATION, _logs

from composition.change_set import HostChangeSetManager
from composition.host_shell import HostShellError, HostShellExecutor
from config import Settings
from coordinator import RunCoordinator
from domain.shell import ShellApprovalError
from domain.side_effect import (
    FileRelease,
    ReplayConfirmation,
    SideEffectError,
    SideEffectSettlement,
    file_arguments_hash,
    side_effect_id,
)
from errors import WorkbenchError
from execution.bwrap import BwrapExecutionBackend
from execution.toolchain import ToolchainDeclaration, ToolchainDoctor, ToolRequirement
from logging_setup import configure_logging, shutdown_logging
from migration_revisions import REVISION_0034, REVISION_0035, REVISION_0037
from migrations_runner import (
    current_migration_revision,
    downgrade_migrations,
    run_contract_migrations,
    run_migrations,
)
from observability import DisabledObservability
from persistence.repositories.side_effect import SideEffectRepository
from providers import ProviderModel, ProviderRecord
from runtime.octop.checkpoints import CheckpointStore
from runtime_adapter import OctopRuntime
from runtime_fake import FakeRuntime
from store import WorkbenchStore as _RealStore


def _grant_for_resume(tmp_path, *, marker="a"):
    """POSIX 保留真实 Doctor；其他平台只测试冻结/复核语义，不探测本机工具链。"""
    if os.name != "posix":
        return _portable_grant(tmp_path, marker=marker)
    return _grant(tmp_path, marker=marker)


def test_resume_requires_a_host_bound_checkpoint(client):
    store = client.app.state.store
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, operation_id(), "hello")
    assert store.interrupt_active_runs() == 1
    path = f"/api/workbench/runs/{run.id}"
    before = client.get(path).json()
    response = client.post(path + "/resume")
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "resume_checkpoint_missing"
    assert client.get(path).json() == before


def _interrupted(client):
    store = client.app.state.store
    conversation = store.list_conversations()[0]
    created = client.post(
        f"/api/workbench/conversations/{conversation.id}/runs",
        json={"message": "请求写入审批", "operation_id": OPERATION},
    )
    run = created.json()["run"]
    event = _events(client, run["id"], stop="approval.required")[-1]
    assert store.interrupt_active_runs() == 1
    return f"/api/workbench/runs/{run['id']}", event


def test_resume_reissues_approval_under_new_attempt_and_snapshot(client):
    path, event = _interrupted(client)
    [parent] = client.get(path).json()["attempts"]
    response = client.post(path + "/resume")
    assert response.status_code == 202, response.text
    old, new = response.json()["attempts"]
    assert old == parent and old["status"] == "interrupted"
    assert new["parent_attempt_id"] == old["id"]
    assert new["execution_snapshot_id"] != old["execution_snapshot_id"]
    fresh = _events(client, response.json()["id"], after=event["seq"], stop="approval.required")[-1]
    assert fresh["attempt_id"] == new["id"]
    assert fresh["payload"]["approval_id"] != event["payload"]["approval_id"]
    assert fresh["payload"]["action_hash"] != event["payload"]["action_hash"]
    assert client.post(path + "/resume").status_code == 409


async def test_real_checkpoint_survives_runtime_restart_requires_new_grant_and_writes_once(tmp_path):
    server, store, coordinator, run = await _run_to_approval(tmp_path)
    try:
        old = store.pending_approval_payload(run.id)
        target = tmp_path / "workspace" / "approved.txt"
        await coordinator.runtime.close_runtime(run.runtime_id)
        assert store.interrupt_active_runs() == 1
        await coordinator.resume(run.id)
        fresh = store.pending_approval_payload(run.id)
        assert fresh["attempt_id"] != old["attempt_id"]
        assert not target.exists()
        with pytest.raises(WorkbenchError) as stale:
            await coordinator.approve(run.id, "approve", expected_interrupt_id=old["approval_id"])
        assert stale.value.code == "approval_target_mismatch"
        await coordinator.approve(run.id, "approve", expected_action_hash=fresh["action_hash"])
        await asyncio.gather(*coordinator.tasks.values())
        assert store.get_run(run.id).status == "succeeded", store.get_run(run.id).error
        assert target.read_text(encoding="utf-8") == "approved body"
        parent, child = store.side_effects_for_run(run.id)
        assert (parent["status"], child["status"]) == ("accepted", "completed")
        assert parent["invocation_id"] != child["invocation_id"]
        assert len([e for e in store.durable_events(run.id, 0) if e.type == "tool.started"]) == 1
        assert sum(m["role"] == "user" for m in server.requests[-1]["messages"]) == 1
    finally:
        await coordinator.close()
        server.close()


async def test_checkpoint_save_then_host_watermark_failure_rolls_back_new_attempt(tmp_path, monkeypatch):
    """图断点已存在而 Host 水位写入失败时，不留下半提交的新 Attempt。"""
    server, store, coordinator, run = await _run_to_approval(tmp_path)
    try:
        assert store.interrupt_active_runs() == 1

        def fail_watermark(*args, **kwargs):
            raise RuntimeError("host watermark write failed")

        with monkeypatch.context() as patch:
            patch.setattr(store._events, "append", fail_watermark)
            with pytest.raises(RuntimeError, match="host watermark write failed"):
                await coordinator.resume(run.id)
        assert len(store.attempts_for_run(run.id)) == 1
        assert store.get_run(run.id).status == "interrupted"

        # 同一真实 checkpoint 可在故障消除后重试，不能伪造另一个位置。
        await coordinator.resume(run.id)
        assert len(store.attempts_for_run(run.id)) == 2
    finally:
        await coordinator.close()
        server.close()


@pytest.mark.parametrize("error_type", [RuntimeError, TimeoutError])
async def test_checkpoint_read_failures_log_host_identity_without_graph_contents(settings, error_type):
    """断点读取异常和超时只记录 Host 关联与错误类型，不带图内容或敏感值。"""

    class FailingGraph:
        async def aget_state(self, config):
            raise error_type("sk-checkpoint-secret")

    class Agent:
        graph = FailingGraph()

        @contextlib.asynccontextmanager
        async def checkpoint_activity(self, thread_id):
            yield

    configure_logging(settings)
    try:
        assert (
            await CheckpointStore.paused(
                Agent(),
                "conversation-1",
                run_id="run-1",
                attempt_id="attempt-1",
            )
            is None
        )
    finally:
        shutdown_logging()
    (record,) = [
        item for item in _logs(settings, "sk-checkpoint-secret") if item["event"] == "runtime.checkpoint_unavailable"
    ]
    assert record["context"] == {
        "conversation_id": "conversation-1",
        "run_id": "run-1",
        "attempt_id": "attempt-1",
        "error_type": error_type.__name__,
    }


@pytest.mark.parametrize("claimed", [False, True])
def test_retry_revokes_unfinished_shell_grants_without_startup(tmp_path, claimed):
    store, run, _ = _store_run(tmp_path)
    context = _context(store, run)
    request = _request(context)
    store.create_shell_approval(request, context)
    if claimed:
        store.claim_shell_approval(request, context)
    store.transition(run.id, "pending", "failed")
    store.retry_run(run.id)
    assert store.shell_approval(run.id, context.tool_call_id, attempt_id=context.attempt_id)["status"] == "cancelled"


def test_retry_same_tool_call_gets_fresh_attempt_scoped_shell_approval(tmp_path):
    """Retry 后同 ID 的 Shell 升级必须重新申请，旧授权只作证据、不能再领取。"""
    store, run, _ = _store_run(tmp_path)
    old = _context(store, run)
    store.create_shell_approval(_request(old), old)
    store.transition(run.id, "pending", "failed")
    store.retry_run(run.id)
    fresh = _context(store, run)
    assert fresh.attempt_id != old.attempt_id

    created = store.create_shell_approval(_request(fresh), fresh)
    assert created["status"] == "pending"
    assert created["attempt_id"] == fresh.attempt_id
    # 旧 Attempt 的证据仍可读，并保持被吊销状态。
    assert store.shell_approval(run.id, old.tool_call_id, attempt_id=old.attempt_id)["status"] == "cancelled"
    assert store.shell_approval(run.id, old.tool_call_id)["approval_id"] == created["approval_id"]
    with pytest.raises(ShellApprovalError) as exc:
        store.claim_shell_approval(_request(old), old)
    assert exc.value.code == "shell_context_invalid"
    claimed = store.claim_shell_approval(_request(fresh), fresh)
    assert claimed["attempt_id"] == fresh.attempt_id


async def test_retry_cannot_replay_standing_command_even_under_new_call_id(tmp_path):
    store, run, _, host, _ = _host(tmp_path)
    first = _context(store, run)
    base = _request(first)
    cmd = type(base)(command="true", description="check", workdir=base.workdir, timeout_ms=base.timeout_ms)
    await host.execute(cmd, first)
    assert store.interrupt_active_runs() == 1
    store.retry_run(run.id)
    with pytest.raises(HostShellError) as exc:
        await host.execute(cmd, _context(store, run, tool_call_id="new-call"))
    assert exc.value.code == "side_effect_replay_forbidden"
    assert sum(e.type == "execution.started" for e in store.durable_events(run.id, 0)) == 1


def test_resume_contract_refuses_history_replay_and_logs_only_host_identity(client, settings):
    path, event = _interrupted(client)
    assert client.post("/api/workbench/runs/missing/resume").status_code == 404
    for body in ({"checkpoint_id": "arbitrary"}, {"attempt_id": event["attempt_id"], "replay": True}):
        assert client.post(path + "/resume", json=body).status_code == 422
    assert client.post(path + "/resume", json={"attempt_id": "old"}).status_code == 409
    ok = client.post(path + "/resume", json={"attempt_id": event["attempt_id"]})
    assert ok.status_code == 202
    responses = client.app.openapi()["paths"]["/api/workbench/runs/{run_id}/resume"]["post"]["responses"]
    assert responses.keys() == {"202", "404", "409", "422", "503"}
    entry = _request_entry(_logs(settings, "请求写入审批", "checkpoint_id", "interrupt_hash"), ok)
    assert entry["operation_id"] == event["operation_id"]
    assert entry["run_id"] == event["run_id"]
    assert entry["conversation_id"] == event["conversation_id"]
    assert entry["attempt_id"] == ok.json()["active_attempt_id"]


@pytest.mark.parametrize(
    "field", ["thread_id", "checkpoint_id", "runtime_version", "graph_version", "interrupt_hash", None]
)
def test_missing_or_changed_runtime_position_never_creates_attempt(settings, field):
    class ChangedRuntime(FakeRuntime):
        async def checkpoint(self, runtime_id, thread_id):
            current = await super().checkpoint(runtime_id, thread_id)
            return replace(current, **{field: "changed"}) if field else None

    with authorized_client(create_test_app(settings, runtime=ChangedRuntime(settings))) as client:
        path, _ = _interrupted(client)
        response = client.post(path + "/resume")
        assert response.status_code == 409
        assert response.json()["error"]["code"] == (
            "resume_checkpoint_changed" if field else "resume_checkpoint_missing"
        )
        assert len(client.get(path).json()["attempts"]) == 1


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("watermark", "resume_watermark_changed"),
        ("revision", "resume_config_changed"),
        ("active", "resume_status_conflict"),
        ("later", "resume_later_intent"),
        ("policy_hash", "resume_config_changed"),
        ("scope_id", "resume_config_changed"),
        ("config_hash", "resume_config_changed"),
        ("toolchain_manifest_hash", "resume_config_changed"),
        ("checkpoint_ns", "resume_checkpoint_missing"),
    ],
)
def test_resume_conflict_keeps_parent_and_never_runs_old_grant(client, change, expected):
    store = client.app.state.store
    path, event = _interrupted(client)
    run = store.get_run(event["run_id"])
    if change == "watermark":
        store.append_event(
            run.id,
            "tool.completed",
            {"name": "read_file"},
            attempt_id=event["attempt_id"],
            allow_historical_attempt=True,
        )
    elif change == "revision":
        store.bump_runtime_revisions({run.runtime_id})
    elif change in {"later", "active"}:
        other, _ = store.create_run(run.conversation_id, operation_id("later"), "new intent")
        if change == "later":
            store.transition(other.id, "pending", "cancelled")
    else:
        # 隔离库故障注入，模拟恢复副本的局部漂移。
        with store.engine.begin() as connection:
            if change == "checkpoint_ns":
                connection.exec_driver_sql(
                    "UPDATE approvals SET checkpoint=json_set(checkpoint, '$.position.checkpoint_ns', 'subgraph')"
                )
            else:
                connection.exec_driver_sql(f"UPDATE execution_snapshots SET {change}='changed'")
    response = client.post(path + "/resume")
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == expected
    [old] = store.attempts_for_run(run.id)
    assert old.status == "interrupted" and old.id == event["attempt_id"]
    assert store.pending_approval_payload(run.id) is None


def test_checkpoint_upgrade_is_repeatable_and_downgrade_protects_evidence(client, settings):
    url = settings.resolved_database_url
    downgrade_migrations(url, REVISION_0034)
    run_migrations(url, "head")
    run_migrations(url, "head")
    assert current_migration_revision(url) == REVISION_0037
    _interrupted(client)
    with pytest.raises(RuntimeError, match="0035_downgrade_requires_review"):
        downgrade_migrations(url, REVISION_0034)
    # 0037、0036 已先降级成功，0035 的证据保护才拦住后续降级。
    assert current_migration_revision(url) == REVISION_0035


async def test_resume_rechecks_grant_manifest_and_freezes_fresh_issuance(tmp_path, settings):
    store = _store(tmp_path)
    grant = _grant_for_resume(tmp_path)
    resolver = _Resolver(grant)
    coordinator = RunCoordinator(store, FakeRuntime(settings), toolchain_resolver=resolver)
    try:
        conv = store.list_conversations()[0]
        run, _ = await coordinator.admit_run(conv.id, OPERATION, "写入")
        coordinator.start_run(run.id, "写入")
        await asyncio.gather(*coordinator.tasks.values())
        assert store.interrupt_active_runs() == 1
        resolver.grant = _grant_for_resume(tmp_path, marker="b")
        with pytest.raises(WorkbenchError) as exc:
            await coordinator.resume(run.id)
        assert exc.value.code == "resume_config_changed"
        resolver.grant = replace(grant, grant_id="rechecked")
        await coordinator.resume(run.id)
        assert store.execution_context_for_run(run.id)["toolchain"].grant_id == "rechecked"
    finally:
        await coordinator.close()


@pytest.mark.parametrize("window", ["released", "effect", "committed"])
def test_recovery_never_reexecutes_an_unverified_graph_result(client, tmp_path, window):
    store = client.app.state.store
    path, event = _interrupted(client)
    assert client.post(path + "/resume").status_code == 202
    fresh = store.pending_approval_payload(event["run_id"])
    run = store.get_run(event["run_id"])
    store.claim_approval(run.id, "approve", expected_interrupt_id=fresh["approval_id"])
    store.transition(run.id, "waiting_for_approval", "running")
    call_id = event["payload"]["approval_id"]
    payload = {"name": "write_file", "tool_call_id": call_id}
    store.append_event(
        run.id,
        "tool.started",
        payload,
        attempt_id=fresh["attempt_id"],
        extra_append=FileRelease(fresh["approval_id"], file_arguments_hash({})),
    )
    marker = tmp_path / "observed"
    if window != "released":
        marker.write_text("once", encoding="utf-8")
    if window == "committed":
        store.append_event(
            run.id,
            "tool.completed",
            payload,
            attempt_id=fresh["attempt_id"],
            extra_append=store.file_side_effect_finisher(run.id, fresh["attempt_id"], "tool.completed", payload),
        )
    assert store.interrupt_active_runs() == 1
    assert client.post(path + "/resume").status_code == 409
    effect = store.side_effects_for_run(run.id)[-1]
    if window != "committed":
        assert effect["status"] == "unknown"
        assert client.post(path + "/retry").status_code == 409
        store.settle_side_effect(effect["id"], run_id=run.id, settlement=SideEffectSettlement("user", "handled"))
        assert client.post(path + "/resume").status_code == 409
    else:
        assert effect["status"] == "completed"
    assert len(store.attempts_for_run(run.id)) == 2
    assert sum(e.type == "tool.started" for e in store.durable_events(run.id, 0)) == 1
    if window != "released":
        assert marker.read_text(encoding="utf-8") == "once"


def test_reconciliation_and_fresh_file_approval_do_not_authorize_replay(tmp_path):
    store, run, _ = _store_run(tmp_path)
    store.create_pending_approval(run, approval_event())
    store.claim_approval(run.id, "approve")
    store.transition(run.id, "waiting_for_approval", "running")
    _release(store, run)
    store.interrupt_active_runs()
    [old] = store.side_effects_for_run(run.id)
    store.settle_side_effect(old["id"], run_id=run.id, settlement=SideEffectSettlement("reviewer", "handled"))
    new, _ = store.retry_run(run.id)
    store.create_pending_approval(new, approval_event(action_id="next"))
    store.claim_approval(run.id, "approve", expected_interrupt_id="next")
    store.transition(run.id, "waiting_for_approval", "running")
    with pytest.raises(SideEffectError) as exc:
        _release(store, run, call_id="next", interrupt="next")
    assert exc.value.code == "side_effect_replay_forbidden"
    assert store.side_effects_for_run(run.id)[-1]["status"] == "accepted"


def test_only_independently_confirmed_idempotent_replay_can_cross_the_release_boundary(tmp_path):
    """仅合成支持幂等键的执行器，Shell 和文件写都没有这样的保证。"""
    store, run, _ = _store_run(tmp_path)
    ledger = SideEffectRepository()
    digest = file_arguments_hash({"value": "a"})

    def accept(call):
        attempt = store.current_attempt_id(run.id)
        invocation = store.create_invocation(
            run_id=run.id, attempt_id=attempt, invocation_thread_id=run.conversation_id, status="running"
        )
        with store.sessions.begin() as session:
            return ledger.accept(
                session,
                side_effect_id=side_effect_id(run.id, attempt, call),
                run_id=run.id,
                attempt_id=attempt,
                invocation_id=invocation.id,
                conversation_id=run.conversation_id,
                tool_call_id=call,
                tool="idempotent_test",
                action_hash=call,
                action_summary="test",
                scope_kind=run.scope_kind,
                scope_id=run.scope_id,
                config_hash=run.config_hash,
                runtime_revision=run.runtime_revision,
                idempotency_key="test-key",
            )

    old = accept("old")
    with store.sessions.begin() as session:
        ledger.start(session, old["id"], evidence_ref="test", action_digest=digest)
    store.interrupt_active_runs()
    store.settle_side_effect(old["id"], run_id=run.id, settlement=SideEffectSettlement("user", "no_effect"))
    store.retry_run(run.id)
    new = accept("new")
    confirmed = ReplayConfirmation(old["id"], new["id"], new["action_hash"], "reviewer")
    for invalid in ((), (replace(confirmed, target_id="another"),), (replace(confirmed, actor=""),)):
        with pytest.raises(SideEffectError), store.sessions.begin() as session:
            ledger.start(session, new["id"], evidence_ref="test", action_digest=digest, confirmations=invalid)
    with store.sessions.begin() as session:
        released = ledger.start(
            session, new["id"], evidence_ref="test", action_digest=digest, confirmations=(confirmed,)
        )
    assert released["status"] == "started" and f"replay_of:{old['id']}" in released["evidence_refs"]


async def test_newer_retry_in_same_conversation_invalidates_the_interrupted_intent(tmp_path, settings):
    store = _store(tmp_path)
    coordinator = RunCoordinator(store, FakeRuntime(settings))
    try:
        conversation = store.list_conversations()[0]
        older, _ = store.create_run(conversation.id, operation_id("earlier"), "earlier")
        store.transition(older.id, "pending", "cancelled")
        run, _ = await coordinator.admit_run(conversation.id, OPERATION, "审批")
        coordinator.start_run(run.id, "审批")
        await asyncio.gather(*coordinator.tasks.values())
        assert store.interrupt_active_runs() == 1
        store.retry_run(older.id)
        store.transition(older.id, "pending", "cancelled")
        with pytest.raises(WorkbenchError) as exc:
            await coordinator.resume(run.id)
        assert exc.value.code == "resume_later_intent"
    finally:
        await coordinator.close()


def test_revision_drift_during_checkpoint_read_is_rechecked_in_admission_transaction(settings):
    class DriftRuntime(FakeRuntime):
        async def checkpoint(self, runtime_id, thread_id):
            app.state.store.bump_runtime_revisions({runtime_id})
            return await super().checkpoint(runtime_id, thread_id)

    app = create_test_app(settings, runtime=DriftRuntime(settings))
    with authorized_client(app) as client:
        path, _ = _interrupted(client)
        response = client.post(path + "/resume")
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "resume_config_changed"
        assert len(client.get(path).json()["attempts"]) == 1


async def test_retry_after_success_can_request_fresh_approval_even_if_runtime_repeats_id(tmp_path, settings):
    store = _store(tmp_path)
    coordinator = RunCoordinator(store, FakeRuntime(settings))
    try:
        conversation = store.list_conversations()[0]
        run, _ = await coordinator.admit_run(conversation.id, OPERATION, "审批")
        coordinator.start_run(run.id, "审批")
        await asyncio.gather(*coordinator.tasks.values())
        first = store.pending_approval_payload(run.id)
        await coordinator.approve(run.id, "reject")
        await asyncio.gather(*coordinator.tasks.values())
        assert store.get_run(run.id).status == "succeeded"
        await coordinator.retry(run.id)
        await asyncio.gather(*coordinator.tasks.values())
        current = store.pending_approval_payload(run.id)
        assert current is not None
        assert current["approval_id"] != first["approval_id"]
        with pytest.raises(WorkbenchError):
            await coordinator.approve(run.id, "approve", expected_action_hash=first["action_hash"])
        assert store.pending_approval_payload(run.id) == current
    finally:
        await coordinator.close()


async def test_paused_question_is_not_a_released_tool_and_requires_a_new_answer(tmp_path):
    server, store, coordinator, run = await _run_to_approval(tmp_path, "ask me a question")
    try:
        old = store.pending_approval_payload(run.id)
        await coordinator.runtime.close_runtime(run.runtime_id)
        assert store.interrupt_active_runs() == 1
        assert not store.attempt_unknown_side_effects(old["attempt_id"])
        await coordinator.resume(run.id)
        current = store.pending_approval_payload(run.id)
        assert current["kind"] == "question" and old["approval_id"] != current["approval_id"]
        await coordinator.approve(run.id, "respond", answer="A", expected_interrupt_id=current["approval_id"])
        await asyncio.gather(*coordinator.tasks.values())
        assert store.get_run(run.id).status == "succeeded"
        assert len(store.attempts_for_run(run.id)) == 2
        assert store.side_effects_for_run(run.id) == []
    finally:
        await coordinator.close()
        server.close()


def test_checkpoint_upgrade_failure_restores_legacy_approval_without_fabricating_position(tmp_path):
    import sqlite3
    from contextlib import closing

    from sqlalchemy.exc import OperationalError

    from backup import backup_host_database, restore_backup, verify_backup
    from contract_gate import initialize_empty_contract
    from store import WorkbenchStore

    database = tmp_path / "workbench.db"
    url = f"sqlite:///{database.as_posix()}"
    initialize_empty_contract(url, tmp_path)
    run_migrations(url, REVISION_0035)
    store = WorkbenchStore(url, tmp_path)
    try:
        store.ensure_default("model", tmp_path / "workspace")
        run, _ = store.create_run(store.list_conversations()[0].id, OPERATION, "legacy")
        store.create_pending_approval(run, approval_event())
        assert store.interrupt_active_runs() == 1
    finally:
        store.engine.dispose()
    downgrade_migrations(url, REVISION_0034)
    backup = backup_host_database(database, tmp_path / "backups")
    verify_backup(backup.backup_dir)
    with closing(sqlite3.connect(database)) as db:
        db.execute("ALTER TABLE approvals ADD COLUMN checkpoint JSON")
    with pytest.raises(OperationalError, match="duplicate column name: checkpoint"):
        run_migrations(url, REVISION_0035)
    assert current_migration_revision(url) == REVISION_0034
    restored = restore_backup(backup.backup_dir, target_dir=tmp_path / "restored")
    restored_url = f"sqlite:///{restored.database_path.as_posix()}"
    for _ in range(2):
        run_migrations(restored_url, REVISION_0035)
        assert current_migration_revision(restored_url) == REVISION_0035
    with closing(sqlite3.connect(restored.database_path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("SELECT status, checkpoint FROM approvals").fetchall() == [("cancelled", None)]


def test_shell_approval_attempt_migration_backfills_and_guards_cross_attempt_history(tmp_path):
    from contract_gate import initialize_empty_contract

    url = f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}"
    initialize_empty_contract(url, tmp_path)
    run_migrations(url, REVISION_0035)
    store = _RealStore(url, tmp_path)
    try:
        _, conversation = store.ensure_default("deepseek-chat", tmp_path / "workspace")
        grant = _grant_for_resume(tmp_path)
        run, _ = store.create_run(conversation.id, "approval-attempt-0036", "hello", toolchain=grant)
        old = _context(store, run, tool_call_id="shared-call")
        store.create_shell_approval(_request(old), old)
        store.transition(run.id, "pending", "failed")
        store.retry_run(run.id)
        fresh = _context(store, run, tool_call_id="shared-call")

        run_migrations(url, "head")
        assert current_migration_revision(url) == REVISION_0037
        created = store.create_shell_approval(_request(fresh), fresh)
        assert created["attempt_id"] == fresh.attempt_id != old.attempt_id
        assert store.shell_approval(run.id, old.tool_call_id, attempt_id=old.attempt_id)["status"] == "cancelled"
        with store.engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA integrity_check").fetchone() == ("ok",)
            assert connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []

        with pytest.raises(RuntimeError, match="0036_downgrade_requires_history_review"):
            downgrade_migrations(url, REVISION_0035)
        with store.engine.begin() as connection:
            connection.exec_driver_sql("DELETE FROM shell_approvals WHERE id = ?", (created["approval_id"],))
        downgrade_migrations(url, REVISION_0035)
        assert current_migration_revision(url) == REVISION_0035
    finally:
        store.engine.dispose()


def test_resume_precommit_busy_keeps_original_attempt(client, monkeypatch):
    path, event = _interrupted(client)
    worker = client.app.state.sqlite_write_worker
    with monkeypatch.context() as patch:
        patch.setattr(worker, "max_pending", 0)
        busy = client.post(path + "/resume")
        assert busy.status_code == 503
        assert busy.json()["error"]["code"] == "sqlite_write_worker_busy"
    assert len(client.get(path).json()["attempts"]) == 1


def test_resume_needs_no_second_write_and_publishes_committed_attempt(client, monkeypatch):
    path, event = _interrupted(client)
    store = client.app.state.store
    worker = client.app.state.sqlite_write_worker
    original = worker.run

    async def saturate_after_commit(operation):
        result = await original(operation)
        worker.max_pending = 0
        assert isinstance(result.payload_json, str)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(worker, "run", saturate_after_commit)
        response = client.post(path + "/resume")
        assert response.status_code == 202, response.text
        assert len(response.json()["attempts"]) == 2
    worker.max_pending = 1
    run_id = event["run_id"]
    [renewed] = store.durable_events(run_id, event["seq"])
    assert renewed.type == "approval.required"
    assert renewed.attempt_id == response.json()["active_attempt_id"]
    assert client.app.state.coordinator.buffers[run_id][-1]["seq"] == renewed.seq
    assert store.interrupt_active_runs() == 1
    assert client.post(path + "/resume").status_code == 202


class _ShellProvider(MockOpenAI):
    """先给可信文件审批断点，再在其结果后请求一次 Shell 升级。"""

    def __init__(self):
        super().__init__()
        self._tool_results = 0

    def _stream_tool(self, writer, name, args):
        self._chunk(
            writer,
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "call-write-file",
                        "type": "function",
                        "function": {
                            "name": "write_file",
                            "arguments": json.dumps({"file_path": "/resume-check.txt", "content": "resume"}),
                        },
                    }
                ],
            },
        )
        self._chunk(writer, {}, "tool_calls")
        writer.write(b"data: [DONE]\n\n")
        writer.flush()

    def _stream_text(self, writer, text):
        self._tool_results += 1
        if self._tool_results > 1:
            super()._stream_text(writer, text)
            return
        # write_file 的真实结果返回后，下一轮模型请求 Shell 升级。
        self._chunk(
            writer,
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "call-shell-resume",
                        "type": "function",
                        "function": {
                            "name": "shell",
                            "arguments": json.dumps(
                                {
                                    "command": "git --version",
                                    "description": "验证恢复后重新审批",
                                    "sandbox_permissions": "git_write",
                                    "justification": "验证显式恢复不串 Attempt",
                                    "timeout_ms": 10000,
                                }
                            ),
                        },
                    }
                ],
            },
        )
        self._chunk(writer, {}, "tool_calls")
        writer.write(b"data: [DONE]\n\n")
        writer.flush()


@pytest.mark.skipif(
    sys.platform != "linux" or not shutil.which("bwrap") or not shutil.which("git"),
    reason="需要 Linux、bwrap 和 Git",
)
async def test_resume_then_second_approval_runs_shell_under_the_new_attempt(tmp_path):
    """恢复后再次审批必须用新 Attempt 的会话配置执行 Shell，不能沿用旧授权上下文。"""
    provider = _ShellProvider()
    git = shutil.which("git")
    assert git is not None
    executable = tmp_path / "git-toolchain" / "bin" / "git"
    executable.parent.mkdir(parents=True)
    shutil.copy2(git, executable)
    version_output = await asyncio.to_thread(subprocess.check_output, [str(executable), "--version"], text=True)
    version = version_output.strip().removeprefix("git version ")
    grant = ToolchainDoctor().doctor(
        ToolchainDeclaration(
            toolchain_version="h4-resume-git",
            requirements=(
                ToolRequirement(
                    name="git",
                    executable=executable,
                    root=executable.parent.parent,
                    declared_version=version,
                ),
            ),
        )
    )
    try:
        settings = Settings(
            _env_file=None,
            data_dir=tmp_path / "agent",
            workspace_dir=tmp_path / "workspace",
            runtime="octop",
            stream_delay=0,
        )
        service = make_provider_service(tmp_path)
        service.create(
            ProviderRecord(
                id="local",
                name="Local Mock",
                protocol="openai-chat",
                base_url=provider.base_url,
                models=[ProviderModel(id="mock-model", context_window=128000, max_output_tokens=8192)],
            ),
            "test-key",
        )
        store = _RealStore(f"sqlite:///{(tmp_path / 'loop.db').as_posix()}", settings.data_dir)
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
        coordinator = RunCoordinator(store, runtime, toolchain_resolver=_Resolver(grant))
        # 测试直接构造 OctopRuntime，未经过 composition 装配；Shell 工具必须显式绑定
        # 执行后端与账本，否则模型看不到 shell 工具，回环无法成立。
        change_sets = HostChangeSetManager(store, write_worker=coordinator.sqlite_write_worker)
        coordinator.attach_change_sets(change_sets)
        runtime.bind_shell_backend(
            HostShellExecutor(
                store,
                lambda selected: BwrapExecutionBackend(toolchain=selected, require_toolchain=True),
                coordinator.journal,
                change_sets=change_sets,
                write_worker=coordinator.sqlite_write_worker,
            )
        )
        try:
            run, _ = await coordinator.admit_run(conversation.id, "loop-shell-resume-12345678", "执行检查")
            coordinator.start_run(run.id, "执行检查")
            await asyncio.gather(*list(coordinator.tasks.values()))
            record = store.get_run(run.id)
            assert record.status == "waiting_for_approval", record.error
            first_approval = store.pending_approval_payload(run.id)
            [attempt_one] = store.attempts_for_run(run.id)
            assert first_approval["attempt_id"] == attempt_one.id
            assert first_approval["tool_name"] == "write_file"

            assert store.interrupt_active_runs() == 1
            await coordinator.resume(run.id)
            reissued = store.pending_approval_payload(run.id)
            old, fresh = store.attempts_for_run(run.id)
            assert fresh.id == reissued["attempt_id"] != old.id

            await coordinator.approve(run.id, "approve", expected_action_hash=reissued["action_hash"])
            await asyncio.gather(*list(coordinator.tasks.values()))
            assert store.get_run(run.id).status == "waiting_for_approval", store.get_run(run.id).error
            second_shell = store.pending_shell_approval_payload(run.id)
            assert second_shell["attempt_id"] == fresh.id

            store.decide_shell_approval_human(
                run.id, second_shell["tool_call_id"], "approve", second_shell["action_hash"]
            )
            await coordinator.approve(run.id, "approve", expected_interrupt_id=second_shell["approval_id"])
            await asyncio.gather(*list(coordinator.tasks.values()))
            assert store.get_run(run.id).status == "succeeded", store.get_run(run.id).error
            assert {
                effect["attempt_id"]
                for effect in store.side_effects_for_run(run.id)
                if effect["started_at"] is not None
            } == {fresh.id}
            assert [
                (event.payload["name"], event.attempt_id)
                for event in store.durable_events(run.id, 0)
                if event.type == "tool.started"
            ] == [("write_file", fresh.id), ("shell", fresh.id)]
        finally:
            await coordinator.close()
    finally:
        provider.close()
