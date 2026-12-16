"""维护窗口内复制受管运行文件，恢复时只在新副本上结算活动 Run。"""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from artifacts import _is_sensitive, change_set_patch_filename, spool_attempt_directory, spool_filename
from backup import (
    BACKUP_FORMAT,
    HOST_DB_FILENAME,
    MANIFEST_FILENAME,
    BackupError,
    BackupResult,
    _artifact,
    _assert_not_secret_name,
    _connect,
    _copy_database,
    _file_sha256,
    _is_secret_name,
    _manifest_digest,
    _ownership_metadata,
    _prepare_restore_target,
    _safe_component,
    _schema_metadata,
    _write_manifest,
    verify_backup,
)
from domain.policy import is_sensitive_name
from domain.run_attempts import TERMINAL_ATTEMPT_STATUSES, TERMINAL_INVOCATION_STATUSES
from migration_revisions import CONTRACT_REVISION, FUNCTIONAL_HEAD, is_at_or_after
from migrations_runner import run_migrations
from sqlite_config import OWNER_RESTORE_APPLICATION_ID
from store import WorkbenchStore

_FORMAT = "syncore-owner-offline-backup"
_RUNTIME_FILES = {"memory.sqlite": "memory", "checkpoints.sqlite": "checkpoints"}
_OWNER_DIRS = {"workspace": "workspaces", "expert": "experts", "workspace_expert": "participants"}


logger = logging.getLogger("syncore.workbench.owner_backup")


@contextmanager
def _operation(event: str) -> Iterator[None]:
    """沿用调用方日志上下文，避免输出原目录、清单或异常正文。"""
    try:
        yield
    except BaseException as exc:
        code = exc.code if isinstance(exc, BackupError) else type(exc).__name__
        logger.warning(event, extra={"event": f"{event}.failed", "context": {"code": code}})
        raise
    else:
        logger.info(event, extra={"event": f"{event}.completed"})


@dataclass(frozen=True)
class OwnerRestoreResult:
    restore_dir: Path
    database_path: Path
    interrupted_runs: int
    coverage: dict[str, bool]
    degraded_reason: str | None = None
    read_only: bool = True
    requires_rebind: bool = True

    @contextmanager
    def open_database(self) -> Iterator[sqlite3.Connection]:
        """只读打开已结算的副本，不触发启动迁移或再次结算。"""
        with closing(sqlite3.connect(f"{self.database_path.as_uri()}?mode=ro", uri=True)) as connection:
            yield connection


@contextmanager
def _new_directory(target: Path) -> Iterator[Path]:
    if target.is_symlink():
        raise BackupError("target_exists", "目标不能是符号链接")
    directory = _prepare_restore_target(target, None)
    try:
        yield directory
    except BaseException as exc:
        shutil.rmtree(directory, ignore_errors=True)
        if isinstance(exc, (OSError, sqlite3.Error, SQLAlchemyError)):
            raise BackupError("backup_io_failed", "无法读取或写入所有者备份") from exc
        raise


def _identity(path: Path) -> tuple[int, ...]:
    info = path.lstat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _copy_file(source: Path, target: Path) -> dict[str, Any]:
    before = _identity(source)
    if source.is_symlink() or not source.is_file():
        raise BackupError("artifact_invalid", "备份仅允许普通文件")
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with source.open("rb") as reader, target.open("xb") as writer:
        shutil.copyfileobj(reader, writer)
    target.chmod(0o600)
    size = target.stat().st_size
    if size != before[2]:
        raise BackupError("artifact_size_mismatch", "文件复制不完整")
    digest = _file_sha256(target)
    if before != _identity(source):
        raise BackupError("source_changed", "复制期间源文件发生变化")
    return {"size": size, "sha256": digest}


def _excluded(name: str) -> bool:
    lower = name.lower()
    return (
        _is_secret_name(name)
        or _is_sensitive((name,))
        or is_sensitive_name(lower, directory=True)
        or is_sensitive_name(lower, directory=False)
        or lower in {"credentials", "secrets"}
    )


