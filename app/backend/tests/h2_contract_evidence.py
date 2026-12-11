"""Tests 共用的 E0/E4/恢复演练证据生成器。"""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import create_engine

from backup import create_migration_baseline, remove_restore
from contract_gate import ACCEPTANCE_CHECKS
from runtime_data_migration import migrate_runtime_data


def write_acceptance_report(
    path: Path,
    backup_id: str,
    *,
    p0: int = 0,
    p1: int = 0,
    status: str = "passed",
    checks: list[dict[str, str]] | None = None,
) -> Path:
    payload = {
        "format": "syncore-h2-acceptance-report",
        "version": 1,
        "status": status,
        "p0": p0,
        "p1": p1,
        "e0_backup_id": backup_id,
        "checks": checks if checks is not None else [{"id": check, "status": "passed"} for check in ACCEPTANCE_CHECKS],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def write_recovery_report(
    path: Path,
    backup_id: str,
    *,
    status: str = "passed",
    restored_schema_version: str = "0017_h2_rewrite_history_ownership",
    integrity_check: str = "ok",
    foreign_key_violations: int = 0,
    history_verified: bool = True,
    checkpoint_memory_verified: bool = True,
) -> Path:
    payload = {
        "format": "syncore-h2-recovery-drill",
        "version": 1,
        "status": status,
        "backup_id": backup_id,
        "restored_schema_version": restored_schema_version,
        "integrity_check": integrity_check,
        "foreign_key_violations": foreign_key_violations,
        "history_verified": history_verified,
        "checkpoint_memory_verified": checkpoint_memory_verified,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def create_contract_evidence(tmp_path: Path, database: Path, database_url: str, data_dir: Path):
    """在 0017 + 04 复制完成后创建 pre-contract 快照 v3 和两份受控测试报告。"""
    engine = create_engine(database_url)
    try:
        migrate_runtime_data(engine, data_dir)
    finally:
        engine.dispose()
    baseline = create_migration_baseline(
        database,
        tmp_path / "e0-backups",
        temp_parent=tmp_path / "e0-restores",
    )
    backup_dir = baseline.backup.backup_dir
    backup_id = baseline.backup.manifest["backup_id"]
    try:
        report_dir = tmp_path / "evidence"
        report_dir.mkdir()
        acceptance = write_acceptance_report(report_dir / "acceptance.json", backup_id)
        recovery = write_recovery_report(report_dir / "recovery.json", backup_id)
    finally:
        remove_restore(baseline.restore)
    return backup_dir, acceptance, recovery, backup_id
