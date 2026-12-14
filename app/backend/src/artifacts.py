"""Artifact 路径归属、内容摘要与安全解析。"""

from __future__ import annotations

import hashlib
import mimetypes
import os
import re
import stat
from collections.abc import Iterable
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, BinaryIO

from errors import WorkbenchError

_SENSITIVE_NAMES = (
    ".env",
    ".git-credentials",
    ".netrc",
    ".npmrc",
    ".pypirc",
    "auth.json",
    "credentials.json",
    "providers.yaml",
    "providers.yml",
    "secrets.json",
    "secrets.json.bak",
    "id_rsa",
    "id_ed25519",
)
_SENSITIVE_DIRS = (".aws", ".git", ".gnupg", ".octop", ".ssh")
_SENSITIVE_SUFFIXES = (".key", ".pem", ".p12", ".pfx")
_SENSITIVE_PREFIXES = ("providers.yaml.import-", "providers.yml.import-")


def _relative_parts(raw: str) -> tuple[str, ...]:
    text = str(raw).strip().replace("\\", "/")
    windows = PureWindowsPath(text)
    if text.startswith("/") or windows.is_absolute() or windows.drive or windows.root:
        raise WorkbenchError("artifact_forbidden", "Artifact 路径越界", 403)
    parts = tuple(part for part in PurePosixPath(text).parts if part not in ("", "."))
    if not parts or any(part == ".." for part in parts):
        raise WorkbenchError("artifact_forbidden", "Artifact 路径越界", 403)
    return parts


def _is_sensitive(parts: tuple[str, ...]) -> bool:
    if any(part.lower() in _SENSITIVE_DIRS for part in parts):
        return True
    name = parts[-1].lower()
    return (
        name in _SENSITIVE_NAMES
        or name.startswith((".env.", *_SENSITIVE_PREFIXES))
        or name.endswith(_SENSITIVE_SUFFIXES)
    )


def _spool_file(parts: tuple[str, ...]) -> bool:
    return (
        len(parts) == 3
        and parts[0] == "execution_spool"
        and re.fullmatch(r"[0-9a-f]{64}", parts[1]) is not None
        and re.fullmatch(r"[0-9a-f]{32}", parts[2]) is not None
    )


def _managed_spool(path: Path, data_dir: Path) -> bool:
    # Workspace 可能包含 Host 数据目录；只保留三种运行 Home 的直属受管布局。
    if not path.is_relative_to(data_dir):
        return False
    parts = path.relative_to(data_dir).parts
    match parts[:-3]:
        case ("experts", _) | ("workspaces", _, "runtime") | ("workspaces", _, "runtime", "participants", _):
            return _spool_file(parts[-3:])
        case _:
            return False


def _classify(raw: str, workspace: Path, agent_home: Path) -> tuple[str, tuple[str, ...]] | None:
    text = str(raw).strip()
    if not text:
        return None
    is_absolute = os.path.isabs(text) or PureWindowsPath(text).is_absolute()
    if is_absolute:
        resolved = Path(text).expanduser().resolve()
        for root_kind, root in (("workspace", workspace), ("agent_home", agent_home)):
            try:
                relative = resolved.relative_to(root.resolve())
            except ValueError:
                continue
            parts = tuple(part for part in relative.parts if part not in ("", "."))
            return (root_kind, parts) if parts else None
        return None
    try:
        parts = _relative_parts(text)
    except WorkbenchError:
        return None
    return "workspace", parts


