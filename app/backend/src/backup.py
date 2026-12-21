"""Host SQLite 在线备份、manifest 与临时恢复验证。

本模块只处理显式传入的 SQLite 数据库文件，不扫描或复制 Agent Home 中的
providers.yaml、credentials.json、.env、local-api-token 等旁路文件。备份使用
SQLite Online Backup API，因此源库处于 WAL 模式并有并发写时仍可取得一致快照。

覆盖范围是 Host DB；如调用方显式传入 Octop checkpoint DB，会作为独立 artifact
逐项列出。manifest 同时记录迁移基线：schema、表计数、关系、runtime_id 映射、
Agent Home 文件数/大小/hash 和 checkpoint 覆盖边界。它不包含 Octop memory、
Artifact 文件或整个 Agent Home，不能把本模块的 manifest 解释为运行时全量备份。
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
from collections import Counter
from collections.abc import Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from domain.execution import ACTIVE_STATUSES as ACTIVE_RUN_STATUSES
from domain.execution import RUN_STATUSES, TERMINAL_STATUSES
from migration_revisions import (
    REVISION_0017,
    REVISION_0021,
    REVISION_0026,
    REVISION_0032,
    REVISION_0034,
    is_at_or_after,
    revision_includes_memory_commits,
    revision_includes_participants,
)

BACKUP_FORMAT: Final = "syncore-host-db-backup"
# v2 是 H2 迁移前基线，按旧 Profile/旧 Home 解释数据；v3 接受 0017 旧结构 E0 备份
# 和 post-09 新结构。v2 不会被静默降级读取，见 _read_manifest。
MANIFEST_VERSION: Final = 3
SCHEMA_PHASE: Final = "h2-post-migration"
MANIFEST_FILENAME: Final = "manifest.json"
BASELINE_FORMAT: Final = "syncore-h2-migration-baseline"
BASELINE_VERSION: Final = 2
BASELINE_FILENAME: Final = "migration-baseline.json"
HOST_DB_FILENAME: Final = "host.sqlite3"
BUSY_TIMEOUT_MS: Final = 15_000
REQUIRED_TABLES: Final = (
    "workspaces",
    "workspace_runtime_configs",
    "experts",
    "conversations",
    "runs",
    "messages",
    "a2ui_messages",
    "artifacts",
    "approvals",
    "run_events",
)
# 0021 之后新增的事实表；0017/0018 的迁移前基线与旧备份不要求这些表。
ATTEMPT_REQUIRED_TABLES: Final = (
    "execution_snapshots",
    "run_attempts",
    "agent_invocations",
)
# 0024 之后长期记忆也是 Host DB 的一部分；旧备份不要求该表。
MEMORY_REQUIRED_TABLES: Final = ("memory_commits",)
# 0022 参与者表与 0024 是并行分支；旧 0024 备份不要求该表，0025 merge 后才要求。
PARTICIPANT_REQUIRED_TABLES: Final = ("conversation_participants",)
# 0032 的一次性 Shell 审批是 Host DB 事实；旧迁移前基线和旧备份不要求该表。
SHELL_APPROVAL_REQUIRED_TABLES: Final = ("shell_approvals",)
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
AGENT_HOME_EXCLUDED_PREFIXES: Final = (".octop/_builtin_skills",)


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
    history_counts: dict[str, int]
    checkpoint_paths: tuple[Path, ...] = ()


@dataclass(frozen=True)
class MigrationBaselineResult:
    backup: BackupResult
    baseline: dict[str, Any]
    baseline_path: Path
    restore: RestoreResult


def _required_tables_for_revision(revision: str | None) -> tuple[str, ...]:
    required = list(REQUIRED_TABLES)
    if is_at_or_after(revision, REVISION_0021):
        required.extend(ATTEMPT_REQUIRED_TABLES)
    if revision_includes_participants(revision):
        required.extend(PARTICIPANT_REQUIRED_TABLES)
    if revision_includes_memory_commits(revision):
        required.extend(MEMORY_REQUIRED_TABLES)
    if is_at_or_after(revision, REVISION_0032):
        required.extend(SHELL_APPROVAL_REQUIRED_TABLES)
    if is_at_or_after(revision, REVISION_0034):
        required.append("side_effects")
    return tuple(required)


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


def _quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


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
        required_tables = _required_tables_for_revision(alembic_version)

        counts: dict[str, int] = {}
        for table in required_tables:
            if table in tables:
                count_row = connection.execute(f"SELECT COUNT(*) FROM {_quote_identifier(table)}").fetchone()
                counts[table] = int(count_row[0] or 0) if count_row else 0
        table_counts: dict[str, int] = {}
        for table in tables:
            count_row = connection.execute(f"SELECT COUNT(*) FROM {_quote_identifier(table)}").fetchone()
            table_counts[table] = int(count_row[0] or 0) if count_row else 0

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
            "missing_tables": [table for table in required_tables if table not in tables],
            "key_table_counts": counts,
            "required_table_counts": counts,
            "table_counts": table_counts,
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


def _grouped_counts(connection: sqlite3.Connection, sql: str) -> dict[str, int]:
    return {str(key): int(count or 0) for key, count in connection.execute(sql)}


def _memory_commit_metadata(connection: sqlite3.Connection, tables: list[str]) -> dict[str, Any]:
    if "memory_commits" not in tables:
        return {}
    return {
        "total": int(connection.execute("SELECT COUNT(*) FROM memory_commits").fetchone()[0] or 0),
        "by_owner_kind": _grouped_counts(
            connection,
            "SELECT owner_kind, COUNT(*) FROM memory_commits GROUP BY owner_kind ORDER BY owner_kind",
        ),
        "by_owner": _grouped_counts(
            connection,
            "SELECT owner_kind || ':' || owner_id, COUNT(*) FROM memory_commits GROUP BY 1 ORDER BY 1",
        ),
        "by_review_status": _grouped_counts(
            connection,
            "SELECT review_status, COUNT(*) FROM memory_commits GROUP BY review_status ORDER BY review_status",
        ),
        "pending_review": int(
            connection.execute(
                "SELECT COUNT(*) FROM memory_commits WHERE review_status = 'pending' "
                "AND revoked_at IS NULL AND deleted_at IS NULL"
            ).fetchone()[0]
            or 0
        ),
        "revoked": int(
            connection.execute("SELECT COUNT(*) FROM memory_commits WHERE revoked_at IS NOT NULL").fetchone()[0] or 0
        ),
        "deleted": int(
            connection.execute("SELECT COUNT(*) FROM memory_commits WHERE deleted_at IS NOT NULL").fetchone()[0] or 0
        ),
    }


def _check_workspace_expert_runs(connection: sqlite3.Connection) -> None:
    """永久删除只移除实例和参与关系。终态 Run 仍须由同一 Run 的每次 Attempt 快照佐证。"""
    terminal = ", ".join("?" for _ in TERMINAL_STATUSES)
    invalid = connection.execute(
        f"""
        SELECT 1 FROM runs r
        JOIN conversations c ON c.id = r.conversation_id
        LEFT JOIN workspace_experts we ON we.id = r.runtime_id
        LEFT JOIN run_attempts a ON a.run_id = r.id
        LEFT JOIN execution_snapshots s ON s.id = a.execution_snapshot_id
        WHERE (r.scope_kind = 'workspace_expert' OR s.scope_kind = 'workspace_expert') AND (
            c.workspace_id IS NULL OR c.expert_owner_id IS NOT NULL
            OR r.workspace_id IS NOT c.workspace_id OR r.scope_id IS NOT r.runtime_id
            OR (we.id IS NOT NULL AND we.workspace_id IS NOT c.workspace_id)
            OR (we.id IS NULL AND r.status NOT IN ({terminal}))
            OR s.run_id IS NOT r.id OR s.scope_kind IS NOT r.scope_kind
            OR s.scope_id IS NOT r.scope_id OR s.runtime_id IS NOT r.runtime_id
            OR s.workspace_id IS NOT r.workspace_id
        ) LIMIT 1
        """,
        TERMINAL_STATUSES,
    ).fetchone()
    if invalid:
        _fail("runtime_mapping_missing", "WorkspaceExpert 运行身份与会话、实例或执行快照不匹配")


def _ownership_metadata(database: Path) -> dict[str, Any]:
    """读取迁移后新表的所有权与 runtime_id 映射；不依赖旧 Profile 表。"""
    connection = _connect(database)
    try:
        tables = _table_rows(connection)
        revision_row = connection.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
        revision = str(revision_row[0]) if revision_row and revision_row[0] is not None else None
        required_tables = _required_tables_for_revision(revision)
        missing = [table for table in required_tables if table not in tables]
        if missing:
            _fail("missing_key_tables", "基线数据库缺少关键表")
        expert_columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(experts)")}
        has_expert_source = "source_workspace_id" in expert_columns

        # 早期 0017 尚无两列 scope。只在这个版本按会话所有者还原，仍须核对 WRC/Expert。
        run_source = "runs"
        if revision == REVISION_0017:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(runs)")}
            if columns.isdisjoint({"scope_kind", "scope_id"}):
                run_source = (
                    "(SELECT r.*, "
                    "CASE WHEN c.workspace_id IS NOT NULL THEN 'workspace' ELSE 'expert' END AS scope_kind, "
                    "COALESCE(c.workspace_id, c.expert_owner_id) AS scope_id "
                    "FROM runs r JOIN conversations c ON c.id = r.conversation_id)"
                )
        supports_instances = is_at_or_after(revision, REVISION_0026)
        if supports_instances and "workspace_experts" not in tables:
            _fail("missing_key_tables", "基线数据库缺少 workspace_experts 表")

        orphan_checks = {
            "workspace_runtime_configs_without_workspace": (
                "SELECT COUNT(*) FROM workspace_runtime_configs c "
                "LEFT JOIN workspaces w ON w.id = c.workspace_id WHERE w.id IS NULL"
            ),
            "conversations_without_exactly_one_owner": (
                "SELECT COUNT(*) FROM conversations c "
                "LEFT JOIN workspaces w ON w.id = c.workspace_id "
                "LEFT JOIN experts e ON e.id = c.expert_owner_id "
                "WHERE (c.workspace_id IS NULL AND c.expert_owner_id IS NULL) "
                "OR (c.workspace_id IS NOT NULL AND c.expert_owner_id IS NOT NULL) "
                "OR (c.workspace_id IS NOT NULL AND w.id IS NULL) "
                "OR (c.expert_owner_id IS NOT NULL AND e.id IS NULL)"
            ),
            "runs_without_conversation": (
                "SELECT COUNT(*) FROM runs r LEFT JOIN conversations c ON c.id = r.conversation_id WHERE c.id IS NULL"
            ),
            "runs_without_resolvable_runtime": (
                f"SELECT COUNT(*) FROM {run_source} WHERE runtime_id IS NULL OR trim(runtime_id) = '' "
                "OR scope_kind IS NULL OR scope_kind NOT IN ('workspace', 'expert', 'workspace_expert') "
                + ("" if supports_instances else "OR scope_kind = 'workspace_expert'")
            ),
            "workspace_runs_without_matching_config": (
                f"SELECT COUNT(*) FROM {run_source} r "
                "JOIN conversations c ON c.id = r.conversation_id "
                "LEFT JOIN workspace_runtime_configs wrc ON wrc.runtime_id = r.runtime_id "
                "WHERE r.scope_kind = 'workspace' AND (c.workspace_id IS NULL OR wrc.id IS NULL "
                "OR wrc.workspace_id IS NOT c.workspace_id OR r.workspace_id IS NOT c.workspace_id "
                "OR r.scope_id IS NOT c.workspace_id)"
            ),
            "expert_runs_without_matching_expert": (
                f"SELECT COUNT(*) FROM {run_source} r "
                "JOIN conversations c ON c.id = r.conversation_id "
                "LEFT JOIN experts e ON e.id = r.runtime_id "
                "WHERE r.scope_kind = 'expert' AND (e.id IS NULL OR r.runtime_id IS NOT c.expert_owner_id "
                "OR r.scope_id IS NOT c.expert_owner_id)"
            ),
            "artifacts_without_run": (
                "SELECT COUNT(*) FROM artifacts a LEFT JOIN runs r ON r.id = a.run_id WHERE r.id IS NULL"
            ),
            "artifacts_without_exactly_one_owner": (
                "SELECT COUNT(*) FROM artifacts a "
                "LEFT JOIN workspaces w ON w.id = a.workspace_id "
                "LEFT JOIN experts e ON e.id = a.expert_owner_id "
                "WHERE (a.workspace_id IS NULL AND a.expert_owner_id IS NULL) "
                "OR (a.workspace_id IS NOT NULL AND a.expert_owner_id IS NOT NULL) "
                "OR (a.workspace_id IS NOT NULL AND w.id IS NULL) "
                "OR (a.expert_owner_id IS NOT NULL AND e.id IS NULL)"
            ),
            "artifacts_with_owner_mismatch": (
                "SELECT COUNT(*) FROM artifacts a "
                "JOIN runs r ON r.id = a.run_id "
                "JOIN conversations c ON c.id = r.conversation_id "
                "WHERE a.workspace_id IS NOT c.workspace_id "
                "OR a.expert_owner_id IS NOT c.expert_owner_id"
            ),
            "experts_without_valid_source_workspace": (
                "SELECT COUNT(*) FROM experts e "
                "LEFT JOIN workspaces w ON w.id = e.source_workspace_id "
                "WHERE e.source_workspace_id IS NOT NULL AND w.id IS NULL"
            ),
            "messages_without_conversation": (
                "SELECT COUNT(*) FROM messages m "
                "LEFT JOIN conversations c ON c.id = m.conversation_id WHERE c.id IS NULL"
            ),
            "messages_without_run": (
                "SELECT COUNT(*) FROM messages m "
                "LEFT JOIN runs r ON r.id = m.run_id WHERE m.run_id IS NOT NULL AND r.id IS NULL"
            ),
            "a2ui_without_conversation": (
                "SELECT COUNT(*) FROM a2ui_messages m "
                "LEFT JOIN conversations c ON c.id = m.conversation_id WHERE c.id IS NULL"
            ),
            "a2ui_without_run": (
                "SELECT COUNT(*) FROM a2ui_messages m LEFT JOIN runs r ON r.id = m.run_id WHERE r.id IS NULL"
            ),
        }
        if "memory_commits" in tables:
            orphan_checks.update(
                {
                    "memory_commits_without_owner": (
                        "SELECT COUNT(*) FROM memory_commits mc "
                        "LEFT JOIN experts e ON mc.owner_kind = 'expert' AND e.id = mc.owner_id "
                        "LEFT JOIN workspaces w ON mc.owner_kind = 'workspace' AND w.id = mc.owner_id "
                        "WHERE (mc.owner_kind = 'expert' AND e.id IS NULL) "
                        "OR (mc.owner_kind = 'workspace' AND w.id IS NULL)"
                    ),
                    # 跨作用域副本保留来源 Conversation 的 owner，不能按目标 owner 重写来源。
                    "memory_commits_with_source_owner_mismatch": (
                        "SELECT COUNT(*) FROM memory_commits mc "
                        "JOIN conversations c ON c.id = mc.source_conversation_id "
                        "WHERE mc.copied_from_id IS NULL AND ("
                        "(mc.owner_kind = 'expert' AND c.expert_owner_id IS NOT mc.owner_id) OR "
                        "(mc.owner_kind = 'workspace' AND c.workspace_id IS NOT mc.owner_id))"
                    ),
                    "memory_commits_with_source_chain_mismatch": (
                        "SELECT COUNT(*) FROM memory_commits mc "
                        "LEFT JOIN runs r ON r.id = mc.source_run_id "
                        "LEFT JOIN run_attempts a ON a.id = mc.source_attempt_id "
                        "WHERE (r.id IS NOT NULL AND mc.source_conversation_id IS NOT NULL "
                        "AND r.conversation_id != mc.source_conversation_id) "
                        "OR (a.id IS NOT NULL AND mc.source_run_id IS NOT NULL "
                        "AND a.run_id != mc.source_run_id)"
                    ),
                }
            )
        if not has_expert_source:
            # 0017 E0 备份仍是 contract 前结构；来源 Workspace 由 0018 preflight 校验。
            orphan_checks.pop("experts_without_valid_source_workspace", None)
        orphans = {name: int(connection.execute(sql).fetchone()[0] or 0) for name, sql in orphan_checks.items()}
        runtime_orphans = {
            "runs_without_resolvable_runtime",
            "workspace_runs_without_matching_config",
            "expert_runs_without_matching_expert",
        }
        if any(orphans[name] for name in runtime_orphans):
            _fail("runtime_mapping_missing", "历史 Run 的运行身份与会话所有权不匹配")
        if supports_instances:
            _check_workspace_expert_runs(connection)
        if any(orphans.values()):
            _fail(
                "relationship_missing",
                "基线数据库存在无法解析的 Workspace/RuntimeConfig/Expert/Conversation/Run/Artifact 关系",
            )

        runtime_rows = connection.execute(
            "SELECT r.id, r.conversation_id, r.runtime_id, "
            "r.scope_kind, r.scope_id, "
            "CASE WHEN c.workspace_id IS NOT NULL THEN 'workspace' ELSE 'expert' END AS conversation_owner_kind, "
            "COALESCE(c.workspace_id, c.expert_owner_id) AS conversation_owner_id "
            f"FROM {run_source} r JOIN conversations c ON c.id = r.conversation_id "
            "ORDER BY r.created_at, r.id"
        ).fetchall()
        runtime_mapping = [
            {
                "run_id": str(run_id),
                "conversation_id": str(conversation_id),
                "runtime_id": str(runtime_id),
                "runtime_kind": str(runtime_kind),
                "runtime_owner_id": str(runtime_owner_id),
                "conversation_owner_kind": str(conversation_owner_kind),
                "conversation_owner_id": str(conversation_owner_id),
            }
            for (
                run_id,
                conversation_id,
                runtime_id,
                runtime_kind,
                runtime_owner_id,
                conversation_owner_kind,
                conversation_owner_id,
            ) in runtime_rows
        ]

        return {
            "workspaces": {
                "total": int(connection.execute("SELECT COUNT(*) FROM workspaces").fetchone()[0] or 0),
                "by_kind": _grouped_counts(
                    connection, "SELECT kind, COUNT(*) FROM workspaces GROUP BY kind ORDER BY kind"
                ),
            },
            "workspace_runtime_configs": {
                "total": int(connection.execute("SELECT COUNT(*) FROM workspace_runtime_configs").fetchone()[0] or 0),
                "by_workspace": _grouped_counts(
                    connection,
                    "SELECT workspace_id, COUNT(*) FROM workspace_runtime_configs "
                    "GROUP BY workspace_id ORDER BY workspace_id",
                ),
            },
            "experts": {
                "total": int(connection.execute("SELECT COUNT(*) FROM experts").fetchone()[0] or 0),
                "archived": int(
                    connection.execute("SELECT COUNT(*) FROM experts WHERE archived_at IS NOT NULL").fetchone()[0] or 0
                ),
                "by_kind": _grouped_counts(
                    connection, "SELECT kind, COUNT(*) FROM experts GROUP BY kind ORDER BY kind"
                ),
                "by_source_workspace": (
                    _grouped_counts(
                        connection,
                        "SELECT COALESCE(source_workspace_id, ''), COUNT(*) FROM experts GROUP BY 1 ORDER BY 1",
                    )
                    if has_expert_source
                    else {}
                ),
            },
            "conversations": {
                "total": int(connection.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] or 0),
                "by_owner_kind": _grouped_counts(
                    connection,
                    "SELECT CASE WHEN workspace_id IS NOT NULL THEN 'workspace' ELSE 'expert' END, COUNT(*) "
                    "FROM conversations GROUP BY 1 ORDER BY 1",
                ),
                "by_workspace": _grouped_counts(
                    connection,
                    "SELECT workspace_id, COUNT(*) FROM conversations "
                    "WHERE workspace_id IS NOT NULL GROUP BY workspace_id ORDER BY workspace_id",
                ),
                "by_expert_owner": _grouped_counts(
                    connection,
                    "SELECT expert_owner_id, COUNT(*) FROM conversations "
                    "WHERE expert_owner_id IS NOT NULL GROUP BY expert_owner_id ORDER BY expert_owner_id",
                ),
            },
            "runs": {
                "total": len(runtime_mapping),
                "by_status": _grouped_counts(
                    connection, "SELECT status, COUNT(*) FROM runs GROUP BY status ORDER BY status"
                ),
                "with_runtime_id": sum(1 for item in runtime_mapping if item["runtime_id"] is not None),
                "without_runtime_id": sum(1 for item in runtime_mapping if item["runtime_id"] is None),
                "by_runtime_kind": dict(Counter(item["runtime_kind"] for item in runtime_mapping)),
            },
            "artifacts": {
                "total": int(connection.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0] or 0),
                "by_root_kind": _grouped_counts(
                    connection,
                    "SELECT root_kind, COUNT(*) FROM artifacts GROUP BY root_kind ORDER BY root_kind",
                ),
                "by_owner_kind": _grouped_counts(
                    connection,
                    "SELECT CASE WHEN workspace_id IS NOT NULL THEN 'workspace' ELSE 'expert' END, COUNT(*) "
                    "FROM artifacts GROUP BY 1 ORDER BY 1",
                ),
            },
            "messages": {
                "total": int(connection.execute("SELECT COUNT(*) FROM messages").fetchone()[0] or 0),
                "with_run": int(
                    connection.execute("SELECT COUNT(*) FROM messages WHERE run_id IS NOT NULL").fetchone()[0] or 0
                ),
                "without_run": int(
                    connection.execute("SELECT COUNT(*) FROM messages WHERE run_id IS NULL").fetchone()[0] or 0
                ),
            },
            "a2ui_messages": {
                "total": int(connection.execute("SELECT COUNT(*) FROM a2ui_messages").fetchone()[0] or 0),
            },
            "memory_commits": _memory_commit_metadata(connection, tables),
            "conversation_participants": {
                "total": (
                    int(connection.execute("SELECT COUNT(*) FROM conversation_participants").fetchone()[0] or 0)
                    if "conversation_participants" in tables
                    else 0
                ),
            },
            "orphans": orphans,
            "runtime_id_mapping": runtime_mapping,
        }
    except sqlite3.DatabaseError as exc:
        raise BackupError("sqlite_read_failed", "读取基线关系失败") from exc
    finally:
        connection.close()


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _agent_home_metadata(owner_kind: str, owner_id: str, home: str | Path) -> dict[str, Any]:
    """统计 Workspace/Expert 运行 Home 的文件数、大小和确定性内容 hash。"""
    if not str(home).strip():
        _fail("agent_home_missing", f"{owner_kind} {owner_id} 未配置运行 Home")
    original = Path(home).expanduser()
    if not original.is_absolute():
        original = original.absolute()
    if original.is_symlink():
        _fail("agent_home_symlink", "运行 Home 不能是符号链接")
    path = original.resolve()
    if not path.exists():
        return {
            "owner_kind": owner_kind,
            "owner_id": owner_id,
            "path": str(original),
            "exists": False,
            "file_count": 0,
            "total_bytes": 0,
            "sha256": "",
        }
    if not path.is_dir():
        _fail("agent_home_not_directory", "运行 Home 不是目录")

    digest = hashlib.sha256()
    digest.update(b"syncore-agent-home-v1\0")
    file_count = 0
    total_bytes = 0

    def walk(directory: Path) -> None:
        nonlocal file_count, total_bytes
        try:
            entries = sorted(directory.iterdir(), key=lambda item: item.name)
        except OSError as exc:
            raise BackupError("agent_home_read_failed", "无法读取运行 Home 目录") from exc
        for entry in entries:
            relative = entry.relative_to(path).as_posix()
            if any(relative == prefix or relative.startswith(f"{prefix}/") for prefix in AGENT_HOME_EXCLUDED_PREFIXES):
                continue
            if entry.is_symlink():
                try:
                    target = os.readlink(entry)
                except OSError as exc:
                    raise BackupError("agent_home_read_failed", "无法读取运行 Home 符号链接") from exc
                encoded = target.encode("utf-8", errors="surrogateescape")
                digest.update(b"L\0")
                digest.update(relative.encode("utf-8"))
                digest.update(b"\0")
                digest.update(encoded)
                digest.update(b"\0")
                file_count += 1
            elif entry.is_dir():
                walk(entry)
            elif entry.is_file():
                try:
                    size = entry.stat().st_size
                    content_hash = _file_digest(entry)
                except OSError as exc:
                    raise BackupError("agent_home_read_failed", "无法读取运行 Home 文件") from exc
                digest.update(b"F\0")
                digest.update(relative.encode("utf-8"))
                digest.update(b"\0")
                digest.update(str(size).encode("ascii"))
                digest.update(b"\0")
                digest.update(content_hash.encode("ascii"))
                digest.update(b"\0")
                file_count += 1
                total_bytes += size
            else:
                _fail("agent_home_unsupported_file", "运行 Home 包含不支持的文件类型")

    walk(path)
    return {
        "owner_kind": owner_kind,
        "owner_id": owner_id,
        "path": str(original),
        "exists": True,
        "file_count": file_count,
        "total_bytes": total_bytes,
        "sha256": digest.hexdigest(),
        "excluded_paths": list(AGENT_HOME_EXCLUDED_PREFIXES),
    }


def _agent_homes_from_database(database: Path) -> list[dict[str, Any]]:
    connection = _connect(database)
    try:
        rows = connection.execute(
            "SELECT 'workspace' AS owner_kind, runtime_id AS owner_id, runtime_home AS home "
            "FROM workspace_runtime_configs "
            "UNION ALL "
            "SELECT 'expert' AS owner_kind, e.id AS owner_id, e.agent_home AS home "
            "FROM experts e "
            "ORDER BY owner_kind, owner_id"
        ).fetchall()
        resolved = [Path(str(home)).expanduser().absolute() for _, _, home in rows]
        if len(set(resolved)) != len(resolved):
            _fail("agent_home_duplicate", "多个 Workspace/Expert 指向同一个运行 Home")
        return [_agent_home_metadata(str(owner_kind), str(owner_id), str(home)) for owner_kind, owner_id, home in rows]
    except sqlite3.DatabaseError as exc:
        raise BackupError("sqlite_read_failed", "读取运行 Home 路径失败") from exc
    finally:
        connection.close()


def _assert_agent_homes_complete(agent_homes: Iterable[Mapping[str, Any]]) -> None:
    missing = [
        f"{home.get('owner_kind')}:{home.get('owner_id')}" for home in agent_homes if home.get("exists") is not True
    ]
    if missing:
        _fail("agent_home_missing", "存在无法读取的运行 Home，基线不完整")


def _baseline_metadata(database: Path, checkpoint_coverage: Mapping[str, Any]) -> dict[str, Any]:
    schema = _schema_metadata(database)
    if schema["missing_tables"]:
        _fail("missing_key_tables", "基线数据库缺少关键表")
    if schema["integrity_check"] != ["ok"]:
        _fail("integrity_check_failed", "基线数据库 integrity_check 未通过")
    if schema["foreign_key_violations"]:
        _fail("foreign_key_violations", "基线数据库存在外键违规")
    if not schema["run_statuses_valid"]:
        _fail("invalid_run_status", "基线数据库包含未知 Run 状态")
    ownership = _ownership_metadata(database)
    agent_homes = _agent_homes_from_database(database)
    _assert_agent_homes_complete(agent_homes)
    return {
        "format": BASELINE_FORMAT,
        "format_version": BASELINE_VERSION,
        "schema_phase": SCHEMA_PHASE,
        "report_filename": BASELINE_FILENAME,
        "captured_at": datetime.now(UTC).isoformat(),
        "schema_version": schema["alembic_version"],
        "schema": schema,
        "required_table_counts": schema["required_table_counts"],
        "ownership": {key: value for key, value in ownership.items() if key != "runtime_id_mapping"},
        "runtime_id_mapping": ownership["runtime_id_mapping"],
        "agent_homes": agent_homes,
        "checkpoint_coverage": dict(checkpoint_coverage),
    }


def _validate_baseline_shape(baseline: object) -> dict[str, Any]:
    if not isinstance(baseline, dict):
        _fail("manifest_invalid", "manifest 缺少迁移基线")
    if baseline.get("format") != BASELINE_FORMAT or baseline.get("format_version") != BASELINE_VERSION:
        _fail("manifest_invalid", "迁移基线格式或版本不受支持")
    if baseline.get("schema_phase") != SCHEMA_PHASE:
        _fail("manifest_invalid", "迁移基线不是迁移后新 schema 阶段")
    if baseline.get("report_filename") != BASELINE_FILENAME:
        _fail("manifest_invalid", "迁移基线报告文件名不合法")
    if not isinstance(baseline.get("schema_version"), str):
        _fail("manifest_invalid", "迁移基线缺少 schema 版本")
    schema = baseline.get("schema")
    if not isinstance(schema, dict) or not isinstance(schema.get("tables"), list):
        _fail("manifest_invalid", "迁移基线缺少 schema 信息")
    required_counts = baseline.get("required_table_counts")
    if not isinstance(required_counts, dict) or not all(
        isinstance(key, str) and isinstance(value, int) and value >= 0 for key, value in required_counts.items()
    ):
        _fail("manifest_invalid", "迁移基线缺少必需表计数")
    ownership = baseline.get("ownership")
    if not isinstance(ownership, dict):
        _fail("manifest_invalid", "迁移基线缺少所有权摘要")
    mapping = baseline.get("runtime_id_mapping")
    if not isinstance(mapping, list):
        _fail("manifest_invalid", "迁移基线缺少 runtime_id 映射")
    for item in mapping:
        if not isinstance(item, dict) or not all(
            isinstance(item.get(field), str)
            for field in (
                "run_id",
                "conversation_id",
                "runtime_id",
                "runtime_kind",
                "runtime_owner_id",
                "conversation_owner_kind",
                "conversation_owner_id",
            )
        ):
            _fail("manifest_invalid", "runtime_id 映射字段不完整")
        if item["runtime_kind"] not in {"workspace", "expert", "workspace_expert"}:
            _fail("manifest_invalid", "runtime_id 映射缺少有效运行身份类型")
        if item["conversation_owner_kind"] not in {"workspace", "expert"}:
            _fail("manifest_invalid", "runtime_id 映射缺少有效会话所有权类型")
    homes = baseline.get("agent_homes")
    if not isinstance(homes, list):
        _fail("manifest_invalid", "迁移基线缺少 Agent Home 清单")
    for home in homes:
        if not isinstance(home, dict) or not isinstance(home.get("owner_kind"), str):
            _fail("manifest_invalid", "运行 Home 条目字段不完整")
        if home.get("owner_kind") not in {"workspace", "expert"} or not isinstance(home.get("owner_id"), str):
            _fail("manifest_invalid", "运行 Home 所有者字段不合法")
        if home.get("exists") is True:
            if not isinstance(home.get("file_count"), int) or not isinstance(home.get("total_bytes"), int):
                _fail("manifest_invalid", "Agent Home 统计字段不完整")
            if not isinstance(home.get("sha256"), str) or len(home["sha256"]) != 64:
                _fail("manifest_invalid", "Agent Home hash 不合法")
            excluded = home.get("excluded_paths")
            if not isinstance(excluded, list) or not all(isinstance(item, str) for item in excluded):
                _fail("manifest_invalid", "Agent Home 排除范围不合法")
            if excluded != list(AGENT_HOME_EXCLUDED_PREFIXES):
                _fail("manifest_invalid", "Agent Home 排除范围与当前基线不一致")
    coverage = baseline.get("checkpoint_coverage")
    if not isinstance(coverage, dict):
        _fail("manifest_invalid", "迁移基线缺少 checkpoint 覆盖边界")
    if coverage.get("octop_memory") is not False or coverage.get("artifact_files") is not False:
        _fail("manifest_invalid", "迁移基线不得声称覆盖 memory 或 Artifact 文件")
    if not isinstance(coverage.get("explicit_databases"), list):
        _fail("manifest_invalid", "迁移基线缺少显式 checkpoint 列表")
    return baseline


def _assert_baseline_matches_database(database: Path, baseline: Mapping[str, Any]) -> None:
    schema = _schema_metadata(database)
    ownership = _ownership_metadata(database)
    if baseline.get("schema_version") != schema["alembic_version"]:
        _fail("baseline_mismatch", "manifest 中的 schema 版本与备份数据库不一致")
    if baseline.get("required_table_counts") != schema["required_table_counts"]:
        _fail("baseline_mismatch", "manifest 中的必需表计数与备份数据库不一致")
    if baseline.get("schema", {}).get("tables") != schema["tables"]:
        _fail("baseline_mismatch", "manifest 中的表清单与备份数据库不一致")
    baseline_ownership = baseline.get("ownership")
    if not isinstance(baseline_ownership, Mapping):
        _fail("baseline_mismatch", "manifest 缺少所有权摘要")
    for key, value in baseline_ownership.items():
        if ownership.get(key) != value:
            _fail("baseline_mismatch", "manifest 中的所有权摘要与备份数据库不一致")
    if baseline.get("runtime_id_mapping") != ownership["runtime_id_mapping"]:
        _fail("baseline_mismatch", "manifest 中的 runtime_id 映射与备份数据库不一致")

    connection = _connect(database)
    try:
        database_homes = {
            f"{owner_kind}:{owner_id}": str(Path(home).expanduser().absolute())
            for owner_kind, owner_id, home in connection.execute(
                "SELECT 'workspace', runtime_id, runtime_home FROM workspace_runtime_configs "
                "UNION ALL "
                "SELECT 'expert', id, agent_home FROM experts "
                "ORDER BY 1, 2"
            ).fetchall()
        }
    except sqlite3.DatabaseError as exc:
        raise BackupError("sqlite_read_failed", "读取备份数据库的运行 Home 路径失败") from exc
    finally:
        connection.close()
    baseline_homes = {
        f"{home['owner_kind']}:{home['owner_id']}": str(home.get("path"))
        for home in baseline.get("agent_homes", [])
        if isinstance(home, dict) and isinstance(home.get("owner_kind"), str) and isinstance(home.get("owner_id"), str)
    }
    if database_homes != baseline_homes:
        _fail("baseline_mismatch", "manifest 中的运行 Home 路径与备份数据库不一致")


def _write_baseline_report(directory: Path, baseline: Mapping[str, Any]) -> Path:
    path = directory / BASELINE_FILENAME
    temporary_path = directory / ".migration-baseline.json.tmp"
    temporary_path.write_text(
        json.dumps(baseline, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.chmod(temporary_path, 0o600)
    temporary_path.replace(path)
    os.chmod(path, 0o600)
    return path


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
    if payload.get("format") != BACKUP_FORMAT:
        _fail("manifest_invalid", "manifest 格式不受支持")
    if payload.get("format_version") == 2:
        _fail(
            "legacy_backup_incompatible",
            "manifest v2 是 H2 迁移前备份，当前代码只接受 v3 迁移后备份；请用迁移前版本复核或重新创建 v3 备份",
        )
    if payload.get("format_version") != MANIFEST_VERSION:
        _fail("manifest_invalid", "manifest 版本不受支持")
    if payload.get("schema_phase") != SCHEMA_PHASE:
        _fail("manifest_invalid", "manifest 不是 H2 迁移后新 schema 备份")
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
    if coverage.get("agent_home_files") is not False:
        _fail("manifest_invalid", "manifest 不得声称覆盖 Agent Home 文件")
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
    artifacts_by_name = {str(artifact["filename"]): artifact for artifact in artifacts}
    checkpoint_names: set[str] = set()
    for checkpoint in checkpoints:
        if not isinstance(checkpoint, dict):
            _fail("manifest_invalid", "octop_checkpoint 必须是对象")
        filename = _safe_component(checkpoint.get("filename"), "octop_checkpoint.filename")
        if filename not in artifact_names:
            _fail("manifest_invalid", "Octop checkpoint 未列入 artifacts")
        if not isinstance(checkpoint.get("size"), int) or checkpoint["size"] < 0:
            _fail("manifest_invalid", "Octop checkpoint 缺少有效 size")
        if not isinstance(checkpoint.get("sha256"), str) or len(checkpoint["sha256"]) != 64:
            _fail("manifest_invalid", "Octop checkpoint 缺少有效 sha256")
        artifact = artifacts_by_name[filename]
        if checkpoint["size"] != artifact["size"] or checkpoint["sha256"] != artifact["sha256"]:
            _fail("manifest_invalid", "Octop checkpoint 摘要与 artifacts 不一致")
        checkpoint_names.add(filename)
    if set(listed_checkpoints) != checkpoint_names:
        _fail("manifest_invalid", "Octop checkpoint 覆盖声明与 artifacts 不一致")

    baseline = _validate_baseline_shape(payload.get("baseline"))
    if baseline["report_filename"] not in artifact_names:
        _fail("manifest_invalid", "迁移基线报告未列入 artifacts")
    if not any(
        artifact.get("filename") == baseline["report_filename"] and artifact.get("kind") == "migration_baseline"
        for artifact in artifacts
    ):
        _fail("manifest_invalid", "迁移基线报告 artifact 类型不合法")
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
    """校验 manifest、文件 hash、路径边界、SQLite 完整性和迁移基线；只读备份。"""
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
    _assert_baseline_matches_database(database_path, manifest["baseline"])
    baseline_checkpoints = manifest["baseline"]["checkpoint_coverage"]["explicit_databases"]
    if baseline_checkpoints != manifest["coverage"]["octop_checkpoint_databases"]:
        _fail("baseline_mismatch", "迁移基线的 checkpoint 覆盖边界与 artifacts 不一致")
    return manifest


def backup_host_database(
    source_db: str | Path,
    backup_root: str | Path,
    *,
    octop_checkpoint_dbs: Iterable[str | Path] = (),
    target_name: str | None = None,
) -> BackupResult:
    """在线备份 Host DB，并生成唯一备份目录、manifest 和迁移基线报告。

    target_name 仅用于测试或受控调用；省略时生成时间戳加随机后缀。目标已存在时
    返回 target_exists，不会覆盖。传入的 checkpoint DB 只按数据库逐项备份，不复制
    其内存数据或 Agent Home 文件；Agent Home 只记录文件数、大小和 hash。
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

        checkpoint_coverage = {
            "host_database": True,
            "explicit_databases": [entry["filename"] for entry in checkpoint_entries],
            "octop_memory": False,
            "artifact_files": False,
            "agent_home_files": False,
            "note": (
                "仅备份 Host DB 与显式传入的 Octop checkpoint DB；Agent Home 只记录文件数、大小与 hash，"
                "不复制 memory、Artifact 或 Agent Home 文件。"
            ),
        }
        baseline = _baseline_metadata(host_path, checkpoint_coverage)
        baseline_path = _write_baseline_report(target, baseline)
        artifacts.append(_artifact(baseline_path, BASELINE_FILENAME, "migration_baseline"))

        manifest: dict[str, Any] = {
            "format": BACKUP_FORMAT,
            "format_version": MANIFEST_VERSION,
            "schema_phase": SCHEMA_PHASE,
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
            "baseline": baseline,
            "octop_checkpoints": checkpoint_entries,
            "coverage": {
                "host_database": True,
                "octop_checkpoint_databases": [entry["filename"] for entry in checkpoint_entries],
                "octop_memory": False,
                "artifact_files": False,
                "agent_home_files": False,
                "note": (
                    "仅备份显式传入的 Host DB 与 Octop checkpoint DB；"
                    "不包含 memory、Artifact 全量文件或 Agent Home 文件。"
                ),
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
            if "shell_approvals" in tables:
                connection.execute(
                    "UPDATE shell_approvals SET status='cancelled', resolved_at=?, updated_at=? "
                    "WHERE status IN ('pending', 'claimed')",
                    (now, now),
                )
            connection.commit()
        return interrupted
    except sqlite3.DatabaseError as exc:
        raise BackupError("recovery_failed", "临时副本 Run 恢复失败") from exc
    finally:
        connection.close()


def _history_counts(database: Path) -> dict[str, int]:
    """在恢复副本上实际读取历史记录，避免只验证表存在。"""
    connection = _connect(database)
    try:
        tables = set(_table_rows(connection))
        readable = ["messages", "a2ui_messages", "runs", "artifacts"]
        if "memory_commits" in tables:
            readable.append("memory_commits")
        if "conversation_participants" in tables:
            readable.append("conversation_participants")
        counts = {
            table: int(connection.execute(f"SELECT COUNT(*) FROM {_quote_identifier(table)}").fetchone()[0] or 0)
            for table in readable
        }
        connection.execute("SELECT id, content FROM messages LIMIT 1").fetchall()
        connection.execute("SELECT id, status FROM runs LIMIT 1").fetchall()
        connection.execute("SELECT id, relative_path FROM artifacts LIMIT 1").fetchall()
        connection.execute("SELECT id, payload FROM a2ui_messages LIMIT 1").fetchall()
        if "memory_commits" in tables:
            connection.execute(
                "SELECT id, owner_kind, owner_id, content_hash, source_conversation_id, "
                "supersedes_id, revoked_at, deleted_at FROM memory_commits LIMIT 1"
            ).fetchall()
        if "conversation_participants" in tables:
            connection.execute(
                "SELECT id, conversation_id, workspace_expert_id, role FROM conversation_participants LIMIT 1"
            ).fetchall()
        return counts
    except sqlite3.DatabaseError as exc:
        raise BackupError("recovery_failed", "恢复副本中的历史消息/Run/Artifact 不可读") from exc
    finally:
        connection.close()


def _restore_checkpoints(
    directory: Path,
    manifest: Mapping[str, Any],
    target: Path,
) -> tuple[Path, ...]:
    """把显式备份的 checkpoint DB 复制到恢复目录并重新校验完整性与 hash。"""
    restored: list[Path] = []
    for entry in manifest["octop_checkpoints"]:
        filename = _safe_component(entry.get("filename"), "octop_checkpoint.filename")
        source = _safe_join(directory, filename, "octop_checkpoint.filename")
        destination = _safe_join(target, filename, "octop_checkpoint.filename")
        if destination.exists():
            _fail("target_exists", "恢复目标已包含同名 checkpoint DB")
        if not source.is_file():
            _fail("artifact_missing", "manifest 声明的 Octop checkpoint DB 不存在")
        if source.stat().st_size != int(entry["size"]) or _file_sha256(source) != entry["sha256"]:
            _fail("artifact_hash_mismatch", "Octop checkpoint DB 与 manifest 不一致")
        shutil.copyfile(source, destination)
        os.chmod(destination, 0o600)
        if _file_sha256(destination) != entry["sha256"]:
            _fail("artifact_hash_mismatch", "恢复后的 Octop checkpoint DB hash 不一致")
        connection = _connect(destination)
        try:
            integrity = [str(row[0]) for row in connection.execute("PRAGMA integrity_check").fetchall()]
            foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
        except sqlite3.DatabaseError as exc:
            raise BackupError("integrity_check_failed", "恢复后的 Octop checkpoint DB 不可读") from exc
        finally:
            connection.close()
        if integrity != ["ok"]:
            _fail("integrity_check_failed", "恢复后的 Octop checkpoint DB integrity_check 未通过")
        if foreign_keys:
            _fail("foreign_key_violations", "恢复后的 Octop checkpoint DB 存在外键违规")
        restored.append(destination)
    return tuple(restored)


def restore_backup(
    backup_dir: str | Path,
    *,
    target_dir: str | Path | None = None,
    temp_parent: str | Path | None = None,
    recover_runs: bool = True,
) -> RestoreResult:
    """把备份恢复到新临时目录并验证；绝不写回 Host DB。

    默认在系统临时目录创建独立目录。target_dir 仅允许全新路径，存在即失败。
    复制 Host DB 与 manifest 显式列出的 checkpoint DB；Host DB 会执行
    integrity_check、foreign_key_check、关键表检查、所有权/历史读取，checkpoint
    DB 会重新校验 hash 与完整性。recover_runs 为真时把备份时仍活动的 Run 改为
    interrupted，模拟重启恢复，但只改临时 Host DB 副本。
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
        ownership_before = _ownership_metadata(destination)
        history_counts = _history_counts(destination)

        interrupted = _recover_active_runs(destination) if recover_runs else 0
        schema_after = _schema_metadata(destination)
        if schema_after["integrity_check"] != ["ok"] or schema_after["foreign_key_violations"]:
            _fail("integrity_check_failed", "恢复后的临时副本校验失败")
        if schema_after["table_counts"] != schema_before["table_counts"]:
            _fail("recovery_failed", "恢复副本的表计数发生变化")
        ownership_after = _ownership_metadata(destination)
        if ownership_after["runtime_id_mapping"] != ownership_before["runtime_id_mapping"]:
            _fail("recovery_failed", "恢复后的 Run runtime_id 或所有权映射变化")
        if _history_counts(destination) != history_counts:
            _fail("recovery_failed", "恢复后的历史记录不可读或计数变化")
        checkpoint_paths = _restore_checkpoints(directory, manifest, target)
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
            history_counts=history_counts,
            checkpoint_paths=checkpoint_paths,
        )
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise


def verify_migration_baseline(backup_dir: str | Path) -> dict[str, Any]:
    """复核备份基线，并重新计算 Agent Home 文件数、大小和内容 hash。"""
    directory = Path(backup_dir).expanduser().resolve()
    manifest = verify_backup(directory)
    baseline = manifest["baseline"]
    for expected in baseline["agent_homes"]:
        actual = _agent_home_metadata(
            str(expected.get("owner_kind") or ""),
            str(expected.get("owner_id") or ""),
            str(expected.get("path") or ""),
        )
        if actual["exists"] is not True:
            _fail("agent_home_missing", "迁移基线中的 Agent Home 已不存在")
        if actual["file_count"] != expected.get("file_count"):
            _fail("agent_home_count_mismatch", "Agent Home 文件数与迁移基线不一致")
        if actual["total_bytes"] != expected.get("total_bytes"):
            _fail("agent_home_size_mismatch", "Agent Home 总大小与迁移基线不一致")
        if actual["sha256"] != expected.get("sha256"):
            _fail("agent_home_hash_mismatch", "Agent Home 内容 hash 与迁移基线不一致")
    return baseline


def create_migration_baseline(
    source_db: str | Path,
    backup_root: str | Path,
    *,
    checkpoint_dbs: Iterable[str | Path] = (),
    target_name: str | None = None,
    temp_parent: str | Path | None = None,
) -> MigrationBaselineResult:
    """为 0017 E0 或 post-09 新 schema 建立 Host DB/checkpoint 备份并完成临时恢复验证。

    调用要求数据库至少处于 0017：0017 E0 备份仍含旧 Profile 表与映射，post-09
    备份不再包含它们；任何缺表、关系或 runtime_id 映射缺失、运行 Home 不完整、
    hash 不一致或恢复失败都会抛 BackupError。源数据库只读，不自动回滚；失败备份
    目录保留供人工判断，成功返回的临时恢复目录由调用方用 remove_restore 清理。
    迁移前 v2 基线必须由迁移前版本创建和复核。
    """
    source = Path(source_db).expanduser().resolve()
    if not source.is_file():
        _fail("source_missing", "Host DB 源文件不存在")

    schema = _schema_metadata(source)
    if schema["missing_tables"]:
        _fail("missing_key_tables", "Host DB 缺少迁移基线必需表")
    if schema["integrity_check"] != ["ok"]:
        _fail("integrity_check_failed", "Host DB integrity_check 未通过")
    if schema["foreign_key_violations"]:
        _fail("foreign_key_violations", "Host DB 存在外键违规")
    if not schema["run_statuses_valid"]:
        _fail("invalid_run_status", "Host DB 包含未知 Run 状态")
    if schema["active_runs"]:
        _fail("active_runs_present", "备份前必须停止所有活动 Run")
    _ownership_metadata(source)
    _assert_agent_homes_complete(_agent_homes_from_database(source))

    backup = backup_host_database(
        source,
        backup_root,
        octop_checkpoint_dbs=checkpoint_dbs,
        target_name=target_name,
    )
    manifest = verify_backup(backup.backup_dir)
    baseline = verify_migration_baseline(backup.backup_dir)
    restore = restore_backup(backup.backup_dir, temp_parent=temp_parent)
    expected_counts = baseline["required_table_counts"]
    for table, count in restore.history_counts.items():
        if expected_counts.get(table) != count:
            remove_restore(restore)
            _fail("recovery_failed", "恢复副本的历史记录计数与基线不一致")
    return MigrationBaselineResult(
        backup=backup,
        baseline=baseline,
        baseline_path=backup.backup_dir / str(manifest["baseline"]["report_filename"]),
        restore=restore,
    )


def remove_restore(result: RestoreResult) -> None:
    """清理调用方不再需要的临时恢复目录。"""
    shutil.rmtree(result.restore_dir, ignore_errors=True)
