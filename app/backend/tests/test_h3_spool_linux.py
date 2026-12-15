from __future__ import annotations

import asyncio
import errno
import hashlib
import os
import shutil
import stat
import sys
import threading
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import assert_private_mode
from test_h3_execution_bwrap import _request

from domain.execution import OutputPolicy
from execution.bwrap import BwrapExecutionBackend, SandboxExecutionError
from execution.spool import ExecutionSpool

pytestmark = pytest.mark.skipif(sys.platform != "linux" or not shutil.which("bwrap"), reason="需要 Linux bwrap")


async def test_binary_streams_have_distinct_host_files_and_paged_reads(tmp_path):
    request = _request(tmp_path, command=r"printf '\377\000ABC'; printf '\001\002XYZ' >&2; exit 7")
    backend = BwrapExecutionBackend()
    result = await (await backend.start(request)).wait()
    await backend.close()
    assert result.exit_code == 7 and result.output_truncated
    assert result.stdout_omitted_bytes == 1 and result.stderr_omitted_bytes == 0
    root = request.scope.runtime_home / "execution_spool"
    store = ExecutionSpool(root, request.attempt_id)
    assert result.stdout_spool.artifact_id != result.stderr_spool.artifact_id
    for meta, raw in [(result.stdout_spool, b"\xff\0ABC"), (result.stderr_spool, b"\1\2XYZ")]:
        assert meta.observed_bytes == meta.stored_bytes == 5
        assert not meta.artifact_truncated and meta.sha256 == hashlib.sha256(raw).hexdigest()
        assert store.read_page(meta.artifact_id, offset=0, limit=3) == raw[:3]
        assert store.read_page(meta.artifact_id, offset=3, limit=3) == raw[3:]
        assert store.read_page(meta.artifact_id, offset=5, limit=3) == b""
        assert str(root) not in repr(result)


@pytest.mark.parametrize("delta", [-1, 0, 1])
async def test_real_dual_stream_quota_keeps_true_tail_and_exit(tmp_path, delta):
    quota = 8 * 1024 * 1024
    size = quota + delta
    request = _request(
        tmp_path,
        command=(
            f"head -c {size - 4} /dev/zero | tr '\\000' x; printf TAIL; "
            f"head -c {size - 4} /dev/zero | tr '\\000' y >&2; printf LAST >&2; exit 23"
        ),
    )
    root = tmp_path / "managed"
    backend = BwrapExecutionBackend(spool_root=root)
    handle = await backend.start(request)
    result = await handle.wait()
    await backend.close()
    assert result.exit_code == 23 and not result.output_limit_reached and not result.unknown_side_effects
    store = ExecutionSpool(root, request.attempt_id)
    assert result.output_truncated
    for meta, fill, tail, preview, omitted in (
        (result.stdout_spool, b"x", b"TAIL", result.stdout_preview, result.stdout_omitted_bytes),
        (result.stderr_spool, b"y", b"LAST", result.stderr_preview, result.stderr_omitted_bytes),
    ):
        expected = (fill * (size - 4) + tail)[:quota]
        assert meta.observed_bytes == size and meta.stored_bytes == min(size, quota)
        assert meta.artifact_truncated is (delta > 0)
        assert meta.sha256 == hashlib.sha256(expected).hexdigest()
        assert store.read_page(meta.artifact_id, offset=quota - 5, limit=9) == expected[quota - 5 :]
        assert preview.startswith(fill.decode()) and preview.endswith(tail.decode())
        assert len(preview.encode()) == 32768
        assert omitted == size - 32768 + len(b"...[truncated]...")
    assert sum([len(e.data.encode()) async for e in handle.events() if e.stream]) <= 2 * 65536


async def test_attempt_quota_is_shared_across_streams_and_concurrent_executions(tmp_path):
    policy = OutputPolicy(spool_bytes_per_stream=10, spool_bytes_total_per_attempt=11)
    request = _request(tmp_path, command="printf 12345678")

    async def execute(execution_id, **kwargs):
        backend = BwrapExecutionBackend(output_policy=policy)
        handle = await backend.start(replace(request, execution_id=execution_id, **kwargs))
        result = await handle.wait()
        await backend.close()
        assert result.exit_code == 0 and not result.output_limit_reached
        return result

    first = await execute("first")
    assert first.stdout_spool.stored_bytes == 8
    results = await asyncio.gather(execute("second"), execute("third", command="printf abcdefgh >&2"))
    assert sum(r.stdout_spool.stored_bytes + r.stderr_spool.stored_bytes for r in results) == 3
    assert all(r.output_truncated for r in results)
    fresh = await execute("fourth", attempt_id="new-attempt")
    assert fresh.stdout_spool.stored_bytes == 8


