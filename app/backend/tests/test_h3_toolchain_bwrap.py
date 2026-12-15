from __future__ import annotations

import asyncio
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from test_h3_execution_bwrap import _request

pytestmark = pytest.mark.skipif(
    platform.system() != "Linux" or shutil.which("bwrap") is None, reason="需要 Linux bwrap"
)


def _grant(tmp_path: Path):
    from execution.toolchain import ToolchainDeclaration, ToolchainDoctor, ToolRequirement

    root = tmp_path / "toolchain"
    executable = root / "bin" / "python"
    executable.parent.mkdir(parents=True)
    executable.write_text("#!/bin/sh\nprintf 'Python 3.13.18\\n'\n", encoding="utf-8")
    executable.chmod(0o755)
    declaration = ToolchainDeclaration(
        toolchain_version="test",
        requirements=(
            ToolRequirement(
                name="python",
                executable=executable,
                root=root,
                declared_version="3.13.18",
            ),
        ),
    )
    return ToolchainDoctor().doctor(declaration)


def _request_with_grant(tmp_path: Path, grant, *, command=("printf", "hello")):
    request = _request(tmp_path, command=command)
    policy = replace(
        request.policy,
        additional_toolchain_roots=tuple(root.host_realpath for root in grant.roots),
    )
    return replace(request, scope=replace(request.scope, policy=policy))


def test_bwrap_plan_mounts_grant_roots_read_only_and_uses_grant_path_env(tmp_path):
    from execution.bwrap import _DEFAULT_PATH, build_bwrap_plan

    grant = _grant(tmp_path)
    request = _request_with_grant(tmp_path, grant)
    root = grant.roots[0]
    request = replace(
        request,
        env={"CUSTOM": "request-value"},
        scope=replace(
            request.scope,
            policy=replace(request.policy, env_allowlist=frozenset({"CUSTOM"})),
        ),
    )

    argv = build_bwrap_plan(request, toolchain=grant).argv

    assert ("--ro-bind", str(root.host_realpath), str(root.mount_path)) in zip(argv, argv[1:], argv[2:], strict=False)
    assert _DEFAULT_PATH not in argv
    assert os.pathsep.join(item.as_posix() for item in grant.path) in argv
    assert "request-value" not in argv
    assert "--setenv" in argv


def test_bwrap_plan_preserves_explicit_system_mode_without_grant(tmp_path):
    from execution.bwrap import _DEFAULT_PATH, build_bwrap_plan

    argv = build_bwrap_plan(_request(tmp_path)).argv

    assert _DEFAULT_PATH in argv


def test_bwrap_plan_rejects_missing_grant_and_roots_mismatch(tmp_path):
    from execution.bwrap import SandboxExecutionError, build_bwrap_plan

    grant = _grant(tmp_path)
    request = _request_with_grant(tmp_path, grant)
    with pytest.raises(SandboxExecutionError) as missing:
        build_bwrap_plan(request)
    assert missing.value.code == "toolchain_unavailable"

    mismatch = replace(
        request.scope.policy,
        additional_toolchain_roots=(tmp_path / "other-root",),
    )
    mismatch_request = replace(request, scope=replace(request.scope, policy=mismatch))
    with pytest.raises(SandboxExecutionError) as caught:
        build_bwrap_plan(mismatch_request, toolchain=grant)
    assert caught.value.code == "toolchain_unavailable"


async def test_bwrap_backend_verifies_grant_before_spawn(tmp_path, monkeypatch):
    from execution.bwrap import BwrapExecutionBackend, SandboxExecutionError

    grant = _grant(tmp_path)
    request = _request_with_grant(tmp_path, grant)
    executable = next(item.host_realpath for item in grant.executables if item.name == "python")
    executable.write_text("#!/bin/sh\nprintf 'tampered\\n'\n", encoding="utf-8")

    async def forbidden_launch(*args, **kwargs):
        raise AssertionError("grant 复核失败前不得创建进程")

    monkeypatch.setattr("execution.bwrap.asyncio.create_subprocess_exec", forbidden_launch)
    with pytest.raises(SandboxExecutionError) as caught:
        await BwrapExecutionBackend(toolchain=grant).start(request)
    assert caught.value.code == "toolchain_unavailable"


async def test_bwrap_backend_rejects_roots_mismatch_before_spawn(tmp_path, monkeypatch):
    from execution.bwrap import BwrapExecutionBackend, SandboxExecutionError

    grant = _grant(tmp_path)
    request = _request_with_grant(tmp_path, grant)
    policy = replace(
        request.policy,
        additional_toolchain_roots=(tmp_path / "other-root",),
    )
    request = replace(request, scope=replace(request.scope, policy=policy))

    async def forbidden_launch(*args, **kwargs):
        raise AssertionError("roots 不一致时不得创建进程")

    monkeypatch.setattr("execution.bwrap.asyncio.create_subprocess_exec", forbidden_launch)
    with pytest.raises(SandboxExecutionError) as caught:
        await BwrapExecutionBackend(toolchain=grant).start(request)
    assert caught.value.code == "toolchain_unavailable"


