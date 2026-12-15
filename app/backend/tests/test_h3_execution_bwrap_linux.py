from __future__ import annotations

import asyncio
import ipaddress
import platform
import shutil
import subprocess
from dataclasses import replace

import httpx
import pytest
from test_h3_execution_bwrap import _request

from execution.bwrap import BwrapExecutionBackend, SandboxExecutionError

pytestmark = pytest.mark.skipif(
    platform.system() != "Linux" or shutil.which("bwrap") is None,
    reason="需要 Linux bwrap",
)


async def test_bwrap_preserves_absolute_cwd_and_confines_writes(tmp_path):
    request = _request(tmp_path)
    nested = request.scope.working_root / "nested"
    nested.mkdir()
    outside = tmp_path / "host-outside"
    request = replace(
        request,
        cwd=str(nested),
        command=(
            "/bin/sh",
            "-c",
            f"printf data > result && pwd && ! touch /etc/h3-forbidden && ! touch {outside}",
        ),
    )
    backend = BwrapExecutionBackend()
    handle = await backend.start(request)
    result = await handle.wait()
    await backend.close()

    assert result.exit_code == 0, result.stderr_preview
    assert result.stdout_preview.strip() == str(nested)
    assert (nested / "result").read_text(encoding="utf-8") == "data"
    assert not outside.exists()


async def test_bwrap_private_home_and_tmpdir_are_writable(tmp_path):
    request = _request(
        tmp_path,
        command=(
            "/bin/sh",
            "-c",
            'printf home > "$HOME/home-write" && printf tmp > "$TMPDIR/tmp-write" '
            '&& test "$(cat "$HOME/home-write")" = home '
            '&& test "$(cat "$TMPDIR/tmp-write")" = tmp',
        ),
    )
    backend = BwrapExecutionBackend()
    handle = await backend.start(request)
    result = await handle.wait()
    await backend.close()

    assert result.exit_code == 0, result.stderr_preview


async def test_bwrap_network_namespace_contains_only_loopback(tmp_path):
    request = _request(tmp_path, command=("cat", "/proc/net/dev"))
    backend = BwrapExecutionBackend()
    handle = await backend.start(request)
    result = await handle.wait()
    await backend.close()

    assert result.exit_code == 0
    interfaces = {line.split(":", 1)[0].strip() for line in result.stdout_preview.splitlines() if ":" in line}
    assert interfaces == {"lo"}


def _init_git_repository(root) -> None:
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "H3 Test"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "h3@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(root), "add", "tracked.txt"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "initial"], check=True)


async def test_bwrap_git_reads_succeed_and_git_directory_is_read_only(tmp_path):
    request = _request(
        tmp_path,
        command=(
            "/bin/sh",
            "-c",
            "git status --short && git diff && git log -1 --oneline && ! touch .git/h3-forbidden",
        ),
    )
    root = request.scope.working_root
    (root / "tracked.txt").write_text("initial", encoding="utf-8")
    _init_git_repository(root)
    (root / "tracked.txt").write_text("changed", encoding="utf-8")

    backend = BwrapExecutionBackend()
    handle = await backend.start(request)
    result = await handle.wait()
    await backend.close()

    assert result.exit_code == 0, result.stderr_preview
    assert " M tracked.txt" in result.stdout_preview
    assert "initial" in result.stdout_preview
    assert not (root / ".git" / "h3-forbidden").exists()


@pytest.mark.parametrize(
    "policy_override",
    [
        {"network": "enabled"},
        {"mode": "danger_full_access"},
    ],
)
async def test_bwrap_rejects_unsupported_escalation_before_launch(tmp_path, monkeypatch, policy_override):
    request = _request(tmp_path)
    scope = replace(request.scope, policy=replace(request.policy, **policy_override))
    request = replace(request, scope=scope)

    async def forbidden_launch(*args, **kwargs):
        raise AssertionError("策略拒绝前不得创建进程")

    monkeypatch.setattr("execution.bwrap.asyncio.create_subprocess_exec", forbidden_launch)
    with pytest.raises(SandboxExecutionError) as caught:
        await BwrapExecutionBackend().start(request)
    assert caught.value.code == "sandbox_unavailable"


