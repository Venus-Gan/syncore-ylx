"""Host SQLite 在线备份、manifest 与临时恢复验证。

本模块只处理显式传入的 SQLite 数据库文件，不扫描或复制 Agent Home 中的
providers.yaml、credentials.json、.env、local-api-token 等旁路文件。备份使用
SQLite Online Backup API，因此源库处于 WAL 模式并有并发写时仍可取得一致快照。

覆盖范围是 Host DB；如调用方显式传入 Octop checkpoint DB，会作为独立 artifact
逐项列出。它不包含 Octop memory、Artifact 文件或整个 Agent Home，不能把本模块
的 manifest 解释为运行时全量备份。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import sqlite3
import tempfile
import time
import uuid
from collections.abc import Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

BACKUP_FORMAT: Final = "syncore-host-db-backup"
MANIFEST_VERSION: Final = 1
MANIFEST_FILENAME: Final = "manifest.json"
HOST_DB_FILENAME: Final = "host.sqlite3"
BUSY_TIMEOUT_MS: Final = 15_000

ACTIVE_RUN_STATUSES: Final = ("pending", "running", "waiting_for_approval", "cancelling")
RUN_STATUSES: Final = (
    "pending",
    "running",
    "waiting_for_approval",
    "cancelling",
    "succeeded",
    "failed",
    "cancelled",
    "interrupted",
)
REQUIRED_TABLES: Final = (
    "workspaces",
    "agent_profiles",
    "conversations",
    "runs",
    "messages",
    "run_events",
)
SECRET_FILENAMES: Final = frozenset(
    {
        ".env",
        ".env.local",
        "auth.json",
        "credentials.json",
        "local-api-token",
        "providers.yaml",
        "providers.yml",
        "secrets.json",
        "secrets.json.bak",
    }
)
SECRET_SUFFIXES: Final = (".key", ".p12", ".pem", ".pfx", ".secret", ".token")


class BackupError(RuntimeError):
    """备份/恢复失败；code 供调用方稳定分支处理。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class BackupResult:
    backup_id: str
    backup_dir: Path
    database_path: Path
    manifest_path: Path
    manifest: dict[str, Any]


@dataclass(frozen=True)
class RestoreResult:
    backup_dir: Path
    restore_dir: Path
    database_path: Path
    manifest: dict[str, Any]
    integrity_check: str
    foreign_key_violations: int
    schema_before: dict[str, Any]
    schema_after: dict[str, Any]
    run_statuses_before: dict[str, int]
    run_statuses_after: dict[str, int]
    interrupted_runs: int


def _fail(code: str, message: str) -> None:
    raise BackupError(code, message)


def _is_secret_name(name: str) -> bool:
    normalized = name.lower()
    return (
        normalized in SECRET_FILENAMES
        or normalized.endswith(SECRET_SUFFIXES)
        or normalized.startswith(("providers.yaml.import-", "providers.yml.import-"))
    )


def _assert_not_secret_name(name: str) -> None:
    if _is_secret_name(name):
        _fail("secret_artifact_rejected", "备份不包含凭据或配置文件")


def _safe_component(value: object, field: str) -> str:
    """manifest 中的文件名只能是单个跨平台安全组件。"""
    if not isinstance(value, str) or not value:
        _fail("manifest_invalid", f"{field} 必须是非空文件名")
    if value in {".", ".."} or any(separator in value for separator in ("/", "\\", ":")):
        _fail("manifest_path_escape", f"{field} 不允许路径分隔符")
    if Path(value).name != value or Path(value).is_absolute():
        _fail("manifest_path_escape", f"{field} 必须是单个文件名")
    return value


def _safe_join(base: Path, name: str, field: str = "artifact") -> Path:
    safe_name = _safe_component(name, field)
    resolved_base = base.resolve()
    candidate = (resolved_base / safe_name).resolve()
    try:
        candidate.relative_to(resolved_base)
    except ValueError as exc:
        raise BackupError("manifest_path_escape", f"{field} 越过备份目录") from exc
    return candidate


