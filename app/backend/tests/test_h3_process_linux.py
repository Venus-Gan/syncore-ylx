from __future__ import annotations

import asyncio
import errno
import logging
import os
import shutil
import signal
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from test_h3_execution_bwrap import _request

from execution.bwrap import BwrapExecutionBackend, SandboxExecutionError
from execution.process import ProcessRef

pytestmark = pytest.mark.skipif(sys.platform != "linux" or not shutil.which("bwrap"), reason="需要 Linux bwrap")
PROC = Path(Path.cwd().anchor) / "proc"


async def test_started_identifies_the_isolated_launcher_and_releases_pidfd(tmp_path):
    backend = BwrapExecutionBackend()
    request = _request(tmp_path, command="printf ready; sleep 3")
    handle = await backend.start(request)
    try:
        events = handle.events()
        started = await anext(events)
        assert (await anext(events)).data == "ready"
        identity = started.identity
        assert identity.execution_id == request.execution_id
        assert identity.pgid == os.getpgid(identity.pid) == identity.pid
        assert identity.start_ticks == int((PROC / str(identity.pid) / "stat").read_text().split()[21])
        assert identity.boot_id == (PROC / "sys/kernel/random/boot_id").read_text().strip()
        try:
            fd = os.pidfd_open(identity.pid)
        except (AttributeError, OSError):
            assert not identity.pidfd_available
        else:
            os.close(fd)
            assert identity.pidfd_available
    finally:
        await backend.close()
    assert not (PROC / str(identity.pid)).exists()
    assert backend.active_execution_count == 0


async def test_abnormal_launcher_death_is_unknown_and_releases_host_descriptors(tmp_path, caplog, monkeypatch):
    def resources():
        targets = []
        for fd in (PROC / "self/fd").iterdir():
            try:
                target = os.readlink(fd)
            except FileNotFoundError:
                continue
            if target.startswith("pipe:") or "pidfd" in target:
                targets.append(target)
        return sorted(targets)

    logger = logging.getLogger("syncore.workbench.execution")
    monkeypatch.setattr(logger, "handlers", [caplog.handler])
    monkeypatch.setattr(logger, "propagate", False)
    caplog.set_level("INFO", logger=logger.name)
    backend = BwrapExecutionBackend()
    before = resources()
    request = _request(tmp_path, command="printf ready; sleep 5")
    handle = await backend.start(request)
    events = handle.events()
    launcher = (await anext(events)).identity.pid
    assert (await anext(events)).data == "ready"
    fd = os.pidfd_open(launcher)
    try:
        signal.pidfd_send_signal(fd, signal.SIGKILL)
    finally:
        os.close(fd)
    result = await asyncio.wait_for(handle.wait(), 2)
    assert resources() == before
    assert result.exit_code == -signal.SIGKILL
    assert result.unknown_side_effects
    assert [event.type async for event in events] == ["exited"]
    (record,) = [entry for entry in caplog.records if entry.name == "syncore.workbench.execution"]
    assert record.context["unknown_side_effects"] and record.context["policy_hash"] == request.policy_hash
    assert record.context["execution_id"] == request.execution_id and record.operation_id == request.operation_id
    assert "ready" not in caplog.text
    await backend.close()


async def test_host_close_waits_for_inflight_start_and_all_active_handles(tmp_path, monkeypatch):
    backend = BwrapExecutionBackend()
    request = _request(tmp_path, command="printf ready; sleep 5")
    first = await backend.start(request)
    launched, resume = asyncio.Event(), asyncio.Event()
    spawn = asyncio.create_subprocess_exec

    async def pause_after_launch(*args, **kwargs):
        process = await spawn(*args, **kwargs)
        launched.set()
        await resume.wait()
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", pause_after_launch)
    starting = asyncio.create_task(backend.start(replace(request, execution_id="another")))
    await launched.wait()
    closing = asyncio.create_task(backend.close())
    repeated = asyncio.create_task(backend.close())
    resume.set()
    second = await starting
    try:
        await asyncio.wait_for(asyncio.gather(closing, repeated), 2)
        assert backend.active_execution_count == 0
        for handle in (first, second):
            result = await handle.wait()
            assert result.cancelled and await handle.cancel(grace_seconds=0) is result
            assert [event.type async for event in handle.events()].count("exited") == 1
        with pytest.raises(RuntimeError, match="closed"):
            await backend.start(request)
    finally:
        await backend.close()


