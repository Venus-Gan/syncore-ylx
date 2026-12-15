from __future__ import annotations

from pathlib import Path

import pytest

from domain.policy import ExecutionLimits, SandboxPolicy


def _policy(root: Path) -> SandboxPolicy:
    return SandboxPolicy(
        mode="workspace_write",
        readable_roots=(root,),
        writable_roots=(root,),
        network="disabled",
        env_allowlist=frozenset({"PATH"}),
        additional_toolchain_roots=(),
        limits=ExecutionLimits(),
    )


def test_runtime_scope_derives_stable_memory_namespaces_and_resolves_paths(tmp_path):
    from domain.ownership import RuntimeScope

    workspace_root = tmp_path / "workspace"
    workspace_root.mkdir()
    workspace_alias = tmp_path / "workspace-alias"
    workspace_alias.symlink_to(workspace_root, target_is_directory=True)
    workspace_home = tmp_path / "agent-home" / "workspace"
    workspace_home.mkdir(parents=True)

    workspace = RuntimeScope.workspace(
        workspace_id="ws-1",
        working_root=workspace_alias,
        runtime_home=workspace_home,
        policy=_policy(workspace_root),
    )
    workspace_expert_home = tmp_path / "agent-home" / "workspace-expert"
    workspace_expert_home.mkdir()
    workspace_expert = RuntimeScope.workspace_expert(
        workspace_expert_id="we-1",
        workspace_id="ws-1",
        working_root=workspace_root,
        runtime_home=workspace_expert_home,
        policy=_policy(workspace_root),
    )
    expert_root = tmp_path / "expert"
    expert_root.mkdir()
    expert_home = tmp_path / "agent-home" / "expert"
    expert_home.mkdir()
    expert = RuntimeScope.expert(
        expert_id="ex-1",
        working_root=expert_root,
        runtime_home=expert_home,
        policy=_policy(expert_root),
    )

    assert (workspace.kind, workspace.id) == ("workspace", "ws-1")
    assert workspace.working_root == workspace_root.resolve()
    assert workspace.runtime_home == workspace_home.resolve()
    assert workspace.memory_namespace == "workspace:ws-1"
    assert (workspace_expert.kind, workspace_expert.id) == ("workspace_expert", "we-1")
    assert workspace_expert.memory_namespace == "workspace:ws-1"
    assert (expert.kind, expert.id) == ("expert", "ex-1")
    assert expert.memory_namespace == "expert:ex-1"


def test_runtime_scope_rejects_identity_and_path_escape_invalid_inputs(tmp_path):
    import pytest

    from domain.ownership import RuntimeScope

    workspace_root = tmp_path / "workspace"
    workspace_root.mkdir()
    runtime_home = tmp_path / "agent-home"
    runtime_home.mkdir()
    policy = _policy(workspace_root)

    with pytest.raises(ValueError, match="workspace_id"):
        RuntimeScope(
            kind="workspace",
            id="ws-1",
            working_root=workspace_root,
            runtime_home=runtime_home,
            policy=policy,
            workspace_id="ws-other",
        )
    with pytest.raises(ValueError, match="working_root"):
        RuntimeScope.workspace(
            workspace_id="ws-1",
            working_root=Path("relative"),
            runtime_home=runtime_home,
            policy=policy,
        )
    with pytest.raises(ValueError, match="working_root"):
        RuntimeScope.workspace(
            workspace_id="ws-1",
            working_root=tmp_path / "outside",
            runtime_home=runtime_home,
            policy=policy,
        )
    with pytest.raises(ValueError, match="workspace_id"):
        RuntimeScope(
            kind="workspace_expert",
            id="we-1",
            working_root=workspace_root,
            runtime_home=runtime_home,
            policy=policy,
        )


def _workspace_scope(tmp_path):
    from domain.ownership import RuntimeScope

    root = tmp_path / "workspace"
    root.mkdir(exist_ok=True)
    home = tmp_path / "agent-home" / "workspace"
    home.mkdir(parents=True, exist_ok=True)
    return RuntimeScope.workspace(
        workspace_id="ws-1",
        working_root=root,
        runtime_home=home,
        policy=_policy(root),
    )


