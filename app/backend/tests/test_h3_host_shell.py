from __future__ import annotations

import json
import platform
import shutil
import subprocess
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.tools import ToolException
from test_h3_shell_approval_persistence import _grant as _synthetic_grant

from api.routes.runs import approval as approval_route
from application.runs.api_use_cases import RunCommands
from application.runs.journal import EventJournal
from composition.adapters import ShellApprovalAdapter
from composition.host_shell import HostShellError, HostShellExecutor
from domain.execution import ExecutionSnapshot
from domain.ownership import RuntimeScope
from domain.policy import ALLOWED_TOOL_NAMES, workspace_sandbox_policy
from domain.shell import ShellApprovalError, ShellToolContext, ShellToolRequest
from execution.bwrap import BwrapExecutionBackend
from execution.toolchain import ToolchainDeclaration, ToolchainDoctor, ToolRequirement
from runtime.octop.shell import run_shell_arguments
from runtime_request import RuntimeRequest
from schemas import ApprovalDTO, ApprovalRequest
from store import WorkbenchStore

needs_bwrap = pytest.mark.skipif(
    platform.system() != "Linux" or shutil.which("bwrap") is None or shutil.which("git") is None,
    reason="需要 Linux bwrap 与 git",
)


def _grant(tmp_path: Path, *, marker: str = "a"):
    git = Path(shutil.which("git")).resolve()
    version = subprocess.check_output([str(git), "--version"], text=True).strip().removeprefix("git version ")
    root = git.parent.parent
    declaration = ToolchainDeclaration(
        toolchain_version=f"b1-host-shell-{marker}",
        requirements=(ToolRequirement(name="git", executable=git, root=root, declared_version=version),),
    )
    return ToolchainDoctor().doctor(declaration)


def _host(tmp_path: Path, grant):
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}")
    store.create_all()
    store.ensure_default("deepseek-chat", tmp_path / "workspace")
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(
        conversation.id,
        "host-shell-operation-12345678",
        "hello",
        toolchain=grant,
    )
    journal = EventJournal(store, snapshot_provider=store.snapshot)
    host = HostShellExecutor(
        store,
        lambda frozen: BwrapExecutionBackend(toolchain=frozen, require_toolchain=True),
        journal,
    )
    return store, run, journal, host


def _context(store: WorkbenchStore, run, *, tool_call_id: str, grant=None) -> ShellToolContext:
    record = store.execution_context_for_run(run.id)
    snapshot_record = record["snapshot"]
    grant = record["toolchain"] if grant is None else grant
    policy = workspace_sandbox_policy(
        Path(snapshot_record.working_root),
        additional_toolchain_roots=tuple(root.host_realpath for root in grant.roots),
    )
    scope = RuntimeScope.workspace(
        workspace_id=snapshot_record.scope_id,
        working_root=Path(snapshot_record.working_root),
        runtime_home=Path(snapshot_record.runtime_home),
        policy=policy,
    )
    snapshot = ExecutionSnapshot.create(
        execution_snapshot_id=snapshot_record.id,
        scope=scope,
        runtime_revision=snapshot_record.runtime_revision,
        config_hash=snapshot_record.config_hash or "c" * 64,
        toolchain=grant,
    )
    return ShellToolContext(
        run_id=run.id,
        main_thread_id=run.conversation_id,
        attempt_id=record["attempt"].id,
        tool_call_id=tool_call_id,
        scope=scope,
        snapshot=snapshot,
    )


def _request(context: ShellToolContext, command: str, *, git_write: bool = False) -> ShellToolRequest:
    values = {
        "command": command,
        "description": "B1 shell",
        "workdir": ".",
        "timeout_ms": 30_000,
    }
    if git_write:
        values["sandbox_permissions"] = "git_write"
        values["justification"] = "需要写 .git 目录"
    return ShellToolRequest.from_model_arguments(values, context)


def _init_git(root: Path) -> None:
    (root / "tracked.txt").write_text("initial\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "B1 Test"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "b1@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(root), "add", "tracked.txt"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "initial"], check=True)