@pytest.mark.parametrize("repeat", [False, True])
async def test_cancelled_start_cannot_leave_an_unregistered_launcher(tmp_path, monkeypatch, repeat):
    backend = BwrapExecutionBackend()
    launched, resume = asyncio.Event(), asyncio.Event()
    spawn = asyncio.create_subprocess_exec
    process = None

    async def pause_after_launch(*args, **kwargs):
        nonlocal process
        process = await spawn(*args, **kwargs)
        launched.set()
        await resume.wait()
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", pause_after_launch)
    starting = asyncio.create_task(backend.start(_request(tmp_path, command="sleep 3")))
    await launched.wait()
    fd = os.pidfd_open(process.pid)
    try:
        starting.cancel()
        if repeat:
            # 排到首次取消处理之后；第二次取消不应传给在途 spawn。
            asyncio.get_running_loop().call_soon(starting.cancel)
            closing = asyncio.create_task(backend.close())
            asyncio.get_running_loop().call_soon(resume.set)
        else:
            resume.set()
        with pytest.raises(asyncio.CancelledError):
            await starting
        if repeat:
            await asyncio.wait_for(closing, 2)
        else:
            await backend.close()
        assert process.returncode is not None and backend.active_execution_count == 0
        assert not (PROC / str(process.pid)).exists()
    finally:
        if process.returncode is None:
            signal.pidfd_send_signal(fd, signal.SIGKILL)
            await process.wait()
        os.close(fd)


async def test_without_pidfd_rejects_before_launch(tmp_path, monkeypatch):
    def unavailable(pid):
        raise OSError("pidfd unavailable")

    async def forbidden(*args, **kwargs):
        pytest.fail("缺少安全信号能力时不应启动沙箱")

    monkeypatch.setattr(os, "pidfd_open", unavailable, raising=False)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden)
    with pytest.raises(SandboxExecutionError) as caught:
        await BwrapExecutionBackend().start(_request(tmp_path))
    assert caught.value.code == "sandbox_unavailable"


@pytest.mark.parametrize("fault", ["invalid_pgrp", "unreadable"])
async def test_invalid_probe_releases_pidfd_and_rejects_before_launch(tmp_path, monkeypatch, fault):
    stat = PROC / str(os.getpid()) / "stat"
    read_bytes = Path.read_bytes

    def faulty_stat(path):
        if path != stat:
            return read_bytes(path)
        if fault == "unreadable":
            raise PermissionError("proc stat unavailable")
        comm, rest = read_bytes(path).rsplit(b")", 1)
        fields = rest.split()
        fields[2] = b"0"
        return comm + b") " + b" ".join(fields)

    async def forbidden(*args, **kwargs):
        pytest.fail("无法确认进程身份时不应启动沙箱")

    monkeypatch.setattr(Path, "read_bytes", faulty_stat)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden)
    backend = BwrapExecutionBackend()
    request = _request(tmp_path)
    before = len(os.listdir(PROC / "self/fd"))
    try:
        assert ProcessRef.supported() is False
        with pytest.raises(SandboxExecutionError) as caught:
            await backend.start(request)
        assert caught.value.code == "sandbox_unavailable"
    finally:
        await backend.close()
        assert backend.active_execution_count == 0
        assert len(os.listdir(PROC / "self/fd")) == before


def _children(pid):
    return [int(value) for value in (PROC / f"{pid}/task/{pid}/children").read_text().split()]


@pytest.mark.parametrize("fault", ["start_ticks", "pgid", "boot_id", "permission", "lost_pidfd"])
async def test_failed_identity_or_signal_is_bounded_unknown_without_replay(tmp_path, monkeypatch, fault):
    backend = BwrapExecutionBackend()
    request = _request(tmp_path, command="echo once >> starts; printf ready; exec sleep 5")
    process = None
    spawn = asyncio.create_subprocess_exec

    async def capture(*args, **kwargs):
        nonlocal process
        process = await spawn(*args, **kwargs)
        if fault == "lost_pidfd":
            open_fd = os.pidfd_open

            def unavailable(pid):
                if pid == process.pid:
                    raise OSError("launcher pidfd unavailable after spawn")
                return open_fd(pid)

            monkeypatch.setattr(os, "pidfd_open", unavailable)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", capture)
    handle = await backend.start(request)
    events = handle.events()
    launcher = (await anext(events)).identity.pid
    assert (await anext(events)).data == "ready"
    (init,) = _children(launcher)
    cleanup_fd = os.pidfd_open(init)
    send = signal.pidfd_send_signal
    read_bytes, read_text = Path.read_bytes, Path.read_text
    attempts = []

    def stat(path):
        data = read_bytes(path)
        if path == PROC / str(launcher) / "stat" and fault in {"start_ticks", "pgid"}:
            fields = data.split()
            index = 21 if fault == "start_ticks" else 4
            fields[index] = str(int(fields[index]) + 1).encode()
            return b" ".join(fields)
        return data

    def text(path, *args, **kwargs):
        if fault == "boot_id" and path == PROC / "sys/kernel/random/boot_id":
            return "different-boot"
        return read_text(path, *args, **kwargs)

    def denied(fd, sig, *args):
        attempts.append(sig)
        raise PermissionError("denied")

    try:
        monkeypatch.setattr(Path, "read_bytes", stat)
        monkeypatch.setattr(Path, "read_text", text)
        monkeypatch.setattr(signal, "pidfd_send_signal", denied)
        result = await asyncio.wait_for(handle.cancel(grace_seconds=0.01), 1.5)
        assert result.cancelled and result.unknown_side_effects and result.exit_code is None
        assert bool(attempts) is (fault == "permission")
        assert process.returncode is None  # 未向无法复核的裸 PID 发信号。
        assert await handle.wait() is result
        assert backend.active_execution_count == 0
        assert [event.type async for event in events] == ["exited"]
        assert (request.scope.working_root / "starts").read_text().splitlines() == ["once"]
    finally:
        try:
            send(cleanup_fd, signal.SIGKILL)
        finally:
            os.close(cleanup_fd)
        await asyncio.wait_for(process.wait(), 2)
        await backend.close()


