"""受管 change_set_patch 文件；下载与删除只接受 32hex ID 和已核对内容。"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import stat
from pathlib import Path

_ID = re.compile(r"[0-9a-f]{32}\Z")


class ChangeSetPatchStore:
    """runtime_home 下的 0700 目录与 0600 patch 文件；不跟随 symlink。"""

    def __init__(self, root: Path) -> None:
        if not root.is_absolute() or root.is_symlink():
            raise ValueError("change_set_patch 根必须是绝对私有目录")
        self.root = root
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if root.is_symlink() or not root.is_dir():
            raise ValueError("change_set_patch 根不是目录")
        os.chmod(root, 0o700)

    def _path(self, artifact_id: str) -> Path:
        if not _ID.fullmatch(artifact_id):
            raise ValueError("无效的 change_set_patch ID")
        return self.root / f"{artifact_id}.patch"

    def write(self, artifact_id: str, content: bytes) -> tuple[int, str]:
        path = self._path(artifact_id)
        temporary = self.root / f".{artifact_id}.tmp"
        try:
            fd = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                0o600,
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
            os.replace(temporary, path)
            os.chmod(path, 0o600)
        finally:
            with contextlib.suppress(FileNotFoundError):
                temporary.unlink()
        return len(content), hashlib.sha256(content).hexdigest()

    def read_verified(self, artifact_id: str, *, size: int, sha256: str) -> bytes:
        path = self._path(artifact_id)
        try:
            fd = os.open(
                path,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
            )
        except OSError as exc:
            raise PermissionError("change_set_patch 不可读取") from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size != size:
                raise PermissionError("change_set_patch 身份或长度不符")
            chunks: list[bytes] = []
            remaining = size + 1
            while remaining:
                chunk = os.read(fd, min(remaining, 65536))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            content = b"".join(chunks)
        finally:
            os.close(fd)
        if len(content) != size or hashlib.sha256(content).hexdigest() != sha256:
            raise PermissionError("change_set_patch 摘要不符")
        return content

    def delete(self, artifact_id: str) -> None:
        try:
            self._path(artifact_id).unlink()
        except FileNotFoundError:
            return
