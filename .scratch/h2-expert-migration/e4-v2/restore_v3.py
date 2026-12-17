#!/usr/bin/env python3
"""把 0017 v3 快照恢复到独立目录并重定位 Workspace/Home 路径。"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path("/home/system/DSHProjet/syncore-ylx")
sys.path.insert(0, str(ROOT / "app" / "backend" / "src"))

from backup import restore_backup  # noqa: E402


def _copy_home(source: Path, target: Path) -> None:
    if target.exists():
        raise RuntimeError(f"target home already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, target)
    os.chmod(target, 0o700)


def main() -> int:
    if len(sys.argv) != 5:
        raise SystemExit("usage: restore_v3.py <source-data> <source-workspace> <backup-dir> <restore-data>")
    source_data = Path(sys.argv[1]).resolve()
    source_workspace = Path(sys.argv[2]).resolve()
    backup_dir = Path(sys.argv[3]).resolve()
    restore_data = Path(sys.argv[4]).resolve()
    if restore_data.exists():
        raise SystemExit("restore target must not exist")
    if not source_data.is_dir() or not source_workspace.is_dir() or not backup_dir.is_dir():
        raise SystemExit("source data/workspace or backup dir missing")
    restore_data.parent.mkdir(parents=True, exist_ok=True)
    restored = restore_backup(backup_dir, target_dir=restore_data)
    restored_db = restore_data / "workbench.db"
    os.replace(restored.database_path, restored_db)
    os.chmod(restored_db, 0o600)

    restore_workspace = restore_data / "workspace"
    shutil.copytree(source_workspace, restore_workspace)
    os.chmod(restore_workspace, 0o700)

    with sqlite3.connect(source_data / "workbench.db") as source:
        runtime_configs = source.execute(
            "SELECT id, runtime_home, legacy_agent_home FROM workspace_runtime_configs"
        ).fetchall()
        experts = source.execute("SELECT id, agent_home, working_root FROM experts").fetchall()
        mappings = source.execute(
            "SELECT legacy_profile_id, legacy_agent_home FROM legacy_profile_expert_map"
        ).fetchall()

    path_map: dict[str, str] = {}
    copied_homes: list[str] = []
    for raw_path in (
        [row[1] for row in runtime_configs]
        + [row[2] for row in runtime_configs]
        + [row[1] for row in experts]
        + [row[2] for row in experts]
        + [row[1] for row in mappings]
    ):
        old = Path(str(raw_path)).expanduser().resolve()
        try:
            relative = old.relative_to(source_data.resolve())
        except ValueError:
            path_map[str(raw_path)] = str(restore_workspace)
            continue
        target_home = restore_data / relative
        if not target_home.exists():
            if old.exists():
                _copy_home(old, target_home)
                copied_homes.append(str(target_home))
            else:
                target_home.mkdir(parents=True, exist_ok=True)
                os.chmod(target_home, 0o700)
        path_map[str(raw_path)] = str(target_home)

    with sqlite3.connect(restored_db) as connection:
        connection.execute("UPDATE workspaces SET root_path = ?", (str(restore_workspace),))
        for config_id, runtime_home, legacy_home in runtime_configs:
            connection.execute(
                "UPDATE workspace_runtime_configs SET runtime_home = ?, legacy_agent_home = ? WHERE id = ?",
                (path_map[runtime_home], path_map[legacy_home], config_id),
            )
        for expert_row_id, agent_home, working_root in experts:
            connection.execute(
                "UPDATE experts SET agent_home = ?, working_root = ? WHERE id = ?",
                (path_map[agent_home], str(restore_workspace), expert_row_id),
            )
        for legacy_profile_id, legacy_home in mappings:
            connection.execute(
                "UPDATE legacy_profile_expert_map SET legacy_agent_home = ? WHERE legacy_profile_id = ?",
                (path_map[legacy_home], legacy_profile_id),
            )
        connection.commit()

        # 显式要求：恢复副本 DB 不得再包含源数据根前缀；若有历史事件文本
        # 携带绝对路径，做逐列前缀替换后再断言。
        rewrites: list[dict[str, object]] = []
        source_prefix = str(source_data.resolve())
        restore_prefix = str(restore_data)
        for (table,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall():
            columns = [row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')]
            text_columns = [
                row[1]
                for row in connection.execute(f'PRAGMA table_info("{table}")')
                if str(row[2]).upper() in {"TEXT", "VARCHAR", "CHAR", "CLOB"}
            ]
            for column in text_columns:
                rows = connection.execute(
                    f'SELECT rowid FROM "{table}" WHERE instr(CAST("{column}" AS TEXT), ?) > 0',
                    (source_prefix,),
                ).fetchall()
                if rows:
                    connection.execute(
                        f'UPDATE "{table}" SET "{column}" = replace("{column}", ?, ?) WHERE instr(CAST("{column}" AS TEXT), ?) > 0',
                        (source_prefix, restore_prefix, source_prefix),
                    )
                    rewrites.append({"table": table, "column": column, "rows": len(rows)})
        connection.commit()

        residual = []
        for (table,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall():
            for row in connection.execute(f'PRAGMA table_info("{table}")'):
                column = row[1]
                if str(row[2]).upper() not in {"TEXT", "VARCHAR", "CHAR", "CLOB"}:
                    continue
                count = connection.execute(
                    f'SELECT COUNT(*) FROM "{table}" WHERE instr(CAST("{column}" AS TEXT), ?) > 0',
                    (source_prefix,),
                ).fetchone()[0]
                if count:
                    residual.append({"table": table, "column": column, "rows": count})
        revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        fk = connection.execute("PRAGMA foreign_key_check").fetchall()
        integrity = connection.execute("PRAGMA integrity_check").fetchall()

    if residual:
        raise RuntimeError(f"restored DB still contains source path: {residual}")
    payload = {
        "restore_data": str(restore_data),
        "restore_database": str(restored_db),
        "restore_workspace": str(restore_workspace),
        "backup_dir": str(backup_dir),
        "backup_id": restored.manifest["backup_id"],
        "revision": revision,
        "integrity_check": [r[0] for r in integrity],
        "foreign_key_violations": len(fk),
        "copied_homes": copied_homes,
        "path_text_rewrites": rewrites,
        "source_root_residual": residual,
        "history_counts": restored.history_counts,
    }
    (restore_data.parent / "restore-v3-result.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
