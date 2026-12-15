"""受控 Toolchain doctor；manifest 值对象由 domain.toolchain 所有。

阶段 A 只冻结工具链事实，不挂载工具链、不修改 ExecutionSnapshot，也不接
bwrap。manifest 只信任显式声明和逐项验证结果，不读取 PATH 或登录 profile。
"""

from __future__ import annotations

import hashlib
import os
import re
import selectors
import signal
import stat
import subprocess
import uuid
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from types import MappingProxyType

from domain.toolchain import (
    ToolchainExecutable,
    ToolchainGrant,
    ToolchainRoot,
    ToolchainUnavailable,
)

_SCHEMA_VERSION = 1
_TOOL_NAME_PATTERN = re.compile(r"[a-z0-9][a-z0-9._-]*")
_VERSION_TOKEN_PATTERN = re.compile(r"(?<![0-9A-Za-z._-])v?(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)(?![0-9A-Za-z._-])")
_SENSITIVE_DIRECTORIES = frozenset({".aws", ".config", ".octop", ".ssh", "SecretStore"})
_MAX_PROBE_OUTPUT_BYTES = 64 * 1024


def _absolute_path(value: Path, field: str) -> Path:
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(f"{field} 必须是 canonical 绝对路径")
    return path


def _non_empty(value: str, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\n" in value or "\r" in value:
        raise ValueError(f"{field} 必须是非空单行字符串")
    return value


@dataclass(frozen=True, slots=True)
class ToolRequirement:
    """Host 显式声明的单个工具；candidate 必须是已定位的实际版本路径。"""

    name: str
    executable: Path
    root: Path
    declared_version: str
    version_args: tuple[str, ...] = ("--version",)
    mount_path: Path | None = None
    root_mount_path: Path | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not _TOOL_NAME_PATTERN.fullmatch(self.name):
            raise ValueError("tool name 必须是小写工具名")
        object.__setattr__(self, "executable", _absolute_path(self.executable, "executable"))
        object.__setattr__(self, "root", _absolute_path(self.root, "root"))
        object.__setattr__(self, "mount_path", _absolute_path(self.mount_path or self.executable, "mount_path"))
        object.__setattr__(
            self, "root_mount_path", _absolute_path(self.root_mount_path or self.root, "root_mount_path")
        )
        _non_empty(self.declared_version, "declared_version")
        if (
            not isinstance(self.version_args, tuple)
            or not self.version_args
            or any(not isinstance(item, str) or not item for item in self.version_args)
        ):
            raise ValueError("version_args 必须是非空 argv tuple")


@dataclass(frozen=True, slots=True)
class ToolchainDeclaration:
    """一次 grant 生成请求的显式输入；空清单不会被解释为宿主默认工具链。"""

    toolchain_version: str
    requirements: tuple[ToolRequirement, ...]
    env: Mapping[str, str] = MappingProxyType({"LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"})

    def __post_init__(self) -> None:
        _non_empty(self.toolchain_version, "toolchain_version")
        if not isinstance(self.requirements, tuple) or not self.requirements:
            raise ValueError("requirements 必须是非空 tuple")
        names = [item.name for item in self.requirements]
        if len(names) != len(set(names)):
            raise ValueError("tool name 不能重复")
        object.__setattr__(self, "env", MappingProxyType(dict(self.env)))

    @classmethod
    def from_dict(cls, payload: Mapping[str, object]) -> ToolchainDeclaration:
        """从显式 Host manifest 读取声明；路径与版本仍由 doctor 验证。"""
        raw_requirements = payload.get("requirements", ())
        if not isinstance(raw_requirements, (list, tuple)) or any(
            not isinstance(item, Mapping) for item in raw_requirements
        ):
            raise ValueError("requirements 必须是 object 列表")
        requirements = tuple(
            ToolRequirement(
                name=str(item["name"]),
                executable=Path(str(item["executable"])),
                root=Path(str(item["root"])),
                declared_version=str(item["declared_version"]),
                version_args=tuple(str(arg) for arg in item.get("version_args", ("--version",))),
                mount_path=Path(str(item["mount_path"])) if item.get("mount_path") else None,
                root_mount_path=Path(str(item["root_mount_path"])) if item.get("root_mount_path") else None,
            )
            for item in raw_requirements
        )
        return cls(
            toolchain_version=str(payload["toolchain_version"]),
            requirements=requirements,
            env={str(key): str(value) for key, value in dict(payload.get("env") or {}).items()},
        )


class ToolchainDoctor:
    """通过显式路径、argv 和文件事实生成 grant；不读取 PATH 或登录环境。"""

    def __init__(self, *, timeout_seconds: float = 2.0, max_output_bytes: int = _MAX_PROBE_OUTPUT_BYTES) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds 必须为正数")
        if max_output_bytes <= 0:
            raise ValueError("max_output_bytes 必须为正数")
        self._timeout_seconds = timeout_seconds
        self._max_output_bytes = max_output_bytes

    def doctor(
        self,
        declaration: ToolchainDeclaration,
        *,
        workspace_roots: Sequence[Path] = (),
        writable_roots: Sequence[Path] = (),
        grant_id: str | None = None,
        created_at: str | None = None,
    ) -> ToolchainGrant:
        if os.name != "posix":
            raise ToolchainUnavailable("ToolchainDoctor 首发仅支持 POSIX")
        try:
            return self._doctor(
                declaration,
                workspace_roots=tuple(Path(item) for item in workspace_roots),
                writable_roots=tuple(Path(item) for item in writable_roots),
                grant_id=grant_id,
                created_at=created_at,
            )
        except ToolchainUnavailable:
            raise
        except (OSError, ValueError) as exc:
            raise ToolchainUnavailable("工具链无法冻结") from exc

    def _doctor(
        self,
        declaration: ToolchainDeclaration,
        *,
        workspace_roots: tuple[Path, ...],
        writable_roots: tuple[Path, ...],
        grant_id: str | None,
        created_at: str | None,
    ) -> ToolchainGrant:
        executables: list[ToolchainExecutable] = []
        roots: dict[Path, ToolchainRoot] = {}
        for requirement in declaration.requirements:
            root = self._inspect_root(
                requirement,
                workspace_roots=workspace_roots,
                writable_roots=writable_roots,
            )
            executable = self._inspect_executable(
                requirement,
                workspace_roots=workspace_roots,
                writable_roots=writable_roots,
            )
            if not executable.is_relative_to(root):
                raise ToolchainUnavailable(f"工具 {requirement.name} 不在声明的 root 内")
            prior = roots.get(requirement.root)
            if prior is not None and prior.mount_path != requirement.root_mount_path:
                raise ToolchainUnavailable("同一 toolchain root 不能映射到多个 mount path")
            roots[requirement.root] = ToolchainRoot(
                host_realpath=requirement.root,
                mount_path=requirement.root_mount_path or requirement.root,
            )
            before = _file_fingerprint(executable)
            version = self._probe_version(executable, requirement.version_args, name=requirement.name)
            if version != requirement.declared_version:
                raise ToolchainUnavailable(f"工具 {requirement.name} 版本不符")
            digest = self._hash_executable(executable)
            if _file_fingerprint(executable) != before:
                raise ToolchainUnavailable(f"工具 {requirement.name} 在探测期间被替换")
            executables.append(
                ToolchainExecutable(
                    name=requirement.name,
                    host_realpath=executable,
                    mount_path=requirement.mount_path or executable,
                    version=version,
                    sha256=digest,
                )
            )
        path: list[Path] = []
        for requirement in declaration.requirements:
            directory = (requirement.mount_path or requirement.executable).parent
            if directory not in path:
                path.append(directory)
        grant = ToolchainGrant.create(
            grant_id=grant_id or f"toolchain-{uuid.uuid4().hex}",
            created_at=created_at or datetime.now(UTC).isoformat(),
            toolchain_version=declaration.toolchain_version,
            declared={item.name: item.declared_version for item in declaration.requirements},
            executables=tuple(executables),
            roots=tuple(roots.values()),
            path=tuple(path),
            env=declaration.env,
        )
        self.verify(grant, workspace_roots=workspace_roots, writable_roots=writable_roots)
        return grant

    def verify(
        self,
        grant: ToolchainGrant,
        *,
        workspace_roots: Sequence[Path] = (),
        writable_roots: Sequence[Path] = (),
    ) -> None:
        """spawn 前可重复调用的失败关闭复核；不重新探测版本。"""
        if os.name != "posix":
            raise ToolchainUnavailable("ToolchainDoctor 首发仅支持 POSIX")
        try:
            self._verify(grant, workspace_roots=workspace_roots, writable_roots=writable_roots)
        except ToolchainUnavailable:
            raise
        except (OSError, ValueError) as exc:
            raise ToolchainUnavailable("工具链复核失败") from exc

    def _verify(
        self,
        grant: ToolchainGrant,
        *,
        workspace_roots: Sequence[Path] = (),
        writable_roots: Sequence[Path] = (),
    ) -> None:
        grant.verify_integrity()
        roots = {item.host_realpath: item for item in grant.roots}
        if len(roots) != len(grant.roots):
            raise ToolchainUnavailable("toolchain root 重复")
        normalized_workspace = tuple(Path(item) for item in workspace_roots)
        normalized_writable = tuple(Path(item) for item in writable_roots)
        for root in grant.roots:
            checked_root = self._inspect_directory(root.host_realpath)
            self._reject_workspace_or_writable(
                checked_root,
                workspace_roots=normalized_workspace,
                writable_roots=normalized_writable,
            )
        for executable in grant.executables:
            if not any(executable.host_realpath.is_relative_to(root.host_realpath) for root in grant.roots):
                raise ToolchainUnavailable(f"工具 {executable.name} 越出 toolchain roots")
            path = self._inspect_file(executable.host_realpath)
            self._reject_workspace_or_writable(
                path,
                workspace_roots=normalized_workspace,
                writable_roots=normalized_writable,
            )
            before = _file_fingerprint(path)
            digest = self._hash_executable(path)
            if _file_fingerprint(path) != before or digest != executable.sha256:
                raise ToolchainUnavailable(f"工具 {executable.name} 内容已变化")

    def _inspect_root(
        self,
        requirement: ToolRequirement,
        *,
        workspace_roots: tuple[Path, ...],
        writable_roots: tuple[Path, ...],
    ) -> Path:
        root = self._inspect_directory(requirement.root)
        self._reject_workspace_or_writable(root, workspace_roots=workspace_roots, writable_roots=writable_roots)
        mount = requirement.root_mount_path or requirement.root
        if not mount.is_absolute() or ".." in mount.parts:
            raise ToolchainUnavailable("root mount path 必须是绝对路径")
        return root

    def _inspect_executable(
        self,
        requirement: ToolRequirement,
        *,
        workspace_roots: tuple[Path, ...],
        writable_roots: tuple[Path, ...],
    ) -> Path:
        executable = self._inspect_file(requirement.executable)
        self._reject_workspace_or_writable(executable, workspace_roots=workspace_roots, writable_roots=writable_roots)
        mount = requirement.mount_path or requirement.executable
        if not mount.is_absolute() or ".." in mount.parts:
            raise ToolchainUnavailable("executable mount path 必须是绝对路径")
        return executable

    def _inspect_directory(self, path: Path) -> Path:
        resolved = self._canonical_path(path)
        if not stat.S_ISDIR(resolved.stat(follow_symlinks=False).st_mode):
            raise ToolchainUnavailable(f"工具链根不是目录: {path}")
        self._assert_trusted_path(resolved, require_directory=True)
        return resolved

    def _inspect_file(self, path: Path) -> Path:
        resolved = self._canonical_path(path)
        metadata = resolved.stat(follow_symlinks=False)
        if not stat.S_ISREG(metadata.st_mode):
            raise ToolchainUnavailable(f"工具不是普通文件: {path}")
        if not os.access(resolved, os.X_OK):
            raise ToolchainUnavailable(f"工具不可执行: {path}")
        self._assert_trusted_path(resolved, require_directory=False)
        return resolved

    def _canonical_path(self, path: Path) -> Path:
        candidate = _absolute_path(path, "tool path")
        if candidate == Path(candidate.anchor):
            raise ToolchainUnavailable("工具路径不能是文件系统根")
        current = Path(candidate.anchor)
        for part in candidate.parts[1:]:
            current = current / part
            if current.is_symlink():
                raise ToolchainUnavailable(f"工具路径不能穿过 symlink: {candidate}")
        if not candidate.exists():
            raise ToolchainUnavailable(f"工具路径不存在: {candidate}")
        canonical = candidate.resolve(strict=True)
        if canonical != candidate:
            raise ToolchainUnavailable(f"工具路径不是 canonical realpath: {candidate}")
        return canonical

    def _assert_trusted_path(self, path: Path, *, require_directory: bool) -> None:
        current = Path(path.anchor)
        for part in path.parts[1:]:
            current = current / part
            if current.name in _SENSITIVE_DIRECTORIES:
                raise ToolchainUnavailable(f"工具链不能位于敏感目录: {current}")
            metadata = current.stat(follow_symlinks=False)
            self._assert_trusted_metadata(metadata, current, is_directory=require_directory or current != path)

    def _assert_trusted_metadata(self, metadata: os.stat_result, path: Path, *, is_directory: bool) -> None:
        if metadata.st_uid not in {0, os.geteuid()}:
            raise ToolchainUnavailable(f"工具链父目录不属于可信 uid: {path}")
        mode = stat.S_IMODE(metadata.st_mode)
        # 仅放行 root/当前 uid 所有的 sticky 公共目录（如 /tmp）：其他用户不能
        # 改名或删除其中已有条目。非 sticky 的 world/group-writable 仍拒绝。
        sticky_public = bool(mode & stat.S_ISVTX) and metadata.st_uid in {0, os.geteuid()}
        if mode & stat.S_IWOTH and not sticky_public:
            raise ToolchainUnavailable(f"工具链父目录 world-writable: {path}")
        if mode & stat.S_IWGRP and metadata.st_gid != os.getegid() and not sticky_public:
            raise ToolchainUnavailable(f"工具链父目录不可信 group-writable: {path}")
        if not is_directory and metadata.st_mode & stat.S_IWOTH:
            raise ToolchainUnavailable(f"工具文件 world-writable: {path}")

    def _reject_workspace_or_writable(
        self,
        path: Path,
        *,
        workspace_roots: tuple[Path, ...],
        writable_roots: tuple[Path, ...],
    ) -> None:
        for forbidden in (*workspace_roots, *writable_roots):
            normalized = forbidden.resolve(strict=False)
            if path == normalized or path.is_relative_to(normalized):
                raise ToolchainUnavailable(f"工具链不能位于 workspace/writable root: {path}")

    def _probe_version(self, executable: Path, version_args: tuple[str, ...], *, name: str) -> str:
        environment = {
            "PATH": str(Path(executable).parent),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
        }
        try:
            process = subprocess.Popen(
                [str(executable), *version_args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd="/",
                env=environment,
                shell=False,
                start_new_session=True,
            )
        except OSError as exc:
            raise ToolchainUnavailable(f"工具 {name} 无法启动") from exc
        stdout = self._read_bounded_probe(process, name=name)
        if process.returncode != 0:
            raise ToolchainUnavailable(f"工具 {name} 版本探测失败")
        text = stdout.decode("utf-8", errors="replace").strip()
        if not text:
            raise ToolchainUnavailable(f"工具 {name} 没有版本输出")
        line = text.splitlines()[0]
        # GNU coreutils 输出独立的两段版本。整行匹配，不能把三段版本截成前缀。
        if "(GNU coreutils)" in line:
            match = re.fullmatch(rf"{re.escape(name)} \(GNU coreutils\) (\d+\.\d+(?:\.\d+)?)", line)
            if not match:
                raise ToolchainUnavailable(f"工具 {name} 版本输出不唯一")
            return match[1]
        versions = _VERSION_TOKEN_PATTERN.findall(line)
        if len(versions) != 1:
            raise ToolchainUnavailable(f"工具 {name} 版本输出不唯一")
        return versions[0]

    def _read_bounded_probe(self, process: subprocess.Popen[bytes], *, name: str) -> bytes:
        """按流有界读取；任一超限立即杀整个探测进程组并 drain。"""
        selector = selectors.DefaultSelector()
        buffers = {"stdout": bytearray(), "stderr": bytearray()}
        streams: dict[str, object] = {}
        deadline = monotonic() + self._timeout_seconds
        try:
            for label, stream in (("stdout", process.stdout), ("stderr", process.stderr)):
                if stream is None:
                    raise ToolchainUnavailable(f"工具 {name} 缺少探测管道")
                os.set_blocking(stream.fileno(), False)
                selector.register(stream, selectors.EVENT_READ, label)
                streams[label] = stream
            while selector.get_map():
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise ToolchainUnavailable(f"工具 {name} 版本探测超时")
                for key, _ in selector.select(remaining):
                    stream = key.fileobj
                    label = key.data
                    buffer = buffers[label]
                    room = self._max_output_bytes + 1 - len(buffer)
                    if room <= 0:
                        raise ToolchainUnavailable(f"工具 {name} 版本输出超过上限")
                    try:
                        chunk = os.read(stream.fileno(), min(8192, room))
                    except BlockingIOError:
                        continue
                    if not chunk:
                        selector.unregister(stream)
                        stream.close()
                        continue
                    buffer.extend(chunk)
                    if len(buffer) > self._max_output_bytes:
                        raise ToolchainUnavailable(f"工具 {name} 版本输出超过上限")
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise ToolchainUnavailable(f"工具 {name} 版本探测超时")
            try:
                process.wait(timeout=remaining)
            except subprocess.TimeoutExpired as exc:
                raise ToolchainUnavailable(f"工具 {name} 版本探测超时") from exc
        except ToolchainUnavailable:
            self._terminate_and_drain(process, selector, streams)
            raise
        except OSError as exc:
            self._terminate_and_drain(process, selector, streams)
            raise ToolchainUnavailable(f"工具 {name} 探测管道失败") from exc
        finally:
            selector.close()
            for stream in streams.values():
                stream.close()
        return bytes(buffers["stdout"])

    def _terminate_and_drain(
        self,
        process: subprocess.Popen[bytes],
        selector: selectors.BaseSelector,
        streams: dict[str, object],
    ) -> None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            with suppress(OSError):
                process.kill()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            with suppress(OSError):
                process.kill()
            with suppress(subprocess.TimeoutExpired):
                process.wait(timeout=1)
        deadline = monotonic() + 0.5
        while selector.get_map() and monotonic() < deadline:
            for key, _ in selector.select(max(0.0, deadline - monotonic())):
                stream = key.fileobj
                try:
                    chunk = os.read(stream.fileno(), 8192)
                except (BlockingIOError, OSError):
                    continue
                if chunk:
                    continue
                selector.unregister(stream)
                stream.close()

    def _hash_executable(self, executable: Path) -> str:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(executable, flags)
        try:
            before = _stat_fingerprint(os.fstat(descriptor))
            digest = hashlib.sha256()
            while chunk := os.read(descriptor, 64 * 1024):
                digest.update(chunk)
            if _stat_fingerprint(os.fstat(descriptor)) != before:
                raise ToolchainUnavailable(f"工具在读取期间变化: {executable}")
        finally:
            os.close(descriptor)
        if _file_fingerprint(executable) != before:
            raise ToolchainUnavailable(f"工具 realpath 在读取期间变化: {executable}")
        return digest.hexdigest()


def _stat_fingerprint(metadata: os.stat_result) -> tuple[int, int, int, int, int, int, int, int]:
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        metadata.st_uid,
        metadata.st_gid,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
    )


def _file_fingerprint(path: Path) -> tuple[int, int, int, int, int, int, int, int]:
    return _stat_fingerprint(path.lstat())