def _host_tools() -> list[tuple[str, Path, Path, str]]:
    mise = shutil.which("mise")
    if mise is None:
        pytest.skip("需要 mise 解析本机工具链")
    values: list[tuple[str, Path, Path, str]] = []
    for name, root_kind in (("python", "bin-parent"), ("node", "bin-parent"), ("uv", "parent"), ("pnpm", "parent")):
        resolved = subprocess.run([mise, "which", name], check=True, capture_output=True, text=True).stdout.strip()
        executable = Path(resolved).resolve(strict=True)
        root = executable.parent.parent if root_kind == "bin-parent" else executable.parent
        version = subprocess.run(
            [str(executable), "--version"],
            check=True,
            capture_output=True,
            text=True,
            timeout=2,
        ).stdout
        match = re.search(r"\d+\.\d+\.\d+", version)
        assert match is not None, version
        values.append((name, executable, root, match.group(0)))
    return values


@pytest.mark.skipif(
    platform.system() != "Linux" or shutil.which("bwrap") is None,
    reason="需要 Linux bwrap",
)
async def test_bwrap_real_jail_uses_locked_toolchain_grant(tmp_path):
    from execution.bwrap import BwrapExecutionBackend
    from execution.toolchain import ToolchainDeclaration, ToolchainDoctor, ToolRequirement

    tools = _host_tools()
    declaration = ToolchainDeclaration(
        toolchain_version="host-readonly-b1",
        requirements=tuple(
            ToolRequirement(name=name, executable=executable, root=root, declared_version=version)
            for name, executable, root, version in tools
        ),
    )
    grant = ToolchainDoctor().doctor(declaration)
    request = _request_with_grant(tmp_path, grant)
    commands = [f"{item.mount_path} --version" for item in grant.executables]
    commands.extend(
        f"if /bin/touch {root.mount_path}/.h3-b1-canary 2>/dev/null; then exit 9; fi" for root in grant.roots
    )
    request = replace(request, command=("/bin/sh", "-c", " && ".join(commands)))

    backend = BwrapExecutionBackend(toolchain=grant)
    handle = await backend.start(request)
    result = await handle.wait()
    await backend.close()

    assert result.exit_code == 0, result.stderr_preview
    for item in grant.executables:
        assert item.version in result.stdout_preview
    for root in grant.roots:
        assert not (root.host_realpath / ".h3-b1-canary").exists()


@pytest.mark.skipif(
    platform.system() != "Linux" or shutil.which("bwrap") is None,
    reason="需要 Linux bwrap",
)
async def test_bwrap_real_jail_accepts_temporary_toolchain_root(tmp_path):
    from execution.bwrap import BwrapExecutionBackend

    grant = _grant(tmp_path)
    request = _request_with_grant(
        tmp_path,
        grant,
        command=(str(grant.executables[0].mount_path), "--version"),
    )

    backend = BwrapExecutionBackend(toolchain=grant)
    handle = await backend.start(request)
    result = await handle.wait()
    await backend.close()

    assert result.exit_code == 0, result.stderr_preview
    assert grant.executables[0].version in result.stdout_preview


@pytest.mark.skipif(
    platform.system() != "Linux" or shutil.which("bwrap") is None,
    reason="需要 Linux bwrap",
)
async def test_persisted_snapshot_policy_and_grant_drive_real_jail(tmp_path):
    from domain.execution import ExecutionRequest
    from domain.ownership import RuntimeScope
    from domain.policy import ExecutionLimits, SandboxPolicy, policy_hash
    from execution.bwrap import BwrapExecutionBackend
    from store import WorkbenchStore

    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'host.db').as_posix()}")
    store.create_all()
    store.ensure_default("model", tmp_path / "workspace")
    grant = _grant(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "operation-persisted-policy", "hello", toolchain=grant)
    context = store.execution_context_for_run(run.id)
    snapshot = context["snapshot"]
    payload = snapshot.policy

    # 只从持久化 Snapshot 重建，不读取默认策略或另造 roots。
    policy = SandboxPolicy(
        mode=payload["mode"],
        readable_roots=tuple(Path(item) for item in payload["readable_roots"]),
        writable_roots=tuple(Path(item) for item in payload["writable_roots"]),
        network=payload["network"],
        env_allowlist=frozenset(payload["env_allowlist"]),
        additional_toolchain_roots=tuple(Path(item) for item in payload["additional_toolchain_roots"]),
        limits=ExecutionLimits(**payload["limits"]),
    )
    assert policy.additional_toolchain_roots == tuple(root.host_realpath for root in grant.roots)
    assert policy_hash(policy) == snapshot.policy_hash
    restored_grant = context["toolchain"]
    assert restored_grant is not None and restored_grant.manifest_hash == snapshot.toolchain_manifest_hash
    scope = RuntimeScope.workspace(
        workspace_id=snapshot.workspace_id,
        working_root=snapshot.working_root,
        runtime_home=snapshot.runtime_home,
        policy=policy,
    )
    request = ExecutionRequest(
        execution_id="execution-persisted-policy",
        execution_snapshot_id=snapshot.id,
        scope=scope,
        command=(str(restored_grant.executables[0].mount_path), "--version"),
        cwd=snapshot.working_root,
        env={},
        operation_id=run.operation_id,
        run_id=run.id,
        attempt_id=context["attempt"].id,
        tool_call_id="tool-persisted-policy",
    )

    backend = BwrapExecutionBackend(toolchain=restored_grant)
    try:
        handle = await backend.start(request)
        result = await handle.wait()
    finally:
        await backend.close()
        store.engine.dispose()

    assert result.exit_code == 0, result.stderr_preview
    assert restored_grant.executables[0].version in result.stdout_preview