def _check_runtime_pages(source: Path, db: sqlite3.Connection) -> None:
    if not source.is_file():
        raise BackupError("artifact_invalid", "运行文件必须是普通文件")
    with source.open("rb") as reader:
        if reader.read(16) != b"SQLite format 3\x00":
            raise BackupError("database_invalid", "运行库缺少完整 SQLite 文件头")
    # SQLite 读取不足一页时可能补零，完整性检查不能代替源文件页边界校验。
    page_size = db.execute("PRAGMA page_size").fetchone()[0]
    if source.stat().st_size % page_size:
        raise BackupError("database_invalid", "运行库末页不完整")


def _copy_runtime_database(source: Path, target: Path) -> dict[str, Any]:
    # SQLite 文件可能仍有已提交的 WAL 页，不能只复制主文件。
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = Path(f"{source}{suffix}")
        if sidecar.is_symlink():
            raise BackupError("artifact_invalid", "SQLite 旁路文件不能是符号链接")
        if sidecar.exists() and (not sidecar.is_file() or sidecar.stat().st_nlink != 1):
            raise BackupError("artifact_invalid", "SQLite 旁路文件必须是独立的普通文件")
    # 停写且已关闭的 WAL 库无需创建 -shm/-wal，避免只读备份改动原目录。
    uri = f"{source.as_uri()}?mode=ro"
    if not Path(f"{source}-wal").exists() and not Path(f"{source}-journal").exists():
        uri += "&immutable=1"
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(uri, uri=True)) as original, closing(_connect(target)) as db:
        _check_runtime_pages(source, original)
        original.backup(db, pages=256)
        db.execute("PRAGMA journal_mode=DELETE").fetchall()
    target.chmod(0o600)
    return {"size": target.stat().st_size, "sha256": _file_sha256(target)}


def _check_runtime_copy(path: Path) -> bool:
    """校验已落盘的独立副本，并按 Octop 的表声明识别同库 checkpoint。"""
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)) as db:
        _check_runtime_pages(path, db)
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise BackupError("database_invalid", "运行库完整性校验失败")
        return (
            db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='checkpoints'").fetchone() is not None
        )


def _runtime_files(
    home: Path, sources: dict[Path, tuple[int, ...]] | None, *, workspace: bool = False
) -> Iterator[tuple[Path, str]]:
    for base in (home, home / ".octop"):
        if base.is_symlink():
            raise BackupError("agent_home_invalid", "运行目录不能是符号链接")
        if sources is not None and base.is_dir():
            sources[base] = _identity(base)
        for name, category in _RUNTIME_FILES.items():
            path = base / name
            if path.exists(follow_symlinks=False):
                wal = Path(f"{path}-wal")
                if sources is not None and wal.exists():
                    sources[wal] = _identity(wal)
                yield path, category

    memory = home / "MEMORY.md"
    if memory.exists(follow_symlinks=False):
        yield memory, "memory"

    def artifacts(directory: Path) -> Iterator[tuple[Path, str]]:
        if sources is not None:
            sources[directory] = _identity(directory)
        for path in sorted(directory.iterdir()):
            if _excluded(path.name):
                continue
            _safe_component(path.name, "artifact")
            if path.is_symlink():
                raise BackupError("artifact_invalid", "产物不能是符号链接")
            if path.is_dir():
                yield from artifacts(path)
            else:
                yield path, "artifact_files"

    root = home / "artifacts"
    if root.is_symlink():
        raise BackupError("artifact_invalid", "产物目录不能是符号链接")
    if root.exists():
        yield from artifacts(root)
    if workspace:
        # 参与实例只由 workspace_experts 独立声明，绝不递归扫描整个 runtime。
        shared = home / "shared"
        if shared.exists(follow_symlinks=False):
            yield from _runtime_files(shared, sources)