def build_artifact_events(
    workspace: str | Path,
    agent_home: str | Path,
    changes: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    """把 Octop 真实文件变更转成 Artifact 事件；删除与敏感路径不产生产物。"""
    workspace_path = Path(workspace).expanduser().resolve()
    agent_home_path = Path(agent_home).expanduser().resolve()
    events: list[dict[str, Any]] = []
    seen: set[tuple[str, tuple[str, ...]]] = set()
    for change in changes:
        after = change.get("after")
        if after is None:
            continue
        raw_path = change.get("path")
        if not isinstance(raw_path, str):
            continue
        classified = _classify(raw_path, workspace_path, agent_home_path)
        if classified is None:
            continue
        root_kind, parts = classified
        candidate = (agent_home_path if root_kind == "agent_home" else workspace_path).joinpath(*parts)
        if candidate.is_relative_to(agent_home_path) and _spool_file(candidate.relative_to(agent_home_path).parts):
            continue
        if _is_sensitive(parts) or (root_kind, parts) in seen:
            continue
        seen.add((root_kind, parts))
        content = str(after)
        data = content.encode("utf-8")
        relative_path = PurePosixPath(*parts).as_posix()
        name = PurePosixPath(relative_path).name
        events.append(
            {
                "type": "artifact",
                "name": name,
                "root_kind": root_kind,
                "relative_path": relative_path,
                "content_type": mimetypes.guess_type(name)[0] or "application/octet-stream",
                "size": len(data),
                "content_hash": hashlib.sha256(data).hexdigest(),
            }
        )
    return events


def artifact_root(store, record) -> Path:
    """按 Run 持久归属解析 Artifact 根；不读取当前选中 Workspace/Expert。"""
    run = store.get_run(record.run_id)
    if (record.root_kind or "agent_home") == "workspace":
        if not run.workspace_id:
            raise WorkbenchError("artifact_forbidden", "Artifact 缺少 Workspace 归属", 409)
        return Path(store.get_workspace(run.workspace_id).root_path)
    if not run.runtime_id:
        raise WorkbenchError("artifact_forbidden", "Artifact 所属 Run 缺少运行身份", 409)
    identity = store.get_runtime_identity(
        run.runtime_id,
        scope_kind=run.scope_kind,
        scope_id=run.scope_id,
        workspace_id=run.workspace_id,
    )
    return Path(identity.agent_home)


def _resolve_artifact(store, record) -> tuple[Path, os.stat_result]:
    if record.root_kind == "execution_spool":
        raise WorkbenchError("artifact_forbidden", "受管输出不能按普通路径读取", 403)
    parts = _relative_parts(record.relative_path)
    if _is_sensitive(parts):
        raise WorkbenchError("artifact_forbidden", "Artifact 不可读取", 403)
    root = artifact_root(store, record).expanduser()
    if not root.is_dir():
        raise WorkbenchError("artifact_not_found", "Artifact 归属目录不存在", 404)
    candidate = root.joinpath(*parts)
    current = candidate
    root_resolved = root.resolve()
    while current != root and current != current.parent:
        if current.is_symlink():
            raise WorkbenchError("artifact_forbidden", "Artifact 符号链接不可读取", 403)
        current = current.parent
    try:
        expected = candidate.lstat()
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root_resolved)
    except FileNotFoundError as exc:
        raise WorkbenchError("artifact_not_found", "Artifact 文件不存在", 404) from exc
    except (OSError, ValueError) as exc:
        raise WorkbenchError("artifact_forbidden", "Artifact 路径越界", 403) from exc
    if _managed_spool(resolved, store.data_dir.resolve()):
        raise WorkbenchError("artifact_forbidden", "受管输出不能按普通路径读取", 403)
    if not stat.S_ISREG(expected.st_mode) or expected.st_nlink != 1 or not expected.st_ino:
        raise WorkbenchError("artifact_forbidden", "Artifact 文件身份不可验证", 403)
    return resolved, expected


def resolve_artifact_path(store, record) -> Path:
    """仅用于路径检查。下载必须走 open_artifact，不能事后重新按路径打开。"""
    return _resolve_artifact(store, record)[0]


def open_artifact(store, record) -> tuple[BinaryIO, os.stat_result]:
    """返回唯一已核对的普通文件描述符；响应结束（含取消）时由传输层关闭。"""
    path, expected = _resolve_artifact(store, record)
    # Windows 没有 O_NOFOLLOW；同样要求打开前后目录项与描述符是同一单链接常规文件。
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
        try:
            opened = os.fstat(fd)
            for info in (opened, path.lstat()):
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_nlink != 1
                    or not os.path.samestat(expected, info)
                    or info.st_ctime_ns != expected.st_ctime_ns
                ):
                    raise PermissionError("Artifact 文件身份发生变化")
            return os.fdopen(fd, "rb"), opened
        except BaseException:
            os.close(fd)
            raise
    except OSError as exc:
        raise WorkbenchError("artifact_forbidden", "Artifact 文件身份不可验证", 403) from exc
