from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from domain.execution import ExecutionSnapshot
from domain.ownership import RuntimeScope
from domain.policy import policy_hash, workspace_sandbox_policy
from domain.shell import (
    ShellApprovalError,
    ShellApprovalRequest,
    ShellToolContext,
    ShellToolRequest,
    verify_approval_context,
)
from domain.toolchain import ToolchainExecutable, ToolchainGrant, ToolchainRoot


def _grant(tmp_path: Path, *, marker: str = "a") -> ToolchainGrant:
    tool_root = tmp_path / f"toolchain-{marker}"
    executable = tool_root / "bin" / "python"
    return ToolchainGrant.create(
        grant_id=f"grant-shell-{marker}",
        created_at="2026-12-15T00:00:00Z",
        toolchain_version=f"shell-test-{marker}",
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


def _context(
    tmp_path: Path,
    *,
    run_id: str = "run-shell",
    attempt_id: str = "attempt-shell",
    tool_call_id: str = "tool-call-shell",
    snapshot_id: str = "snapshot-shell",
    workspace_id: str = "workspace-shell",
    policy=None,
    grant: ToolchainGrant | None = None,
) -> ShellToolContext:
    workspace = tmp_path / "workspace"
    runtime_home = tmp_path / "runtime-home"
    workspace.mkdir(exist_ok=True)
    runtime_home.mkdir(exist_ok=True)
    selected_grant = _grant(tmp_path) if grant is None else grant
    selected_policy = policy or workspace_sandbox_policy(
        workspace,
        additional_toolchain_roots=tuple(root.host_realpath for root in selected_grant.roots),
    )
    scope = RuntimeScope.workspace(
        workspace_id=workspace_id,
        working_root=workspace,
        runtime_home=runtime_home,
        policy=selected_policy,
    )
    snapshot = ExecutionSnapshot.create(
        execution_snapshot_id=snapshot_id,
        scope=scope,
        runtime_revision=1,
        config_hash="a" * 64,
        toolchain=selected_grant,
    )
    return ShellToolContext(
        run_id=run_id,
        attempt_id=attempt_id,
        tool_call_id=tool_call_id,
        scope=scope,
        snapshot=snapshot,
    )


def _arguments(**overrides):
    values = {
        "command": "pytest -q",
        "description": "运行后端测试",
        "workdir": "app/backend",
        "timeout_ms": 120_000,
    }
    values.update(overrides)
    return values


def test_model_input_accepts_only_minimal_shell_fields_and_resolves_relative_workdir(tmp_path):
    context = _context(tmp_path)

    request = ShellToolRequest.from_model_arguments(_arguments(), context)

    assert request.command == "pytest -q"
    assert request.description == "运行后端测试"
    assert request.workdir == (context.scope.working_root / "app/backend").as_posix()
    assert request.timeout_ms == 120_000
    assert request.escalation is None
    assert request.requires_approval is False


@pytest.mark.parametrize(
    "forbidden",
    ["env", "roots", "snapshot", "snapshot_id", "policy", "policy_hash", "action_hash", "execution_snapshot_id"],
)
def test_model_input_rejects_host_context_arguments(tmp_path, forbidden):
    with pytest.raises(ShellApprovalError) as caught:
        ShellToolRequest.from_model_arguments(_arguments(**{forbidden: {"PATH": "/tmp"}}), _context(tmp_path))
    assert caught.value.code == "shell_input_unknown_field"


@pytest.mark.parametrize("workdir", ["/tmp", "../outside", "app/../../outside", "C:\\outside"])
def test_model_input_rejects_absolute_or_escaping_workdir(tmp_path, workdir):
    with pytest.raises(ShellApprovalError) as caught:
        ShellToolRequest.from_model_arguments(_arguments(workdir=workdir), _context(tmp_path))
    assert caught.value.code == "shell_workdir_invalid"


def test_model_input_rejects_timeout_above_execution_policy(tmp_path):
    with pytest.raises(ShellApprovalError) as caught:
        ShellToolRequest.from_model_arguments(_arguments(timeout_ms=300_001), _context(tmp_path))
    assert caught.value.code == "shell_timeout_exceeds_policy"


@pytest.mark.parametrize("permission", ["network", "danger_full_access", "danger-full-access", "root"])
def test_network_and_danger_permissions_are_never_upgradable(tmp_path, permission):
    with pytest.raises(ShellApprovalError) as caught:
        ShellToolRequest.from_model_arguments(
            _arguments(sandbox_permissions=permission, justification="需要更多权限"),
            _context(tmp_path),
        )
    assert caught.value.code == "shell_escalation_forbidden"


def test_escalation_requires_justification_and_git_write_is_explicit(tmp_path):
    context = _context(tmp_path)
    with pytest.raises(ShellApprovalError) as caught:
        ShellToolRequest.from_model_arguments(_arguments(sandbox_permissions="git_write"), context)
    assert caught.value.code == "shell_justification_required"

    request = ShellToolRequest.from_model_arguments(
        _arguments(sandbox_permissions="git_write", justification="提交前更新 .git 索引"),
        context,
    )
    assert request.requires_approval is True
    assert request.escalation == "git_write"


def test_workspace_write_escalation_is_only_wider_from_read_only(tmp_path):
    workspace = tmp_path / "workspace"
    read_only = replace(
        workspace_sandbox_policy(workspace),
        mode="read_only",
        writable_roots=(),
        additional_toolchain_roots=(),
    )
    request = ShellToolRequest.from_model_arguments(
        _arguments(sandbox_permissions="workspace_write", justification="运行会写缓存的测试"),
        _context(tmp_path, policy=read_only, grant=None),
    )
    assert request.requires_approval is True

    with pytest.raises(ShellApprovalError) as caught:
        ShellToolRequest.from_model_arguments(
            _arguments(sandbox_permissions="workspace_write", justification="重复声明已有权限"),
            _context(tmp_path),
        )
    assert caught.value.code == "shell_escalation_not_wider"


@pytest.mark.parametrize(
    ("fragment", "secret"),
    [
        ("export AWS_SECRET_ACCESS_KEY=AKIAIOSFODNN7EXAMPLE", "AKIAIOSFODNN7EXAMPLE"),
        ("curl -H 'Cookie: session=cookie-secret-123' https://example.test", "cookie-secret-123"),
        ("git clone https://deploy:url-pass-987@example.test/repo.git", "url-pass-987"),
        ("tool --api-key=cli-api-555", "cli-api-555"),
        ("tool --password 'cli-pass-777'", "cli-pass-777"),
        ("curl -H 'Authorization: Bearer bearer-token-888' https://example.test", "bearer-token-888"),
        ("env MY_APP_CLIENT_SECRET=prefix-secret-999 tool", "prefix-secret-999"),
        ("git clone https://ghp_1234567890abcdef@github.com/org/repo.git", "ghp_1234567890abcdef"),
        ("curl -H 'X-Custom-Auth: custom-secret-456' https://example.test", "custom-secret-456"),
        ("openssl rsa -passin pass:openssl-pass-789", "openssl-pass-789"),
        ("aws configure set aws_secret_access_key aws-secret-321", "aws-secret-321"),
        ("docker login -p docker-pass-654 registry.test", "docker-pass-654"),
        ("psql -c \"CREATE USER x IDENTIFIED BY PASSWORD 'sql-pass-987'\"", "sql-pass-987"),
    ],
)
def test_display_redacts_review_secret_forms_before_persisting_payload(tmp_path, fragment, secret):
    context = _context(tmp_path)
    request = ShellToolRequest.from_model_arguments(
        {
            "command": "true && " + fragment,
            "description": f"运行命令 {fragment}",
            "timeout_ms": 10_000,
            "sandbox_permissions": "git_write",
            "justification": f"需要检查 {fragment}",
        },
        context,
    )
    approval = ShellApprovalRequest.create(request, context)

    serialized = json.dumps(dict(approval.payload), ensure_ascii=False)
    assert secret not in serialized, fragment
    assert "[redacted]" in serialized, fragment


@pytest.mark.parametrize(
    ("fragment", "secret"),
    [
        ("curl -u deploy:curl-pass-111 https://example.test", "curl-pass-111"),
        ("curl --user deploy:curl-pass-222 https://example.test", "curl-pass-222"),
        ("sshpass -p ssh-pass-333 ssh host", "ssh-pass-333"),
        ("mysql -pmysql-pass-444 -h db", "mysql-pass-444"),
        ("mysql -p mysql-pass-555 -h db", "mysql-pass-555"),
        ("redis-cli -a redis-pass-123 ping", "redis-pass-123"),
    ],
)
def test_short_option_sensitive_invocations_redact_entire_display(tmp_path, fragment, secret):
    context = _context(tmp_path)
    request = ShellToolRequest.from_model_arguments(
        {
            "command": "true && " + fragment,
            "description": f"运行 {fragment}",
            "timeout_ms": 10_000,
            "sandbox_permissions": "git_write",
            "justification": f"需要检查 {fragment}",
        },
        context,
    )
    approval = ShellApprovalRequest.create(request, context)

    assert approval.payload["command_display"] == "[redacted]"
    assert approval.payload["description"] == "[redacted]"
    assert approval.payload["justification"] == "[redacted]"
    serialized = json.dumps(dict(approval.payload), ensure_ascii=False)
    assert secret not in serialized, fragment


def test_command_display_keeps_full_redacted_command_tail(tmp_path):
    tail = "TAIL-MARKER-ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    command = "printf " + "x" * 450 + " " + tail
    context = _context(tmp_path)
    request = ShellToolRequest.from_model_arguments(
        {
            "command": command,
            "description": "长命令审阅",
            "timeout_ms": 10_000,
            "sandbox_permissions": "git_write",
            "justification": "需要审阅完整命令尾部",
        },
        context,
    )
    approval = ShellApprovalRequest.create(request, context)

    assert len(command) > 422
    assert approval.payload["command_display"] == command
    assert approval.payload["command_display"].endswith(tail)
    assert len(approval.payload["command_display"]) == len(command)


def test_action_hash_binds_exact_command_cwd_scope_snapshot_policy_toolchain_ids_and_ttl(tmp_path):
    base_context = _context(tmp_path)
    request = ShellToolRequest.from_model_arguments(
        _arguments(sandbox_permissions="git_write", justification="更新 .git 索引"),
        base_context,
    )
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    base = ShellApprovalRequest.create(request, base_context, now=now)

    def approval_for(context, *, current_request=request, at=now):
        return ShellApprovalRequest.create(current_request, context, now=at)

    changed_policy = replace(
        base_context.scope.policy,
        limits=replace(base_context.scope.policy.limits, wall_seconds=299.0),
    )
    variants = {
        "command": approval_for(
            base_context,
            current_request=ShellToolRequest.from_model_arguments(
                _arguments(
                    command="pytest -q app/backend/tests",
                    sandbox_permissions="git_write",
                    justification="更新 .git 索引",
                ),
                base_context,
            ),
        ),
        "cwd": approval_for(
            base_context,
            current_request=ShellToolRequest.from_model_arguments(
                _arguments(workdir="app", sandbox_permissions="git_write", justification="更新 .git 索引"),
                base_context,
            ),
        ),
        "scope": approval_for(_context(tmp_path, workspace_id="workspace-shell-2")),
        "snapshot": approval_for(_context(tmp_path, snapshot_id="snapshot-shell-2")),
        "policy": approval_for(_context(tmp_path, policy=changed_policy)),
        "toolchain": approval_for(_context(tmp_path, grant=_grant(tmp_path, marker="b"))),
        "run": approval_for(_context(tmp_path, run_id="run-other")),
        "attempt": approval_for(_context(tmp_path, attempt_id="attempt-other")),
        "tool_call": approval_for(_context(tmp_path, tool_call_id="tool-call-other")),
        "ttl": approval_for(base_context, at=now + timedelta(seconds=1)),
    }

    assert len(base.action_hash) == 64
    assert base.payload["command_sha256"] == hashlib.sha256(b"pytest -q").hexdigest()
    for name, variant in variants.items():
        assert variant.action_hash != base.action_hash, name
    assert base.payload["policy_hash"] == policy_hash(request.effective_policy(base_context))
    assert base.payload["scope_id"] == base_context.scope.id
    assert base.payload["execution_snapshot_id"] == base_context.snapshot.execution_snapshot_id
    assert base.payload["toolchain_grant_hash"] == base_context.snapshot.toolchain_manifest_hash


def test_claim_and_spawn_recheck_rejects_tamper_expiry_and_context_change(tmp_path):
    context = _context(tmp_path)
    request = ShellToolRequest.from_model_arguments(
        _arguments(sandbox_permissions="git_write", justification="更新 .git 索引"),
        context,
    )
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    approval = ShellApprovalRequest.create(request, context, now=now)

    verify_approval_context(
        approval.payload,
        approval.action_hash,
        request,
        context,
        now=now + timedelta(seconds=30),
    )

    expired = now + timedelta(seconds=301)
    with pytest.raises(ShellApprovalError) as caught:
        verify_approval_context(approval.payload, approval.action_hash, request, context, now=expired)
    assert caught.value.code == "shell_approval_expired"

    with pytest.raises(ShellApprovalError) as caught:
        verify_approval_context(approval.payload, "0" * 64, request, context, now=now)
    assert caught.value.code == "shell_approval_hash_mismatch"

    with pytest.raises(ShellApprovalError) as caught:
        verify_approval_context(
            approval.payload,
            approval.action_hash,
            request,
            _context(tmp_path, tool_call_id="tool-call-other"),
            now=now,
        )
    assert caught.value.code == "shell_approval_context_changed"

    changed_timeout = ShellToolRequest.from_model_arguments(
        _arguments(timeout_ms=60_000, sandbox_permissions="git_write", justification="更新 .git 索引"),
        context,
    )
    with pytest.raises(ShellApprovalError) as caught:
        verify_approval_context(approval.payload, approval.action_hash, changed_timeout, context, now=now)
    assert caught.value.code == "shell_approval_context_changed"
