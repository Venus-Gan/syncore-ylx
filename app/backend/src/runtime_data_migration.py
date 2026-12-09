"""H2-04 受控运行数据迁移：复制 Home、映射 memory namespace 并切换 DB 指针。

本步骤在 Alembic 0017 之后、Host 对外服务之前执行。它不做历史迁移改写，只读取
WRC/Expert/旧映射，把旧 Agent Home 的白名单运行数据复制到新 Home，全部校验通过
后才更新 workspace_runtime_configs.runtime_home 与 experts.agent_home。
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from runtime_homes import (
    JOURNAL_DIR,
    RuntimeHomeError,
    ensure_private_dir,
    ensure_private_dir_within,
    expert_runtime_home,
    load_journal,
    workspace_runtime_home,
    write_journal,
)
from runtime_request import runtime_memory_namespace
from runtime_sqlite_migration import copy_runtime_database

logger = logging.getLogger("syncore.workbench.migration")

ROOT_RUNTIME_FILES = ("AGENTS.md", "BOOTSTRAP.md", "MEMORY.md", "USER.md", "PROACTIVE.md")
OCTOP_TREE_DIRS = ("agents", "sessions")
_MUTABLE_OCTOP_PREFIXES = (".octop/agents/", ".octop/sessions/")
_SENSITIVE_DIRS = {".aws", ".git", ".gnupg", ".octop", ".ssh"}
_SENSITIVE_NAMES = {
    ".env",
    ".git-credentials",
    ".netrc",
    ".npmrc",
    ".pypirc",
    "auth.json",
    "credentials.json",
    "providers.yaml",
    "providers.yml",
    "secrets.json",
    "secrets.json.bak",
    "id_rsa",
    "id_ed25519",
}
_SENSITIVE_SUFFIXES = (".key", ".pem", ".p12", ".pfx")


class RuntimeDataMigrationError(RuntimeError):
    """运行数据复制失败；code 稳定，reason 只作展示。"""

    def __init__(self, code: str, reason: str):
        self.code = code
        self.reason = reason
        super().__init__(f"h2_runtime_migration_failed: {reason}")


def _fail(reason: str, *, code: str = "runtime_data_migration_failed") -> None:
    raise RuntimeDataMigrationError(code, reason)


@dataclass(frozen=True)
class RuntimeTarget:
    key: str
    kind: str
    owner_id: str
    runtime_id: str
    legacy_runtime_id: str
    source_home: Path
    target_home: Path
    expected_threads: frozenset[str]
    artifact_paths: tuple[str, ...]
    expected_owner: str
    run_count: int


@dataclass
class _PreparedTarget:
    target: RuntimeTarget
    staging: Path
    entry: dict[str, Any] = field(default_factory=dict)


def _iso_now() -> str:
    return datetime.now(UTC).isoformat()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ensure_within(path: Path, root: Path) -> None:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError as exc:
        raise RuntimeDataMigrationError("runtime_data_outside_root", "路径超出应用数据根") from exc


def _assert_no_symlink(path: Path, root: Path) -> None:
    current = path
    while current != root and current != current.parent:
        if current.is_symlink():
            _fail(f"运行数据包含符号链接: {current.name}")
        current = current.parent
    if root.is_symlink():
        _fail("Agent Home 不能是符号链接")


def _artifact_parts(raw: str) -> tuple[str, ...]:
    text = str(raw).strip().replace("\\", "/")
    windows = PureWindowsPath(text)
    if text.startswith("/") or windows.is_absolute() or windows.drive or windows.root:
        _fail("Artifact 路径不是受控相对路径")
    parts = tuple(part for part in PurePosixPath(text).parts if part not in ("", "."))
    if not parts or any(part == ".." for part in parts):
        _fail("Artifact 路径越界")
    lowered = tuple(part.lower() for part in parts)
    name = lowered[-1]
    if any(part in _SENSITIVE_DIRS for part in lowered):
        _fail("Artifact 路径属于敏感目录")
    if (
        name in _SENSITIVE_NAMES
        or name.startswith((".env.", "providers.yaml.import-", "providers.yml.import-"))
        or name.endswith(_SENSITIVE_SUFFIXES)
    ):
        _fail("Artifact 路径属于敏感文件")
    return parts


def _is_mutable_path(relative: str) -> bool:
    return relative.startswith(_MUTABLE_OCTOP_PREFIXES)


def _copy_file(
    source: Path,
    destination: Path,
    source_home: Path,
    manifest: dict[str, dict[str, Any]],
) -> None:
    _assert_no_symlink(source, source_home)
    if not source.is_file():
        _fail(f"白名单文件不存在: {source.relative_to(source_home).as_posix()}")
    relative = source.relative_to(source_home).as_posix()
    source_size = source.stat().st_size
    source_digest = _sha256_file(source)
    if relative in manifest:
        if manifest[relative]["source_sha256"] != source_digest:
            _fail(f"同一路径出现不同内容: {relative}")
        return
    ensure_private_dir(destination.parent)
    shutil.copy2(source, destination)
    os.chmod(destination, 0o600)
    target_size = destination.stat().st_size
    target_digest = _sha256_file(destination)
    if target_size != source_size or target_digest != source_digest:
        _fail(f"文件复制后内容与源不一致: {relative}", code="runtime_data_copy_mismatch")
    manifest[relative] = {
        "source_size": source_size,
        "source_sha256": source_digest,
        "target_size": target_size,
        "target_sha256": target_digest,
        "mutable": _is_mutable_path(relative),
        "database": False,
    }


def _copy_tree(
    source_dir: Path,
    target_dir: Path,
    source_home: Path,
    manifest: dict[str, dict[str, Any]],
) -> None:
    if not source_dir.exists():
        return
    if source_dir.is_symlink() or not source_dir.is_dir():
        _fail(f"运行目录不合法: {source_dir.relative_to(source_home).as_posix()}")
    for current, dirnames, filenames in os.walk(source_dir, followlinks=False):
        current_path = Path(current)
        for dirname in list(dirnames):
            child = current_path / dirname
            if child.is_symlink():
                _fail(f"运行目录包含符号链接: {child.relative_to(source_home).as_posix()}")
        for filename in filenames:
            source = current_path / filename
            relative = source.relative_to(source_dir)
            _copy_file(source, target_dir / relative, source_home, manifest)


def _has_checkpoint_table(database: Path) -> bool:
    if not database.is_file() or database.is_symlink():
        return False
    connection = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return (
            connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'checkpoints'").fetchone()
            is not None
        )
    finally:
        connection.close()


def _validate_required_runtime_state(target: RuntimeTarget) -> None:
    if target.run_count <= 0:
        return
    memory = target.source_home / ".octop" / "memory.sqlite"
    checkpoints = target.source_home / ".octop" / "checkpoints.sqlite"
    if not memory.is_file() or memory.is_symlink():
        _fail("有历史 Run 的运行作用域缺少 memory.sqlite", code="runtime_data_memory_missing")
    if not _has_checkpoint_table(memory) and not _has_checkpoint_table(checkpoints):
        _fail("有历史 Run 的运行作用域缺少可解析 checkpoint", code="runtime_data_checkpoint_missing")


def _verify_staged_files(staging: Path) -> None:
    if not staging.is_dir():
        _fail("staging Home 不存在")
    for path in staging.rglob("*"):
        if path.is_symlink():
            _fail(f"staging 包含符号链接: {path.relative_to(staging).as_posix()}")


def _reject_symlinks(root: Path) -> None:
    for path in root.rglob("*"):
        if path.is_symlink():
            _fail(f"目标 Home 包含符号链接: {path.relative_to(root).as_posix()}")


def _files_map(root: Path) -> dict[str, tuple[int, str]]:
    result: dict[str, tuple[int, str]] = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            _fail(f"目标 Home 包含符号链接: {path.relative_to(root).as_posix()}")
        if path.is_dir():
            continue
        if not path.is_file():
            _fail(f"目标 Home 包含不支持的路径: {path.relative_to(root).as_posix()}")
        result[path.relative_to(root).as_posix()] = (path.stat().st_size, _sha256_file(path))
    return result


def _assert_target_matches_staging(staging: Path, target_home: Path) -> None:
    staging_files = _files_map(staging)
    target_files = _files_map(target_home)
    if staging_files != target_files:
        missing = sorted(set(staging_files) - set(target_files))
        extra = sorted(set(target_files) - set(staging_files))
        detail = f"缺失 {missing[:3]}，多余 {extra[:3]}"
        _fail(f"目标 Home 无 journal 且与源复制结果不一致: {detail}", code="runtime_data_target_mismatch")


def _prepare_target(
    target: RuntimeTarget,
    staging: Path,
    *,
    data_root: Path,
    owner_by_thread: dict[str, str],
) -> dict[str, Any]:
    ensure_private_dir_within(staging, data_root, create=True)
    manifest: dict[str, dict[str, Any]] = {}
    databases: dict[str, dict[str, Any]] = {}
    source_home = target.source_home
    if not source_home.exists():
        _fail("旧 Agent Home 缺失", code="runtime_data_source_missing")
    if source_home.is_symlink() or not source_home.is_dir():
        _fail("旧 Agent Home 不是受控目录")
    _ensure_within(source_home, data_root)
    _validate_required_runtime_state(target)

    for filename in ROOT_RUNTIME_FILES:
        source = source_home / filename
        if source.exists():
            _copy_file(source, staging / filename, source_home, manifest)
    octop = source_home / ".octop"
    if octop.exists():
        if octop.is_symlink() or not octop.is_dir():
            _fail(".octop 不是受控目录")
        for database_path in sorted(octop.glob("*.sqlite")):
            if database_path.is_symlink():
                _fail(f"runtime 数据库是符号链接: {database_path.name}")
            relative = database_path.relative_to(source_home).as_posix()
            destination = staging / relative
            ensure_private_dir(destination.parent)
            entry = copy_runtime_database(
                database_path,
                destination,
                old_runtime_id=target.legacy_runtime_id,
                new_runtime_id=target.runtime_id,
                old_namespace=runtime_memory_namespace(target.legacy_runtime_id),
                new_namespace=runtime_memory_namespace(target.runtime_id),
                expected_threads=set(target.expected_threads),
                owner_by_thread=owner_by_thread,
                expected_owner=target.expected_owner,
            )
            databases[relative] = entry
            manifest[relative] = {
                "source_size": entry["source_size"],
                "source_sha256": entry["source_sha256"],
                "target_size": entry["target_size"],
                "target_sha256": entry["target_sha256"],
                "mutable": True,
                "database": True,
            }
        for dirname in OCTOP_TREE_DIRS:
            _copy_tree(octop / dirname, staging / ".octop" / dirname, source_home, manifest)
    for relative_path in target.artifact_paths:
        parts = _artifact_parts(relative_path)
        source = source_home.joinpath(*parts)
        _copy_file(source, staging.joinpath(*parts), source_home, manifest)

    # 首次复制完成后重新读取 staging，核对 copy 时写入的源记录与目标大小/hash。
    for relative, metadata in manifest.items():
        path = staging.joinpath(*PurePosixPath(relative).parts)
        if path.stat().st_size != metadata["target_size"]:
            _fail(f"复制后目标文件大小与记录不一致: {relative}", code="runtime_data_copy_mismatch")
        if _sha256_file(path) != metadata["target_sha256"]:
            _fail(f"复制后目标文件 hash 与记录不一致: {relative}", code="runtime_data_copy_mismatch")
        if not metadata["database"] and (
            metadata["source_size"] != metadata["target_size"] or metadata["source_sha256"] != metadata["target_sha256"]
        ):
            _fail(f"复制后目标文件与源不一致: {relative}", code="runtime_data_copy_mismatch")
    _verify_staged_files(staging)

    return {
        "key": target.key,
        "kind": target.kind,
        "owner_id": target.owner_id,
        "runtime_id": target.runtime_id,
        "legacy_runtime_id": target.legacy_runtime_id,
        "source_home": str(source_home),
        "target_home": str(target.target_home),
        "origin": "migrated",
        "files": manifest,
        "databases": databases,
        "completed_at": _iso_now(),
    }


def _has_table(connection: sqlite3.Connection, table: str) -> bool:
    return (
        connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()
        is not None
    )


def _verify_entry(entry: dict[str, Any], target: RuntimeTarget) -> None:
    if entry.get("target_home") != str(target.target_home):
        _fail("迁移 journal 的目标 Home 与当前配置不一致", code="runtime_data_target_mismatch")
    _reject_symlinks(target.target_home)
    for relative, metadata in entry.get("files", {}).items():
        path = target.target_home.joinpath(*PurePosixPath(relative).parts)
        if path.is_symlink() or not path.is_file():
            _fail(f"迁移 journal 记录的文件缺失: {relative}", code="runtime_data_target_mismatch")
        if metadata.get("database"):
            continue
        if metadata.get("mutable"):
            continue
        if path.stat().st_size != metadata.get("target_size"):
            _fail(f"迁移 journal 记录的目标文件大小不一致: {relative}", code="runtime_data_target_mismatch")
        if _sha256_file(path) != metadata.get("target_sha256"):
            _fail(f"迁移 journal 记录的目标文件 hash 不一致: {relative}", code="runtime_data_target_mismatch")
    for relative, metadata in entry.get("databases", {}).items():
        path = target.target_home.joinpath(*PurePosixPath(relative).parts)
        if path.is_symlink() or not path.is_file():
            _fail(f"迁移 journal 记录的数据库缺失: {relative}", code="runtime_data_target_mismatch")
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                _fail(
                    f"迁移 journal 记录的数据库 integrity_check 失败: {relative}",
                    code="runtime_data_target_mismatch",
                )
            namespace = str(metadata.get("namespace") or "")
            if namespace:
                current_tables = {
                    str(row[0])
                    for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
                    if str(row[0]).startswith(f"{namespace}_")
                }
                expected_tables = {f"{namespace}_{suffix}" for suffix in metadata.get("namespace_tables", [])}
                if not expected_tables.issubset(current_tables):
                    _fail(f"迁移 journal 记录的 namespace 表缺失: {relative}")
            if not _has_table(connection, "checkpoints"):
                continue
            legacy_runtime_id = str(entry.get("legacy_runtime_id") or "")
            legacy_namespace = runtime_memory_namespace(legacy_runtime_id) if legacy_runtime_id else ""
            if legacy_runtime_id:
                namespaces = connection.execute(
                    "SELECT checkpoint_ns FROM checkpoints WHERE checkpoint_ns IS NOT NULL AND checkpoint_ns != ''"
                ).fetchall()
                if any(legacy_runtime_id in str(row[0]) or legacy_namespace in str(row[0]) for row in namespaces):
                    _fail(f"迁移后的 checkpoint_ns 仍包含旧运行身份: {relative}")
            expected_threads = set(metadata.get("checkpoint_threads", []))
            if expected_threads:
                current_threads = {
                    str(row[0]) for row in connection.execute("SELECT DISTINCT thread_id FROM checkpoints")
                }
                if not expected_threads.issubset(current_threads):
                    _fail(f"迁移 journal 记录的 checkpoint thread 缺失: {relative}")
        finally:
            connection.close()


def _verify_existing(target: RuntimeTarget, entry: dict[str, Any], data_root: Path) -> dict[str, Any]:
    home = target.target_home
    ensure_private_dir_within(home, data_root, create=False)
    _verify_entry(entry, target)
    return entry


def _load_targets(engine: Engine, data_root: Path) -> tuple[list[RuntimeTarget], dict[str, str]]:
    with engine.connect() as connection:
        workspace_rows = list(
            connection.execute(
                sa.text(
                    "SELECT workspace_id, runtime_id, legacy_agent_home, runtime_home "
                    "FROM workspace_runtime_configs ORDER BY workspace_id"
                )
            ).mappings()
        )
        expert_rows = list(
            connection.execute(
                sa.text(
                    "SELECT e.id AS expert_id, m.legacy_profile_id, m.legacy_agent_home "
                    "FROM experts e JOIN legacy_profile_expert_map m ON m.expert_id = e.id "
                    "ORDER BY e.id"
                )
            ).mappings()
        )
        conversation_rows = list(
            connection.execute(
                sa.text("SELECT id, workspace_id, expert_owner_id FROM conversations ORDER BY id")
            ).mappings()
        )
        artifact_rows = list(
            connection.execute(
                sa.text(
                    "SELECT c.workspace_id, c.expert_owner_id, a.relative_path "
                    "FROM artifacts a JOIN runs r ON r.id = a.run_id "
                    "JOIN conversations c ON c.id = r.conversation_id "
                    "WHERE COALESCE(a.root_kind, 'agent_home') != 'workspace' ORDER BY a.id"
                )
            ).mappings()
        )
        run_rows = list(
            connection.execute(
                sa.text(
                    "SELECT c.workspace_id, c.expert_owner_id, COUNT(r.id) AS run_count "
                    "FROM runs r JOIN conversations c ON c.id = r.conversation_id "
                    "GROUP BY c.workspace_id, c.expert_owner_id"
                )
            ).mappings()
        )

    owner_by_thread: dict[str, str] = {}
    threads_by_owner: dict[str, set[str]] = {}
    for row in conversation_rows:
        conversation_id = str(row["id"])
        if row["workspace_id"] is not None:
            owner = f"workspace:{row['workspace_id']}"
        elif row["expert_owner_id"] is not None:
            owner = f"expert:{row['expert_owner_id']}"
        else:
            continue
        owner_by_thread[conversation_id] = owner
        threads_by_owner.setdefault(owner, set()).add(conversation_id)

    paths_by_owner: dict[str, set[str]] = {}
    for row in artifact_rows:
        if row["workspace_id"] is not None:
            owner = f"workspace:{row['workspace_id']}"
        elif row["expert_owner_id"] is not None:
            owner = f"expert:{row['expert_owner_id']}"
        else:
            continue
        paths_by_owner.setdefault(owner, set()).add(str(row["relative_path"]))

    runs_by_owner: dict[str, int] = {}
    for row in run_rows:
        if row["workspace_id"] is not None:
            owner = f"workspace:{row['workspace_id']}"
        elif row["expert_owner_id"] is not None:
            owner = f"expert:{row['expert_owner_id']}"
        else:
            continue
        runs_by_owner[owner] = int(row["run_count"])

    targets: list[RuntimeTarget] = []
    for row in workspace_rows:
        workspace_id = str(row["workspace_id"])
        target_home = workspace_runtime_home(data_root, workspace_id)
        if not row["legacy_agent_home"]:
            _fail("WorkspaceRuntimeConfig 缺少旧 Home")
        owner = f"workspace:{workspace_id}"
        targets.append(
            RuntimeTarget(
                key=f"workspace-{workspace_id}",
                kind="workspace",
                owner_id=workspace_id,
                runtime_id=str(row["runtime_id"]),
                legacy_runtime_id=str(row["runtime_id"]),
                source_home=Path(str(row["legacy_agent_home"])),
                target_home=target_home,
                expected_threads=frozenset(threads_by_owner.get(owner, set())),
                artifact_paths=tuple(sorted(paths_by_owner.get(owner, set()))),
                expected_owner=owner,
                run_count=runs_by_owner.get(owner, 0),
            )
        )
    for row in expert_rows:
        expert_id = str(row["expert_id"])
        target_home = expert_runtime_home(data_root, expert_id)
        owner = f"expert:{expert_id}"
        targets.append(
            RuntimeTarget(
                key=f"expert-{expert_id}",
                kind="expert",
                owner_id=expert_id,
                runtime_id=expert_id,
                legacy_runtime_id=str(row["legacy_profile_id"]),
                source_home=Path(str(row["legacy_agent_home"])),
                target_home=target_home,
                expected_threads=frozenset(threads_by_owner.get(owner, set())),
                artifact_paths=tuple(sorted(paths_by_owner.get(owner, set()))),
                expected_owner=owner,
                run_count=runs_by_owner.get(owner, 0),
            )
        )
    return targets, owner_by_thread


def _load_journal(data_root: Path) -> tuple[Path, dict[str, Any]]:
    try:
        return load_journal(data_root)
    except RuntimeHomeError as exc:
        _fail(str(exc), code=exc.code)


def _write_journal(path: Path, payload: dict[str, Any], data_root: Path) -> None:
    try:
        write_journal(path, payload, data_root)
    except RuntimeHomeError as exc:
        _fail(str(exc), code=exc.code)


def migrate_runtime_data(engine: Engine, data_dir: Path) -> dict[str, Any]:
    """复制全部 Workspace/Expert Home；重复调用按 journal 校验后直接通过。"""
    data_root = Path(data_dir).expanduser().resolve()
    ensure_private_dir(data_root)
    data_root = data_root.resolve()
    targets, owner_by_thread = _load_targets(engine, data_root)
    journal_path, journal = _load_journal(data_root)
    journal_targets: dict[str, Any] = dict(journal.get("targets", {}))
    prepared: list[_PreparedTarget] = []
    staging_root = data_root / JOURNAL_DIR / "staging"
    ensure_private_dir_within(staging_root, data_root, create=True)
    for stale in staging_root.iterdir():
        if stale.is_dir() and not stale.is_symlink():
            shutil.rmtree(stale)
        else:
            stale.unlink()

    logger.info(
        "runtime data migration starting",
        extra={
            "event": "runtime_data_migration.start",
            "context": {"data_dir": str(data_root), "target_count": len(targets)},
        },
    )
    try:
        for target in targets:
            if not target.source_home.exists() or target.source_home.is_symlink():
                _fail(f"旧 Agent Home 缺失或不是受控目录: {target.source_home}", code="runtime_data_source_missing")
            existing = journal_targets.get(target.key)
            if target.target_home.exists() or target.target_home.is_symlink():
                if existing is None:
                    ensure_private_dir_within(target.target_home, data_root, create=False)
                    staging = staging_root / f"{target.key}-{uuid.uuid4().hex}"
                    entry = _prepare_target(
                        target,
                        staging,
                        data_root=data_root,
                        owner_by_thread=owner_by_thread,
                    )
                    _assert_target_matches_staging(staging, target.target_home)
                    journal_targets[target.key] = entry
                    shutil.rmtree(staging, ignore_errors=True)
                    ensure_private_dir_within(target.target_home, data_root, create=False)
                else:
                    journal_targets[target.key] = _verify_existing(target, existing, data_root)
                continue
            if existing is not None:
                _fail(f"迁移 journal 记录的目标 Home 已消失: {target.target_home}")
            staging = staging_root / f"{target.key}-{uuid.uuid4().hex}"
            entry = _prepare_target(
                target,
                staging,
                data_root=data_root,
                owner_by_thread=owner_by_thread,
            )
            prepared.append(_PreparedTarget(target=target, staging=staging, entry=entry))

        for item in prepared:
            ensure_private_dir_within(item.target.target_home.parent, data_root, create=True)
            if item.target.target_home.exists() or item.target.target_home.is_symlink():
                _fail(f"目标 Home 在迁移期间出现: {item.target.target_home}")
            os.replace(item.staging, item.target.target_home)
            ensure_private_dir_within(item.target.target_home, data_root, create=False)
            journal_targets[item.target.key] = item.entry

        journal["targets"] = {key: journal_targets[key] for key in sorted(journal_targets)}
        journal["updated_at"] = _iso_now()
        _write_journal(journal_path, journal, data_root)

        with engine.begin() as connection:
            for target in targets:
                if target.kind == "workspace":
                    connection.execute(
                        sa.text(
                            "UPDATE workspace_runtime_configs SET runtime_home = :home, updated_at = :updated_at "
                            "WHERE workspace_id = :workspace_id"
                        ),
                        {
                            "home": str(target.target_home),
                            "updated_at": _iso_now(),
                            "workspace_id": target.owner_id,
                        },
                    )
                else:
                    connection.execute(
                        sa.text(
                            "UPDATE experts SET agent_home = :home, updated_at = :updated_at WHERE id = :expert_id"
                        ),
                        {
                            "home": str(target.target_home),
                            "updated_at": _iso_now(),
                            "expert_id": target.owner_id,
                        },
                    )
    except RuntimeHomeError as exc:
        logger.exception(
            "runtime data migration failed",
            extra={
                "event": "runtime_data_migration.failed",
                "context": {"data_dir": str(data_root), "target_count": len(targets)},
            },
        )
        raise RuntimeDataMigrationError("runtime_data_migration_failed", str(exc)) from exc
    except Exception:
        logger.exception(
            "runtime data migration failed",
            extra={
                "event": "runtime_data_migration.failed",
                "context": {"data_dir": str(data_root), "target_count": len(targets)},
            },
        )
        raise
    finally:
        for item in prepared:
            if item.staging.exists():
                shutil.rmtree(item.staging, ignore_errors=True)
        for stale in staging_root.iterdir():
            if stale.is_dir() and not stale.is_symlink():
                shutil.rmtree(stale, ignore_errors=True)
            else:
                stale.unlink(missing_ok=True)

    logger.info(
        "runtime data migration complete",
        extra={
            "event": "runtime_data_migration.complete",
            "context": {
                "data_dir": str(data_root),
                "target_count": len(targets),
                "copied_count": len(prepared),
            },
        },
    )
    return {
        "targets": len(targets),
        "copied": len(prepared),
        "journal": str(journal_path),
    }