@needs_bwrap
@pytest.mark.asyncio
async def test_standing_sandbox_executes_consecutive_commands_without_approval(tmp_path):
    grant = _grant(tmp_path)
    store, run, _journal, host = _host(tmp_path, grant)
    root = Path(store.execution_context_for_run(run.id)["snapshot"].working_root)
    try:
        first = _request(_context(store, run, tool_call_id="call-1"), "printf one > first.txt")
        second = _request(
            _context(store, run, tool_call_id="call-2"),
            'test "$(cat first.txt)" = one && printf two >> first.txt',
        )
        assert (await host.execute(first, _context(store, run, tool_call_id="call-1")))["exit_code"] == 0
        assert (await host.execute(second, _context(store, run, tool_call_id="call-2")))["exit_code"] == 0
        assert (root / "first.txt").read_text(encoding="utf-8") == "onetwo"
        assert store.shell_approval(run.id, "call-1") is None
    finally:
        store.engine.dispose()


@needs_bwrap
@pytest.mark.asyncio
async def test_git_read_only_standing_and_single_approved_git_write(tmp_path):
    grant = _grant(tmp_path)
    store, run, _journal, host = _host(tmp_path, grant)
    root = Path(store.execution_context_for_run(run.id)["snapshot"].working_root)
    _init_git(root)
    try:
        standing_context = _context(store, run, tool_call_id="git-read")
        standing = _request(standing_context, "git status --short && ! touch .git/standing-forbidden")
        assert (await host.execute(standing, standing_context))["exit_code"] == 0
        assert not (root / ".git" / "standing-forbidden").exists()

        write_context = _context(store, run, tool_call_id="git-write")
        write_request = _request(write_context, "touch .git/approved-marker && git status --short", git_write=True)
        effective = write_request.effective_policy(write_context)
        assert set(effective.writable_roots) == {root, root / ".git"}
        host.request_approval(write_request, write_context)
        assert host.approve(write_request, write_context)["status"] == "claimed"
        result = await host.execute(write_request, write_context)
        assert result["exit_code"] == 0
        assert (root / ".git" / "approved-marker").is_file()
        assert store.shell_approval(run.id, "git-write")["status"] == "consumed"
    finally:
        store.engine.dispose()


@needs_bwrap
@pytest.mark.asyncio
async def test_approval_failures_happen_before_spawn(tmp_path):
    grant = _grant(tmp_path)
    store, run, _journal, host = _host(tmp_path, grant)
    root = Path(store.execution_context_for_run(run.id)["snapshot"].working_root)
    try:
        required_context = _context(store, run, tool_call_id="approval-required")
        required_request = _request(required_context, "touch required-marker", git_write=True)
        host.request_approval(required_request, required_context)
        with pytest.raises(HostShellError) as required:
            await host.execute(required_request, required_context)
        assert required.value.code == "shell_approval_not_claimed"
        assert store.shell_approval(run.id, "approval-required")["status"] == "pending"
        assert not (root / "required-marker").exists()

        reject_context = _context(store, run, tool_call_id="rejected")
        reject_request = _request(reject_context, "touch rejected-marker", git_write=True)
        host.request_approval(reject_request, reject_context)
        assert host.reject(reject_request, reject_context)["status"] == "cancelled"
        with pytest.raises(HostShellError) as rejected:
            await host.execute(reject_request, reject_context)
        assert rejected.value.code == "shell_approval_not_claimed"
        assert store.shell_approval(run.id, "rejected")["status"] == "cancelled"
        assert not (root / "rejected-marker").exists()

        claimed_reject_context = _context(store, run, tool_call_id="claimed-rejected")
        claimed_reject = _request(claimed_reject_context, "touch claimed-rejected-marker", git_write=True)
        host.request_approval(claimed_reject, claimed_reject_context)
        assert host.approve(claimed_reject, claimed_reject_context)["status"] == "claimed"
        assert host.reject(claimed_reject, claimed_reject_context)["status"] == "cancelled"
        with pytest.raises(HostShellError) as claimed_rejected:
            await host.execute(claimed_reject, claimed_reject_context)
        assert claimed_rejected.value.code == "shell_approval_not_claimed"
        assert not (root / "claimed-rejected-marker").exists()

        expired_context = _context(store, run, tool_call_id="expired")
        expired_request = _request(expired_context, "touch expired-marker", git_write=True)
        host.request_approval(
            expired_request,
            expired_context,
            now=datetime.now(UTC) - timedelta(seconds=600),
        )
        with pytest.raises(HostShellError) as expired:
            host.approve(expired_request, expired_context)
        assert expired.value.code == "shell_approval_expired"
        assert not (root / "expired-marker").exists()

        changed_context = _context(store, run, tool_call_id="changed")
        original = _request(changed_context, "touch original-marker", git_write=True)
        host.request_approval(original, changed_context)
        changed = _request(changed_context, "touch changed-marker", git_write=True)
        with pytest.raises(HostShellError) as context_changed:
            host.approve(changed, changed_context)
        assert context_changed.value.code == "shell_approval_context_changed"
        assert not (root / "changed-marker").exists()
        assert not (root / "original-marker").exists()

        cancelled_context = _context(store, run, tool_call_id="cancelled")
        cancelled_request = _request(cancelled_context, "touch cancelled-marker", git_write=True)
        host.request_approval(cancelled_request, cancelled_context)
        store.cancel_shell_approvals(run.id)
        with pytest.raises(HostShellError) as cancelled:
            await host.execute(cancelled_request, cancelled_context)
        assert cancelled.value.code == "shell_approval_not_claimed"
        assert not (root / "cancelled-marker").exists()

        tampered_context = _context(store, run, tool_call_id="tampered")
        tampered_request = _request(tampered_context, "touch tampered-marker", git_write=True)
        created = host.request_approval(tampered_request, tampered_context)
        from db_models import ShellApprovalRecord

        with store.sessions.begin() as session:
            record = session.get(ShellApprovalRecord, created["approval_id"])
            record.action_payload = {**record.action_payload, "cwd": str(root / "other")}
        with pytest.raises(HostShellError) as tampered:
            host.approve(tampered_request, tampered_context)
        assert tampered.value.code == "shell_approval_hash_mismatch"
        assert not (root / "tampered-marker").exists()
    finally:
        store.engine.dispose()