def _artifact_path(row: sqlite3.Row) -> Path | None:
    kind = row["root_kind"] or "agent_home"
    if kind in {"agent_home", "workspace"}:
        parts = tuple(_safe_component(part, "artifact") for part in row["relative_path"].split("/"))
        if any(_excluded(part) for part in parts):
            return None
        if kind == "workspace":
            if not row["workspace_root"] or not row["content_hash"]:
                raise BackupError("artifact_invalid", "Workspace 产物缺少工作根或内容摘要")
            return Path(*parts)
        if parts[0] in {"participants", "execution_spool", "change_set_patch", "workspace_artifacts"}:
            raise BackupError("artifact_invalid", "普通产物不得跨入独立受管目录")
        return Path(*parts)
    if (
        kind not in {"execution_spool", "change_set_patch"}
        or row["relative_path"]
        or not row["attempt_id"]
        or not row["content_hash"]
        or row["snapshot_runtime"] != row["runtime_id"]
    ):
        raise BackupError("artifact_invalid", "受管产物的执行身份或文件信息无效")
    try:
        if kind == "execution_spool":
            return Path(kind, spool_attempt_directory(row["attempt_id"]), spool_filename(row["id"]))
        filename = change_set_patch_filename(row["id"])
    except ValueError as exc:
        raise BackupError("artifact_invalid", "受管产物 ID 无效") from exc
    try:
        metadata = json.loads(row["change_set_metadata"] or "null")
    except ValueError as exc:
        raise BackupError("artifact_invalid", "无法解析 patch 元数据") from exc
    if (
        not isinstance(metadata, dict)
        or metadata.get("patch_sha256") != row["content_hash"]
        or metadata.get("patch_size") != row["size"]
    ):
        raise BackupError("artifact_invalid", "patch 摘要不匹配")
    if not row["size"] and "finalize_failed" in metadata.get("limitations", []):
        return None
    return Path(kind, filename)


def _registered_files(db: sqlite3.Connection) -> dict[tuple[str, str], dict[Path, list[sqlite3.Row]]]:
    db.row_factory = sqlite3.Row
    rows = db.execute(
        "SELECT a.*, r.scope_kind, r.scope_id, r.runtime_id, "
        "s.runtime_id AS snapshot_runtime, s.runtime_home AS snapshot_home, "
        # workspace 标识文件相对工作根，直属 Expert 产物的会话所有者仍是 Expert。
        "CASE WHEN r.scope_kind = 'expert' AND a.expert_owner_id = r.scope_id "
        "AND s.scope_kind = r.scope_kind AND s.scope_id = r.scope_id AND s.runtime_id = r.runtime_id "
        "AND s.workspace_id IS r.workspace_id THEN s.working_root "
        "WHEN r.scope_kind != 'expert' THEN w.root_path END AS workspace_root, "
        "we.id AS participant, c.runtime_home AS workspace_home "
        "FROM artifacts a JOIN runs r ON r.id = a.run_id "
        "LEFT JOIN run_attempts t ON t.id = a.attempt_id AND t.run_id = r.id "
        "LEFT JOIN execution_snapshots s ON s.id = t.execution_snapshot_id AND s.run_id = r.id "
        "LEFT JOIN workspaces w ON w.id = a.workspace_id AND w.id = r.workspace_id "
        "LEFT JOIN workspace_runtime_configs c ON c.workspace_id = w.id "
        "LEFT JOIN workspace_experts we ON we.id = r.runtime_id ORDER BY a.id"
    )
    registered = {}
    for row in rows:
        path = _artifact_path(row)
        if path is not None:
            if row["root_kind"] == "workspace":
                if row["scope_kind"] == "expert":
                    owner = ("expert_artifacts", row["expert_owner_id"])
                else:
                    owner = ("workspace_artifacts", row["workspace_id"])
            elif row["scope_kind"] == "workspace_expert" and row["participant"] is None:
                # 终态及每次 Attempt 的归属由 Host 快照的 _ownership_metadata 统一核验。
                participant = Path("participants") / _safe_component(row["runtime_id"], "runtime_id")
                if not row["workspace_home"] or row["snapshot_home"] != str(Path(row["workspace_home"]) / participant):
                    raise BackupError("runtime_mapping_missing", "已删除实例的历史运行目录不匹配")
                owner = ("participant_history", row["workspace_id"])
                path = participant / path
            else:
                owner = (row["scope_kind"], row["scope_id"])
            registered.setdefault(owner, {}).setdefault(path, []).append(row)
    return registered


