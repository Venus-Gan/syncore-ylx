#!/usr/bin/env python3
"""H2 出口后的旧工作台导入守卫。

09 已删除 `agent_profiles`、旧映射与迁移期旧列。本脚本不再写入旧表，也不
提供自动导入：检测到旧库时明确失败，指引使用迁移前备份按 Runbook 恢复到
新目录后，由当前 Host 启动流程只执行受支持的升级。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNBOOK = "docs/runbooks/h2-expert-migration.md"


def _inspect(source: Path) -> dict:
    source_db = source / "workbench.db"
    if not source_db.is_file():
        return {"status": "source_missing", "source": str(source)}
    try:
        with sqlite3.connect(f"{source_db.resolve().as_uri()}?mode=ro", uri=True) as connection:
            tables = {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            revision = None
            if "alembic_version" in tables:
                row = connection.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
                revision = str(row[0]) if row and row[0] is not None else None
    except sqlite3.DatabaseError as exc:
        return {"status": "source_invalid", "source": str(source), "error": str(exc)}
    return {
        "status": "manual-restore-required",
        "source": str(source),
        "schema_version": revision,
        "has_legacy_agent_profiles": "agent_profiles" in tables,
        "guidance": (
            "09 已删除旧 Profile 表与运行目录；本脚本不再迁移或写入旧库。"
            f"请按 {RUNBOOK} 先用迁移前备份恢复到全新目录，再由当前 Host 启动升级。"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="检查旧工作台数据并指引备份恢复")
    parser.add_argument("--source", required=True, type=Path, help="旧数据目录，例如 <repo>/.var/agent")
    parser.add_argument("--target", type=Path, help="兼容旧参数；本脚本不会写入目标")
    parser.add_argument("--workspace-root", type=Path, help="兼容旧参数；本脚本不会复制 Workspace")
    parser.add_argument("--dry-run", action="store_true", help="只检查并输出状态；仍不会写入")
    args = parser.parse_args()
    result = _inspect(args.source.expanduser().resolve())
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "manual-restore-required" and args.dry_run else 2


if __name__ == "__main__":
    raise SystemExit(main())
