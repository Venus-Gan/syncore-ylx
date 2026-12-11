"""H2 runtime Home 的受控路径派生、目录权限与迁移 journal。"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

try:  # pragma: no cover - Windows 走线程锁；测试与真实发布 Linux 走 flock。
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

JOURNAL_DIR = ".h2-runtime-migration"
JOURNAL_NAME = "journal.json"
JOURNAL_VERSION = 1
_SAFE_COMPONENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_JOURNAL_THREAD_LOCK = threading.Lock()
_QUARANTINE_NAME = re.compile(r"^\.deleting-[A-Za-z0-9][A-Za-z0-9_-]{0,127}-[0-9a-f]{32}$")


def pending_runtime_quarantines(data_dir: Path, *, kind: str) -> Iterator[Path]:
    """返回上次删除提交后仍未清理的受控隔离目录；目录本身就是恢复证据。"""

    root = Path(data_dir).resolve()
    if kind == "expert":
        candidates = root.glob("experts/.deleting-*")
    elif kind == "workspace_expert":
        candidates = root.glob("workspaces/*/runtime/participants/.deleting-*")
    else:
        raise ValueError(f"未知 quarantine 类型: {kind}")
    for candidate in candidates:
        if not _QUARANTINE_NAME.fullmatch(candidate.name):
            continue
        ensure_private_dir_within(candidate, root, create=False)
        yield candidate


class RuntimeHomeError(ValueError):
    """受控运行 Home 的稳定失败；code 供调用方分支，reason 只作展示。"""

    def __init__(self, reason: str, *, code: str = "runtime_home_invalid"):
        self.code = code
        self.reason = reason
        super().__init__(f"runtime_home_invalid: {reason}")


def require_component(value: str, label: str) -> str:
    if not _SAFE_COMPONENT.fullmatch(value):
        raise RuntimeHomeError(f"{label} 不是安全的单一路径组件")
    return value


def ensure_private_dir(path: Path) -> Path:
    if path.is_symlink():
        raise RuntimeHomeError("目录不能是符号链接")
    if path.exists() and not path.is_dir():
        raise RuntimeHomeError("路径不是目录")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.is_dir():
        raise RuntimeHomeError("路径不是目录")
    os.chmod(path, 0o700)
    return path


def ensure_private_dir_within(path: Path, data_root: Path, *, create: bool = True) -> Path:
    """逐级校验 data_root -> path 的祖先，拒绝 symlink/逃逸；创建后再次 resolve。"""
    root = Path(data_root).expanduser().resolve()
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        relative = candidate.relative_to(root)
    except ValueError as exc:
        raise RuntimeHomeError("路径超出应用数据根") from exc
    if any(part == ".." for part in relative.parts):
        raise RuntimeHomeError("路径包含父级跳转")
    current = root
    for part in relative.parts:
        if part in ("", "."):
            continue
        current = current / part
        if current.is_symlink():
            raise RuntimeHomeError("路径祖先包含符号链接")
        if current.exists():
            if not current.is_dir():
                raise RuntimeHomeError("路径祖先不是目录")
            continue
        if not create:
            raise RuntimeHomeError("路径不存在")
        try:
            current.mkdir(mode=0o700)
        except FileExistsError:
            # 并发建目录时另一个线程可能已创建；symlink 仍需失败关闭。
            if current.is_symlink() or not current.is_dir():
                raise RuntimeHomeError("路径祖先不是目录") from None
    resolved = candidate.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise RuntimeHomeError("路径解析后超出应用数据根") from exc
    if not candidate.is_dir():
        raise RuntimeHomeError("路径不是目录")
    os.chmod(candidate, 0o700)
    return candidate


def workspace_runtime_home(data_dir: Path, workspace_id: str) -> Path:
    return Path(data_dir).resolve() / "workspaces" / require_component(workspace_id, "workspace_id") / "runtime"


def expert_runtime_home(data_dir: Path, expert_id: str) -> Path:
    return Path(data_dir).resolve() / "experts" / require_component(expert_id, "expert_id")


def workspace_expert_runtime_home(data_dir: Path, workspace_id: str, workspace_expert_id: str) -> Path:
    return (
        Path(data_dir).resolve()
        / "workspaces"
        / require_component(workspace_id, "workspace_id")
        / "runtime"
        / "participants"
        / require_component(workspace_expert_id, "workspace_expert_id")
    )


def journal_path(data_dir: Path) -> Path:
    root = Path(data_dir).resolve()
    directory = ensure_private_dir_within(root / JOURNAL_DIR, root, create=True)
    path = directory / JOURNAL_NAME
    if path.is_symlink():
        raise RuntimeHomeError("迁移 journal 不能是符号链接")
    return path


@contextlib.contextmanager
def journal_lock(data_dir: Path) -> Iterator[None]:
    root = Path(data_dir).resolve()
    directory = ensure_private_dir_within(root / JOURNAL_DIR, root, create=True)
    lock_path = directory / ".journal.lock"
    if lock_path.is_symlink():
        raise RuntimeHomeError("迁移 journal 锁不能是符号链接")
    with _JOURNAL_THREAD_LOCK, lock_path.open("a+", encoding="utf-8") as handle:
        os.chmod(lock_path, 0o600)
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def load_journal(data_dir: Path) -> tuple[Path, dict[str, Any]]:
    path = journal_path(data_dir)
    if not path.exists():
        return path, {"version": JOURNAL_VERSION, "targets": {}}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeHomeError(f"迁移 journal 无法读取: {exc}") from exc
    if payload.get("version") != JOURNAL_VERSION or not isinstance(payload.get("targets"), dict):
        raise RuntimeHomeError("迁移 journal 版本或结构不受支持")
    return path, payload


def write_journal(path: Path, payload: dict[str, Any], data_root: Path) -> None:
    ensure_private_dir_within(path.parent, data_root, create=True)
    if path.is_symlink():
        raise RuntimeHomeError("迁移 journal 不能是符号链接")
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def register_new_runtime_home(
    data_dir: Path,
    *,
    kind: str,
    owner_id: str,
    runtime_id: str,
    source_home: Path,
) -> Path:
    """为启动后新建的 Workspace 建立空 Home 并写入受控 journal，避免下次启动误判。"""
    if kind == "workspace":
        target = workspace_runtime_home(data_dir, owner_id)
    elif kind == "expert":
        target = expert_runtime_home(data_dir, owner_id)
    else:
        raise RuntimeHomeError("未知 runtime Home 类型")
    root = Path(data_dir).resolve()
    key = f"{kind}-{owner_id}"
    try:
        with journal_lock(root):
            path, journal = load_journal(root)
            targets = journal.get("targets", {})
            if key in targets:
                raise RuntimeHomeError("该运行作用域已登记迁移 journal")
            if target.exists() or target.is_symlink():
                raise RuntimeHomeError("新运行 Home 已存在")
            ensure_private_dir_within(target, root, create=True)
            try:
                targets[key] = {
                    "key": key,
                    "kind": kind,
                    "owner_id": owner_id,
                    "runtime_id": runtime_id,
                    "legacy_runtime_id": runtime_id,
                    "source_home": str(source_home),
                    "target_home": str(target),
                    "origin": "created",
                    "files": {},
                    "databases": {},
                    "completed_at": datetime.now(UTC).isoformat(),
                }
                journal["targets"] = targets
                journal["updated_at"] = datetime.now(UTC).isoformat()
                write_journal(path, journal, root)
            except Exception:
                shutil.rmtree(target, ignore_errors=True)
                if kind == "workspace":
                    with contextlib.suppress(OSError):
                        target.parent.rmdir()
                raise
    except RuntimeHomeError:
        raise
    except OSError as exc:
        raise RuntimeHomeError(f"新运行 Home 注册失败: {exc}") from exc
    return target