@needs_bwrap
@pytest.mark.asyncio
async def test_consumed_approval_cannot_be_reused_for_second_spawn(tmp_path):
    grant = _grant(tmp_path)
    store, run, _journal, host = _host(tmp_path, grant)
    root = Path(store.execution_context_for_run(run.id)["snapshot"].working_root)
    try:
        context = _context(store, run, tool_call_id="double-spawn")
        request = _request(context, "touch double-marker", git_write=True)
        host.request_approval(request, context)
        host.approve(request, context)
        assert (await host.execute(request, context))["exit_code"] == 0
        (root / "double-marker").unlink()

        with pytest.raises(HostShellError) as caught:
            await host.execute(request, context)
        assert caught.value.code == "shell_approval_not_claimed"
        assert not (root / "double-marker").exists()
    finally:
        store.engine.dispose()


@needs_bwrap
@pytest.mark.asyncio
async def test_gitfile_worktree_fails_closed_before_spawn(tmp_path):
    grant = _grant(tmp_path)
    store, run, _journal, host = _host(tmp_path, grant)
    root = Path(store.execution_context_for_run(run.id)["snapshot"].working_root)
    (root / ".git").write_text("gitdir: /tmp/other-worktree\n", encoding="utf-8")
    try:
        context = _context(store, run, tool_call_id="gitfile")
        request = _request(context, "touch gitfile-marker", git_write=True)
        host.request_approval(request, context)
        host.approve(request, context)
        result = await host.execute(request, context)
        assert result["error"] == "execution_start_failed"
        assert not (root / "gitfile-marker").exists()
    finally:
        store.engine.dispose()


@needs_bwrap
@pytest.mark.parametrize("forbidden", ["env", "roots", "snapshot", "policy", "action_hash"])
def test_host_shell_input_rejects_model_supplied_host_context(tmp_path, forbidden):
    grant = _grant(tmp_path)
    store, run, _journal, _host_executor = _host(tmp_path, grant)
    try:
        context = _context(store, run, tool_call_id=f"input-{forbidden}")
        with pytest.raises(ShellApprovalError) as caught:
            ShellToolRequest.from_model_arguments(
                {
                    "command": "true",
                    "description": "越权输入",
                    "timeout_ms": 1000,
                    forbidden: "x",
                },
                context,
            )
        assert caught.value.code == "shell_input_unknown_field"
    finally:
        store.engine.dispose()


