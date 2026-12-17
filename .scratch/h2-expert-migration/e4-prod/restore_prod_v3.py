#!/usr/bin/env python3
"""把真实副本的 0017 v3 恢复到独立目录，并处理 4 个 Workspace 的路径重定位。"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path("/home/system/DSHProjet/syncore-ylx")
BASE = ROOT / ".e2e-data/prod-migration-copy"
SOURCE = BASE / "source"
SOURCE_WORKSPACES = BASE / "workspaces"
RESTORE = BASE / "restore"
PROD = Path.home() / ".syncore-ylx"
sys.path.insert(0, str(ROOT / "app" / "backend" / "src"))

from backup import restore_backup  # noqa: E402


def _copy_tree(source: Path, target: Path) -> None:
    if target.exists():
        raise RuntimeError(f"target already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, target)
    os.chmod(target, 0o700)


def _map_path(raw: str, *, source_data: Path, restore_data: Path, workspace_map: dict[str, Path]) -> tuple[str, Path]:
    old = Path(str(raw)).expanduser().resolve()
    try:
        relative = old.relative_to(source_data.resolve())
        target = restore_data / relative
        return str(target), target
    except ValueError:
        pass
    for workspace_id, source_root in workspace_map.items():
        try:
            relative = old.relative_to(source_root)
            target = restore_data / "workspaces" / workspace_id / relative
            return str(target), target
        except ValueError:
            continue
    raise RuntimeError(f"cannot safely relocate path outside copied roots: {old}")


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("usage: restore_prod_v3.py <backup-dir>")
    backup_dir = Path(sys.argv[1]).resolve()
    if RESTORE.exists():
        raise SystemExit("restore target must not exist")
    restored = restore_backup(backup_dir, target_dir=RESTORE)
    restored_db = RESTORE / "workbench.db"
    os.replace(restored.database_path, restored_db)
    os.chmod(restored_db, 0o600)

    with sqlite3.connect(SOURCE / "workbench.db") as source:
        workspaces = source.execute("SELECT id, root_path FROM workspaces ORDER BY created_at").fetchall()
        runtime_configs = source.execute(
            "SELECT id, workspace_id, runtime_home, legacy_agent_home FROM workspace_runtime_configs"
        ).fetchall()
        experts = source.execute(
            "SELECT id, source_workspace_id, agent_home, working_root FROM experts"
        ).fetchall()
        mappings = source.execute(
            "SELECT legacy_profile_id, legacy_agent_home FROM legacy_profile_expert_map"
        ).fetchall()
        profiles = source.execute("SELECT id, agent_home FROM agent_profiles ORDER BY created_at").fetchall()

    workspace_map = {str(row[0]): Path(str(row[1])).expanduser().resolve() for row in workspaces}
    restore_workspace_roots: dict[str, Path] = {}
    for workspace_id, source_root in workspace_map.items():
        target = RESTORE / "workspaces" / workspace_id
        if target.exists():
            raise RuntimeError(f"restore workspace already exists: {target}")
        if not source_root.is_dir() or source_root.is_symlink():
            raise RuntimeError(f"source workspace is not a safe directory: {source_root}")
        _copy_tree(source_root, target)
        restore_workspace_roots[workspace_id] = target

    home_paths: list[str] = (
        [row[2] for row in runtime_configs]
        + [row[3] for row in runtime_configs]
        + [row[2] for row in experts]
        + [row[3] for row in experts]
        + [row[1] for row in mappings]
        + [row[1] for row in profiles]
    )
    path_map: dict[str, str] = {}
    copied_homes: list[str] = []
    for raw in home_paths:
        if str(raw) in path_map:
            continue
        target_text, target = _map_path(
            str(raw), source_data=SOURCE, restore_data=RESTORE, workspace_map=workspace_map
        )
        path_map[str(raw)] = target_text
        if target.exists():
            continue
        source_path = Path(str(raw)).expanduser().resolve()
        if source_path.is_dir():
            _copy_tree(source_path, target)
            copied_homes.append(str(target))
        else:
            target.mkdir(parents=True, exist_ok=True)
            os.chmod(target, 0o700)

    with sqlite3.connect(restored_db) as connection:
        for workspace_id, source_root in workspace_map.items():
            connection.execute(
                "UPDATE workspaces SET root_path = ? WHERE id = ?",
                (str(restore_workspace_roots[workspace_id]), workspace_id),
            )
        for config_id, workspace_id, runtime_home, legacy_home in runtime_configs:
            connection.execute(
                "UPDATE workspace_runtime_configs SET runtime_home = ?, legacy_agent_home = ? WHERE id = ?",
                (path_map[runtime_home], path_map[legacy_home], config_id),
            )
        for expert_id, source_workspace_id, agent_home, _working_root in experts:
            target_working_root = restore_workspace_roots[str(source_workspace_id)]
            connection.execute(
                "UPDATE experts SET agent_home = ?, working_root = ? WHERE id = ?",
                (path_map[agent_home], str(target_working_root), expert_id),
            )
        for legacy_profile_id, legacy_home in mappings:
            connection.execute(
                "UPDATE legacy_profile_expert_map SET legacy_agent_home = ? WHERE legacy_profile_id = ?",
                (path_map[legacy_home], legacy_profile_id),
            )
        for profile_id, agent_home in profiles:
            connection.execute(
                "UPDATE agent_profiles SET agent_home = ? WHERE id = ?",
                (path_map[agent_home], profile_id),
            )
        connection.commit()

        forbidden = [
            (str(SOURCE.resolve()), "prefix"),
            (str(PROD), "prefix"),
            ("/home/system/syncore-workspace", "prefix"),
            ("/home/system/DSHProjet/home", "prefix"),
            ("/home/system/DSHProjet", "exact"),
        ]
        residual = []
        rewrite_candidates = []
        tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        for table in tables:
            for row in connection.execute(f'PRAGMA table_info("{table}")'):
                column = row[1]
                if str(row[2]).upper() not in {"TEXT", "VARCHAR", "CHAR", "CLOB"}:
                    continue
                for value, match in forbidden:
                    if match == "exact":
                        count = connection.execute(
                            f'SELECT COUNT(*) FROM "{table}" WHERE CAST("{column}" AS TEXT) = ?', (value,)
                        ).fetchone()[0]
                    else:
                        count = connection.execute(
                            f'SELECT COUNT(*) FROM "{table}" WHERE instr(CAST("{column}" AS TEXT), ?) > 0', (value,)
                        ).fetchone()[0]
                    if count:
                        residual.append({"table": table, "column": column, "value": value, "rows": count})
        revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        fk = connection.execute("PRAGMA foreign_key_check").fetchall()
        integrity = [row[0] for row in connection.execute("PRAGMA integrity_check").fetchall()]
        counts = {
            table: connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            for table in ("workspaces", "conversations", "messages", "runs", "artifacts", "experts")
        }

    if residual:
        raise RuntimeError(f"restored DB still contains forbidden paths: {residual}")
    payload = {
        "restore_data": str(RESTORE),
        "restore_database": str(restored_db),
        "backup_dir": str(backup_dir),
        "backup_id": restored.manifest["backup_id"],
        "revision": revision,
        "integrity_check": integrity,
        "foreign_key_violations": len(fk),
        "counts": counts,
        "workspace_roots": {key: str(value) for key, value in restore_workspace_roots.items()},
        "copied_homes": copied_homes,
        "forbidden_path_residual": residual,
    }
    (BASE / "restore-v3-result.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
