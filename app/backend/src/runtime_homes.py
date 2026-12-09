"""H2 runtime Home 的受控路径派生与目录权限。"""

from __future__ import annotations

import os
import re
from pathlib import Path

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
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.is_dir():
        raise RuntimeHomeError("路径不是目录")
    os.chmod(path, 0o700)
    return path


def workspace_runtime_home(data_dir: Path, workspace_id: str) -> Path:
    return Path(data_dir).resolve() / "workspaces" / require_component(workspace_id, "workspace_id") / "runtime"


def expert_runtime_home(data_dir: Path, expert_id: str) -> Path:
    return Path(data_dir).resolve() / "experts" / require_component(expert_id, "expert_id")
