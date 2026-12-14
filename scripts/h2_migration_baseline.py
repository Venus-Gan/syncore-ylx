#!/usr/bin/env python3
"""建立 H2 迁移后基线、备份 Host DB/checkpoint 并完成临时恢复验证。

06 起备份只接受迁移后的新 schema；迁移前 v2 基线需在升级到 06 前用旧版本创建和
复核。09 后必需表不再包含旧 Profile 映射，旧表若存在会按 schema 差异失败。当前入口
用于迁移后备份、恢复演练和日常 Host DB 备份验证。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "app" / "backend"
sys.path.insert(0, str(BACKEND / "src"))

from backup import (  # noqa: E402
    BackupError,
    create_migration_baseline,
    remove_restore,
    restore_backup,
    verify_backup,
    verify_migration_baseline,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="建立 H2 Expert 迁移后基线并验证备份恢复")
    parser.add_argument(
        "--database",
        type=Path,
        default=Path.home() / ".syncore-ylx" / "workbench.db",
        help="Host DB 路径",
    )
    parser.add_argument(
        "--backup-root",
        type=Path,
        default=Path.home() / ".syncore-ylx" / "migration-baselines",
        help="基线备份根目录；已有目录不会被覆盖",
    )
    parser.add_argument(
        "--checkpoint-db",
        type=Path,
        action="append",
        default=[],
        help="显式 Octop checkpoint DB；可重复传入",
    )
    parser.add_argument(
        "--temp-parent",
        type=Path,
        default=None,
        help="临时恢复目录的父目录；省略时使用系统临时目录",
    )
    parser.add_argument("--target-name", default=None, help="受控备份目录名，仅测试或人工指定时使用")
    parser.add_argument("--keep-restore", action="store_true", help="保留临时恢复目录供人工检查")
    parser.add_argument(
        "--verify-only",
        type=Path,
        default=None,
        metavar="BACKUP_DIR",
        help="只复核已有基线备份，不再创建新备份",
    )
    parser.add_argument(
        "--restore-from",
        type=Path,
        default=None,
        metavar="BACKUP_DIR",
        help="人工恢复来源备份；必须与 --restore-to 同时使用",
    )
    parser.add_argument(
        "--restore-to",
        type=Path,
        default=None,
        metavar="NEW_DIR",
        help="恢复目标；必须是尚不存在的全新目录，父目录需已存在",
    )
    return parser


def main() -> int:
    args = _parser().parse_args()
    if (args.restore_from is None) != (args.restore_to is None):
        print("--restore-from 与 --restore-to 必须同时使用", file=sys.stderr)
        return 2
    if args.verify_only is not None and args.restore_from is not None:
        print("--verify-only 不能与 --restore-from/--restore-to 同时使用", file=sys.stderr)
        return 2
    try:
        if args.restore_from is not None:
            manifest = verify_backup(args.restore_from)
            result = restore_backup(args.restore_from, target_dir=args.restore_to)
            print(
                json.dumps(
                    {
                        "status": "restored",
                        "backup_dir": str(result.backup_dir),
                        "restore_dir": str(result.restore_dir),
                        "database_path": str(result.database_path),
                        "backup_id": manifest["backup_id"],
                        "integrity_check": result.integrity_check,
                        "foreign_key_violations": result.foreign_key_violations,
                        "interrupted_runs": result.interrupted_runs,
                        "history_counts": result.history_counts,
                        "note": "仅恢复到新目录；不会替换或覆盖当前 Host DB。",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        if args.verify_only is not None:
            baseline = verify_migration_baseline(args.verify_only)
            print(
                json.dumps(
                    {
                        "status": "verified",
                        "backup_dir": str(Path(args.verify_only).expanduser().resolve()),
                        "schema_version": baseline["schema_version"],
                        "schema_phase": baseline["schema_phase"],
                        "required_table_counts": baseline["required_table_counts"],
                        "runtime_id_count": len(baseline["runtime_id_mapping"]),
                        "agent_home_count": len(baseline["agent_homes"]),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        database = args.database.expanduser()
        if not database.is_file():
            raise BackupError("source_missing", f"Host DB 不存在：{database}")
        result = create_migration_baseline(
            database,
            args.backup_root,
            checkpoint_dbs=args.checkpoint_db,
            target_name=args.target_name,
            temp_parent=args.temp_parent,
        )
        payload = {
            "status": "verified",
            "backup_dir": str(result.backup.backup_dir),
            "manifest": str(result.backup.manifest_path),
            "baseline_report": str(result.baseline_path),
            "schema_version": result.baseline["schema_version"],
            "schema_phase": result.baseline["schema_phase"],
            "required_table_counts": result.baseline["required_table_counts"],
            "runtime_id_count": len(result.baseline["runtime_id_mapping"]),
            "agent_home_count": len(result.baseline["agent_homes"]),
            "checkpoint_coverage": result.baseline["checkpoint_coverage"],
            "restore": {
                "directory": str(result.restore.restore_dir),
                "integrity_check": result.restore.integrity_check,
                "foreign_key_violations": result.restore.foreign_key_violations,
                "history_counts": result.restore.history_counts,
            },
        }
        if args.keep_restore:
            payload["restore"]["removed"] = False
        else:
            remove_restore(result.restore)
            payload["restore"]["removed"] = True
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    except BackupError as exc:
        print(
            json.dumps(
                {
                    "status": "failed",
                    "code": exc.code,
                    "message": str(exc),
                },
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