@dataclass(frozen=True)
class _FilePlan:
    source: Path
    name: Path
    category: str
    records: list[sqlite3.Row]


@dataclass(frozen=True)
class _ComponentPlan:
    kind: str
    owner_id: str
    runtime_id: str
    relative: Path
    files: list[_FilePlan]
    exclusions: list[dict[str, str]]


def _plan_components(
    database: Path, target: Path, *, backup: Path | None = None, sources: dict[Path, tuple[int, ...]] | None = None
) -> list[_ComponentPlan]:
    with closing(_connect(database)) as connection:
        owners = connection.execute(
            "SELECT 'workspace', workspace_id, runtime_id, runtime_home FROM workspace_runtime_configs "
            "UNION ALL SELECT 'expert', id, id, agent_home FROM experts "
            "UNION ALL SELECT 'workspace_expert', id, id, runtime_home FROM workspace_experts ORDER BY 1, 2"
        ).fetchall()
        registered = _registered_files(connection)
    if len({Path(row[3]) for row in owners}) != len(owners):
        raise BackupError("agent_home_duplicate", "不同所有者不能共用运行目录")
    # 先记录所有声明文件，再开始复制，覆盖尚未复制或已经复制的源变化。
    plans = []
    for kind, owner_id, runtime_id, original in owners:
        relative = Path("components") / _OWNER_DIRS[kind] / _safe_component(runtime_id, "runtime_id")
        # 恢复只从备份内的受管相对路径取文件，不访问数据库中的历史绝对路径。
        home = backup / relative if backup is not None else Path(original)
        if not home.is_absolute() or home.resolve() != home or not home.is_dir() or target.is_relative_to(home):
            raise BackupError("agent_home_invalid", "运行目录缺失、重叠或包含符号链接")
        declared = registered.pop((kind, owner_id), {})
        paths = dict(_runtime_files(home, sources, workspace=kind == "workspace"))
        for name in declared:
            paths.setdefault(home / name, "artifact_files")
        files = [
            _FilePlan(path, path.relative_to(home), category, declared.get(path.relative_to(home), []))
            for path, category in paths.items()
        ]
        exclusions = []
        if kind == "workspace":
            # 已删除实例仅保留快照声明的历史文件，不枚举旧 Home 或再建实例。
            for name, records in registered.pop(("participant_history", owner_id), {}).items():
                path = home / name
                if path.resolve() != path:
                    raise BackupError("artifact_invalid", "历史产物路径不能包含符号链接")
                if path.exists(follow_symlinks=False):
                    files.append(_FilePlan(path, name, "artifact_files", records))
                else:
                    exclusions.extend({"reason": "participant_deleted", "artifact_id": row["id"]} for row in records)
                    if sources is not None:
                        parent = next(parent for parent in path.parents if parent.exists())
                        sources.setdefault(parent, _identity(parent))
        if kind in {"workspace", "expert"}:
            # 只按登记路径取工作根产物，独立存放以免与同名运行文件冲突。
            for name, records in registered.pop((f"{kind}_artifacts", owner_id), {}).items():
                if any(row["workspace_root"] != records[0]["workspace_root"] for row in records):
                    raise BackupError("artifact_invalid", "同一产物路径对应多个工作根")
                archived = Path("workspace_artifacts") / name
                source = home / archived if backup is not None else Path(records[0]["workspace_root"]) / name
                files.append(_FilePlan(source, archived, "artifact_files", records))
        for item in files:
            path = item.source
            if path.resolve() != path or not path.is_file() or path.is_symlink() or path.lstat().st_nlink != 1:
                raise BackupError("artifact_invalid", "受管文件路径不能包含符号链接")
            if sources is not None:
                sources[path] = _identity(path)
                sources.setdefault(path.parent, _identity(path.parent))
        plans.append(_ComponentPlan(kind, owner_id, runtime_id, relative, files, exclusions))
    if registered:
        raise BackupError("runtime_mapping_missing", "受管产物缺少运行目录映射")

    return plans


