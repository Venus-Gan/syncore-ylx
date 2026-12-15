"""Linux bwrap 的进程身份；领域事件只持有不可变快照。"""

from __future__ import annotations

import asyncio
import errno
import os
import signal
from contextlib import closing, suppress
from pathlib import Path

from domain.execution import ProcessIdentity

# Linux uapi/linux/pidfd.h，自 6.9 起可对固定身份所在的进程组发信号。
_PIDFD_SIGNAL_PROCESS_GROUP = 1 << 2


def _identity(execution_id: str, pid: int, has_pidfd: bool) -> ProcessIdentity:
    pgid = ticks = boot = None
    with suppress(OSError, ValueError, IndexError):
        # comm 可以包含空格或右括号；最后一个右括号之后才是字段 3。
        fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")", 1)[1].split()
        pgid, ticks = int(fields[2]), int(fields[19])
        boot = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip() or None
    return ProcessIdentity(execution_id, pid, pgid, ticks, boot, has_pidfd)


class ProcessRef:
    def __init__(self, execution_id: str, pid: int) -> None:
        self._fd: int | None = None
        if hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"):
            with suppress(OSError):
                self._fd = os.pidfd_open(pid)
        try:
            self.identity = _identity(execution_id, pid, self._fd is not None)
        except BaseException:
            self.close()
            raise

    @classmethod
    def supported(cls) -> bool:
        # 无 pidfd 时，复核与数字 PID 信号之间仍可能发生复用，故启动前拒绝。
        try:
            with closing(cls("probe", os.getpid())) as probe:
                return probe.identity.pidfd_available and probe.identity.boot_id is not None
        except (OSError, ValueError):
            return False

    def _check(self) -> None:
        i = self.identity
        if self._fd is None or not i.boot_id or i.start_ticks is None or i != _identity(i.execution_id, i.pid, True):
            raise ProcessLookupError("进程身份无法复核")

    def _children(self) -> list[int]:
        pid = self.identity.pid
        children = Path(f"/proc/{pid}/task/{pid}/children").read_text(encoding="ascii").split()
        self._check()
        return [int(child) for child in children]

    def _signal(self, sig: signal.Signals, *, group: bool = False) -> None:
        self._check()
        assert self._fd is not None
        signal.pidfd_send_signal(self._fd, sig, None, _PIDFD_SIGNAL_PROCESS_GROUP if group else 0)

    def _terminate_group(self) -> None:
        try:
            self._signal(signal.SIGTERM, group=True)
        except OSError as exc:
            if exc.errno != errno.EINVAL:
                raise
            # 旧内核不支持组信号，通知 init 的直接子进程；仍由 PID 1 回收整棵树。
            for pid in self._children():
                with closing(ProcessRef(self.identity.execution_id, pid)) as child:
                    if pid in self._children():
                        child._signal(signal.SIGTERM)

    async def stop(self, wait: asyncio.Task[int], grace_seconds: float) -> bool:
        """等待 bwrap 回收 PID 1；返回是否无法确认副作用。"""
        try:
            children = self._children()
            if not children:
                # 尚未启动 PID namespace，或 bwrap 已经回收了 init。
                self._signal(signal.SIGTERM)
                if not (await asyncio.wait({wait}, timeout=grace_seconds))[0]:
                    self._signal(signal.SIGKILL)
                return True
            with closing(ProcessRef(self.identity.execution_id, children[0])) as init:
                if self._children() != children or len(children) != 1:
                    raise ProcessLookupError("无法确认沙箱 init")
                if init.identity.pgid == init.identity.pid:
                    init._terminate_group()
                if (await asyncio.wait({wait}, timeout=grace_seconds))[0]:
                    return False
                # PID namespace 的 init 退出时内核同步收回全部后代，包括 setsid 后的进程。
                init._signal(signal.SIGKILL)
        except (OSError, ValueError):
            # 不能向失配的 PID/PGID 发信号。仅尝试仍可独立复核的 bwrap 启动器。
            with suppress(OSError):
                self._signal(signal.SIGKILL)
        return True

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
