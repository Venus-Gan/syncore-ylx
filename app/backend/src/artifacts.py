"""Artifact 路径归属、内容摘要与安全解析。"""

from __future__ import annotations

import hashlib
import mimetypes
import os
from collections.abc import Iterable
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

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
        if root_kind == "agent_home" and "execution_spool" in parts:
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


def resolve_artifact_path(store, record) -> Path:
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
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root_resolved)
    except FileNotFoundError as exc:
        raise WorkbenchError("artifact_not_found", "Artifact 文件不存在", 404) from exc
    except (OSError, ValueError) as exc:
        raise WorkbenchError("artifact_forbidden", "Artifact 路径越界", 403) from exc
    # 普通 Workspace 允许同名目录，但不得从包含 Host Home 的工作区绕过受管读取。
    data_dir = store.data_dir.resolve()
    if resolved.is_relative_to(data_dir):
        relative = resolved.relative_to(data_dir).parts
        if relative and relative[0] in ("workspaces", "experts") and "execution_spool" in relative:
            raise WorkbenchError("artifact_forbidden", "受管输出不能按普通路径读取", 403)
    if not resolved.is_file():
        raise WorkbenchError("artifact_not_found", "Artifact 文件不存在", 404)
    return resolved