def _copy_components(plans: list[_ComponentPlan], target: Path, *, restoring: bool = False) -> list[dict[str, Any]]:
    components = []
    for plan in plans:
        output = target / plan.relative
        output.mkdir(mode=0o700, parents=True)
        files = []
        for item in plan.files:
            destination = output / item.name
            runtime_db = item.category == _RUNTIME_FILES.get(item.source.name)
            if runtime_db and not restoring:
                metadata = _copy_runtime_database(item.source, destination)
            else:
                metadata = _copy_file(item.source, destination)
            if runtime_db and _check_runtime_copy(destination) and item.category == "memory":
                metadata["contains_checkpoints"] = True
            for row in item.records:
                if row["size"] != metadata["size"] or (
                    row["content_hash"] and row["content_hash"] != metadata["sha256"]
                ):
                    raise BackupError("artifact_mismatch", "产物文件与 Host DB 登记的大小或摘要不匹配")
            files.append({"path": item.name.as_posix(), "kind": item.category, **metadata})
        components.append(
            {
                "owner_kind": plan.kind,
                "owner_id": plan.owner_id,
                "runtime_id": plan.runtime_id,
                "path": plan.relative.as_posix(),
                "files": files,
            }
        )
    return components


def _exclusions(plans: list[_ComponentPlan]) -> list[dict[str, str]]:
    return [
        {"reason": "credentials_excluded"},
        {"reason": "ordinary_workspace_excluded"},
        *(item for plan in plans for item in plan.exclusions),
    ]


def _coverage(components: list[dict[str, Any]]) -> dict[str, bool]:
    included = set()
    for component in components:
        for item in component["files"]:
            included.add(item["kind"])
            if item.get("contains_checkpoints"):
                included.add("checkpoints")
    return {"host_database": True, **{kind: kind in included for kind in ("memory", "checkpoints", "artifact_files")}}


def _checked_schema(database: Path) -> dict[str, Any]:
    schema = _schema_metadata(database)
    if schema["integrity_check"] != ["ok"] or schema["foreign_key_violations"] or schema["missing_tables"]:
        raise BackupError("database_invalid", "Host DB 完整性、外键或必需表校验失败")
    if not schema["run_statuses_valid"]:
        raise BackupError("invalid_run_status", "备份数据库包含未知 Run 状态")
    _ownership_metadata(database)
    return schema


def _verify_recovery(database: Path) -> None:
    schema = _checked_schema(database)
    if schema["active_runs"]:
        raise BackupError("recovery_failed", "恢复后仍有活动 Run")
    with closing(_connect(database)) as connection:
        for table, terminal in (
            ("run_attempts", TERMINAL_ATTEMPT_STATUSES),
            ("agent_invocations", TERMINAL_INVOCATION_STATUSES),
        ):
            if table in schema["tables"]:
                statuses = connection.execute(f"SELECT DISTINCT status FROM {table}")
                if any(status not in terminal for (status,) in statuses):
                    raise BackupError("recovery_failed", "恢复后 Attempt 或 Invocation 未结算")


@_operation("owner_backup")
def backup_owner_offline(
    source_db: str | Path,
    backup_root: str | Path,
    *,
    maintenance_mode: bool = False,
    target_name: str | None = None,
) -> BackupResult:
    """调用方须先停止新准入与所有写入，并保持维护模式至清单发布。"""
    if maintenance_mode is not True:
        raise BackupError("maintenance_mode_required", "所有者备份必须显式进入维护模式")
    source = _direct_path(source_db)
    if not source.is_file():
        raise BackupError("source_missing", "Host DB 源文件不存在")
    _assert_not_secret_name(source.name)
    name = _safe_component(target_name if target_name is not None else f"owner-{uuid.uuid4().hex}", "target_name")
    _assert_not_secret_name(name)
    root = _direct_path(backup_root)
    destination = root / name
    if destination.exists(follow_symlinks=False):
        raise BackupError("target_exists", "备份目标已存在")
    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".owner-", dir=root))
    except OSError as exc:
        raise BackupError("backup_io_failed", "无法创建备份临时目录") from exc
    try:
        return _publish_backup(source, staging, destination)
    except BaseException as exc:
        shutil.rmtree(staging, ignore_errors=True)
        if isinstance(exc, (OSError, sqlite3.Error)):
            raise BackupError("backup_io_failed", "无法读取或写入所有者备份") from exc
        raise