def _canonical_json(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _manifest_digest(payload: Mapping[str, Any]) -> str:
    body = dict(payload)
    body.pop("manifest_sha256", None)
    return hashlib.sha256(_canonical_json(body)).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _connect(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(database), timeout=BUSY_TIMEOUT_MS / 1000)
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    return connection


def _table_rows(connection: sqlite3.Connection) -> list[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [str(row[0]) for row in rows]


def _checkpoint_metadata(source: Path) -> dict[str, Any]:
    connection = _connect(source)
    try:
        journal_row = connection.execute("PRAGMA journal_mode").fetchone()
        page_count = connection.execute("PRAGMA page_count").fetchone()
        page_size = connection.execute("PRAGMA page_size").fetchone()
        try:
            checkpoint_row = connection.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
        except sqlite3.DatabaseError:
            checkpoint_row = None
        journal_mode = str(journal_row[0]) if journal_row else "unknown"
        checkpoint: dict[str, int] | None = None
        if checkpoint_row is not None and len(checkpoint_row) >= 3:
            checkpoint = {
                "busy": int(checkpoint_row[0] or 0),
                "log_pages": int(checkpoint_row[1] or 0),
                "checkpointed_pages": int(checkpoint_row[2] or 0),
            }
        return {
            "journal_mode": journal_mode,
            "page_count": int(page_count[0] or 0) if page_count else 0,
            "page_size": int(page_size[0] or 0) if page_size else 0,
            "wal_checkpoint": checkpoint,
            "wal_file_present": Path(f"{source}-wal").exists(),
            "shm_file_present": Path(f"{source}-shm").exists(),
        }
    except sqlite3.DatabaseError as exc:
        raise BackupError("sqlite_read_failed", "无法读取源 SQLite 的 checkpoint 元数据") from exc
    finally:
        connection.close()


def _schema_metadata(database: Path) -> dict[str, Any]:
    connection = _connect(database)
    try:
        integrity_rows = connection.execute("PRAGMA integrity_check").fetchall()
        integrity_check = [str(row[0]) for row in integrity_rows]
        foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
        tables = _table_rows(connection)
        schema_version_row = connection.execute("PRAGMA schema_version").fetchone()
        user_version_row = connection.execute("PRAGMA user_version").fetchone()
        page_count_row = connection.execute("PRAGMA page_count").fetchone()
        freelist_row = connection.execute("PRAGMA freelist_count").fetchone()

        alembic_version: str | None = None
        if "alembic_version" in tables:
            row = connection.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
            alembic_version = str(row[0]) if row and row[0] is not None else None

        counts: dict[str, int] = {}
        for table in REQUIRED_TABLES:
            if table in tables:
                count_row = connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()
                counts[table] = int(count_row[0] or 0) if count_row else 0

        run_statuses: dict[str, int] = {}
        if "runs" in tables:
            for status, count in connection.execute(
                "SELECT status, COUNT(*) FROM runs GROUP BY status ORDER BY status"
            ):
                run_statuses[str(status)] = int(count or 0)

        return {
            "alembic_version": alembic_version,
            "schema_version": int(schema_version_row[0] or 0) if schema_version_row else 0,
            "user_version": int(user_version_row[0] or 0) if user_version_row else 0,
            "page_count": int(page_count_row[0] or 0) if page_count_row else 0,
            "freelist_count": int(freelist_row[0] or 0) if freelist_row else 0,
            "tables": tables,
            "missing_tables": [table for table in REQUIRED_TABLES if table not in tables],
            "key_table_counts": counts,
            "run_statuses": run_statuses,
            "run_statuses_valid": all(status in RUN_STATUSES for status in run_statuses),
            "active_runs": sum(count for status, count in run_statuses.items() if status in ACTIVE_RUN_STATUSES),
            "integrity_check": integrity_check,
            "foreign_key_violations": len(foreign_keys),
        }
    except sqlite3.DatabaseError as exc:
        raise BackupError("sqlite_read_failed", "SQLite 数据库结构或完整性读取失败") from exc
    finally:
        connection.close()


def _remove_sidecars(database: Path) -> None:
    for suffix in ("-wal", "-shm", "-journal"):
        with suppress(OSError):
            Path(f"{database}{suffix}").unlink()


def _copy_database(source: Path, destination: Path) -> None:
    if destination.exists():
        _fail("target_exists", "备份目标已存在，不覆盖已有文件")
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    source_connection: sqlite3.Connection | None = None
    destination_connection: sqlite3.Connection | None = None
    try:
        source_connection = _connect(source)
        destination_connection = _connect(destination)
        for attempt in range(3):
            try:
                source_connection.backup(destination_connection, pages=256, sleep=0.01)
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() or attempt == 2:
                    raise BackupError("backup_busy", "源数据库持续被占用，在线备份未完成") from exc
                time.sleep(0.05)
            else:
                break
        destination_connection.execute("PRAGMA journal_mode=DELETE").fetchall()
        destination_connection.commit()
    except sqlite3.DatabaseError as exc:
        raise BackupError("backup_failed", "SQLite Online Backup API 执行失败") from exc
    finally:
        if destination_connection is not None:
            destination_connection.close()
        if source_connection is not None:
            source_connection.close()
        _remove_sidecars(destination)
    os.chmod(destination, 0o600)


def _artifact(path: Path, filename: str, kind: str) -> dict[str, Any]:
    return {
        "filename": filename,
        "kind": kind,
        "size": path.stat().st_size,
        "sha256": _file_sha256(path),
    }


def _write_manifest(directory: Path, payload: dict[str, Any]) -> Path:
    body = dict(payload)
    body["manifest_sha256"] = _manifest_digest(body)
    manifest_path = directory / MANIFEST_FILENAME
    temporary_path = directory / ".manifest.json.tmp"
    temporary_path.write_text(
        json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.chmod(temporary_path, 0o600)
    temporary_path.replace(manifest_path)
    return manifest_path


def _read_manifest(directory: Path) -> dict[str, Any]:
    manifest_path = directory / MANIFEST_FILENAME
    if not manifest_path.is_file():
        _fail("manifest_missing", "备份缺少 manifest.json")
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise BackupError("manifest_invalid", "manifest.json 不是有效 JSON") from exc
    if not isinstance(payload, dict):
        _fail("manifest_invalid", "manifest 根节点必须是对象")
    stored_digest = payload.get("manifest_sha256")
    if not isinstance(stored_digest, str) or not hmac.compare_digest(stored_digest, _manifest_digest(payload)):
        _fail("manifest_hash_mismatch", "manifest 自身校验失败")
    if payload.get("format") != BACKUP_FORMAT or payload.get("format_version") != MANIFEST_VERSION:
        _fail("manifest_invalid", "manifest 格式或版本不受支持")
    _safe_component(payload.get("backup_id"), "backup_id")
    created_at = payload.get("created_at")
    if not isinstance(created_at, str):
        _fail("manifest_invalid", "manifest 缺少 created_at")
    try:
        datetime.fromisoformat(created_at)
    except ValueError as exc:
        raise BackupError("manifest_invalid", "created_at 不是 ISO 时间") from exc

    coverage = payload.get("coverage")
    if not isinstance(coverage, dict) or coverage.get("host_database") is not True:
        _fail("manifest_invalid", "manifest 未声明 Host DB 覆盖")
    if coverage.get("octop_memory") is not False or coverage.get("artifact_files") is not False:
        _fail("manifest_invalid", "manifest 不得声称覆盖 memory 或 Artifact 文件")
    listed_checkpoints = coverage.get("octop_checkpoint_databases")
    if not isinstance(listed_checkpoints, list) or not all(isinstance(item, str) for item in listed_checkpoints):
        _fail("manifest_invalid", "coverage.octop_checkpoint_databases 必须是字符串列表")
    for item in listed_checkpoints:
        _safe_component(item, "coverage.octop_checkpoint_databases")

    checkpoint_metadata = payload.get("checkpoint")
    if not isinstance(checkpoint_metadata, dict):
        _fail("manifest_invalid", "manifest 缺少 checkpoint 元数据")
    source = payload.get("source")
    if not isinstance(source, dict):
        _fail("manifest_invalid", "manifest 缺少 source")
    source_name = source.get("database_filename")
    if source_name is not None:
        _safe_component(source_name, "source.database_filename")
        _assert_not_secret_name(str(source_name))

    artifacts = payload.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        _fail("manifest_invalid", "manifest 缺少 artifacts")
    artifact_names: set[str] = set()
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            _fail("manifest_invalid", "artifact 必须是对象")
        filename = _safe_component(artifact.get("filename"), "artifact.filename")
        _assert_not_secret_name(filename)
        if filename in artifact_names:
            _fail("manifest_invalid", "artifact 文件名重复")
        artifact_names.add(filename)
        if not isinstance(artifact.get("sha256"), str) or len(artifact["sha256"]) != 64:
            _fail("manifest_invalid", "artifact 缺少有效 sha256")
        if not isinstance(artifact.get("size"), int) or artifact["size"] < 0:
            _fail("manifest_invalid", "artifact 缺少有效 size")

    database = payload.get("database")
    if not isinstance(database, dict):
        _fail("manifest_invalid", "manifest 缺少 database")
    _safe_component(database.get("filename"), "database.filename")
    if database.get("filename") not in artifact_names:
        _fail("manifest_invalid", "database 未列入 artifacts")
    if not isinstance(database.get("sha256"), str) or len(database["sha256"]) != 64:
        _fail("manifest_invalid", "database 缺少有效 sha256")

    checkpoints = payload.get("octop_checkpoints")
    if not isinstance(checkpoints, list):
        _fail("manifest_invalid", "manifest 缺少 octop_checkpoints")
    checkpoint_names: set[str] = set()
    for checkpoint in checkpoints:
        if not isinstance(checkpoint, dict):
            _fail("manifest_invalid", "octop_checkpoint 必须是对象")
        filename = _safe_component(checkpoint.get("filename"), "octop_checkpoint.filename")
        if filename not in artifact_names:
            _fail("manifest_invalid", "Octop checkpoint 未列入 artifacts")
        checkpoint_names.add(filename)
    if set(listed_checkpoints) != checkpoint_names:
        _fail("manifest_invalid", "Octop checkpoint 覆盖声明与 artifacts 不一致")
    return payload


def _validate_contents(directory: Path, manifest: Mapping[str, Any]) -> Path:
    artifacts = manifest["artifacts"]
    expected = {MANIFEST_FILENAME}
    for artifact in artifacts:
        expected.add(str(artifact["filename"]))
    for path in directory.rglob("*"):
        if path.is_dir():
            _fail("unexpected_artifact", "备份目录不允许子目录")
        relative = path.relative_to(directory).as_posix()
        if relative not in expected:
            if _is_secret_name(path.name):
                _fail("secret_artifact_found", "备份目录包含凭据文件")
            _fail("unexpected_artifact", "备份目录包含未声明文件")

    database_path: Path | None = None
    for artifact in artifacts:
        path = _safe_join(directory, str(artifact["filename"]))
        if not path.is_file():
            _fail("artifact_missing", "manifest 声明的 artifact 不存在")
        if path.stat().st_size != int(artifact["size"]):
            _fail("artifact_size_mismatch", "artifact 大小与 manifest 不一致")
        if _file_sha256(path) != artifact["sha256"]:
            _fail("artifact_hash_mismatch", "artifact hash 与 manifest 不一致")
        if artifact["filename"] == manifest["database"]["filename"]:
            if _file_sha256(path) != manifest["database"].get("sha256"):
                _fail("database_hash_mismatch", "Host DB hash 与 manifest 不一致")
            database_path = path
    if database_path is None:
        _fail("manifest_invalid", "未找到 Host DB artifact")
    return database_path


def verify_backup(backup_dir: str | Path) -> dict[str, Any]:
    """校验 manifest、文件 hash、路径边界和 SQLite 完整性；只读备份。"""
    directory = Path(backup_dir).expanduser().resolve()
    if not directory.is_dir():
        _fail("backup_not_found", "备份目录不存在")
    manifest = _read_manifest(directory)
    database_path = _validate_contents(directory, manifest)
    schema = _schema_metadata(database_path)
    if schema["integrity_check"] != ["ok"]:
        _fail("integrity_check_failed", "备份数据库 integrity_check 未通过")
    if schema["foreign_key_violations"]:
        _fail("foreign_key_violations", "备份数据库存在外键违规")
    if schema["missing_tables"]:
        _fail("missing_key_tables", "备份数据库缺少关键表")
    if not schema["run_statuses_valid"]:
        _fail("invalid_run_status", "备份数据库包含未知 Run 状态")
    return manifest


def backup_host_database(
    source_db: str | Path,
    backup_root: str | Path,
    *,
    octop_checkpoint_dbs: Iterable[str | Path] = (),
    target_name: str | None = None,
) -> BackupResult:
    """在线备份 Host DB，并生成唯一备份目录和 manifest。

    target_name 仅用于测试或受控调用；省略时生成时间戳加随机后缀。目标已存在时
    返回 target_exists，不会覆盖。传入的 checkpoint DB 只按数据库逐项备份，不复制
    其内存数据或 Agent Home 文件。
    """
    source = Path(source_db).expanduser().resolve()
    if not source.is_file():
        _fail("source_missing", "Host DB 源文件不存在")
    _assert_not_secret_name(source.name)

    root = Path(backup_root).expanduser().resolve()
    if root.exists() and not root.is_dir():
        _fail("backup_root_invalid", "备份根路径不是目录")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(root, 0o700)

    if target_name is None:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        target_name = f"backup-{stamp}-{uuid.uuid4().hex[:8]}"
    target_name = _safe_component(target_name, "target_name")
    _assert_not_secret_name(target_name)
    target = root / target_name
    if target.exists():
        _fail("target_exists", "备份目标已存在，不覆盖已有数据")
    target.mkdir(mode=0o700)
    os.chmod(target, 0o700)

    checkpoint_paths: list[Path] = []
    seen_paths = {source}
    try:
        for checkpoint in octop_checkpoint_dbs:
            checkpoint_path = Path(checkpoint).expanduser().resolve()
            if not checkpoint_path.is_file():
                _fail("source_missing", "显式传入的 Octop checkpoint DB 不存在")
            _assert_not_secret_name(checkpoint_path.name)
            if checkpoint_path in seen_paths:
                _fail("duplicate_checkpoint", "同一个 checkpoint DB 不能重复备份")
            seen_paths.add(checkpoint_path)
            checkpoint_paths.append(checkpoint_path)

        checkpoint_metadata = _checkpoint_metadata(source)
        host_path = target / HOST_DB_FILENAME
        _copy_database(source, host_path)
        host_schema = _schema_metadata(host_path)

        checkpoint_entries: list[dict[str, Any]] = []
        artifacts: list[dict[str, Any]] = [
            _artifact(host_path, HOST_DB_FILENAME, "host_db"),
        ]
        for index, checkpoint_path in enumerate(checkpoint_paths, start=1):
            filename = f"octop-{index:03d}.sqlite3"
            destination = target / filename
            _copy_database(checkpoint_path, destination)
            checkpoint_schema = _schema_metadata(destination)
            if checkpoint_schema["integrity_check"] != ["ok"]:
                _fail("integrity_check_failed", "Octop checkpoint DB 完整性检查未通过")
            checkpoint_entries.append(
                {
                    "filename": filename,
                    "schema": checkpoint_schema,
                    "size": destination.stat().st_size,
                    "sha256": _file_sha256(destination),
                }
            )
            artifacts.append(_artifact(destination, filename, "octop_checkpoint_db"))

        manifest: dict[str, Any] = {
            "format": BACKUP_FORMAT,
            "format_version": MANIFEST_VERSION,
            "backup_id": target_name,
            "created_at": datetime.now(UTC).isoformat(),
            "source": {"database_filename": source.name},
            "checkpoint": checkpoint_metadata,
            "database": {
                "filename": HOST_DB_FILENAME,
                "size": host_path.stat().st_size,
                "sha256": _file_sha256(host_path),
                "schema": host_schema,
            },
            "octop_checkpoints": checkpoint_entries,
            "coverage": {
                "host_database": True,
                "octop_checkpoint_databases": [entry["filename"] for entry in checkpoint_entries],
                "octop_memory": False,
                "artifact_files": False,
                "note": "仅备份显式传入的 Host DB 与 Octop checkpoint DB；不包含 memory 或 Artifact 全量文件。",
            },
            "artifacts": artifacts,
        }
        manifest_path = _write_manifest(target, manifest)
        verify_backup(target)
        return BackupResult(
            backup_id=target_name,
            backup_dir=target,
            database_path=host_path,
            manifest_path=manifest_path,
            manifest=manifest,
        )
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise


def _prepare_restore_target(
    target_dir: Path | str | None,
    temp_parent: Path | str | None,
) -> Path:
    if target_dir is not None:
        target = Path(target_dir).expanduser().resolve()
        if target.exists():
            _fail("target_exists", "恢复目标已存在，不覆盖已有数据")
        if not target.parent.is_dir():
            _fail("target_parent_missing", "恢复目标的父目录不存在")
        target.mkdir(mode=0o700)
        return target

    parent: Path | None = None
    if temp_parent is not None:
        parent = Path(temp_parent).expanduser().resolve()
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="syncore-restore-", dir=str(parent) if parent else None)).resolve()


def _recover_active_runs(database: Path) -> int:
    connection = _connect(database)
    try:
        tables = _table_rows(connection)
        if "runs" not in tables:
            return 0
        placeholders = ",".join("?" for _ in ACTIVE_RUN_STATUSES)
        rows = connection.execute(
            f"SELECT status, COUNT(*) FROM runs WHERE status IN ({placeholders}) GROUP BY status",
            ACTIVE_RUN_STATUSES,
        ).fetchall()
        interrupted = sum(int(row[1] or 0) for row in rows)
        if interrupted:
            now = datetime.now(UTC).isoformat()
            connection.execute(
                f"UPDATE runs SET status='interrupted', error=?, updated_at=? WHERE status IN ({placeholders})",
                ("恢复验证：Run 已中断", now, *ACTIVE_RUN_STATUSES),
            )
            if "approvals" in tables:
                connection.execute(
                    "UPDATE approvals SET status='cancelled', resolved_at=?, updated_at=? "
                    "WHERE status IN ('pending', 'responding')",
                    (now, now),
                )
            connection.commit()
        return interrupted
    except sqlite3.DatabaseError as exc:
        raise BackupError("recovery_failed", "临时副本 Run 恢复失败") from exc
    finally:
        connection.close()


def restore_backup(
    backup_dir: str | Path,
    *,
    target_dir: str | Path | None = None,
    temp_parent: str | Path | None = None,
    recover_runs: bool = True,
) -> RestoreResult:
    """把备份恢复到新临时目录并验证；绝不写回 Host DB。

    默认在系统临时目录创建独立目录。target_dir 仅允许全新路径，存在即失败。
    临时副本会执行 integrity_check、foreign_key_check、关键表检查；recover_runs
    为真时把备份时仍活动的 Run 改为 interrupted，模拟重启恢复，但只改临时副本。
    """
    directory = Path(backup_dir).expanduser().resolve()
    manifest = verify_backup(directory)
    source_database = _safe_join(directory, str(manifest["database"]["filename"]), "database.filename")
    target = _prepare_restore_target(target_dir, temp_parent)
    destination = target / HOST_DB_FILENAME
    try:
        shutil.copyfile(source_database, destination)
        os.chmod(destination, 0o600)
        schema_before = _schema_metadata(destination)
        if schema_before["integrity_check"] != ["ok"]:
            _fail("integrity_check_failed", "恢复副本 integrity_check 未通过")
        if schema_before["foreign_key_violations"]:
            _fail("foreign_key_violations", "恢复副本存在外键违规")
        if schema_before["missing_tables"]:
            _fail("missing_key_tables", "恢复副本缺少关键表")
        if not schema_before["run_statuses_valid"]:
            _fail("invalid_run_status", "恢复副本包含未知 Run 状态")

        interrupted = _recover_active_runs(destination) if recover_runs else 0
        schema_after = _schema_metadata(destination)
        if schema_after["integrity_check"] != ["ok"] or schema_after["foreign_key_violations"]:
            _fail("integrity_check_failed", "恢复后的临时副本校验失败")
        return RestoreResult(
            backup_dir=directory,
            restore_dir=target,
            database_path=destination,
            manifest=manifest,
            integrity_check="ok",
            foreign_key_violations=schema_after["foreign_key_violations"],
            schema_before=schema_before,
            schema_after=schema_after,
            run_statuses_before=schema_before["run_statuses"],
            run_statuses_after=schema_after["run_statuses"],
            interrupted_runs=interrupted,
        )
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise


def remove_restore(result: RestoreResult) -> None:
    """清理调用方不再需要的临时恢复目录。"""
    shutil.rmtree(result.restore_dir, ignore_errors=True)
