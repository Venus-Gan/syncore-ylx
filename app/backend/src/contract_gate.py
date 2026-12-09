"""H2 0018 contract 迁移的人工闸门。

默认 Host 启动只把旧库升级到 0017。0018 删除旧表、旧列并允许清理旧 Home，
必须由操作者显式调用 contract 命令，并提供：

1. 已验证的 0017 pre-contract 快照 manifest（仍包含旧 Profile 表，schema 位于 0017；
   它不是原始 E0 v2 备份）；
2. E4 验收报告（passed，P0/P1 均为 0，引用同一 backup_id）；
3. 历史恢复演练报告（同一 backup_id，恢复到 0017 后可读）。

任一证据缺失、伪造、过期或不匹配，都在 0018 DDL 之前失败关闭。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backup import HOST_DB_FILENAME, BackupError, verify_backup, verify_migration_baseline
from legacy_contract import CLEANUP_MANIFEST, cleanup_pending_legacy_agent_homes
from migration_revisions import CONTRACT_REVISION, PRECONTRACT_REVISION, is_at_or_after
from migrations_runner import current_migration_revision, run_contract_migrations, run_migrations
from runtime_data_migration import migrate_runtime_data
from store import WorkbenchStore

REVISION_0017 = PRECONTRACT_REVISION
REVISION_0018 = CONTRACT_REVISION
ACCEPTANCE_FORMAT = "syncore-h2-acceptance-report"
RECOVERY_FORMAT = "syncore-h2-recovery-drill"
STABLE_TABLES = (
    "agent_profiles",
    "conversations",
    "runs",
    "messages",
    "artifacts",
    "legacy_profile_expert_map",
)
ACCEPTANCE_CHECKS = (
    "workspace_history",
    "expert_history",
    "checkpoint_memory",
    "backup_restore",
    "browser_no_profiles",
    "legacy_cleanup_safety",
)
CONTRACT_COMMAND = (
    "PYTHONPATH=app/backend/src mise exec -- uv run --directory app/backend --no-sync "
    "python ../../scripts/h2_contract_apply.py"
)


class ContractGateError(RuntimeError):
    """0018 人工闸门未通过；调用方不得继续修改 schema。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ContractEvidence:
    backup_dir: Path
    acceptance_report: Path
    recovery_report: Path

    @classmethod
    def from_paths(cls, backup_dir: str | Path, acceptance_report: str | Path, recovery_report: str | Path):
        return cls(
            backup_dir=Path(backup_dir).expanduser().resolve(),
            acceptance_report=Path(acceptance_report).expanduser().resolve(),
            recovery_report=Path(recovery_report).expanduser().resolve(),
        )