def _publish_backup(source: Path, target: Path, destination: Path) -> BackupResult:
    name = destination.name
    with closing(_connect(source)) as monitor:
        sources = {source: _identity(source)}
        version = monitor.execute("PRAGMA data_version").fetchone()
        database = target / HOST_DB_FILENAME
        plans = _plan_components(source, target, sources=sources)
        _copy_database(source, database)
        schema = _checked_schema(database)
        components = _copy_components(plans, target)
        manifest = {
            "format": _FORMAT,
            "format_version": 1,
            "backup_id": name,
            "alembic_version": schema["alembic_version"],
            "consistency": {"mode": "maintenance"},
            "database": _artifact(database, HOST_DB_FILENAME, "host_db"),
            "coverage": _coverage(components),
            "exclusions": _exclusions(plans),
            "components": components,
        }
        manifest["manifest_sha256"] = _manifest_digest(manifest)
        _write_manifest(target, manifest)
        if any(_identity(path) != identity for path, identity in sources.items()):
            raise BackupError("source_changed", "备份期间源文件发生变化")
        if monitor.execute("PRAGMA data_version").fetchone() != version:
            raise BackupError("source_changed", "备份期间 Host DB 发生变化")
    if destination.exists(follow_symlinks=False):
        raise BackupError("target_exists", "备份目标已存在")
    target.rename(destination)
    return BackupResult(name, destination, destination / HOST_DB_FILENAME, destination / MANIFEST_FILENAME, manifest)


def _direct_path(raw: str | Path) -> Path:
    path = Path(raw).expanduser().absolute()
    if ".." in path.parts or any(part.is_symlink() for part in (path, *path.parents)):
        raise BackupError("path_invalid", "目录不能包含父级跳转或符号链接")
    return path


def _check_restore_target(backup: Path, target: Path) -> None:
    if target.is_relative_to(backup):
        raise BackupError("target_invalid", "恢复目录必须与备份目录隔离")
    database = backup / HOST_DB_FILENAME
    if database.is_symlink() or not database.is_file():
        raise BackupError("database_invalid", "缺少有效的 Host DB")
    # 在创建任何目录前只比较历史路径文本，不打开、解析或创建历史目录。
    try:
        with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro&immutable=1", uri=True)) as db:
            homes = {Path(home) for (home,) in db.execute("SELECT root_path FROM workspaces") if home}
            for workspace, home in db.execute("SELECT workspace_id, runtime_home FROM workspace_runtime_configs"):
                path = Path(home)
                homes.add(path)
                if path.parts[-3:] == ("workspaces", workspace, "runtime"):
                    homes.add(path.parents[2])
            for expert, home, working_root in db.execute("SELECT id, agent_home, working_root FROM experts"):
                if working_root:
                    homes.add(Path(working_root))
                path = Path(home)
                homes.add(path)
                if path.parts[-2:] == ("experts", expert):
                    homes.add(path.parents[1])
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workspace_experts'").fetchone():
                homes.update(Path(home) for (home,) in db.execute("SELECT runtime_home FROM workspace_experts"))
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='execution_snapshots'").fetchone():
                for work, runtime in db.execute("SELECT working_root, runtime_home FROM execution_snapshots"):
                    homes.update(Path(root) for root in (work, runtime) if root)
            if any(target.is_relative_to(home) for home in homes):
                raise BackupError("target_invalid", "恢复目录不能位于原数据根、运行目录或 Workspace 中")
    except sqlite3.Error as exc:
        raise BackupError("database_invalid", "无法读取备份所有权信息") from exc


