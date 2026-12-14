from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import inspect

from contract_gate import initialize_empty_contract
from domain.execution import ExecutionSnapshot
from domain.ownership import RuntimeScope
from domain.policy import workspace_sandbox_policy
from domain.shell import ShellApprovalError, ShellToolContext, ShellToolRequest
from domain.toolchain import ToolchainExecutable, ToolchainGrant, ToolchainRoot
from migration_revisions import FUNCTIONAL_HEAD, REVISION_0031
from migrations_runner import current_migration_revision, downgrade_migrations, run_migrations
from store import WorkbenchStore


def _grant(tmp_path: Path) -> ToolchainGrant:
    tool_root = tmp_path / "toolchain"
    executable = tool_root / "bin" / "python"
    return ToolchainGrant.create(
        grant_id="grant-persist",
        created_at="2026-12-15T00:00:00Z",
        toolchain_version="persist-test",
        declared={"python": "3.13.18"},
        executables=(
            ToolchainExecutable(
                name="python",
                host_realpath=executable,
                mount_path=executable,
                version="3.13.18",
                sha256=hashlib.sha256(b"python").hexdigest(),
            ),
        ),
        roots=(ToolchainRoot(host_realpath=tool_root, mount_path=tool_root),),
        path=(tool_root / "bin",),
        env={"LANG": "C.UTF-8"},
    )


def _store_run(tmp_path: Path):
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}")
    store.create_all()
    store.ensure_default("deepseek-chat", tmp_path / "workspace")
    grant = _grant(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(
        conversation.id,
        "shell-approval-operation-12345678",
        "hello",
        toolchain=grant,
    )
    return store, run, grant


def _context(
    store: WorkbenchStore,
    run,
    *,
    tool_call_id: str = "tool-call-shell",
    policy=None,
    grant: ToolchainGrant | None = None,
) -> ShellToolContext:
    context = store.execution_context_for_run(run.id)
    record = context["snapshot"]
    attempt = context["attempt"]
    selected_grant = context["toolchain"] if grant is None else grant
    selected_policy = policy or workspace_sandbox_policy(
        Path(record.working_root),
        additional_toolchain_roots=tuple(root.host_realpath for root in selected_grant.roots),
    )
    scope = RuntimeScope.workspace(
        workspace_id=record.scope_id,
        working_root=Path(record.working_root),
        runtime_home=Path(record.runtime_home),
        policy=selected_policy,
    )
    snapshot = ExecutionSnapshot.create(
        execution_snapshot_id=record.id,
        scope=scope,
        runtime_revision=record.runtime_revision,
        config_hash=record.config_hash or "b" * 64,
        toolchain=selected_grant,
    )
    return ShellToolContext(
        run_id=run.id,
        attempt_id=attempt.id,
        tool_call_id=tool_call_id,
        scope=scope,
        snapshot=snapshot,
    )


def _request(context: ShellToolContext, *, command: str = "git add app/backend") -> ShellToolRequest:
    return ShellToolRequest.from_model_arguments(
        {
            "command": command,
            "description": "更新 Git 索引",
            "workdir": ".",
            "timeout_ms": 60_000,
            "sandbox_permissions": "git_write",
            "justification": "需要写入 .git 索引后运行检查",
        },
        context,
    )


def test_shell_approval_is_claimed_and_consumed_exactly_once(tmp_path):
    store, run, _grant_value = _store_run(tmp_path)
    context = _context(store, run)
    request = _request(context)
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)

    created = store.create_shell_approval(request, context, now=now)
    assert created["status"] == "pending"
    assert created["approval_id"]
    assert created["payload"]["command_sha256"]
    assert "command" not in created["payload"]

    claimed = store.claim_shell_approval(request, context, now=now + timedelta(seconds=5))
    assert claimed["status"] == "claimed"
    with pytest.raises(ShellApprovalError) as caught:
        store.claim_shell_approval(request, context, now=now + timedelta(seconds=6))
    assert caught.value.code == "shell_approval_consumed"

    consumed = store.consume_shell_approval_for_spawn(request, context, now=now + timedelta(seconds=7))
    assert consumed["status"] == "consumed"
    with pytest.raises(ShellApprovalError) as caught:
        store.consume_shell_approval_for_spawn(request, context, now=now + timedelta(seconds=8))
    assert caught.value.code == "shell_approval_consumed"




def test_claim_rejects_tampered_payload_and_duplicate_pending(tmp_path):
    from db_models import ShellApprovalRecord

    store, run, _grant_value = _store_run(tmp_path)
    context = _context(store, run)
    request = _request(context)
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    created = store.create_shell_approval(request, context, now=now)

    with pytest.raises(ShellApprovalError) as caught:
        store.create_shell_approval(request, context, now=now)
    assert caught.value.code == "shell_approval_already_exists"

    with store.sessions.begin() as session:
        record = session.get(ShellApprovalRecord, created["approval_id"])
        record.action_payload = {**record.action_payload, "cwd": "/tmp/other"}
    with pytest.raises(ShellApprovalError) as caught:
        store.claim_shell_approval(request, context, now=now + timedelta(seconds=5))
    assert caught.value.code == "shell_approval_hash_mismatch"
    assert store.shell_approval(run.id, context.tool_call_id)["status"] == "pending"