def _dual_root_grant(tmp_path, system):
    from composition.toolchain import ExplicitToolchainGrantResolver
    from domain.toolchain import COMMAND_MOUNT

    if system:
        git = shutil.which("git")
        chroot = shutil.which("gnuchroot") or shutil.which("chroot")
        if not git or not chroot:
            pytest.skip("需要两个不同系统目录下的 git 和 GNU chroot")
        tools = {"git": Path(git).resolve(), "chroot": Path(chroot).resolve()}
        if {item.parent for item in tools.values()} != {Path(Path.cwd().anchor, "usr", d) for d in ("bin", "sbin")}:
            pytest.skip("本机 Git 与 GNU chroot 不在预期系统根中")
    else:
        tools = {"one": tmp_path / "usr/bin/one", "two": tmp_path / "bin/two"}
        for name, executable in tools.items():
            executable.parent.mkdir(parents=True)
            executable.write_text(f"#!/bin/sh\necho '{name} 1.2.3'\n")
            executable.chmod(0o755)
            (executable.parent / "unlisted").write_bytes(executable.read_bytes())
            (executable.parent / "unlisted").chmod(0o755)
    requirements = []
    for name, executable in tools.items():
        version = subprocess.check_output([executable, "--version"], text=True).splitlines()[0].split()[-1]
        item = {
            "name": name,
            "root": str(executable.parent),
            "executable": str(executable),
            "declared_version": version,
        }
        if not system:
            item.update(root_mount_path=str(COMMAND_MOUNT), mount_path=str(COMMAND_MOUNT / name))
        requirements.append(item)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"toolchain_version": "dual-root", "requirements": requirements}))
    workspace = tmp_path / "workspace"
    grant = ExplicitToolchainGrantResolver(manifest).resolve(
        working_root=workspace, readable_roots=(workspace,), writable_roots=(workspace,)
    )
    return grant, tools


@pytest.mark.skipif(platform.system() != "Linux" or not shutil.which("bwrap"), reason="需要 Linux bwrap")
@pytest.mark.parametrize("system", [False, True], ids=["same-basename", "system-bins"])
async def test_distinct_command_roots_preserve_grant_in_real_jail(tmp_path, system):
    from domain.toolchain import COMMAND_MOUNT, SYSTEM_BIN_DIRS, ToolchainGrant
    from execution.bwrap import BwrapExecutionBackend

    grant, tools = await asyncio.to_thread(_dual_root_grant, tmp_path, system)
    expected = tuple(COMMAND_MOUNT / item.parent.relative_to(item.anchor) for item in tools.values())
    assert grant.path == expected and len(set(expected)) == 2 and SYSTEM_BIN_DIRS.isdisjoint(grant.path)
    assert {root.mount_path for root in grant.roots} == set(expected)
    for command in grant.executables:
        assert command.mount_path == expected[list(tools).index(command.name)] / command.name
        assert command.sha256 == hashlib.sha256(tools[command.name].read_bytes()).hexdigest()
    frozen = ToolchainGrant.from_dict(grant.to_dict())
    assert frozen.manifest_hash == grant.manifest_hash
    checks = [f'test "$PATH" = "{os.pathsep.join(map(str, expected))}"', "! command -v unlisted", "! command -v cat"]
    for name, mount in zip(tools, expected, strict=True):
        checks += [f'test "$(command -v {name})" = "{mount / name}"', f'test ! -w "{mount}"', f"{name} --version"]
    request = _request_with_grant(tmp_path, frozen, command=("/bin/sh", "-c", " && ".join(checks)))
    backend = BwrapExecutionBackend(toolchain=frozen, require_toolchain=True)
    try:
        result = await (await backend.start(request)).wait()
        assert result.exit_code == 0, result.stderr_preview
        assert all(version in result.stdout_preview for version in frozen.declared.values())
        assert frozen.manifest_hash == grant.manifest_hash
    finally:
        await backend.close()
