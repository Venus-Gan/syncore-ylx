#!/usr/bin/env python3
"""冻结的遗留导入器：只支持 0001_initial 的旧工作台数据。

它直接读写旧 `agent_profiles` 与 `agents/<profile-id>`，不是 H2 之后的 Expert 导入器；
09 决定删除或重写前保持行为不变。"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "apps" / "web" / "backend"
sys.path.insert(0, str(BACKEND / "src"))

from migrations_runner import run_migrations  # noqa: E402


def _private(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def _fail(message: str) -> None:
    raise SystemExit(message)


def _copy_database(source: Path, target: Path) -> None:
    with sqlite3.connect(source) as src, sqlite3.connect(target) as dst:
        src.backup(dst)


def _copy_tree(source: Path, target: Path) -> bool:
    if not source.exists():
        return False
    shutil.copytree(source, target, dirs_exist_ok=True)
    return True


def migrate(source: Path, target: Path, workspace_root: Path, dry_run: bool = False) -> dict:
    source = source.expanduser().resolve()
    target = target.expanduser().resolve()
    workspace_root = workspace_root.expanduser().resolve()
    source_db = source / "workbench.db"
    if not source_db.is_file():
        _fail(f"旧数据源缺少 workbench.db：{source}")
    if target == source:
        _fail("目标目录不能与旧数据源相同")
    if target.exists() and any(target.iterdir()):
        _fail(f"目标目录非空，拒绝覆盖：{target}")

    with sqlite3.connect(source_db) as connection:
        legacy_profiles = connection.execute(
            "SELECT id, workspace FROM agent_profiles ORDER BY created_at"
        ).fetchall()
        revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()
    if not legacy_profiles:
        _fail(f"旧数据库中没有任何 agent_profiles 记录：{source_db}")
    if revision and revision[0] != "0001_initial":
        _fail(f"仅支持从 0001_initial 迁移，当前版本：{revision[0]}")

    plan = {
        "source": str(source),
        "target": str(target),
        "workspace_root": str(workspace_root),
        # 保留旧 manifest 字段名，避免冻结脚本输出格式变化。
        "profiles": len(legacy_profiles),
        "status": "dry-run" if dry_run else "migrated",
    }
    if dry_run:
        return plan

    _private(target)
    target_db = target / "workbench.db"
    _copy_database(source_db, target_db)
    os.chmod(target_db, 0o600)
    run_migrations(f"sqlite:///{target_db.as_posix()}")

    copied_workspaces: dict[str, str] = {}
    warnings: list[str] = []
    with sqlite3.connect(target_db) as connection:
        workspaces = connection.execute("SELECT id, root_path FROM workspaces ORDER BY created_at").fetchall()
        multiple = len(workspaces) > 1
        for workspace_id, old_root in workspaces:
            old_path = Path(old_root)
            if multiple:
                slug = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in old_path.name)
                destination = workspace_root / f"{slug or 'workspace'}-{workspace_id[:8]}"
            else:
                destination = workspace_root
            if not _copy_tree(old_path, destination):
                warnings.append(f"旧 Workspace 不存在，未复制文件：{old_path}")
            copied_workspaces[workspace_id] = str(destination.resolve())
            connection.execute(
                "UPDATE workspaces SET root_path = ?, updated_at = ? WHERE id = ?",
                (str(destination.resolve()), datetime.now(UTC).isoformat(), workspace_id),
            )

        legacy_profile_rows = connection.execute(
            "SELECT id, workspace_id FROM agent_profiles ORDER BY created_at"
        ).fetchall()
        for legacy_profile_id, workspace_id in legacy_profile_rows:
            old_root = next((Path(root) for wid, root in workspaces if wid == workspace_id), None)
            agent_home = _private(target / "agents" / legacy_profile_id)
            if old_root is not None:
                _copy_tree(old_root, agent_home)
            connection.execute(
                "UPDATE agent_profiles SET agent_home = ? WHERE id = ?",
                (str(agent_home.resolve()), legacy_profile_id),
            )
        connection.commit()

    manifest = {
        **plan,
        "migrated_at": datetime.now(UTC).isoformat(),
        "workspaces": copied_workspaces,
        "warnings": warnings,
    }
    (target / "migration-legacy.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="显式迁移 syncore-ylx 开发期工作台数据")
    parser.add_argument("--source", required=True, type=Path, help="旧数据目录，例如 <repo>/.var/agent")
    parser.add_argument("--target", type=Path, default=Path.home() / ".syncore-ylx", help="目标数据根")
    parser.add_argument(
        "--workspace-root",
        type=Path,
        default=Path.home() / "syncore-workspace",
        help="迁移后用户 Workspace 根目录",
    )
    parser.add_argument("--dry-run", action="store_true", help="只检查并输出计划，不写入目标")
    args = parser.parse_args()
    result = migrate(args.source, args.target, args.workspace_root, args.dry_run)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