@pytest.mark.parametrize("failure", ["full", "zero", "create"])
async def test_spool_io_failure_is_explicit_discarded_and_drained(tmp_path, monkeypatch, failure):
    size = 2 * 1024 * 1024
    root = tmp_path / "managed"
    request = _request(tmp_path, command=f"head -c {size} /dev/zero; printf OK >&2; exit 13")
    original_write, original_open = os.write, os.open
    attempts = 0

    def faulty_open(path, flags, *args, **kwargs):
        nonlocal attempts
        if failure == "create" and flags & os.O_EXCL and not attempts:
            attempts += 1
            raise OSError(errno.EIO, "sensitive fault detail")
        return original_open(path, flags, *args, **kwargs)

    def faulty_write(fd, data):
        nonlocal attempts
        if failure != "create" and bytes(data[:1]) == b"\0":
            attempts += 1
            if attempts == 1:
                return original_write(fd, data[:3])
            if failure == "zero":
                return 0
            # 由内核返回真实 ENOSPC，不填满开发机磁盘。
            with (Path.cwd().parents[-1] / "dev" / "full").open("wb", buffering=0) as full:
                return original_write(full.fileno(), data)
        return original_write(fd, data)

    monkeypatch.setattr(os, "write", faulty_write)
    monkeypatch.setattr(os, "open", faulty_open)
    backend = BwrapExecutionBackend(spool_root=root, output_policy=OutputPolicy(on_spool_limit="terminate"))
    handle = await backend.start(request)
    result = await asyncio.wait_for(handle.wait(), 3)
    events = [event async for event in handle.events()]
    await backend.close()
    code = "spool_no_space" if failure == "full" else "spool_io_error"
    assert [e.data for e in events if e.type == "failed"] == [f"{code}:stdout"]
    assert events[-1].type == "exited" and events[-1].exit_code == result.exit_code == 13
    assert not (result.output_limit_reached or result.cancelled or result.timed_out or result.unknown_side_effects)
    assert result.stdout_spool.observed_bytes == size and result.stdout_spool.stored_bytes == 0
    assert result.stdout_spool.sha256 == hashlib.sha256(b"").hexdigest()
    assert result.stdout_spool.artifact_truncated and result.stdout_spool.artifact_id is None
    assert result.stderr_spool.stored_bytes == 2 and result.stderr_preview == "OK"
    assert attempts == (1 if failure == "create" else 2)
    assert [f.name for f in root.glob("*/*")] == [result.stderr_spool.artifact_id]


async def test_private_files_are_scoped_and_only_readable_in_bounded_pages(tmp_path):
    root = tmp_path / "managed"
    request = replace(_request(tmp_path), attempt_id="../../opaque")
    backend = BwrapExecutionBackend(spool_root=root)
    result = await (await backend.start(request)).wait()
    await backend.close()
    store = ExecutionSpool(root, request.attempt_id)
    key = result.stdout_spool.artifact_id
    (path,) = root.glob("*/*")
    assert_private_mode(root)
    assert_private_mode(path.parent)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert store.read_page(key, offset=0, limit=6) == b"hello"
    other = ExecutionSpool(root, "different")
    with pytest.raises(FileNotFoundError):
        other.read_page(key, offset=0, limit=1)
    with pytest.raises(FileNotFoundError):
        other.delete(key)
    for bad_key in ("..", "../" + key, str(path), key + "\0", ""):
        with pytest.raises(ValueError):
            store.read_page(bad_key, offset=0, limit=1)
        with pytest.raises(ValueError):
            store.delete(bad_key)
    for offset, limit in ((-1, 1), (True, 1), (0, False), (0, 0), (0, 65537), (2**64, 1)):
        with pytest.raises(ValueError):
            store.read_page(key, offset=offset, limit=limit)
    store.delete(key)
    assert not path.exists()


@pytest.mark.parametrize("target", ["file", "hardlink", "directory", "root"])
async def test_replaced_spool_path_is_not_read_or_deleted(tmp_path, target):
    request = _request(tmp_path)
    root = tmp_path / "managed"
    backend = BwrapExecutionBackend(spool_root=root)
    result = await (await backend.start(request)).wait()
    await backend.close()
    store = ExecutionSpool(root, request.attempt_id)
    key = result.stdout_spool.artifact_id
    (file,) = root.glob("*/*")
    path = {"directory": file.parent, "root": root}.get(target, file)
    outside = tmp_path / "outside"
    path.rename(outside)
    if target == "hardlink":
        path.hardlink_to(outside)
    else:
        path.symlink_to(outside)
    with pytest.raises(OSError):
        store.read_page(key, offset=0, limit=10)
    with pytest.raises(OSError):
        store.delete(key)
    assert outside.exists() and path.exists()