def _load_json(path: Path, *, code: str, label: str) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise ContractGateError(code, f"{label}不存在或不是普通文件: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ContractGateError(code, f"{label}无法读取: {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ContractGateError(code, f"{label}必须是 JSON 对象: {path}")
    return payload


def _sqlite_path(database_url: str, *, code: str) -> Path:
    if not database_url.startswith("sqlite:///"):
        raise ContractGateError(code, "contract 闸门只支持 SQLite Host DB")
    return Path(database_url.removeprefix("sqlite:///")).expanduser().resolve()


def _stable_table_signature(connection: sqlite3.Connection, table: str) -> dict[str, Any]:
    columns = [
        [str(row[1]), str(row[2]), int(row[3]), row[4], int(row[5])]
        for row in connection.execute(f'PRAGMA table_info("{table}")')
    ]
    rows = connection.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
    digest = hashlib.sha256()
    for row in rows:
        digest.update(repr(tuple(row)).encode("utf-8"))
        digest.update(b"\n")
    return {"columns": columns, "rows": len(rows), "sha256": digest.hexdigest()}


def _stable_signatures(database: Path, *, code: str) -> dict[str, dict[str, Any]]:
    try:
        with sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True) as connection:
            tables = {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            missing = [table for table in STABLE_TABLES if table not in tables]
            if missing:
                raise ContractGateError(code, f"稳定旧表缺失: {', '.join(missing)}")
            return {table: _stable_table_signature(connection, table) for table in STABLE_TABLES}
    except sqlite3.DatabaseError as exc:
        raise ContractGateError(code, f"稳定旧表无法读取: {exc}") from exc


def _assert_current_database_matches_e0(evidence: ContractEvidence, database_url: str) -> None:
    code = "h2_contract_current_db_changed"
    current = _stable_signatures(_sqlite_path(database_url, code=code), code=code)
    backup = _stable_signatures(evidence.backup_dir / HOST_DB_FILENAME, code="h2_contract_backup_invalid")
    changed = [table for table in STABLE_TABLES if current[table] != backup[table]]
    if changed:
        raise ContractGateError(
            code,
            "E0 后当前 Host DB 的稳定旧表已变化，不能应用 0018: "
            + ", ".join(changed)
            + "。请重新停写 Host、重做 E0 备份与证据。",
        )


def _require_zero(payload: dict[str, Any], key: str, *, code: str, label: str) -> None:
    value = payload.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value != 0:
        raise ContractGateError(code, f"{label}的 {key} 必须为 0")


def _validate_acceptance(payload: dict[str, Any], backup_id: str) -> None:
    code = "h2_contract_acceptance_invalid"
    if payload.get("format") != ACCEPTANCE_FORMAT or payload.get("version") != 1:
        raise ContractGateError(code, "E4 验收报告格式或版本不受支持")
    if payload.get("status") != "passed":
        raise ContractGateError(code, "E4 验收报告不是 passed")
    _require_zero(payload, "p0", code=code, label="E4 验收报告")
    _require_zero(payload, "p1", code=code, label="E4 验收报告")
    if payload.get("e0_backup_id") != backup_id:
        raise ContractGateError(code, "E4 验收报告没有引用当前 E0 备份")
    checks = payload.get("checks")
    if not isinstance(checks, list):
        raise ContractGateError(code, "E4 验收报告缺少 checks 矩阵")
    passed: set[str] = set()
    for check in checks:
        if not isinstance(check, dict):
            raise ContractGateError(code, "E4 验收报告 checks 项必须是对象")
        check_id = check.get("id")
        if isinstance(check_id, str) and check.get("status") == "passed":
            passed.add(check_id)
    missing = sorted(set(ACCEPTANCE_CHECKS) - passed)
    if missing:
        raise ContractGateError(code, f"E4 验收矩阵缺少通过项: {', '.join(missing)}")


def _validate_recovery(payload: dict[str, Any], backup_id: str) -> None:
    code = "h2_contract_recovery_invalid"
    if payload.get("format") != RECOVERY_FORMAT or payload.get("version") != 1:
        raise ContractGateError(code, "恢复演练报告格式或版本不受支持")
    if payload.get("status") != "passed":
        raise ContractGateError(code, "恢复演练报告不是 passed")
    if payload.get("backup_id") != backup_id:
        raise ContractGateError(code, "恢复演练没有使用当前 E0 备份")
    if payload.get("restored_schema_version") != REVISION_0017:
        raise ContractGateError(code, "恢复演练必须回到 0017 旧结构")
    if payload.get("integrity_check") != "ok":
        raise ContractGateError(code, "恢复演练 integrity_check 未通过")
    _require_zero(payload, "foreign_key_violations", code=code, label="恢复演练报告")
    if payload.get("history_verified") is not True:
        raise ContractGateError(code, "恢复演练未验证历史消息/Run/Artifact")
    if payload.get("checkpoint_memory_verified") is not True:
        raise ContractGateError(code, "恢复演练未验证 checkpoint/memory")


def verify_contract_evidence(
    evidence: ContractEvidence,
    *,
    database_url: str | None = None,
) -> dict[str, Any]:
    """校验三类证据；返回可用于日志/命令输出的摘要。

    database_url 仅在 0017 应用 0018 前传入，用于确认 E0 后稳定旧表没有写入。
    """
    try:
        manifest = verify_backup(evidence.backup_dir)
        baseline = verify_migration_baseline(evidence.backup_dir)
    except BackupError as exc:
        raise ContractGateError("h2_contract_backup_invalid", f"E0 备份 manifest 校验失败: {exc}") from exc
    except Exception as exc:  # noqa: BLE001 - 备份校验失败一律在 DDL 前关闭
        raise ContractGateError("h2_contract_backup_invalid", f"E0 备份无法校验: {exc}") from exc

    if not isinstance(baseline, dict):
        raise ContractGateError("h2_contract_backup_invalid", "E0 备份缺少迁移基线")
    if baseline.get("schema_version") != REVISION_0017:
        raise ContractGateError("h2_contract_backup_invalid", "0017 pre-contract 快照必须来自 0017 旧结构")
    tables = set(baseline.get("schema", {}).get("tables", []))
    required = {"agent_profiles", "legacy_profile_expert_map"}
    if not required <= tables:
        raise ContractGateError("h2_contract_backup_invalid", "E0 备份未包含旧 Profile 表与映射")
    for home in baseline.get("agent_homes", []):
        path = Path(str(home.get("path") or ""))
        kind = home.get("owner_kind")
        if kind == "expert" and "experts" not in path.parts:
            raise ContractGateError("h2_contract_backup_invalid", "E0 备份的 Expert Home 尚未复制到 experts/")
        if kind == "workspace" and (path.name != "runtime" or "workspaces" not in path.parts):
            raise ContractGateError(
                "h2_contract_backup_invalid", "E0 备份的 Workspace Home 尚未复制到 workspaces/*/runtime"
            )

    backup_db = evidence.backup_dir / HOST_DB_FILENAME
    try:
        with sqlite3.connect(f"{backup_db.as_uri()}?mode=ro", uri=True) as connection:
            actual = {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    except sqlite3.DatabaseError as exc:
        raise ContractGateError("h2_contract_backup_invalid", f"E0 备份数据库无法读取: {exc}") from exc
    if not required <= actual:
        raise ContractGateError("h2_contract_backup_invalid", "E0 备份数据库缺少旧 Profile 表与映射")

    acceptance = _load_json(
        evidence.acceptance_report,
        code="h2_contract_acceptance_missing",
        label="E4 验收报告",
    )
    recovery = _load_json(
        evidence.recovery_report,
        code="h2_contract_recovery_missing",
        label="恢复演练报告",
    )
    backup_id = str(manifest.get("backup_id") or "")
    if not backup_id:
        raise ContractGateError("h2_contract_backup_invalid", "E0 备份 manifest 缺少 backup_id")
    _validate_acceptance(acceptance, backup_id)
    _validate_recovery(recovery, backup_id)
    if database_url is not None:
        _assert_current_database_matches_e0(evidence, database_url)
    return {
        "backup_id": backup_id,
        "schema_version": baseline["schema_version"],
        "acceptance_report": str(evidence.acceptance_report),
        "recovery_report": str(evidence.recovery_report),
        "checks": list(ACCEPTANCE_CHECKS),
    }


def cleanup_pending(data_dir: Path) -> list[str]:
    return cleanup_pending_legacy_agent_homes(Path(data_dir))


def cleanup_manifest_exists(data_dir: Path) -> bool:
    path = Path(data_dir).expanduser().resolve() / CLEANUP_MANIFEST
    return path.is_file() and not path.is_symlink()


def contract_guidance(data_dir: Path) -> str:
    root = Path(data_dir).expanduser().resolve()
    return (
        "检测到 0017 旧结构；默认启动不会应用不可逆的 0018 contract 迁移，也不会删除旧 Home。"
        "请先停止 Host，依次执行：\n"
        f"  1) {CONTRACT_COMMAND} --data-dir {root} --prepare\n"
        "  2) 用 scripts/h2_migration_baseline.py 在 0017 创建并验证 E0 备份\n"
        "  3) 完成 E4 验收与历史恢复演练并生成两份 JSON 报告\n"
        f"  4) {CONTRACT_COMMAND} --data-dir {root} --backup-dir <E0备份目录> "
        "--acceptance-report <E4报告> --recovery-report <恢复演练报告> --apply\n"
        "通过后重新启动 Host。详见 docs/runbooks/h2-expert-migration.md。"
    )


def cleanup_guidance(data_dir: Path) -> str:
    root = Path(data_dir).expanduser().resolve()
    return (
        "0018 已应用，但旧 Home 清理 manifest 仍存在；默认启动不会在无闸门时清理。"
        f"请使用同一证据重新执行 contract 命令：{CONTRACT_COMMAND} --data-dir {root} "
        "--backup-dir <E0备份目录> --acceptance-report <E4报告> "
        "--recovery-report <恢复演练报告> --apply"
    )


def prepare_runtime_migration(database_url: str, data_dir: Path) -> dict[str, Any]:
    """显式执行 04 文件复制（只到 0017），供操作者随后创建 E0 备份。"""
    data_root = Path(data_dir).expanduser().resolve()
    revision = current_migration_revision(database_url)
    if not is_at_or_after(revision, REVISION_0017):
        run_migrations(database_url, REVISION_0017)
        revision = REVISION_0017
    if is_at_or_after(revision, REVISION_0018):
        return {"revision": revision, "prepared": False, "reason": "0018 已应用"}
    store = WorkbenchStore(database_url, data_root)
    try:
        migrate_runtime_data(store.engine, data_root)
    finally:
        store.engine.dispose()
    return {"revision": revision, "prepared": True}


def assert_precontract_schema(database_url: str) -> None:
    """pre-contract 启动必须具备 review 后的 0017 字段；旧 0017 只能 contract 补列。"""
    code = "h2_precontract_schema_legacy"
    database = _sqlite_path(database_url, code=code)
    if not database.is_file():
        return
    try:
        with sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True) as connection:
            tables = {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if "runs" in tables:
                columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(runs)")}
                if not {"scope_kind", "scope_id"} <= columns:
                    raise ContractGateError(
                        code,
                        "旧 0017 开发库缺少 runs.scope_kind/scope_id，不能运行 pre-contract E4；"
                        "请先用显式 contract 补列，或从迁移前备份恢复后重建 0017。",
                    )
            if "experts" in tables:
                columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(experts)")}
                if not {"source_workspace_id", "working_root"} <= columns:
                    raise ContractGateError(
                        code,
                        "旧 0017 开发库缺少 experts.source_workspace_id/working_root，不能运行 "
                        "pre-contract E4；请先用显式 contract 补列，或从迁移前备份恢复后重建 0017。",
                    )
    except sqlite3.DatabaseError as exc:
        raise ContractGateError(code, f"pre-contract 启动前无法读取数据库: {exc}") from exc


def _assert_empty_contract_database(database_url: str) -> None:
    code = "h2_contract_empty_initialize_forbidden"
    database = _sqlite_path(database_url, code=code)
    if not database.is_file():
        return
    try:
        with sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True) as connection:
            tables = {
                str(row[0])
                for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
                if str(row[0]) != "alembic_version" and not str(row[0]).startswith("sqlite_")
            }
            for table in sorted(tables):
                count = int(connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
                if count:
                    raise ContractGateError(
                        code,
                        f"空库初始化只允许完全无业务数据的 0017 schema；{table} 仍有 {count} 行。"
                        "请使用 E0/E4 证据 contract，或从迁移前备份恢复。",
                    )
    except sqlite3.DatabaseError as exc:
        raise ContractGateError(code, f"空库初始化前无法读取数据库: {exc}") from exc


def initialize_empty_contract(database_url: str, data_dir: Path) -> dict[str, Any]:
    """显式初始化一个无旧数据的空库到 0018，不伪造 E0/E4 证据。

    该入口先升到 0017，再确认旧表、旧映射与所有业务表为空；任何旧数据或既有
    Workspace/Run 都会失败关闭。它不是普通启动路径，也不接受带数据的开发库。
    """
    data_root = Path(data_dir).expanduser().resolve()
    data_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    revision = current_migration_revision(database_url)
    if revision is None or not is_at_or_after(revision, REVISION_0017):
        run_migrations(database_url, REVISION_0017)
        revision = REVISION_0017
    if revision not in {REVISION_0017, REVISION_0018}:
        raise ContractGateError("h2_contract_revision_invalid", f"数据库 revision 不受空库初始化支持: {revision}")
    if revision == REVISION_0018:
        _assert_empty_contract_database(database_url)
        return {"mode": "initialize_empty_noop", "revision_after": REVISION_0018, "ddl_applied": False}
    _assert_empty_contract_database(database_url)
    deleted = run_contract_migrations(database_url, data_dir=data_root)
    return {
        "mode": "initialize_empty",
        "revision_before": REVISION_0017,
        "revision_after": REVISION_0018,
        "ddl_applied": True,
        "deleted_legacy_homes": deleted,
    }


def apply_contract_upgrade(
    database_url: str,
    data_dir: Path,
    evidence: ContractEvidence | None = None,
    *,
    require_evidence: bool = True,
) -> dict[str, Any]:
    """显式应用/重试 0018；所有证据在迁移、复制或清理之前校验。"""
    data_root = Path(data_dir).expanduser().resolve()
    revision = current_migration_revision(database_url)
    if not is_at_or_after(revision, REVISION_0017):
        run_migrations(database_url, REVISION_0017)
        revision = REVISION_0017
    if revision not in {REVISION_0017, REVISION_0018}:
        raise ContractGateError("h2_contract_revision_invalid", f"数据库 revision 不受 contract 命令支持: {revision}")

    summary: dict[str, Any] = {"revision_before": revision}
    if require_evidence:
        if evidence is None:
            raise ContractGateError("h2_contract_evidence_missing", "缺少 E0 备份、验收报告或恢复演练报告")
        summary["evidence"] = verify_contract_evidence(
            evidence,
            database_url=database_url if revision == REVISION_0017 else None,
        )

    if revision == REVISION_0018:
        deleted = cleanup_pending(data_root)
        summary.update({"revision_after": REVISION_0018, "deleted_legacy_homes": deleted, "ddl_applied": False})
        return summary

    store = WorkbenchStore(database_url, data_root)
    try:
        migrate_runtime_data(store.engine, data_root)
    finally:
        store.engine.dispose()

    # 该入口先登记并校验旧 Home manifest，再执行 0018，成功后立即清理；
    # 清理失败保留 manifest，由同一命令重试而不会重跑 DDL。
    deleted = run_contract_migrations(database_url, data_dir=data_root)
    summary.update({"revision_after": REVISION_0018, "deleted_legacy_homes": deleted, "ddl_applied": True})
    return summary