async def test_older_pidfd_kernel_uses_verified_children_for_term(tmp_path, monkeypatch):
    backend = BwrapExecutionBackend()
    handle = await backend.start(_request(tmp_path, command="printf ready; exec sleep 3"))
    events = handle.events()
    await anext(events)
    assert (await anext(events)).data == "ready"
    send = signal.pidfd_send_signal
    signals = []

    def old_kernel(fd, sig, info, flags):
        if flags:
            raise OSError(errno.EINVAL, "unsupported group flag")
        signals.append(sig)
        send(fd, sig, info, flags)

    monkeypatch.setattr(signal, "pidfd_send_signal", old_kernel)
    await backend.close()
    assert signals == [signal.SIGTERM]
    result = await handle.wait()
    assert result.cancelled and not result.unknown_side_effects


_TREE = """
import os, signal
signal.signal(signal.SIGTERM, lambda *_: os.write(1, b'term'))
if not os.fork():
    os.setsid()
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if not os.fork():
        os.write(1, b'ready')
while True:
    signal.pause()
"""


async def test_launcher_killed_during_cancel_grace_is_unknown(tmp_path):
    backend = BwrapExecutionBackend()
    handle = await backend.start(_request(tmp_path, command=("/usr/bin/python3", "-c", _TREE)))
    events = handle.events()
    launcher = (await anext(events)).identity.pid
    fd = os.pidfd_open(launcher)
    try:
        assert (await anext(events)).data == "ready"
        cancelling = asyncio.create_task(handle.cancel(grace_seconds=3.0))
        assert (await asyncio.wait_for(anext(events), 1)).data == "term"
        signal.pidfd_send_signal(fd, signal.SIGKILL)
        result = await asyncio.wait_for(cancelling, 2)
        assert result.cancelled and not result.timed_out and result.exit_code is None
        assert result.unknown_side_effects
        assert await handle.wait() is result
    finally:
        os.close(fd)
        await backend.close()


@pytest.mark.parametrize("action", ["cancel", "timeout", "close"])
async def test_namespace_shutdown_drains_term_and_reaps_detached_grandchild(tmp_path, action):
    backend = BwrapExecutionBackend()
    request = _request(tmp_path, command=("/usr/bin/python3", "-c", _TREE))
    if action == "timeout":
        policy = replace(request.policy, limits=replace(request.policy.limits, wall_seconds=0.5))
        request = replace(request, scope=replace(request.scope, policy=policy))
    handle = await backend.start(request)
    try:
        events = handle.events()
        launcher = (await anext(events)).identity.pid
        assert (await anext(events)).data == "ready"
        (init,) = _children(launcher)
        (leader,) = _children(init)
        (detached,) = _children(leader)
        (grandchild,) = _children(detached)
        assert os.getpgid(leader) == init != os.getpgid(detached)
        if action == "close":
            await asyncio.gather(backend.close(), backend.close())
        elif action == "cancel":
            a, b = await asyncio.gather(handle.cancel(grace_seconds=0.1), handle.cancel(grace_seconds=0.2))
            assert a is b
        result = await asyncio.wait_for(handle.wait(), 2)
        assert result.timed_out is (action == "timeout")
        assert result.cancelled is (action != "timeout")
        assert result.stdout_preview == "readyterm"
        assert result.unknown_side_effects  # 忽略 TERM，必须强杀，无法确认副作用。
        assert [event.type async for event in events].count("exited") == 1
        assert backend.active_execution_count == 0
        for pid in (launcher, init, leader, detached, grandchild):
            assert not (PROC / str(pid)).exists()
    finally:
        await backend.close()
