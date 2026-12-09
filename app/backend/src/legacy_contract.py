"""H2 出口的旧 Agent Home 清理。

只接受旧迁移记录登记、位于数据根 agents/<profile-id> 的精确 canonical
目录；路径异常、缺失、symlink 或删除失败都会保留其余目录并报错。清理清单写入
数据根的受控 manifest，契约迁移完成后仍可重试；用户 Workspace 目录永不触碰。
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.engine import Engine

CLEANUP_MANIFEST = ".h2-legacy-home-cleanup.json"


class LegacyHomeCleanupError(RuntimeError):
    """旧 Home 清理失败；调用方必须保留剩余目录并停止自动化流程。"""


def _manifest_path(data_root: Path) -> Path:
    return Path(data_root).resolve() / CLEANUP_MANIFEST


def _write_manifest(data_root: Path, homes: list[str]) -> None:
    path = _manifest_path(data_root)
    if not homes:
        path.unlink(missing_ok=True)
        return
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(
        json.dumps({"version": 1, "homes": sorted(set(homes))}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    os.chmod(path, 0o600)


def _validate_legacy_home(raw_home: str, data_root: Path) -> Path:
    if not raw_home or raw_home != raw_home.rstrip("/\\"):
        raise LegacyHomeCleanupError(f"旧 Home 含尾斜杠或为空: {raw_home!r}")
    if os.path.normpath(raw_home) != raw_home:
        raise LegacyHomeCleanupError(f"旧 Home 不是精确 canonical 路径: {raw_home!r}")
    candidate = Path(raw_home)
    if not candidate.is_absolute() or any(part in ("", ".", "..") for part in candidate.parts):
        raise LegacyHomeCleanupError(f"旧 Home 不是受控绝对路径: {raw_home!r}")
    root = data_root.resolve()
    try:
        relative = candidate.relative_to(root)
    except ValueError as exc:
        raise LegacyHomeCleanupError(f"旧 Home 超出数据根: {raw_home!r}") from exc
    if len(relative.parts) != 2 or relative.parts[0] != "agents" or not relative.parts[1]:
        raise LegacyHomeCleanupError(f"旧 Home 必须是 agents/<profile-id>: {raw_home!r}")
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise LegacyHomeCleanupError(f"旧 Home 路径包含 symlink: {raw_home!r}")
    if not candidate.is_dir():
        raise LegacyHomeCleanupError(f"旧 Home 缺失或不是目录: {raw_home!r}")
    resolved = candidate.resolve()
    if resolved != candidate:
        raise LegacyHomeCleanupError(f"旧 Home 不是精确 canonical 路径: {raw_home!r}")
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise LegacyHomeCleanupError(f"旧 Home 解析后超出数据根: {raw_home!r}") from exc
    return resolved


def collect_legacy_agent_homes(engine: Engine, data_dir: Path) -> list[str]:
    """从 0017 结构读取登记过的旧 Home，校验后写入待清理 manifest。"""
    data_root = Path(data_dir).expanduser().resolve()
    with engine.connect() as connection:
        tables = {
            str(row[0]) for row in connection.execute(sa.text("SELECT name FROM sqlite_master WHERE type = 'table'"))
        }
        homes: list[str] = []
        if "workspace_runtime_configs" in tables:
            columns = {
                str(row[1]) for row in connection.execute(sa.text("PRAGMA table_info(workspace_runtime_configs)"))
            }
            if "legacy_agent_home" in columns:
                homes.extend(
                    str(row[0])
                    for row in connection.execute(
                        sa.text(
                            "SELECT legacy_agent_home FROM workspace_runtime_configs "
                            "WHERE legacy_agent_home IS NOT NULL AND legacy_agent_home != ''"
                        )
                    )
                )
        if "legacy_profile_expert_map" in tables:
            homes.extend(
                str(row[0])
                for row in connection.execute(
                    sa.text(
                        "SELECT legacy_agent_home FROM legacy_profile_expert_map "
                        "WHERE legacy_agent_home IS NOT NULL AND legacy_agent_home != ''"
                    )
                )
            )
    unique = sorted(set(homes))
    for home in unique:
        _validate_legacy_home(home, data_root)
    _write_manifest(data_root, unique)
    return unique


def cleanup_pending_legacy_agent_homes(data_dir: Path) -> list[str]:
    """删除 manifest 中全部安全旧 Home；任一失败保留 manifest 并报错。"""
    data_root = Path(data_dir).expanduser().resolve()
    path = _manifest_path(data_root)
    if not path.is_file() or path.is_symlink():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LegacyHomeCleanupError(f"旧 Home 清理 manifest 无法读取: {exc}") from exc
    homes = payload.get("homes")
    if payload.get("version") != 1 or not isinstance(homes, list) or not all(isinstance(item, str) for item in homes):
        raise LegacyHomeCleanupError("旧 Home 清理 manifest 版本或结构不受支持")
    # 先整批校验，任一异常都不删除，避免路径异常时留下半批结果。
    resolved_homes = [(raw_home, _validate_legacy_home(raw_home, data_root)) for raw_home in homes]
    deleted: list[str] = []
    remaining = list(homes)
    for raw_home, resolved in resolved_homes:
        try:
            shutil.rmtree(resolved)
        except OSError as exc:
            _write_manifest(data_root, remaining)
            raise LegacyHomeCleanupError(f"旧 Home 删除失败，已保留其余目录: {raw_home}: {exc}") from exc
        deleted.append(str(resolved))
        remaining.remove(raw_home)
    _write_manifest(data_root, remaining)
    return deleted