@needs_bwrap
@pytest.mark.asyncio
async def test_backend_toolchain_must_match_frozen_snapshot_before_spawn(tmp_path):
    grant_a = _grant(tmp_path, marker="a")
    store, run, journal, _host_executor = _host(tmp_path, grant_a)
    root = Path(store.execution_context_for_run(run.id)["snapshot"].working_root)
    context = _context(store, run, tool_call_id="toolchain-mismatch")
    request = _request(context, "touch toolchain-mismatch-marker")
    grant_b = _grant(tmp_path, marker="b")
    mismatched = HostShellExecutor(
        store,
        lambda _frozen: BwrapExecutionBackend(toolchain=grant_b, require_toolchain=True),
        journal,
    )
    try:
        with pytest.raises(HostShellError) as caught:
            await mismatched.execute(request, context)
        assert caught.value.code == "toolchain_mismatch"
        assert not (root / "toolchain-mismatch-marker").exists()
    finally:
        store.engine.dispose()


@needs_bwrap
@pytest.mark.asyncio
async def test_standing_execution_rejects_persisted_toolchain_context_mismatch(tmp_path):
    grant_a = _grant(tmp_path, marker="a")
    store, run, _journal, host = _host(tmp_path, grant_a)
    root = Path(store.execution_context_for_run(run.id)["snapshot"].working_root)
    context = _context(store, run, tool_call_id="standing-toolchain", grant=_grant(tmp_path, marker="b"))
    request = _request(context, "touch standing-toolchain-marker")
    try:
        with pytest.raises(HostShellError) as caught:
            await host.execute(request, context)
        assert caught.value.code == "shell_context_invalid"
        assert not (root / "standing-toolchain-marker").exists()
    finally:
        store.engine.dispose()


@needs_bwrap
@pytest.mark.asyncio
async def test_standing_execution_rejects_persisted_config_context_mismatch(tmp_path):
    from db_models import ExecutionSnapshotRecord

    grant = _grant(tmp_path)
    store, run, _journal, host = _host(tmp_path, grant)
    snapshot = store.execution_context_for_run(run.id)["snapshot"]
    with store.sessions.begin() as session:
        session.get(ExecutionSnapshotRecord, snapshot.id).config_hash = "c" * 64
    context = _context(store, run, tool_call_id="standing-config")
    context = replace(context, snapshot=replace(context.snapshot, config_hash="d" * 64))
    root = Path(snapshot.working_root)
    request = _request(context, "touch standing-config-marker")
    try:
        with pytest.raises(HostShellError) as caught:
            await host.execute(request, context)
        assert caught.value.code == "shell_context_invalid"
        assert not (root / "standing-config-marker").exists()
    finally:
        store.engine.dispose()


@needs_bwrap
@pytest.mark.asyncio
async def test_approve_and_reject_require_exact_request_context_and_hash(tmp_path):
    grant = _grant(tmp_path)
    store, run, _journal, host = _host(tmp_path, grant)
    context = _context(store, run, tool_call_id="decision-binding")
    original = _request(context, "touch decision-original-marker", git_write=True)
    other = _request(context, "touch decision-other-marker", git_write=True)
    created = host.request_approval(original, context)
    try:
        with pytest.raises(HostShellError) as approve_changed:
            host.approve(other, context)
        assert approve_changed.value.code == "shell_approval_context_changed"
        with pytest.raises(HostShellError) as approve_hash:
            host.approve(original, context, expected_action_hash="0" * 64)
        assert approve_hash.value.code == "shell_approval_hash_mismatch"
        assert store.shell_approval(run.id, context.tool_call_id)["status"] == "pending"

        with pytest.raises(HostShellError) as reject_changed:
            host.reject(other, context)
        assert reject_changed.value.code == "shell_approval_context_changed"
        with pytest.raises(HostShellError) as reject_hash:
            host.reject(original, context, expected_action_hash="0" * 64)
        assert reject_hash.value.code == "shell_approval_hash_mismatch"
        assert store.shell_approval(run.id, context.tool_call_id)["status"] == "pending"

        assert (
            host.reject(
                original,
                context,
                expected_action_hash=created["action_hash"],
            )["status"]
            == "cancelled"
        )
    finally:
        store.engine.dispose()