def test_execution_snapshot_derives_policy_hash_from_the_scope_policy(tmp_path):
    from dataclasses import FrozenInstanceError, replace

    import pytest

    from domain.execution import ExecutionSnapshot
    from domain.policy import policy_hash

    scope = _workspace_scope(tmp_path)
    snapshot = ExecutionSnapshot.create(
        execution_snapshot_id="snapshot-1",
        scope=scope,
        runtime_revision=1,
        config_hash="config-h1",
    )

    assert snapshot.execution_snapshot_id == "snapshot-1"
    assert snapshot.scope is scope
    assert snapshot.policy_hash == policy_hash(scope.policy)
    assert len(snapshot.policy_hash) == 64
    assert snapshot.runtime_revision == 1
    assert snapshot.config_hash == "config-h1"
    with pytest.raises(ValueError, match="policy_hash"):
        replace(snapshot, policy_hash="0" * 64)
    with pytest.raises(FrozenInstanceError):
        snapshot.runtime_revision = 2


def _execution_request(tmp_path, **overrides):
    from domain.execution import ExecutionRequest

    scope = _workspace_scope(tmp_path)
    values = {
        "execution_id": "exec-1",
        "execution_snapshot_id": "snapshot-1",
        "scope": scope,
        "command": ("/bin/sh", "-c", "printf hello"),
        "cwd": str(scope.working_root),
        "env": {"PATH": "/usr/bin"},
        "operation_id": "op-1",
        "run_id": "run-1",
        "attempt_id": "attempt-1",
        "tool_call_id": "tool-call-1",
    }
    values.update(overrides)
    return ExecutionRequest(**values)


def test_execution_request_carries_attempt_id_and_reads_policy_only_from_scope(tmp_path):
    from dataclasses import FrozenInstanceError, fields

    import pytest

    from domain.execution import ExecutionRequest
    from domain.policy import policy_hash

    request = _execution_request(tmp_path)

    assert request.attempt_id == "attempt-1"
    assert "policy" not in {item.name for item in fields(ExecutionRequest)}
    assert "limits" not in {item.name for item in fields(ExecutionRequest)}
    assert request.policy is request.scope.policy
    assert request.policy_hash == policy_hash(request.scope.policy)
    assert Path(request.cwd) == request.scope.working_root
    with pytest.raises(TypeError):
        request.env["SECRET"] = "value"
    with pytest.raises(FrozenInstanceError):
        request.attempt_id = "attempt-2"


def test_execution_request_env_must_stay_within_policy_allowlist(tmp_path):
    import pytest

    with pytest.raises(ValueError, match="SECRET_TOKEN"):
        _execution_request(tmp_path, env={"PATH": "/usr/bin", "SECRET_TOKEN": "do-not-accept"})
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        _execution_request(tmp_path, env={"OPENAI_API_KEY": "sk-not-allowed"})

    legal = _execution_request(tmp_path)
    assert dict(legal.env) == {"PATH": "/usr/bin"}


def test_execution_request_env_values_stay_out_of_policy_hash_preimage(tmp_path, monkeypatch):
    from dataclasses import replace

    import domain.policy
    from domain.policy import policy_hash

    scope = _workspace_scope(tmp_path)
    policy = replace(scope.policy, env_allowlist=frozenset({"PATH", "SECRET_TOKEN"}))
    request = _execution_request(
        tmp_path,
        scope=replace(scope, policy=policy),
        env={"PATH": "/usr/bin", "SECRET_TOKEN": "super-secret-env-value"},
    )
    captured: list[bytes] = []
    real_sha256 = domain.policy.hashlib.sha256

    def capture(data: bytes = b""):
        captured.append(data)
        return real_sha256(data)

    monkeypatch.setattr(domain.policy.hashlib, "sha256", capture)
    digest = policy_hash(request.policy)

    assert digest == request.policy_hash
    preimage = captured[0].decode("utf-8")
    assert "SECRET_TOKEN" in preimage
    assert "super-secret-env-value" not in preimage
    assert "/usr/bin" not in preimage