async def test_bwrap_rejects_unrepresented_roots_before_launch(tmp_path, monkeypatch):
    request = _request(tmp_path)
    root = request.scope.working_root
    extra = tmp_path / "extra-root"
    extra.mkdir()
    policies = (
        replace(request.policy, readable_roots=(root, extra), writable_roots=(root, extra)),
        replace(request.policy, readable_roots=(root, extra), writable_roots=(root,)),
    )

    async def forbidden_launch(*args, **kwargs):
        raise AssertionError("未表示 roots 拒绝前不得创建进程")

    monkeypatch.setattr("execution.bwrap.asyncio.create_subprocess_exec", forbidden_launch)
    for policy in policies:
        scoped_request = replace(request, scope=replace(request.scope, policy=policy))
        with pytest.raises(SandboxExecutionError) as caught:
            await BwrapExecutionBackend().start(scoped_request)
        assert caught.value.code == "sandbox_unrepresentable"


async def test_bwrap_rejects_gitfile_and_sensitive_symlink(tmp_path):
    request = _request(tmp_path)
    root = request.scope.working_root
    (root / ".git").write_text("gitdir: ../actual-git-dir", encoding="utf-8")
    with pytest.raises(SandboxExecutionError, match="gitfile") as caught:
        await BwrapExecutionBackend().start(request)
    assert caught.value.code == "sandbox_unrepresentable"

    (root / ".git").unlink()
    (tmp_path / "secret-target").write_text("secret", encoding="utf-8")
    (root / ".env").symlink_to(tmp_path / "secret-target")
    with pytest.raises(SandboxExecutionError, match="symlink") as caught:
        await BwrapExecutionBackend().start(request)
    assert caught.value.code == "sandbox_unrepresentable"


async def test_bwrap_missing_or_broken_never_falls_back_to_host(tmp_path):
    sentinel = tmp_path / "host-sentinel"
    request = _request(
        tmp_path,
        command=("/bin/sh", "-c", f"touch {sentinel}"),
    )
    missing = tmp_path / "missing-bwrap"
    with pytest.raises(SandboxExecutionError) as caught:
        await BwrapExecutionBackend(executable=missing).start(request)
    assert caught.value.code == "sandbox_unavailable"
    assert not sentinel.exists()

    broken = tmp_path / "broken-bwrap"
    broken.write_text("#!/bin/sh\nexit 42\n", encoding="utf-8")
    broken.chmod(0o755)
    backend = BwrapExecutionBackend(executable=broken)
    handle = await backend.start(request)
    result = await handle.wait()
    await backend.close()
    assert result.exit_code == 42
    assert not sentinel.exists()


@pytest.mark.skipif(not shutil.which("curl") or not shutil.which("getent"), reason="需要 curl 和 getent")
async def test_bwrap_cannot_fetch_host_package_or_resolve_names(tmp_path):
    # 同一 hosts 查询在 Host 必须能返回回环地址，在隔离环境中不能读取 Host 记录。
    lookup = ["getent", "-s", "files", "hosts", "localhost"]
    addresses = (await asyncio.to_thread(subprocess.check_output, lookup, text=True)).splitlines()
    assert addresses and all(ipaddress.ip_address(line.split()[0]).is_loopback for line in addresses)
    requests = []

    async def serve(reader, writer):
        try:
            requests.append(await reader.readline())
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 7\r\nConnection: close\r\n\r\nfixture")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(serve, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        url = f"http://127.0.0.1:{port}/fixture.whl"
        async with httpx.AsyncClient(trust_env=False) as client:
            assert (await client.get(url)).content == b"fixture"
        request = _request(
            tmp_path,
            command=(
                "/bin/sh",
                "-c",
                f"curl -fsS --max-time 2 -o fixture.whl {url}; test $? -eq 7 || exit 1; "
                f"{' '.join(lookup)}; test $? -eq 2 || exit 2; "
                "test ! -e fixture.whl",
            ),
        )
        backend = BwrapExecutionBackend()
        try:
            result = await (await backend.start(request)).wait()
        finally:
            await backend.close()
        assert result.exit_code == 0, result.stderr_preview
        assert len(requests) == 1