@needs_bwrap
@pytest.mark.asyncio
async def test_execution_events_and_artifacts_keep_correlation_ids(tmp_path):
    grant = _grant(tmp_path)
    store, run, _journal, host = _host(tmp_path, grant)
    conversation = store.list_conversations()[0]
    try:
        context = _context(store, run, tool_call_id="artifact-call")
        large = _request(context, "head -c 100000 /dev/zero")
        result = await host.execute(large, context)
        assert result["exit_code"] == 0
        events = list(store.durable_events(run.id, 0))
        completed = [event for event in events if event.type == "tool.completed"]
        assert completed
        payload = completed[-1].payload
        assert payload["execution_id"] and payload["tool_call_id"] == "artifact-call"
        assert payload["artifact_ids"]
        artifacts = store.snapshot(conversation.id)["artifacts"]
        assert artifacts
        artifact = artifacts[0]
        assert artifact.attempt_id == context.attempt_id
        assert artifact.execution_id == payload["execution_id"]
        assert artifact.tool_call_id == "artifact-call"
        artifact_ids = set(payload["artifact_ids"])
        assert artifact_ids == {item.id for item in artifacts}
        assert set(result["artifact_ids"]) == artifact_ids
        exited = [event for event in events if event.type == "execution.exited"]
        assert exited and set(exited[-1].payload["artifact_ids"]) == artifact_ids
    finally:
        store.engine.dispose()


@needs_bwrap
@pytest.mark.asyncio
async def test_agent_shell_tool_standing_consecutive_and_args_are_strict(tmp_path):
    grant = _grant(tmp_path)
    store, run, _journal, host = _host(tmp_path, grant)
    root = Path(store.execution_context_for_run(run.id)["snapshot"].working_root)
    try:
        first = _context(store, run, tool_call_id="agent-standing-1")
        second = _context(store, run, tool_call_id="agent-standing-2")
        first_result = json.loads(
            await run_shell_arguments(
                host, {"command": "touch agent-one-marker", "description": "连续命令一", "timeout_ms": 5000}, first
            )
        )
        second_result = json.loads(
            await run_shell_arguments(
                host, {"command": "touch agent-two-marker", "description": "连续命令二", "timeout_ms": 5000}, second
            )
        )
        assert first_result["exit_code"] == second_result["exit_code"] == 0
        assert (root / "agent-one-marker").exists()
        assert (root / "agent-two-marker").exists()
        assert set(first_result) <= {
            "exit_code",
            "timed_out",
            "cancelled",
            "unknown_side_effects",
            "output_truncated",
            "stdout_preview",
            "stderr_preview",
            "artifact_ids",
            "error",
            "sandbox",
            "output_limit_reached",
            "spool_errors",
        }
        with pytest.raises(ToolException) as caught:
            await run_shell_arguments(host, {"command": "true", "description": "越权", "decision": "approve"}, first)
        assert "shell_input_unknown_field" in str(caught.value)
    finally:
        store.engine.dispose()


@needs_bwrap
@pytest.mark.asyncio
async def test_agent_shell_tool_escalation_requires_real_human_decision(tmp_path):
    grant = _grant(tmp_path)
    store, run, _journal, host = _host(tmp_path, grant)
    root = Path(store.execution_context_for_run(run.id)["snapshot"].working_root)
    try:
        approved = _context(store, run, tool_call_id="agent-human-approve")

        def human_approve(_payload):
            pending = store.pending_shell_approval(run.id)
            store.decide_shell_approval_human(run.id, pending["tool_call_id"], "approve", pending["action_hash"])
            return {"decisions": [{"type": "approve"}]}

        result = json.loads(
            await run_shell_arguments(
                host,
                {
                    "command": "touch agent-approved-marker",
                    "description": "需要人类批准",
                    "timeout_ms": 5000,
                    "sandbox_permissions": "git_write",
                    "justification": "写入 .git 标记",
                },
                approved,
                interrupt_fn=human_approve,
            )
        )
        assert result["exit_code"] == 0
        assert result["sandbox"] == "workspace_write"
        assert result["stdout_preview"] == ""
        assert (root / "agent-approved-marker").exists()

        output_context = _context(store, run, tool_call_id="agent-human-output")

        def human_output(_payload):
            pending = store.pending_shell_approval(run.id)
            store.decide_shell_approval_human(run.id, pending["tool_call_id"], "approve", pending["action_hash"])
            return {"decisions": [{"type": "approve"}]}

        output_result = json.loads(
            await run_shell_arguments(
                host,
                {
                    "command": "printf approved-output; printf approved-error >&2",
                    "description": "批准输出",
                    "timeout_ms": 5000,
                    "sandbox_permissions": "git_write",
                    "justification": "输出预览",
                },
                output_context,
                interrupt_fn=human_output,
            )
        )
        assert output_result["exit_code"] == 0
        assert "approved-output" in output_result["stdout_preview"]
        assert "approved-error" in output_result["stderr_preview"]
        assert output_result["sandbox"] == "workspace_write"

        self_approved = _context(store, run, tool_call_id="agent-self-approve")
        with pytest.raises(ToolException) as caught:
            await run_shell_arguments(
                host,
                {
                    "command": "touch agent-self-approved-marker",
                    "description": "模型自我批准",
                    "timeout_ms": 5000,
                    "sandbox_permissions": "git_write",
                    "justification": "不应执行",
                },
                self_approved,
                interrupt_fn=lambda _payload: {"decisions": [{"type": "approve"}]},
            )
        assert "shell_approval_not_claimed" in str(caught.value)
        assert not (root / "agent-self-approved-marker").exists()

        rejected = _context(store, run, tool_call_id="agent-human-reject")

        def human_reject(_payload):
            pending = store.pending_shell_approval(run.id)
            store.decide_shell_approval_human(run.id, pending["tool_call_id"], "reject", pending["action_hash"])
            return {"decisions": [{"type": "reject"}]}

        with pytest.raises(ToolException) as rejected_error:
            await run_shell_arguments(
                host,
                {
                    "command": "touch agent-rejected-marker",
                    "description": "人类拒绝",
                    "timeout_ms": 5000,
                    "sandbox_permissions": "git_write",
                    "justification": "不应执行",
                },
                rejected,
                interrupt_fn=human_reject,
            )
        assert "shell_approval_rejected" in str(rejected_error.value)
        assert not (root / "agent-rejected-marker").exists()
    finally:
        store.engine.dispose()


