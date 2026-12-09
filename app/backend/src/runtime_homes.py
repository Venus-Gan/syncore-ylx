"""H2 runtime Home 的受控路径派生、目录权限与迁移 journal。"""

from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

JOURNAL_DIR = ".h2-runtime-migration"
JOURNAL_NAME = "journal.json"
JOURNAL_VERSION = 1
_SAFE_COMPONENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")


class RuntimeHomeError(ValueError):
    def __init__(self, reason: str):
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


def workspace_runtime_home(data_dir: Path, workspace_id: str) -> Path:
    return Path(data_dir).resolve() / "workspaces" / require_component(workspace_id, "workspace_id") / "runtime"


def expert_runtime_home(data_dir: Path, expert_id: str) -> Path:
    return Path(data_dir).resolve() / "experts" / require_component(expert_id, "expert_id")


def journal_path(data_dir: Path) -> Path:
    ensure_private_dir(Path(data_dir).resolve() / JOURNAL_DIR)
    return Path(data_dir).resolve() / JOURNAL_DIR / JOURNAL_NAME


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


def write_journal(path: Path, payload: dict[str, Any]) -> None:
    ensure_private_dir(path.parent)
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
    key = f"{kind}-{owner_id}"
    path, journal = load_journal(data_dir)
    targets = journal.get("targets", {})
    if key in targets:
        raise RuntimeHomeError("该运行作用域已登记迁移 journal")
    if target.exists() or target.is_symlink():
        raise RuntimeHomeError("新运行 Home 已存在")
    ensure_private_dir(target)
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
        write_journal(path, journal)
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return target
