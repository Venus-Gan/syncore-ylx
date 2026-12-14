#!/usr/bin/env python3
"""显式应用 H2 0018 contract 迁移。

默认 Host 启动只升级到 0017；本命令是唯一会应用 0018、复制运行数据并删除
旧 Home 的入口。执行前必须提供 E0 备份目录、E4 验收报告和恢复演练报告；
任一证据缺失或与备份不匹配时，在修改 schema 前失败。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Windows 控制台/管道默认可能是 cp1252，中文错误信息会让 print 抛 UnicodeEncodeError，
# 导致 CLI 在输出稳定 JSON 前崩溃。统一按 UTF-8 输出，失败时退回原流。
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, OSError):
    pass

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app" / "backend" / "src"))

from backup import BackupError  # noqa: E402
from contract_gate import (  # noqa: E402
    REVISION_0017,
    REVISION_0018,
    ContractEvidence,
    ContractGateError,
    apply_contract_upgrade,
    initialize_empty_contract,
    prepare_runtime_migration,
)
from legacy_contract import LegacyHomeCleanupError  # noqa: E402
from migrations_runner import (  # noqa: E402
    ContractMigrationNotAuthorized,
    current_migration_revision,
)
from runtime_data_migration import RuntimeDataMigrationError  # noqa: E402
from runtime_homes import RuntimeHomeError  # noqa: E402

EXPECTED_FAILURES = (
    ContractGateError,
    ContractMigrationNotAuthorized,
    RuntimeDataMigrationError,
    LegacyHomeCleanupError,
    BackupError,
    RuntimeHomeError,
)


def _print_failure(exc: Exception) -> None:
    print(
        json.dumps(
            {
                "status": "failed",
                "code": getattr(exc, "code", type(exc).__name__),
                "message": str(exc),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="显式应用 H2 0018 contract 迁移")
    parser.add_argument("--data-dir", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare", action="store_true", help="只执行 04 文件复制到 0017，不应用 0018")
    mode.add_argument(
        "--initialize-empty",
        action="store_true",
        help="仅对无旧表/旧映射/无业务数据的空库显式初始化到 0018；不接受 E0/E4 证据",
    )
    mode.add_argument("--apply", action="store_true", help="确认执行不可逆 0018")
    parser.add_argument("--backup-dir", type=Path, help="已验证的 0017 pre-contract 快照目录")
    parser.add_argument("--acceptance-report", type=Path, help="E4 验收报告 JSON")
    parser.add_argument("--recovery-report", type=Path, help="历史恢复演练报告 JSON")
    args = parser.parse_args()
    data_dir = args.data_dir.expanduser().resolve()
    database = data_dir / "workbench.db"
    if not args.apply and not args.prepare and not args.initialize_empty:
        print("未提供 --prepare、--initialize-empty 或 --apply；未修改任何数据。")
        return 2
    if not database.is_file() and not args.initialize_empty:
        print(f"数据库不存在: {database}", file=sys.stderr)
        return 2
    database_url = f"sqlite:///{database.as_posix()}"
    if args.initialize_empty:
        try:
            result = initialize_empty_contract(database_url, data_dir)
        except EXPECTED_FAILURES as exc:
            _print_failure(exc)
            return 2
        status = "noop" if result.get("mode") == "initialize_empty_noop" else "initialized"
        print(json.dumps({"status": status, **result}, ensure_ascii=False, indent=2))
        return 0
    revision = current_migration_revision(database_url)
    if revision not in (REVISION_0017, REVISION_0018):
        print(
            f"数据库 revision 为 {revision!r}；contract 命令只接受 0017 或 0018。"
            "请先用当前 Host 启动到 0017（会停止并输出指引），再运行本命令。",
            file=sys.stderr,
        )
        return 2
    if args.prepare:
        try:
            result = prepare_runtime_migration(database_url, data_dir)
        except EXPECTED_FAILURES as exc:
            _print_failure(exc)
            return 2
        print(json.dumps({"status": "prepared", **result}, ensure_ascii=False, indent=2))
        return 0
    if not args.backup_dir or not args.acceptance_report or not args.recovery_report:
        print("--apply 必须同时提供 --backup-dir、--acceptance-report、--recovery-report", file=sys.stderr)
        return 2
    evidence = ContractEvidence.from_paths(
        args.backup_dir,
        args.acceptance_report,
        args.recovery_report,
    )
    try:
        result = apply_contract_upgrade(database_url, data_dir, evidence)
    except EXPECTED_FAILURES as exc:
        _print_failure(exc)
        return 2
    print(json.dumps({"status": "applied", **result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
