"""H2-04 受控运行数据迁移：复制 Home、映射 memory namespace 并切换 DB 指针。

本步骤在 Alembic 0017 之后、Host 对外服务之前执行。它不做历史迁移改写，只读取
WRC/Expert/旧映射，把旧 Agent Home 的白名单运行数据复制到新 Home，全部校验通过
后才更新 workspace_runtime_configs.runtime_home 与 experts.agent_home。
"""

from __future__ import annotations

import hashlib
import json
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

from runtime_homes import ensure_private_dir, expert_runtime_home, workspace_runtime_home
from runtime_request import runtime_memory_namespace
from runtime_sqlite_migration import copy_runtime_database

logger = logging.getLogger("syncore.workbench.migration")

JOURNAL_DIR = ".h2-runtime-migration"
JOURNAL_NAME = "journal.json"
JOURNAL_VERSION = 1
ROOT_RUNTIME_FILES = ("AGENTS.md", "BOOTSTRAP.md", "MEMORY.md", "USER.md", "PROACTIVE.md")
OCTOP_TREE_DIRS = ("agents", "sessions")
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
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(f"h2_runtime_migration_failed: {reason}")


def _fail(reason: str) -> None:
    raise RuntimeDataMigrationError(reason)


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


@dataclass
class _PreparedTarget:
    target: RuntimeTarget
    staging: Path | None = None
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
        raise RuntimeDataMigrationError("路径超出应用数据根") from exc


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


def _copy_file(source: Path, destination: Path, source_home: Path, manifest: dict[str, dict[str, Any]]) -> None:
    _assert_no_symlink(source, source_home)
    if not source.is_file():
        _fail(f"白名单文件不存在: {source.relative_to(source_home).as_posix()}")
    relative = source.relative_to(source_home).as_posix()
    digest = _sha256_file(source)
    if relative in manifest:
        if manifest[relative]["sha256"] != digest:
            _fail(f"同一路径出现不同内容: {relative}")
        return
    ensure_private_dir(destination.parent)
    shutil.copy2(source, destination)
    os.chmod(destination, 0o600)
    manifest[relative] = {"size": destination.stat().st_size, "sha256": digest}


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


def _prepare_target(
    target: RuntimeTarget,
    staging: Path,
    *,
    data_root: Path,
    owner_by_thread: dict[str, str],
) -> dict[str, Any]:
    ensure_private_dir(staging)
    manifest: dict[str, dict[str, Any]] = {}
    databases: dict[str, dict[str, Any]] = {}
    source_home = target.source_home
    if source_home.exists():
        if source_home.is_symlink() or not source_home.is_dir():
            _fail("旧 Agent Home 不是受控目录")
        _ensure_within(source_home, data_root)
    elif source_home.is_symlink():
        _fail("旧 Agent Home 不能是符号链接")

    if source_home.is_dir():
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
                    "size": destination.stat().st_size,
                    "sha256": entry["target_sha256"],
                }
            for dirname in OCTOP_TREE_DIRS:
                _copy_tree(octop / dirname, staging / ".octop" / dirname, source_home, manifest)
        for relative_path in target.artifact_paths:
            parts = _artifact_parts(relative_path)
            source = source_home.joinpath(*parts)
            _copy_file(source, staging.joinpath(*parts), source_home, manifest)

    return {
        "key": target.key,
        "kind": target.kind,
        "owner_id": target.owner_id,
        "runtime_id": target.runtime_id,
        "legacy_runtime_id": target.legacy_runtime_id,
        "source_home": str(source_home),
        "target_home": str(target.target_home),
        "pre_existing": False,
        "files": manifest,
        "databases": databases,
        "completed_at": _iso_now(),
    }


def _verify_entry(entry: dict[str, Any], target: RuntimeTarget) -> None:
    if entry.get("target_home") != str(target.target_home):
        _fail("迁移 journal 的目标 Home 与当前配置不一致")
    for relative in entry.get("files", {}):
        path = target.target_home.joinpath(*PurePosixPath(relative).parts)
        if path.is_symlink() or not path.is_file():
            _fail(f"迁移 journal 记录的文件缺失: {relative}")
    for relative in entry.get("databases", {}):
        path = target.target_home.joinpath(*PurePosixPath(relative).parts)
        if path.is_symlink() or not path.is_file():
            _fail(f"迁移 journal 记录的数据库缺失: {relative}")
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                _fail(f"迁移 journal 记录的数据库 integrity_check 失败: {relative}")
        finally:
            connection.close()


def _verify_existing(target: RuntimeTarget, entry: dict[str, Any] | None) -> dict[str, Any]:
    home = target.target_home
    if home.is_symlink() or not home.is_dir():
        _fail("目标 Home 已存在但不是受控目录")
    ensure_private_dir(home)
    if entry is not None:
        _verify_entry(entry, target)
        return entry
    return {
        "key": target.key,
        "kind": target.kind,
        "owner_id": target.owner_id,
        "runtime_id": target.runtime_id,
        "legacy_runtime_id": target.legacy_runtime_id,
        "source_home": str(target.source_home),
        "target_home": str(home),
        "pre_existing": True,
        "files": {},
        "databases": {},
        "completed_at": _iso_now(),
    }


def _load_journal(data_root: Path) -> tuple[Path, dict[str, Any]]:
    journal_dir = data_root / JOURNAL_DIR
    ensure_private_dir(journal_dir)
    path = journal_dir / JOURNAL_NAME
    if not path.exists():
        return path, {"version": JOURNAL_VERSION, "targets": {}}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _fail(f"迁移 journal 无法读取: {exc}")
    if payload.get("version") != JOURNAL_VERSION or not isinstance(payload.get("targets"), dict):
        _fail("迁移 journal 版本或结构不受支持")
    return path, payload


def _write_journal(path: Path, payload: dict[str, Any]) -> None:
    ensure_private_dir(path.parent)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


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
            )
        )
    return targets, owner_by_thread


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
    ensure_private_dir(staging_root)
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
            existing = journal_targets.get(target.key)
            if target.target_home.exists() or target.target_home.is_symlink():
                if existing is not None:
                    journal_targets[target.key] = _verify_existing(target, existing)
                else:
                    journal_targets[target.key] = _verify_existing(target, None)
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

        # 所有复制与校验完成后再原子落到最终路径；任一失败时不留下半套目标 Home。
        for item in prepared:
            assert item.staging is not None
            ensure_private_dir(item.target.target_home.parent)
            if item.target.target_home.exists() or item.target.target_home.is_symlink():
                _fail(f"目标 Home 在迁移期间出现: {item.target.target_home}")
            os.replace(item.staging, item.target.target_home)
            ensure_private_dir(item.target.target_home)
            journal_targets[item.target.key] = item.entry

        journal["targets"] = {key: journal_targets[key] for key in sorted(journal_targets)}
        journal["updated_at"] = _iso_now()
        _write_journal(journal_path, journal)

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
            if item.staging is not None and item.staging.exists():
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
