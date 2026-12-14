"""Linux Host 的 execution_spool；调用方负责授权，不把路径交给模型。"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import io
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from uuid import uuid4

from domain.execution import OutputPolicy


class ExecutionSpool:
    """一个 Attempt 的受管目录；业务 ID 不直接参与路径拼接。"""

    def __init__(self, root: Path, attempt_id: str) -> None:
        if root.anchor != "/" or ".." in root.parts or not root.name or not attempt_id.strip():
            raise ValueError("需要绝对受管目录和非空 Attempt ID")
        self.root = root
        self._attempt = hashlib.sha256(attempt_id.encode()).hexdigest()

    @contextmanager
    def _directory(self, *, create: bool = False, lock: bool = False) -> Iterator[int]:
        flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
        fd = os.open(self.root.anchor, flags)
        try:
            for part in self.root.parent.parts[1:]:
                child = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = child
            for part in (self.root.name, self._attempt):
                if create:
                    with suppress(FileExistsError):
                        os.mkdir(part, 0o700, dir_fd=fd)
                child = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = child
                info = os.fstat(fd)
                if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
                    raise PermissionError("spool 目录必须为 Host 私有")
            if lock:
                import fcntl

                # 跨 handle 和 backend 串行更新该 Attempt；关闭目录 fd 即解锁。
                fcntl.flock(fd, fcntl.LOCK_EX)
            yield fd
        finally:
            os.close(fd)

    @staticmethod
    def _check_id(artifact_id: str) -> None:
        if not isinstance(artifact_id, str) or not re.fullmatch(r"[0-9a-f]{32}", artifact_id):
            raise ValueError("无效的 spool ID")

    @staticmethod
    def _check_file(info: os.stat_result) -> None:
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600
        ):
            raise PermissionError("spool 必须为 Host 私有的常规文件")

    def read_page(self, artifact_id: str, *, offset: int, limit: int) -> bytes:
        if type(offset) is not int or not 0 <= offset < 2**63 or type(limit) is not int or not 1 <= limit <= 65536:
            raise ValueError("无效的 spool 分页范围")
        with self._open_read(artifact_id) as fd:
            return os.pread(fd, limit, offset)

    @contextmanager
    def _open_read(self, artifact_id: str) -> Iterator[int]:
        self._check_id(artifact_id)
        with self._directory() as directory:
            fd = os.open(artifact_id, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            try:
                before = os.fstat(fd)
                self._check_file(before)
                yield fd
                after = os.stat(artifact_id, dir_fd=directory, follow_symlinks=False)
                self._check_file(after)
                if not os.path.samestat(before, after) or before.st_ctime_ns != after.st_ctime_ns:
                    raise PermissionError("spool 文件已变更")
            finally:
                os.close(fd)

    def read_verified(
        self, artifact_id: str, *, size: int, sha256: str, offset: int = 0, limit: int | None = None
    ) -> bytes:
        """一次顺序读取同时校验全部存储字节并截取所需区间，不按路径二次打开。"""
        if (
            type(offset) is not int
            or not 0 <= offset <= size
            or (limit is not None and (type(limit) is not int or not 1 <= limit <= 65536))
        ):
            raise ValueError("无效的 spool 分页范围")
        end = size if limit is None else min(size, offset + limit)
        digest = hashlib.sha256()
        output = io.BytesIO()
        with self._open_read(artifact_id) as fd:
            if os.fstat(fd).st_size != size:
                raise PermissionError("spool 文件长度不符")
            pos = 0
            while pos < size:
                chunk = os.read(fd, min(size - pos, 65536))
                if not chunk:
                    raise PermissionError("spool 文件不完整")
                digest.update(chunk)
                if pos < end and pos + len(chunk) > offset:
                    output.write(chunk[max(0, offset - pos) : end - pos])
                pos += len(chunk)
        if digest.hexdigest() != sha256:
            raise PermissionError("spool 文件摘要不符")
        return output.getvalue()

    def delete(self, artifact_id: str) -> None:
        self._delete(artifact_id, expected=None)

    def delete_attempt(self) -> None:
        """删除该 Attempt 的全部受管文件；不存在或已清理视为成功。"""
        try:
            with self._directory() as directory, os.scandir(directory) as entries:
                names = [entry.name for entry in entries if re.fullmatch(r"[0-9a-f]{32}", entry.name) is not None]
        except FileNotFoundError:
            return
        for name in names:
            try:
                self.delete(name)
            except FileNotFoundError:
                continue
        try:
            os.rmdir(self.root / self._attempt)
        except FileNotFoundError:
            return
        except OSError as exc:
            if exc.errno != errno.ENOTEMPTY:
                raise

    def _delete(self, artifact_id: str, expected: os.stat_result | None) -> None:
        self._check_id(artifact_id)
        with self._directory(lock=True) as directory:
            info = os.stat(artifact_id, dir_fd=directory, follow_symlinks=False)
            self._check_file(info)
            if expected is not None and not os.path.samestat(info, expected):
                raise PermissionError("spool 文件已被替换")
            os.unlink(artifact_id, dir_fd=directory)


class SpoolStream:
    """每流最多一个在途写操作；只在事件循环确认写完后提交计数和摘要。"""

    def __init__(self, store: ExecutionSpool, policy: OutputPolicy) -> None:
        self._store = store
        self._policy = policy
        self._identity: os.stat_result | None = None
        self.artifact_id = uuid4().hex
        self.limit_reached = False
        self.error: str | None = None
        self.stored = 0
        self.digest = hashlib.sha256()

    def _append(self, chunk: bytes) -> int:
        with self._store._directory(create=True, lock=True) as directory:
            with os.scandir(directory) as entries:
                used = sum(entry.stat(follow_symlinks=False).st_size for entry in entries)
            chunk = chunk[: max(0, self._policy.spool_bytes_total_per_attempt - used)]
            if not chunk:
                return 0
            flags = os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
            if self._identity is None:
                flags |= os.O_CREAT | os.O_EXCL
            fd = os.open(self.artifact_id, flags, 0o600, dir_fd=directory)
            try:
                info = os.fstat(fd)
                self._store._check_file(info)
                if self._identity is not None and not os.path.samestat(info, self._identity):
                    raise PermissionError("spool 文件已被替换")
                self._identity = info
                pending = memoryview(chunk)
                while pending:
                    count = os.write(fd, pending)
                    if not count:
                        raise OSError(errno.EIO, "spool short write")
                    pending = pending[count:]
                return len(chunk)
            finally:
                os.close(fd)

    def _discard(self) -> bool:
        if self._identity is not None:
            try:
                self._store._delete(self.artifact_id, self._identity)
            except OSError:
                return False
        return True

    async def write(self, chunk: bytes) -> None:
        if self.limit_reached or self.error:
            return
        allowed = self._policy.spool_bytes_per_stream - self.stored
        loop = asyncio.get_running_loop()
        pending = loop.run_in_executor(None, self._append, chunk[:allowed])
        try:
            count = await asyncio.shield(pending)
        except asyncio.CancelledError:
            # S4 的 drain 期限已到；不能关闭别的线程仍在使用的 fd 或发布未完成文件。
            def discard_late_write(done: asyncio.Future) -> None:
                done.exception()
                loop.run_in_executor(None, self._discard)

            pending.add_done_callback(discard_late_write)
            self.error = "spool_incomplete"
            self.stored = 0
            self.digest = hashlib.sha256()
            raise
        except OSError as exc:
            self.error = "spool_no_space" if exc.errno == errno.ENOSPC else "spool_io_error"
            self.stored = 0
            self.digest = hashlib.sha256()
            if not await asyncio.to_thread(self._discard):
                self.error = "spool_cleanup_failed"
            return
        self.stored += count
        self.digest.update(chunk[:count])
        self.limit_reached = count < len(chunk)