async def test_untrusted_or_mounted_spool_roots_rejected_before_spawn(tmp_path):
    request = _request(tmp_path, command="touch started")
    workspace = request.scope.working_root
    link = tmp_path / "redirect"
    link.symlink_to(workspace, target_is_directory=True)
    for root in (workspace / "spool", link / "spool", tmp_path / ".." / "spool", Path("relative")):
        backend = BwrapExecutionBackend(spool_root=root)
        with pytest.raises(SandboxExecutionError) as error:
            await backend.start(request)
        assert error.value.code == "sandbox_unrepresentable"
        await backend.close()
    assert not (workspace / "started").exists() and not (workspace / "spool").exists()


@pytest.mark.parametrize("cause", ["cancel", "timeout", "limit"])
async def test_termination_keeps_first_cause_when_term_handler_overflows(tmp_path, cause):
    script = """
import os, signal
signal.signal(signal.SIGTERM, lambda *_: os.write(1, b'term'))
os.write(1, b'ready')
while True:
    signal.pause()
"""
    request = _request(tmp_path, command=("/usr/bin/python3", "-c", script))
    if cause == "timeout":
        policy = replace(request.policy, limits=replace(request.policy.limits, wall_seconds=0.4))
        request = replace(request, scope=replace(request.scope, policy=policy))
    backend = BwrapExecutionBackend(
        output_policy=OutputPolicy(spool_bytes_per_stream=4 if cause == "limit" else 5, on_spool_limit="terminate")
    )
    handle = await backend.start(request)
    events = handle.events()
    assert (await anext(events)).type == "started" and (await anext(events)).data == "ready"
    if cause == "cancel":
        await handle.cancel(grace_seconds=0.1)
    result = await asyncio.wait_for(handle.wait(), 2)
    await backend.close()
    assert result.stdout_preview == "readyterm" and result.stdout_spool.artifact_truncated
    assert result.unknown_side_effects and result.exit_code is None
    assert result.timed_out is (cause == "timeout")
    assert result.cancelled is (cause != "timeout")
    assert result.output_limit_reached is (cause == "limit")
    assert [event.type async for event in events].count("exited") == 1


async def test_stalled_disk_does_not_publish_a_late_write_after_drain_deadline(tmp_path, monkeypatch):
    root = tmp_path / "managed"
    backend = BwrapExecutionBackend(spool_root=root)
    request = _request(tmp_path, command="printf stuck")
    write, unlink = os.write, os.unlink
    resume = threading.Event()
    discarded = threading.Event()

    def stalled_write(fd, data):
        if bytes(data) == b"stuck":
            assert resume.wait(4)
        return write(fd, data)

    def track_unlink(path, *args, **kwargs):
        unlink(path, *args, **kwargs)
        if kwargs.get("dir_fd") is not None:
            discarded.set()

    monkeypatch.setattr(os, "write", stalled_write)
    monkeypatch.setattr(os, "unlink", track_unlink)
    handle = await backend.start(request)
    try:
        result = await asyncio.wait_for(handle.wait(), 2)
        assert result.exit_code == 0 and result.unknown_side_effects
        assert result.stdout_spool.artifact_id is None and result.stdout_spool.artifact_truncated
        assert [e.data async for e in handle.events() if e.type == "failed"] == ["spool_incomplete:stdout"]
    finally:
        resume.set()
        await backend.close()
    assert await asyncio.to_thread(discarded.wait, 2)
    assert not list(root.glob("*/*"))


@pytest.mark.parametrize("delta", [-1, 0, 1])
async def test_real_pair_preview_matches_fake_at_total_boundary(tmp_path, delta):
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    stdout = "界" * 8
    stderr = "b" * (24 + delta)
    request = _request(tmp_path, command=f"printf '{stdout}'; printf '{stderr}' >&2")
    policy = OutputPolicy(preview_bytes_per_stream=48, preview_bytes_total=48)
    backend = BwrapExecutionBackend(output_policy=policy)
    handle = await backend.start(request)
    result = await handle.wait()
    await backend.close()
    fake = FakeExecutionBackend(FakeExecutionScenario(stdout=stdout, stderr=stderr, output_policy=policy))
    expected = await (await fake.start(request)).wait()
    assert len(result.stdout_preview.encode()) + len(result.stderr_preview.encode()) <= 48
    assert result.stdout_preview == expected.stdout_preview == stdout
    assert result.stderr_preview == expected.stderr_preview
    assert result.stderr_omitted_bytes == expected.stderr_omitted_bytes == (18 if delta == 1 else 0)
    assert result.output_truncated is expected.output_truncated is (delta == 1)
    assert [e.data async for e in handle.events() if e.type == "truncated"] == (["stderr"] if delta == 1 else [])