@needs_bwrap
@pytest.mark.asyncio
async def test_shell_approval_projects_to_existing_approval_dto(tmp_path):
    grant = _grant(tmp_path)
    store, run, _journal, host = _host(tmp_path, grant)
    try:
        context = _context(store, run, tool_call_id="projected-shell")
        request = _request(context, "touch projected-marker", git_write=True)
        host.request_approval(request, context)
        dto = store.pending_shell_approval_payload(run.id)
        assert dto["action"] == dto["tool_name"] == "shell"
        assert dto["kind"] == "approval"
        assert dto["tool_call_id"] == "projected-shell"
        assert dto["allowed_decisions"] == ["approve", "reject"]
        assert dto["action_hash"] == store.shell_approval(run.id, "projected-shell")["action_hash"]
        assert dto["parameters"]["command_display"] == "touch projected-marker"
        assert dto["parameters"]["sandbox_permissions"] == "git_write"
        assert ApprovalDTO.model_validate(dto).action_hash == dto["action_hash"]
    finally:
        store.engine.dispose()


def test_shell_is_grant_gated_in_production_allowlist():
    assert "shell" in ALLOWED_TOOL_NAMES
    assert not {"bash", "execute"}.intersection(ALLOWED_TOOL_NAMES)
    assert RuntimeRequest.__dataclass_fields__["allow_shell"].default is False


@pytest.mark.asyncio
async def test_human_shell_approval_route_requires_expected_hash_and_claims(tmp_path):
    grant = _synthetic_grant(tmp_path)
    store, run, _journal, host = _host(tmp_path, grant)
    context = _context(store, run, tool_call_id="route-shell")
    request = _request(context, "touch route-marker", git_write=True)
    created = host.request_approval(request, context)
    calls = []

    class Control:
        async def approve(self, run_id, decision, *, answer, expected_action_hash, expected_interrupt_id):
            calls.append((run_id, decision, answer, expected_action_hash, expected_interrupt_id))

    services = SimpleNamespace(
        run_commands=RunCommands(object(), Control(), ShellApprovalAdapter(store)),
        runs=SimpleNamespace(get=lambda run_id: {"id": run_id}),
    )
    fake_request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(services=services)))
    try:
        with pytest.raises(Exception) as missing:
            await approval_route(run.id, ApprovalRequest(decision="approve"), fake_request)
        assert getattr(missing.value, "code", "") == "shell_approval_hash_required"
        assert store.shell_approval(run.id, "route-shell")["status"] == "pending"

        with pytest.raises(Exception) as forbidden:
            await approval_route(
                run.id,
                ApprovalRequest(decision="respond", answer="x", expected_action_hash=created["action_hash"]),
                fake_request,
            )
        assert getattr(forbidden.value, "code", "") == "shell_approval_decision_invalid"

        result = await approval_route(
            run.id,
            ApprovalRequest(decision="approve", expected_action_hash=created["action_hash"]),
            fake_request,
        )
        assert result == {"id": run.id}
        assert calls and calls[0][1] == "approve"
        assert calls[0][2:] == (None, None, created["approval_id"])
        assert store.shell_approval(run.id, "route-shell")["status"] == "claimed"
    finally:
        store.engine.dispose()


