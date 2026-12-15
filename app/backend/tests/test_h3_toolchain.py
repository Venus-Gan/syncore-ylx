from __future__ import annotations

import hashlib
import os
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest


def _executable(name: str, root: Path, *, version: str = "1.2.3", digest: str = "a" * 64):
    from execution.toolchain import ToolchainExecutable

    return ToolchainExecutable(
        name=name,
        host_realpath=root / "bin" / name,
        mount_path=root / "bin" / name,
        version=version,
        sha256=digest,
    )


def _grant(tmp_path: Path, **overrides):
    from execution.toolchain import ToolchainGrant, ToolchainRoot

    root = overrides.pop("root", tmp_path / "toolchain")
    executables = overrides.pop(
        "executables",
        (_executable("python", root), _executable("node", root)),
    )
    values = {
        "grant_id": "grant-1",
        "created_at": "2026-12-14T00:00:00Z",
        "toolchain_version": "mise-test-1",
        "declared": {"python": "1.2.3", "node": "1.2.3"},
        "executables": executables,
        "roots": (ToolchainRoot(host_realpath=root, mount_path=root),),
        "path": (root / "bin",),
        "env": {"LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
    }
    values.update(overrides)
    return ToolchainGrant.create(**values)


def test_manifest_hash_is_canonical_and_ignores_audit_identity(tmp_path):
    first = _grant(tmp_path)
    second = _grant(
        tmp_path,
        grant_id="grant-2",
        created_at="2027-01-01T00:00:00Z",
        declared={"node": "1.2.3", "python": "1.2.3"},
        executables=(_executable("node", tmp_path / "toolchain"), _executable("python", tmp_path / "toolchain")),
        env={"LC_ALL": "C.UTF-8", "LANG": "C.UTF-8"},
    )

    assert len(first.manifest_hash) == 64
    assert first.manifest_hash == second.manifest_hash
    assert first.manifest_hash == hashlib.sha256(first.canonical_bytes()).hexdigest()


def test_manifest_hash_binds_order_sensitive_path_and_toolchain_facts(tmp_path):
    base = _grant(tmp_path)
    root = tmp_path / "toolchain"
    reordered_path = _grant(tmp_path, path=(root / "other-bin", root / "bin"))
    changed_version = _grant(
        tmp_path,
        executables=(_executable("python", root, version="1.2.4"), _executable("node", root)),
    )
    changed_hash = _grant(
        tmp_path,
        executables=(_executable("python", root), _executable("node", root, digest="b" * 64)),
    )

    assert reordered_path.manifest_hash != base.manifest_hash
    assert changed_version.manifest_hash != base.manifest_hash
    assert changed_hash.manifest_hash != base.manifest_hash


def test_grant_is_frozen_and_rejects_tampered_or_escaping_manifests(tmp_path):
    from execution.toolchain import ToolchainGrant, ToolchainRoot

    grant = _grant(tmp_path)
    with pytest.raises(FrozenInstanceError):
        grant.toolchain_version = "changed"
    with pytest.raises(TypeError):
        grant.env["LANG"] = "changed"

    root = tmp_path / "toolchain"
    with pytest.raises(ValueError, match="manifest_hash"):
        ToolchainGrant(
            grant_id="grant-1",
            created_at="2026-12-14T00:00:00Z",
            toolchain_version="mise-test-1",
            declared={"python": "1.2.3"},
            executables=(_executable("python", root),),
            roots=(ToolchainRoot(host_realpath=root, mount_path=root),),
            path=(root / "bin",),
            env={"LANG": "C.UTF-8"},
            manifest_hash="0" * 64,
        )
    with pytest.raises(ValueError, match="path"):
        _grant(tmp_path, path=(tmp_path / "outside-bin",))
    with pytest.raises(ValueError, match="name"):
        _grant(
            tmp_path,
            executables=(_executable("python", root), _executable("python", root, digest="b" * 64)),
        )
    with pytest.raises(ValueError, match="sha256"):
        _grant(tmp_path, executables=(_executable("python", root, digest="not-a-digest"),))


pytestmark = pytest.mark.skipif(os.name != "posix", reason="Toolchain doctor 的首发信任规则只适用于 POSIX")


def _tool_script(root: Path, name: str, output: str, *, exit_code: int = 0) -> Path:
    path = root / "bin" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\nprintf '%s\\n' {output!r}\nexit {exit_code}\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _declaration(tmp_path: Path):
    from execution.toolchain import ToolchainDeclaration, ToolRequirement

    values = (
        ("python", "Python 3.13.18", "3.13.18"),
        ("node", "v26.14.0", "26.14.0"),
        ("uv", "uv 0.13.9 (x86_64-unknown-linux-gnu)", "0.13.9"),
        ("pnpm", "12.21.0", "12.21.0"),
    )
    requirements = []
    for name, output, version in values:
        tool_root = tmp_path / "tools" / name
        executable = _tool_script(tool_root, name, output)
        requirements.append(
            ToolRequirement(
                name=name,
                executable=executable,
                root=tool_root,
                declared_version=version,
            )
        )
    return ToolchainDeclaration(
        toolchain_version="mise-test-1",
        requirements=tuple(requirements),
    )


def test_doctor_freezes_explicit_python_node_uv_pnpm_facts(tmp_path):
    from execution.toolchain import ToolchainDoctor

    declaration = _declaration(tmp_path)
    grant = ToolchainDoctor().doctor(
        declaration,
        grant_id="grant-1",
        created_at="2026-12-14T00:00:00Z",
    )

    assert grant.grant_id == "grant-1"
    assert [item.name for item in grant.executables] == ["node", "pnpm", "python", "uv"]
    assert {item.version for item in grant.executables} == {"3.13.18", "26.14.0", "0.13.9", "12.21.0"}
    assert all(item.read_only is True for item in grant.roots)
    assert len(grant.roots) == 4
    assert grant.path == tuple(
        (tmp_path / "tools" / name / "bin").resolve() for name in ("python", "node", "uv", "pnpm")
    )
    assert grant.manifest_hash == hashlib.sha256(grant.canonical_bytes()).hexdigest()
    grant.verify_integrity()


def test_doctor_fails_closed_for_missing_symlink_version_and_untrusted_paths(tmp_path):
    from dataclasses import replace

    from execution.toolchain import ToolchainDoctor, ToolchainUnavailable

    declaration = _declaration(tmp_path)
    doctor = ToolchainDoctor()
    first = declaration.requirements[0]
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    cases = [
        replace(first, executable=tmp_path / "missing" / "python"),
        replace(first, executable=workspace / "python"),
        replace(first, declared_version="3.13"),
        replace(first, executable=_tool_script(tmp_path / "nonzero", "python", "Python 3.13.18", exit_code=3)),
    ]
    symlink = tmp_path / "linked" / "python"
    symlink.parent.mkdir()
    symlink.symlink_to(first.executable)
    cases.append(replace(first, executable=symlink))

    for requirement in cases:
        with pytest.raises(ToolchainUnavailable) as raised:
            doctor.doctor(replace(declaration, requirements=(requirement,)))
        assert raised.value.code == "toolchain_unavailable"

    world_writable = tmp_path / "world-writable"
    world_writable.mkdir()
    world_writable.chmod(0o777)
    executable = _tool_script(world_writable, "python", "Python 3.13.18")
    with pytest.raises(ToolchainUnavailable):
        doctor.doctor(
            replace(
                declaration,
                requirements=(replace(first, executable=executable, root=world_writable),),
            )
        )


def test_doctor_rejects_workspace_and_writable_roots_even_when_executable_exists(tmp_path):
    from execution.toolchain import ToolchainDoctor, ToolchainUnavailable

    declaration = _declaration(tmp_path)
    workspace = tmp_path / "workspace"
    tool_root = workspace / "toolchain"
    executable = _tool_script(tool_root, "python", "Python 3.13.18")
    requirement = declaration.requirements[0]
    from dataclasses import replace

    case = replace(declaration, requirements=(replace(requirement, executable=executable, root=tool_root),))
    with pytest.raises(ToolchainUnavailable):
        ToolchainDoctor().doctor(case, workspace_roots=(workspace,))
    with pytest.raises(ToolchainUnavailable):
        ToolchainDoctor().doctor(case, writable_roots=(workspace,))


def test_version_probe_uses_argv_minimal_env_and_no_shell(tmp_path, monkeypatch):
    import execution.toolchain as toolchain

    declaration = _declaration(tmp_path)
    seen: list[dict[str, object]] = []
    real_popen = toolchain.subprocess.Popen

    def capture(args, **kwargs):
        seen.append({"args": args, **kwargs})
        return real_popen(args, **kwargs)

    monkeypatch.setattr(toolchain.subprocess, "Popen", capture)
    toolchain.ToolchainDoctor().doctor(declaration)

    assert len(seen) == 4
    for call in seen:
        assert isinstance(call["args"], list)
        assert call["shell"] is False
        assert call["cwd"] == "/"
        assert call["env"]["PATH"].endswith("/bin")
        assert "HOME" not in call["env"]
    assert all("-c" not in call["args"] for call in seen)


def test_doctor_does_not_scan_path_for_missing_explicit_tool(tmp_path, monkeypatch):
    from dataclasses import replace

    from execution.toolchain import ToolchainDoctor, ToolchainUnavailable

    declaration = _declaration(tmp_path)
    path_dir = tmp_path / "fake-path"
    _tool_script(path_dir, "python", "Python 3.13.18")
    monkeypatch.setenv("PATH", str(path_dir / "bin"))
    requirement = replace(declaration.requirements[0], executable=tmp_path / "not-there" / "python")

    with pytest.raises(ToolchainUnavailable):
        ToolchainDoctor().doctor(replace(declaration, requirements=(requirement,)))


def test_verify_grant_detects_executable_replacement_after_doctor(tmp_path):
    from execution.toolchain import ToolchainDoctor, ToolchainUnavailable

    declaration = _declaration(tmp_path)
    grant = ToolchainDoctor().doctor(declaration)
    python = next(item for item in grant.executables if item.name == "python")
    python.host_realpath.write_text("#!/bin/sh\nprintf 'Python 9.9.9\\n'\n", encoding="utf-8")

    with pytest.raises(ToolchainUnavailable):
        ToolchainDoctor().verify(grant)


def test_doctor_rejects_non_executable_and_timed_out_tools(tmp_path):
    from dataclasses import replace

    from execution.toolchain import ToolchainDoctor, ToolchainUnavailable

    declaration = _declaration(tmp_path)
    first = declaration.requirements[0]
    non_executable = _tool_script(tmp_path / "non-exec", "python", "Python 3.13.18")
    non_executable.chmod(0o644)
    slow = tmp_path / "slow" / "bin" / "python"
    slow.parent.mkdir(parents=True)
    slow.write_text("#!/bin/sh\nexec /bin/sleep 3\n", encoding="utf-8")
    slow.chmod(0o755)

    for requirement, timeout in (
        (replace(first, executable=non_executable, root=non_executable.parent.parent), 2.0),
        (replace(first, executable=slow, root=slow.parent.parent), 0.1),
    ):
        with pytest.raises(ToolchainUnavailable):
            ToolchainDoctor(timeout_seconds=timeout).doctor(replace(declaration, requirements=(requirement,)))


def test_verify_rejects_symlink_replacement_and_forbidden_workspace(tmp_path):
    from execution.toolchain import ToolchainDoctor, ToolchainUnavailable

    declaration = _declaration(tmp_path)
    grant = ToolchainDoctor().doctor(declaration)
    python = next(item for item in grant.executables if item.name == "python")
    replacement = tmp_path / "replacement-python"
    replacement.write_bytes(python.host_realpath.read_bytes())
    replacement.chmod(0o755)
    python.host_realpath.unlink()
    python.host_realpath.symlink_to(replacement)

    with pytest.raises(ToolchainUnavailable):
        ToolchainDoctor().verify(grant)

    clean_grant = ToolchainDoctor().doctor(_declaration(tmp_path / "clean"))
    with pytest.raises(ToolchainUnavailable):
        ToolchainDoctor().verify(clean_grant, workspace_roots=(tmp_path / "clean",))


def test_doctor_bounds_probe_output_and_kills_group_immediately(tmp_path):
    from time import monotonic, sleep

    from execution.toolchain import (
        ToolchainDeclaration,
        ToolchainDoctor,
        ToolchainUnavailable,
        ToolRequirement,
    )

    root = tmp_path / "overflow"
    executable = root / "bin" / "python"
    executable.parent.mkdir(parents=True)
    executable.write_text(
        "#!/bin/sh\ni=0\nwhile [ \"$i\" -lt 1000 ]; do\n  printf 'x'\n  i=$((i + 1))\ndone\n/bin/sleep 30\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)
    declaration = ToolchainDeclaration(
        toolchain_version="mise-test-1",
        requirements=(
            ToolRequirement(
                name="python",
                executable=executable,
                root=root,
                declared_version="3.13.18",
            ),
        ),
    )

    started = monotonic()
    with pytest.raises(ToolchainUnavailable) as raised:
        ToolchainDoctor(timeout_seconds=5.0, max_output_bytes=64).doctor(declaration)
    elapsed = monotonic() - started
    sleep(0.1)

    assert raised.value.code == "toolchain_unavailable"
    assert elapsed < 2.0, f"输出超限后仍等待了 {elapsed:.2f}s"


@pytest.mark.parametrize(
    "output,accepted",
    [
        ("cat (GNU coreutils) 9.9", True),
        ("cat (GNU coreutils) 9.90", False),
        ("cat (GNU coreutils) 9.9.1", False),
        ("cat (GNU coreutils) 9.9beta", False),
        ("cat (GNU coreutils) 9.9 9.9", False),
        ("cat (GNU coreutils) 9.9.1 9.9", False),
        ("unknown 9.9", False),
    ],
)
def test_gnu_coreutils_exact_version(tmp_path, output, accepted):
    from execution.toolchain import ToolchainDeclaration, ToolchainDoctor, ToolchainUnavailable, ToolRequirement

    executable = _tool_script(tmp_path, "cat", output)
    declaration = ToolchainDeclaration("test", (ToolRequirement("cat", executable, tmp_path, "9.9"),))
    if accepted:
        assert ToolchainDoctor().doctor(declaration).declared["cat"] == "9.9"
    else:
        with pytest.raises(ToolchainUnavailable):
            ToolchainDoctor().doctor(declaration)