@_operation("owner_restore")
def restore_owner_backup(backup_dir: str | Path, *, target_dir: str | Path) -> OwnerRestoreResult:
    """只恢复到全新目录，历史路径保留为原始事实，执行前必须重新绑定。"""
    backup = _direct_path(backup_dir)
    manifest_path = backup / MANIFEST_FILENAME
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise BackupError("manifest_missing", "缺少有效的所有者备份清单")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise BackupError("manifest_invalid", "无法读取所有者备份清单") from exc
    if not isinstance(manifest, dict):
        raise BackupError("manifest_invalid", "清单必须是对象")
    for path in backup.rglob("*"):
        if path.is_symlink() or (not path.is_dir() and (not path.is_file() or path.lstat().st_nlink != 1)):
            raise BackupError("artifact_invalid", "备份中不允许链接或特殊文件")
    legacy = manifest.get("format") == BACKUP_FORMAT
    if legacy:
        manifest = verify_backup(backup)
        if manifest["octop_checkpoints"]:
            raise BackupError("manifest_invalid", "带独立 checkpoint 的旧备份请使用 restore_backup")
    elif (
        manifest.get("format") != _FORMAT
        or manifest.get("format_version") != 1
        or manifest.get("consistency") != {"mode": "maintenance"}
        or manifest.get("manifest_sha256") != _manifest_digest(manifest)
    ):
        raise BackupError("manifest_invalid", "所有者备份清单格式或摘要不匹配")
    target = _direct_path(target_dir)
    _check_restore_target(backup, target)
    with _new_directory(target) as directory:
        # SQLAlchemy 将问号后的路径解析为连接参数，必须避免误开隔离根之外的库。
        if "?" in str(directory):
            raise BackupError("target_invalid", "恢复目录不能包含 SQLite URL 查询分隔符")
        database = directory / f".restoring-{uuid.uuid4().hex}"
        metadata = _copy_file(backup / HOST_DB_FILENAME, database)
        expected = manifest.get("database")
        if legacy:
            expected = {key: expected[key] for key in ("filename", "size", "sha256")}
        else:
            metadata["kind"] = "host_db"
        if {"filename": HOST_DB_FILENAME, **metadata} != expected:
            raise BackupError("database_hash_mismatch", "Host DB 与清单不匹配")
        schema = _checked_schema(database)
        plans = [] if legacy else _plan_components(database, directory, backup=backup)
        components = _copy_components(plans, directory, restoring=True)
        coverage = _coverage(components)
        if not legacy and (
            components != manifest.get("components")
            or _exclusions(plans) != manifest.get("exclusions")
            or coverage != manifest.get("coverage")
            or schema["alembic_version"] != manifest.get("alembic_version")
        ):
            raise BackupError("component_mismatch", "所有者映射或运行文件与清单不匹配")
        url = f"sqlite:///{database.as_posix()}"
        revision = schema["alembic_version"]
        if legacy and revision != FUNCTIONAL_HEAD:
            # 旧版缺少副作用账本等当前结算所需的表。只升级已通过 contract 的隔离副本。
            if not is_at_or_after(revision, CONTRACT_REVISION):
                raise BackupError("legacy_backup_incompatible", "未通过契约迁移的备份请按原迁移手册处理")
            run_migrations(url, FUNCTIONAL_HEAD)
        store = WorkbenchStore(url, data_dir=directory)
        try:
            interrupted = store.interrupt_active_runs()
        finally:
            store.engine.dispose()
        _verify_recovery(database)
        # 结算和标识都必须落在主文件，不能依赖移动时可能丢失的 WAL。
        with closing(_connect(database)) as db:
            if db.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
                raise BackupError("recovery_failed", "隔离副本仍有未落盘的 WAL")
            db.execute(f"PRAGMA application_id={OWNER_RESTORE_APPLICATION_ID}")
            if db.execute("PRAGMA application_id").fetchone() != (OWNER_RESTORE_APPLICATION_ID,):
                raise BackupError("recovery_failed", "隔离副本只读标识写入失败")
        database = database.rename(directory / HOST_DB_FILENAME)
        return OwnerRestoreResult(
            directory, database, interrupted, coverage, degraded_reason="host_database_only" if legacy else None
        )
