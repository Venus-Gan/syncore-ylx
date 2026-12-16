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
from domain.shell import ShellApprovalError, ShellToolContext, ShellToolRequest, shell_action_hash
from domain.toolchain import ToolchainExecutable, ToolchainGrant, ToolchainRoot
from migration_revisions import FUNCTIONAL_HEAD, REVISION_0031
from migrations_runner import current_migration_revision, downgrade_migrations, run_migrations
from store import WorkbenchStore


def _grant(tmp_path: Path, *, marker: str = "persist") -> ToolchainGrant:
    tool_root = tmp_path / f"toolchain-{marker}"
    executable = tool_root / "bin" / "python"
    return ToolchainGrant.create(
        grant_id=f"grant-persist-{marker}",
        created_at="2026-12-15T00:00:00Z",
        toolchain_version=f"persist-test-{marker}",
        declared={"python": "3.13.18"},
        executables=(
            ToolchainExecutable(
                name="python",
                host_realpath=executable,
                mount_path=executable,
                version="3.13.18",
                sha256=hashlib.sha256(marker.encode("utf-8")).hexdigest(),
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
    from db_models import ExecutionSnapshotRecord

    context = store.execution_context_for_run(run.id)
    with store.sessions.begin() as session:
        session.get(ExecutionSnapshotRecord, context["snapshot"].id).config_hash = "c" * 64
    return store, run, grant


def _context(
    store: WorkbenchStore,
    run,
    *,
    tool_call_id: str = "tool-call-shell",
    snapshot_id: str | None = None,
    runtime_home: Path | None = None,
    config_hash: str | None = None,
    policy=None,
    grant: ToolchainGrant | None = None,
) -> ShellToolContext:
    context = store.execution_context_for_run(run.id)
    record = context["snapshot"]
    attempt = context["attempt"]
    selected_grant = context["toolchain"] if grant is None else grant
    selected_policy = policy or workspace_sandbox_policy(
        Path(record.working_root),
        additional_toolchain_roots=(
            tuple(root.host_realpath for root in selected_grant.roots) if selected_grant is not None else ()
        ),
    )
    scope_values = {
        "working_root": Path(record.working_root),
        "runtime_home": runtime_home or Path(record.runtime_home),
        "policy": selected_policy,
    }
    if record.scope_kind == "workspace":
        scope = RuntimeScope.workspace(workspace_id=record.scope_id, **scope_values)
    elif record.scope_kind == "workspace_expert":
        scope = RuntimeScope.workspace_expert(
            workspace_expert_id=record.scope_id,
            workspace_id=record.workspace_id,
            **scope_values,
        )
    else:
        scope = RuntimeScope.expert(expert_id=record.scope_id, **scope_values)
    snapshot = ExecutionSnapshot.create(
        execution_snapshot_id=snapshot_id or record.id,
        scope=scope,
        runtime_revision=record.runtime_revision,
        config_hash=config_hash or record.config_hash or "b" * 64,
        toolchain=selected_grant,
    )
    return ShellToolContext(
        run_id=run.id,
        main_thread_id=run.conversation_id,
        attempt_id=attempt.id,
        tool_call_id=tool_call_id,
        scope=scope,
        snapshot=snapshot,
    )


def _request(
    context: ShellToolContext,
    *,
    command: str = "git add app/backend",
    workdir: str = ".",
) -> ShellToolRequest:
    return ShellToolRequest.from_model_arguments(
        {
            "command": command,
            "description": "更新 Git 索引",
            "workdir": workdir,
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


@pytest.mark.parametrize("mode", ["column", "payload_rehash"])
def test_expiry_column_and_payload_must_match_even_with_recomputed_hash(tmp_path, mode):
    from db_models import ShellApprovalRecord

    store, run, _grant_value = _store_run(tmp_path)
    context = _context(store, run)
    request = _request(context)
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    created = store.create_shell_approval(request, context, now=now)
    changed_expiry = (now + timedelta(seconds=600)).isoformat()

    with store.sessions.begin() as session:
        record = session.get(ShellApprovalRecord, created["approval_id"])
        if mode == "column":
            record.expires_at = changed_expiry
        else:
            payload = {**record.action_payload, "expires_at": changed_expiry}
            record.action_payload = payload
            record.action_hash = shell_action_hash(payload)

    with pytest.raises(ShellApprovalError) as caught:
        store.claim_shell_approval(request, context, now=now + timedelta(seconds=5))
    assert caught.value.code == "shell_approval_expiry_mismatch"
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

    assert (
        store.consume_shell_approval_for_spawn(request, context, now=now + timedelta(seconds=8))["status"] == "consumed"
    )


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


def test_claim_rejects_runtime_home_and_config_hash_drift(tmp_path):
    store, run, _grant_value = _store_run(tmp_path)
    context = _context(store, run)
    request = _request(context)
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    store.create_shell_approval(request, context, now=now)

    for changed_context in (
        _context(store, run, runtime_home=tmp_path / "other-home"),
        _context(store, run, config_hash="d" * 64),
    ):
        with pytest.raises(ShellApprovalError) as caught:
            store.claim_shell_approval(request, changed_context, now=now + timedelta(seconds=5))
        assert caught.value.code == "shell_context_invalid"
    assert store.shell_approval(run.id, context.tool_call_id)["status"] == "pending"


def test_nonempty_env_allowlist_is_bound_and_authorizes_execution(tmp_path):
    from db_models import ExecutionSnapshotRecord
    from domain.execution import ExecutionRequest
    from domain.policy import policy_hash

    store, run, _grant_value = _store_run(tmp_path)
    context = _context(store, run)
    policy = replace(context.scope.policy, env_allowlist=frozenset({"LANG"}))
    scope = replace(context.scope, policy=policy)
    snapshot = replace(
        context.snapshot,
        scope=scope,
        policy_hash=policy_hash(policy),
    )
    context = replace(context, scope=scope, snapshot=snapshot)
    with store.sessions.begin() as session:
        session.get(ExecutionSnapshotRecord, context.snapshot.execution_snapshot_id).policy_hash = policy_hash(policy)
    request = _request(context)
    now = datetime.now(UTC)
    store.create_shell_approval(request, context, now=now)
    store.claim_shell_approval(request, context, now=now + timedelta(seconds=5))
    store.consume_shell_approval_for_spawn(request, context, now=now + timedelta(seconds=6))
    execution = ExecutionRequest(
        execution_id="exec-env-allowlist",
        execution_snapshot_id=context.snapshot.execution_snapshot_id,
        scope=replace(context.scope, policy=request.effective_policy(context)),
        command=request.command,
        cwd=request.workdir,
        env={},
        operation_id=store.get_run(run.id).operation_id,
        run_id=run.id,
        attempt_id=context.attempt_id,
        tool_call_id=context.tool_call_id,
        timeout_seconds=request.timeout_ms / 1000,
    )
    assert store.run_for_execution(execution).id == run.id


def test_claim_rejects_changed_cwd_snapshot_grant_and_policy(tmp_path):
    variants = [
        ("cwd", "shell_approval_context_changed"),
        ("snapshot", "shell_context_invalid"),
        ("grant", "shell_context_invalid"),
        ("policy", "shell_context_invalid"),
    ]
    for variant, code in variants:
        case = tmp_path / variant
        case.mkdir()
        store, run, _grant_value = _store_run(case)
        context = _context(store, run)
        request = _request(context)
        now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
        store.create_shell_approval(request, context, now=now)

        changed_request = request
        changed_context = context
        if variant == "cwd":
            changed_request = _request(context, workdir="app")
        elif variant == "snapshot":
            changed_context = _context(store, run, snapshot_id="snapshot-other")
        elif variant == "grant":
            changed_context = _context(store, run, grant=_grant(case, marker="other"))
        elif variant == "policy":
            changed_policy = replace(
                context.scope.policy,
                limits=replace(context.scope.policy.limits, wall_seconds=299.0),
            )
            changed_context = _context(store, run, policy=changed_policy)

        with pytest.raises(ShellApprovalError) as caught:
            store.claim_shell_approval(changed_request, changed_context, now=now + timedelta(seconds=5))
        assert caught.value.code == code, variant


def test_consume_after_claim_rejects_expiry_and_marks_approval_expired(tmp_path):
    store, run, _grant_value = _store_run(tmp_path)
    context = _context(store, run)
    request = _request(context)
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    store.create_shell_approval(request, context, now=now)
    store.claim_shell_approval(request, context, now=now + timedelta(seconds=5))

    with pytest.raises(ShellApprovalError) as caught:
        store.consume_shell_approval_for_spawn(request, context, now=now + timedelta(seconds=301))
    assert caught.value.code == "shell_approval_expired"
    assert store.shell_approval(run.id, context.tool_call_id)["status"] == "expired"


def test_ineligible_run_state_rejects_create_claim_and_consume(tmp_path):
    from db_models import RunRecord

    states = ["cancelling", "succeeded", "failed", "cancelled", "interrupted"]
    for state in states:
        for operation in ("create", "claim", "consume"):
            case = tmp_path / f"{state}-{operation}"
            case.mkdir()
            store, run, _grant_value = _store_run(case)
            context = _context(store, run)
            request = _request(context)
            now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
            if operation in {"claim", "consume"}:
                store.create_shell_approval(request, context, now=now)
            if operation == "consume":
                store.claim_shell_approval(request, context, now=now + timedelta(seconds=5))
            with store.sessions.begin() as session:
                session.get(RunRecord, run.id).status = state

            with pytest.raises(ShellApprovalError) as caught:
                if operation == "create":
                    store.create_shell_approval(request, context, now=now)
                elif operation == "claim":
                    store.claim_shell_approval(request, context, now=now + timedelta(seconds=6))
                else:
                    store.consume_shell_approval_for_spawn(request, context, now=now + timedelta(seconds=6))
            assert caught.value.code == "shell_context_invalid", (state, operation)


def test_workspace_and_expert_delete_remove_shell_approval_rows(tmp_path):
    from test_h2_ticket07_expert_api import _seed_expert_conversation

    from persistence.expert_service import ExpertService
    from workspaces import WorkspaceService

    store, _run, _grant_value = _store_run(tmp_path)

    app_data = tmp_path / "agent"
    app_data.mkdir()
    workspaces = WorkspaceService(store.sessions, app_data, "deepseek-chat")
    workspace = workspaces.create(str(tmp_path / "workspace-delete"), "Delete")
    workspace_conversation = store.create_conversation(workspace.id, "Workspace delete")
    workspace_run, _ = store.create_run(
        workspace_conversation.id,
        "workspace-shell-delete-12345678",
        "hello",
    )
    workspace_context = _context(store, workspace_run)
    store.create_shell_approval(_request(workspace_context), workspace_context)
    store.transition(workspace_run.id, "pending", "failed")
    workspaces.archive(workspace.id)
    workspaces.delete_host(workspace.id, retain_agent_homes=True)

    workspace_id = store.list_conversations()[0].workspace_id
    expert_id, _, expert_conversation_id = _seed_expert_conversation(store, workspace_id)
    expert_run, _ = store.create_run(
        expert_conversation_id,
        "expert-shell-delete-12345678",
        "hello",
    )
    expert_context = _context(store, expert_run)
    store.create_shell_approval(_request(expert_context), expert_context)
    store.transition(expert_run.id, "pending", "failed")
    experts = ExpertService(store.sessions, app_data, "deepseek-chat")
    experts.archive(expert_id)
    experts.delete(expert_id, confirm=True)

    with store.engine.connect() as connection:
        assert connection.exec_driver_sql("SELECT COUNT(*) FROM shell_approvals").scalar_one() == 0
        assert connection.exec_driver_sql("SELECT COUNT(*) FROM side_effects").scalar_one() == 0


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
        assert connection.exec_driver_sql("SELECT COUNT(*) FROM side_effects").scalar_one() == 0


def test_cancelled_shell_approval_does_not_block_0032_downgrade(tmp_path):
    url = f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}"
    initialize_empty_contract(url, tmp_path)
    run_migrations(url, "head")
    store = WorkbenchStore(url, tmp_path)
    try:
        store.ensure_default("deepseek-chat", tmp_path / "workspace")
        conversation = store.list_conversations()[0]
        run, _ = store.create_run(conversation.id, "shell-downgrade-operation-12345678", "hello")
        context = _context(store, run)
        store.create_shell_approval(_request(context), context)
        store.transition(run.id, "pending", "failed")
        store.cancel_shell_approvals(run.id)
        assert store.shell_approval(run.id, context.tool_call_id)["status"] == "cancelled"
        # 在隔离夹具中先验证 0034 守卫，再构造仅有 cancelled 审批的旧库场景。
        with pytest.raises(RuntimeError, match="0034_downgrade_requires_review"):
            downgrade_migrations(url, REVISION_0031)
        with store.engine.begin() as connection:
            connection.exec_driver_sql("DELETE FROM side_effects")

        downgrade_migrations(url, REVISION_0031)
        assert "shell_approvals" not in inspect(store.engine).get_table_names()
    finally:
        store.engine.dispose()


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
        indexes = {item["name"] for item in inspect(store.engine).get_indexes("shell_approvals")}
        assert {
            "ix_shell_approvals_run_id",
            "ix_shell_approvals_attempt_id",
            "ix_shell_approvals_conversation_id",
            "ix_shell_approvals_status",
            "ix_shell_approvals_pending_run",
        } <= indexes
        with store.engine.connect() as connection:
            assert connection.exec_driver_sql("SELECT COUNT(*) FROM shell_approvals").scalar_one() == 0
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