def test_expired_approval_is_persisted_as_expired_and_rejected(tmp_path):
    store, run, _grant_value = _store_run(tmp_path)
    context = _context(store, run)
    request = _request(context)
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    store.create_shell_approval(request, context, now=now)

    with pytest.raises(ShellApprovalError) as caught:
        store.claim_shell_approval(request, context, now=now + timedelta(seconds=301))
    assert caught.value.code == "shell_approval_expired"
    assert store.shell_approval(run.id, context.tool_call_id)["status"] == "expired"


def test_spawn_recheck_rejects_context_change_and_keeps_one_time_state(tmp_path):
    store, run, _grant_value = _store_run(tmp_path)
    context = _context(store, run)
    request = _request(context)
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    store.create_shell_approval(request, context, now=now)
    store.claim_shell_approval(request, context, now=now + timedelta(seconds=5))

    changed_policy = replace(
        context.scope.policy,
        limits=replace(context.scope.policy.limits, wall_seconds=299.0),
    )
    changed = _context(store, run, policy=changed_policy)
    with pytest.raises(ShellApprovalError) as caught:
        store.consume_shell_approval_for_spawn(request, changed, now=now + timedelta(seconds=7))
    assert caught.value.code == "shell_context_invalid"

    with pytest.raises(ShellApprovalError) as caught:
        store.consume_shell_approval_for_spawn(
            _request(context, command="git add other"),
            context,
            now=now + timedelta(seconds=7),
        )
    assert caught.value.code == "shell_approval_context_changed"

    assert store.consume_shell_approval_for_spawn(request, context, now=now + timedelta(seconds=8))[
        "status"
    ] == "consumed"


def test_standing_sandbox_command_never_creates_approval(tmp_path):
    store, run, _grant_value = _store_run(tmp_path)
    context = _context(store, run)
    standing = ShellToolRequest.from_model_arguments(
        {"command": "pytest -q", "description": "运行测试", "timeout_ms": 30_000},
        context,
    )
    with pytest.raises(ShellApprovalError) as caught:
        store.create_shell_approval(standing, context)
    assert caught.value.code == "shell_approval_not_required"
    assert store.shell_approval(run.id, context.tool_call_id) is None



def test_terminal_run_cannot_claim_or_consume_pending_approval(tmp_path):
    store, run, _grant_value = _store_run(tmp_path)
    context = _context(store, run)
    request = _request(context)
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    store.create_shell_approval(request, context, now=now)
    store.transition(run.id, "pending", "failed")

    with pytest.raises(ShellApprovalError) as caught:
        store.claim_shell_approval(request, context, now=now + timedelta(seconds=5))
    assert caught.value.code == "shell_context_invalid"


def test_conversation_delete_removes_shell_approval_rows(tmp_path):
    from conversations import ConversationService

    store, run, _grant_value = _store_run(tmp_path)
    context = _context(store, run)
    request = _request(context)
    store.create_shell_approval(request, context)
    store.transition(run.id, "pending", "failed")
    ConversationService(store.sessions).archive(run.conversation_id)
    ConversationService(store.sessions).delete(run.conversation_id)

    with store.engine.connect() as connection:
        assert connection.exec_driver_sql("SELECT COUNT(*) FROM shell_approvals").scalar_one() == 0

def test_0032_shell_approval_migration_is_additive_and_downgrade_guarded(tmp_path):
    url = f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}"
    initialize_empty_contract(url, tmp_path)
    run_migrations(url, REVISION_0031)
    store = WorkbenchStore(url, tmp_path)
    try:
        store.ensure_default("deepseek-chat", tmp_path / "workspace")
        conversation = store.list_conversations()[0]
        run, _ = store.create_run(conversation.id, "shell-migration-operation-12345678", "hello")
        assert "shell_approvals" not in inspect(store.engine).get_table_names()
        run_migrations(url, "head")
        assert current_migration_revision(url) == FUNCTIONAL_HEAD != REVISION_0031
        columns = {item["name"] for item in inspect(store.engine).get_columns("shell_approvals")}
        assert {
            "id",
            "run_id",
            "attempt_id",
            "conversation_id",
            "tool_call_id",
            "status",
            "action_hash",
            "action_payload",
            "expires_at",
            "claimed_at",
            "consumed_at",
        } <= columns
        with store.engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO shell_approvals (id, run_id, conversation_id, tool_call_id, status, "
                "action_hash, action_payload, expires_at, created_at, updated_at) "
                "VALUES ('shell-guard', ?, ?, 'tool-guard', 'pending', ?, '{}', "
                "'2026-12-15T00:00:00+00:00', '2026-12-15T00:00:00+00:00', "
                "'2026-12-15T00:00:00+00:00')",
                (run.id, conversation.id, "a" * 64),
            )
        with pytest.raises(RuntimeError, match="0032_downgrade_requires_review"):
            downgrade_migrations(url, REVISION_0031)
        with store.engine.begin() as connection:
            connection.exec_driver_sql("DELETE FROM shell_approvals")
        downgrade_migrations(url, REVISION_0031)
        assert "shell_approvals" not in inspect(store.engine).get_table_names()
    finally:
        store.engine.dispose()