@needs_bwrap
@pytest.mark.asyncio
async def test_agent_shell_tool_failure_is_tool_error_with_structured_result(tmp_path):
    grant = _grant(tmp_path)
    store, run, _journal, host = _host(tmp_path, grant)
    try:
        context = _context(store, run, tool_call_id="agent-failure")
        with pytest.raises(ToolException) as caught:
            await run_shell_arguments(
                host,
                {"command": "printf failed-output; exit 7", "description": "失败结果", "timeout_ms": 5000},
                context,
            )
        payload = json.loads(str(caught.value))
        assert payload["exit_code"] == 7
        assert payload["sandbox"] == "workspace_write"
        assert "failed-output" in payload["stdout_preview"]
        events = [event for event in store.durable_events(run.id, 0) if event.type in ("tool.failed", "tool.completed")]
        assert [event.type for event in events] == ["tool.failed"]
    finally:
        store.engine.dispose()


@needs_bwrap
@pytest.mark.asyncio
async def test_same_tool_call_approval_request_is_idempotent_and_hash_bound(tmp_path):
    grant = _grant(tmp_path)
    store, run, _journal, host = _host(tmp_path, grant)
    context = _context(store, run, tool_call_id="idempotent-shell")
    request = _request(context, "touch idempotent-marker", git_write=True)
    try:
        first = host.request_approval(request, context)
        second = host.request_approval(request, context)
        assert first["approval_id"] == second["approval_id"]
        assert first["action_hash"] == second["action_hash"]

        changed = _request(context, "touch changed-marker", git_write=True)
        with pytest.raises(HostShellError) as mismatch:
            host.request_approval(changed, context)
        assert mismatch.value.code == "shell_approval_context_changed"
        assert store.pending_shell_approval(run.id)["tool_call_id"] == "idempotent-shell"

        host.approve(request, context)
        claimed = host.request_approval(request, context)
        assert claimed["status"] == "claimed"
        assert (await host.execute(request, context))["exit_code"] == 0
        with pytest.raises(HostShellError) as consumed:
            host.request_approval(request, context)
        assert consumed.value.code == "shell_approval_consumed"
    finally:
        store.engine.dispose()


@needs_bwrap
def test_human_decision_expired_claim_fails_closed(tmp_path):
    grant = _grant(tmp_path)
    store, run, _journal, host = _host(tmp_path, grant)
    try:
        context = _context(store, run, tool_call_id="human-expired")
        request = _request(context, "touch expired-human-marker", git_write=True)
        approval = host.request_approval(request, context, now=datetime.now(UTC) - timedelta(seconds=600))
        with pytest.raises(ShellApprovalError) as caught:
            store.decide_shell_approval_human(
                run.id,
                context.tool_call_id,
                "approve",
                approval["action_hash"],
            )
        assert caught.value.code == "shell_approval_expired"
        assert store.shell_approval(run.id, context.tool_call_id)["status"] == "expired"
    finally:
        store.engine.dispose()


@needs_bwrap
@pytest.mark.asyncio
async def test_model_preview_redaction_cannot_expand_dual_stream_budget(tmp_path):
    store, run, _journal, host = _host(tmp_path, _grant(tmp_path))
    try:
        context = _context(store, run, tool_call_id="agent-pair-budget")
        # 两流原始内容合计小于 64 KiB，短敏感值换成长占位符会再次突破总预算。
        command = "i=0; while [ $i -lt 3500 ]; do echo sk-abcd; echo 'Bearer x' >&2; i=$((i+1)); done"
        payload = json.loads(await run_shell_arguments(host, {"command": command, "description": "输出预算"}, context))
        out, err = payload["stdout_preview"], payload["stderr_preview"]
        assert out and err and "sk-abcd" not in out and "Bearer x" not in err
        assert len(out.encode()) + len(err.encode()) <= 65536
    finally:
        store.engine.dispose()
