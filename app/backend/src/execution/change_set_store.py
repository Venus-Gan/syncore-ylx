"""受管 change_set_patch 文件；dirfd + O_NOFOLLOW 的读取、分页与幂等删除。"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import stat
from pathlib import Path

_ID = re.compile(r"[0-9a-f]{32}\Z")
_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


class ChangeSetPatchRangeError(ValueError):
    """请求偏移或分页边界无效；由 Artifact adapter 映射为 416。"""


class ChangeSetPatchStore:
    """runtime_home/change_set_patch 下只允许 0700 owner 目录与 0600 单链接文件。"""

    def __init__(self, root: Path) -> None:
        if not root.is_absolute():
            raise ValueError("change_set_patch 根必须是绝对路径")
        self.root = root

    def _name(self, artifact_id: str) -> str:
        if not _ID.fullmatch(artifact_id):
            raise ValueError("无效的 change_set_patch ID")
        return f"{artifact_id}.patch"

    def _validate_ancestors(self) -> None:
        anchor = Path(self.root.anchor)
        current = anchor
        for part in self.root.parent.relative_to(anchor).parts:
            current = current / part
            try:
                fd = os.open(current, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW)
            except OSError as exc:
                raise PermissionError("ChangeSet patch 祖先目录不可信") from exc
            try:
                info = os.fstat(fd)
            finally:
                os.close(fd)
            if not stat.S_ISDIR(info.st_mode):
                raise PermissionError("ChangeSet patch 祖先不是目录")
            euid = os.geteuid() if hasattr(os, "geteuid") else info.st_uid
            if info.st_uid not in {euid, 0}:
                raise PermissionError("ChangeSet patch 祖先 owner 不符")
            mode = stat.S_IMODE(info.st_mode)
            if info.st_uid == 0 and mode & stat.S_ISVTX:
                continue
            if mode & 0o002:
                raise PermissionError("ChangeSet patch 祖先目录对所有人可写")
            if mode & 0o020 and info.st_gid != os.getgid():
                raise PermissionError("ChangeSet patch 祖先目录对异组可写")

    def _open_root(self, *, create: bool) -> int:
        self._validate_ancestors()
        parent = self.root.parent
        parent_fd = os.open(parent, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW)
        try:
            if create:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(self.root.name, 0o700, dir_fd=parent_fd)
            root_fd = os.open(self.root.name, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW, dir_fd=parent_fd)
        finally:
            os.close(parent_fd)
        try:
            info = os.fstat(root_fd)
            if not stat.S_ISDIR(info.st_mode):
                raise PermissionError("change_set_patch 根不是目录")
            if getattr(os, "geteuid", lambda: info.st_uid)() != info.st_uid:
                raise PermissionError("change_set_patch 根 owner 不符")
            if stat.S_IMODE(info.st_mode) != 0o700:
                raise PermissionError("change_set_patch 根权限不符")
            return root_fd
        except BaseException:
            os.close(root_fd)
            raise

    @staticmethod
    def _check_file(info: os.stat_result) -> None:
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600
            or getattr(os, "geteuid", lambda: info.st_uid)() != info.st_uid
        ):
            raise PermissionError("change_set_patch 文件身份不符")

    def write(self, artifact_id: str, content: bytes) -> tuple[int, str]:
        name = self._name(artifact_id)
        temporary = f".{artifact_id}.tmp"
        root_fd = self._open_root(create=True)
        try:
            fd = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW,
                0o600,
                dir_fd=root_fd,
            )
            try:
                offset = 0
                while offset < len(content):
                    written = os.write(fd, content[offset:])
                    if written <= 0:
                        raise OSError("change_set_patch 写入未前进")
                    offset += written
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(temporary, name, src_dir_fd=root_fd, dst_dir_fd=root_fd)
            opened = os.open(name, os.O_RDONLY | _O_NOFOLLOW, dir_fd=root_fd)
            try:
                info = os.fstat(opened)
                self._check_file(info)
                if info.st_size != len(content):
                    raise PermissionError("change_set_patch 写入长度不符")
            finally:
                os.close(opened)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temporary, dir_fd=root_fd)
            os.close(root_fd)
        return len(content), hashlib.sha256(content).hexdigest()

    def read_verified(
        self,
        artifact_id: str,
        *,
        size: int,
        sha256: str,
        offset: int = 0,
        limit: int | None = None,
    ) -> bytes:
        if offset < 0 or offset > size:
            raise ChangeSetPatchRangeError("change_set_patch offset 越界")
        if limit is not None and (limit < 1 or limit > 65536):
            raise ChangeSetPatchRangeError("change_set_patch limit 越界")
        name = self._name(artifact_id)
        root_fd = self._open_root(create=False)
        try:
            content = self._read_verified_fd(root_fd, name, size=size, sha256=sha256)
        finally:
            os.close(root_fd)
        if offset == size or limit is None:
            return content[offset:]
        return content[offset : offset + limit]

    @staticmethod
    def _read_verified_fd(root_fd: int, name: str, *, size: int, sha256: str) -> bytes:
        before = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
        ChangeSetPatchStore._check_file(before)
        if before.st_size != size:
            raise PermissionError("change_set_patch 长度不符")
        fd = os.open(name, os.O_RDONLY | _O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0), dir_fd=root_fd)
        try:
            opened = os.fstat(fd)
            after_open = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
            for info in (opened, after_open):
                ChangeSetPatchStore._check_file(info)
                if not os.path.samestat(before, info) or info.st_size != size:
                    raise PermissionError("change_set_patch 打开前身份变化")
            chunks: list[bytes] = []
            remaining = size + 1
            while remaining:
                chunk = os.read(fd, min(remaining, 65536))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            after_read = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
            if not os.path.samestat(before, after_read) or after_read.st_size != size:
                raise PermissionError("change_set_patch 读取后身份变化")
        finally:
            os.close(fd)
        content = b"".join(chunks)
        if len(content) != size or hashlib.sha256(content).hexdigest() != sha256:
            raise PermissionError("change_set_patch 摘要不符")
        return content

    def delete(self, artifact_id: str, *, size: int | None = None, sha256: str | None = None) -> None:
        name = self._name(artifact_id)
        try:
            root_fd = self._open_root(create=False)
        except FileNotFoundError:
            return
        try:
            try:
                info = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
            except FileNotFoundError:
                return
            self._check_file(info)
            if size is not None or sha256 is not None:
                if size is None or sha256 is None:
                    raise ValueError("change_set_patch 删除校验参数不完整")
                self._read_verified_fd(root_fd, name, size=size, sha256=sha256)
            after = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
            if (after.st_dev, after.st_ino) != (info.st_dev, info.st_ino):
                raise PermissionError("change_set_patch 删除前文件身份变化")
            self._check_file(after)
            os.unlink(name, dir_fd=root_fd)
        finally:
            os.close(root_fd)