def test_execution_request_rejects_path_escape_and_missing_attempt_id(tmp_path):
    import pytest

    _workspace_scope(tmp_path)
    with pytest.raises(ValueError, match="cwd"):
        _execution_request(tmp_path, cwd=str(tmp_path / "outside"))
    with pytest.raises(ValueError, match="attempt_id"):
        _execution_request(tmp_path, attempt_id=" ")
    with pytest.raises(ValueError, match="command"):
        _execution_request(tmp_path, command=())


def test_process_event_and_result_expose_bounded_execution_outcomes():
    import pytest

    from domain.execution import ProcessEvent, ProcessResult

    stdout = ProcessEvent.stdout(sequence=2, data="hello")
    stderr = ProcessEvent.stderr(sequence=3, data="warning")
    truncated = ProcessEvent.truncated(sequence=4, data="stdout:8")
    artifact = ProcessEvent.artifact(sequence=5, artifact_id="artifact-1")
    exited = ProcessEvent.exited(sequence=6, exit_code=0)

    assert (stdout.type, stdout.stream, stdout.data) == ("stdout", "stdout", "hello")
    assert (stderr.type, stderr.stream, stderr.data) == ("stderr", "stderr", "warning")
    assert truncated.type == "truncated"
    assert artifact.artifact_id == "artifact-1"
    assert exited.exit_code == 0
    with pytest.raises(ValueError, match="stream"):
        ProcessEvent(sequence=2, type="stdout", data="bad")
    with pytest.raises(ValueError, match="sequence"):
        ProcessEvent.started(sequence=0)

    result = ProcessResult(exit_code=0, duration_seconds=0.25)
    assert (result.exit_code, result.timed_out, result.cancelled) == (0, False, False)
    assert result.output_preview == ""
    assert result.spool_artifact is None
    assert result.unknown_side_effects is False
    assert result.output_truncated is False
    timed_out = ProcessResult(
        exit_code=None,
        duration_seconds=1.0,
        timed_out=True,
        output_preview="head...tail",
        unknown_side_effects=True,
    )
    assert timed_out.timed_out is True
    assert timed_out.unknown_side_effects is True
    with pytest.raises(ValueError, match="duration_seconds"):
        ProcessResult(exit_code=0, duration_seconds=-1)
    with pytest.raises(ValueError, match="timed_out"):
        ProcessResult(exit_code=None, duration_seconds=1, timed_out=True, cancelled=True)


def test_execution_keeps_shell_tools_closed_and_restricts_host_backend_to_bwrap():
    from pathlib import Path

    import execution.fake
    from domain.policy import ALLOWED_TOOL_NAMES

    assert "bash" not in ALLOWED_TOOL_NAMES
    assert "execute" not in ALLOWED_TOOL_NAMES
    execution_root = Path(execution.fake.__file__).parent
    implementation_files = sorted(path.name for path in execution_root.glob("*.py"))
    assert implementation_files == [
        "__init__.py",
        "bwrap.py",
        "change_set.py",
        "change_set_store.py",
        "fake.py",
        "output.py",
        "process.py",
        "spool.py",
        "toolchain.py",
    ]
    assert "execution.fake" not in (execution_root / "bwrap.py").read_text(encoding="utf-8")
    for path in (execution_root / "__init__.py", execution_root / "fake.py", execution_root / "output.py"):
        source = path.read_text(encoding="utf-8")
        for forbidden in ("subprocess", "create_subprocess", "bwrap"):
            assert forbidden not in source, f"{path.name} 不应包含 Host 执行实现: {forbidden}"


@pytest.mark.parametrize("runtime_revision", [True, False, "1", 1.5, 0, -1])
def test_execution_snapshot_rejects_non_int_or_non_positive_runtime_revision(tmp_path, runtime_revision):
    from domain.execution import ExecutionSnapshot

    scope = _workspace_scope(tmp_path)
    with pytest.raises((TypeError, ValueError), match="runtime_revision"):
        ExecutionSnapshot.create(
            execution_snapshot_id="snapshot-1",
            scope=scope,
            runtime_revision=runtime_revision,
            config_hash="config-h1",
        )
