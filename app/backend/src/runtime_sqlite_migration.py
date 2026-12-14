"""Runtime Agent Home 内 SQLite 的受控复制、namespace 映射与完整性校验。"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path
from typing import Any


class RuntimeSqliteMigrationError(RuntimeError):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(f"h2_runtime_migration_failed: {reason}")


def _fail(reason: str) -> None:
    raise RuntimeSqliteMigrationError(reason)


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _connect_read_only(database: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)


def _connect(database: Path) -> sqlite3.Connection:
    return sqlite3.connect(database)


def _schema_objects(connection: sqlite3.Connection) -> list[tuple[str, str, str]]:
    return [
        (str(row[0]), str(row[1]), str(row[2]))
        for row in connection.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' "
            "ORDER BY type, name"
        )
    ]


def _check_sqlite(connection: sqlite3.Connection, label: str) -> None:
    integrity = connection.execute("PRAGMA integrity_check").fetchall()
    if integrity != [("ok",)]:
        _fail(f"{label} SQLite integrity_check 失败")
    foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
    if foreign_keys:
        _fail(f"{label} SQLite foreign_key_check 发现 {len(foreign_keys)} 条违规")


def _normalize(value: Any) -> Any:
    if isinstance(value, bytes):
        return ("blob", value.hex())
    return value


def _table_rows_digest(connection: sqlite3.Connection, table: str) -> str:
    rows = connection.execute(f"SELECT * FROM {_quote(table)}").fetchall()
    normalized = sorted((tuple(_normalize(value) for value in row) for row in rows), key=repr)
    payload = json.dumps(normalized, ensure_ascii=False, separators=(",", ":"), default=repr)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _namespace_digest(connection: sqlite3.Connection, prefix: str) -> tuple[dict[str, str], dict[str, str]]:
    tables = {
        str(row[0])
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        if str(row[0]).startswith(f"{prefix}_")
    }
    digests = {name[len(prefix) + 1 :]: _table_rows_digest(connection, name) for name in sorted(tables)}
    schemas = {
        name[len(prefix) + 1 :]: str(
            connection.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone()[0]
        )
        for name in sorted(tables)
    }
    return digests, schemas


def _fts_tables(connection: sqlite3.Connection, prefix: str) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    for object_type, name, sql in _schema_objects(connection):
        if object_type != "table" or not name.startswith(f"{prefix}_"):
            continue
        normalized = " ".join(sql.upper().split())
        if normalized.startswith("CREATE VIRTUAL TABLE") and " USING FTS5" in normalized:
            result.append((name, sql))
    return result


def _map_namespace(connection: sqlite3.Connection, old_prefix: str, new_prefix: str) -> None:
    if old_prefix == new_prefix:
        return
    objects = _schema_objects(connection)
    old_tables = {
        name for object_type, name, _sql in objects if object_type == "table" and name.startswith(f"{old_prefix}_")
    }
    if not old_tables:
        return
    existing_new = {
        name for object_type, name, _sql in objects if object_type == "table" and name.startswith(f"{new_prefix}_")
    }
    if existing_new:
        _fail("目标 memory namespace 已存在，拒绝覆盖")

    fts_tables = _fts_tables(connection, old_prefix)
    fts_names = {name for name, _sql in fts_tables}
    shadow_names = {
        name
        for name in old_tables
        if any(
            name == f"{fts_name}{suffix}"
            for fts_name in fts_names
            for suffix in ("_data", "_idx", "_docsize", "_config")
        )
    }
    triggers = [
        (name, sql)
        for object_type, name, sql in objects
        if object_type == "trigger" and name.startswith(f"{old_prefix}_")
    ]
    indexes = [
        (name, sql)
        for object_type, name, sql in objects
        if object_type == "index" and name.startswith(f"{old_prefix}_")
    ]
    for name, _sql in triggers:
        connection.execute(f"DROP TRIGGER {_quote(name)}")
    for name, _sql in indexes:
        connection.execute(f"DROP INDEX {_quote(name)}")

    # FTS5 的影子表保留索引字节；把旧前缀影子表数据复制到新虚拟表下，避免重建时改变分词结果。
    for name in sorted(old_tables - fts_names - shadow_names):
        connection.execute(f"ALTER TABLE {_quote(name)} RENAME TO {_quote(name.replace(old_prefix, new_prefix, 1))}")

    fts_shadow_pairs: list[tuple[str, str]] = []
    for old_name, sql in fts_tables:
        connection.execute(sql.replace(old_prefix, new_prefix))
        old_shadows = {table for table in old_tables if table.startswith(f"{old_name}_")}
        for old_shadow in sorted(old_shadows):
            new_shadow = old_shadow.replace(old_prefix, new_prefix, 1)
            fts_shadow_pairs.append((old_shadow, new_shadow))
    for old_shadow, new_shadow in fts_shadow_pairs:
        columns = [str(row[1]) for row in connection.execute(f"PRAGMA table_info({_quote(new_shadow)})")]
        column_list = ",".join(_quote(column) for column in columns)
        connection.execute(f"DELETE FROM {_quote(new_shadow)}")
        connection.execute(
            f"INSERT INTO {_quote(new_shadow)} ({column_list}) SELECT {column_list} FROM {_quote(old_shadow)}"
        )
    for name, _sql in fts_tables:
        connection.execute(f"DROP TABLE {_quote(name)}")

    for _name, sql in indexes:
        connection.execute(sql.replace(old_prefix, new_prefix))
    for _name, sql in triggers:
        connection.execute(sql.replace(old_prefix, new_prefix))

    remaining = [
        name
        for object_type, name, _sql in _schema_objects(connection)
        if object_type in {"table", "index", "trigger"} and name.startswith(f"{old_prefix}_")
    ]
    if remaining:
        _fail(f"旧 memory namespace 仍有 {len(remaining)} 个对象")
    expected = {name[len(old_prefix) + 1 :] for name in old_tables}
    mapped = {
        str(row[0])[len(new_prefix) + 1 :]
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        if str(row[0]).startswith(f"{new_prefix}_")
    }
    if mapped != expected:
        _fail("memory namespace 映射后的表集合不一致")


def _validate_fts(connection: sqlite3.Connection, prefix: str) -> None:
    for name, _sql in _fts_tables(connection, prefix):
        try:
            connection.execute(f"INSERT INTO {_quote(name)} ({_quote(name)}) VALUES ('integrity-check')")
        except sqlite3.Error as exc:
            _fail(f"FTS 表 {name} 完整性校验失败: {exc}")


def _checkpoint_namespaces(connection: sqlite3.Connection) -> dict[str, str]:
    if not connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'checkpoints'").fetchone():
        return {}
    rows = connection.execute(
        "SELECT rowid, checkpoint_ns FROM checkpoints "
        "WHERE checkpoint_ns IS NOT NULL AND checkpoint_ns != '' ORDER BY rowid"
    ).fetchall()
    return {str(rowid): str(value) for rowid, value in rows}


def _reject_legacy_checkpoint_namespaces(
    connection: sqlite3.Connection,
    old_runtime_id: str,
    old_namespace: str,
) -> None:
    for rowid, value in _checkpoint_namespaces(connection).items():
        if old_runtime_id in value or old_namespace in value:
            _fail(f"checkpoint rowid={rowid} 的 checkpoint_ns 仍包含旧运行身份")


def _checkpoint_threads(connection: sqlite3.Connection) -> set[str]:
    if not connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'checkpoints'").fetchone():
        return set()
    return {str(row[0]) for row in connection.execute("SELECT DISTINCT thread_id FROM checkpoints")}


def _rewrite_checkpoint_metadata(
    connection: sqlite3.Connection,
    old_runtime_id: str,
    new_runtime_id: str,
) -> int:
    if old_runtime_id == new_runtime_id:
        return 0
    if not connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'checkpoints'").fetchone():
        return 0
    changed = 0
    rows = connection.execute(
        "SELECT rowid, metadata FROM checkpoints WHERE metadata IS NOT NULL ORDER BY rowid"
    ).fetchall()
    for rowid, raw in rows:
        try:
            metadata = json.loads(bytes(raw).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            if old_runtime_id.encode("utf-8") in bytes(raw):
                _fail(f"checkpoint metadata 无法解析旧身份: {exc}")
            continue
        if not isinstance(metadata, dict):
            continue
        before = dict(metadata)
        for key in ("agent_id", "lc_agent_name"):
            value = metadata.get(key)
            if value is not None and value not in {old_runtime_id, new_runtime_id}:
                _fail(f"checkpoint metadata.{key} 不属于当前运行身份")
            if value == old_runtime_id:
                metadata[key] = new_runtime_id
        if metadata != before:
            encoded = json.dumps(metadata, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            connection.execute("UPDATE checkpoints SET metadata = ? WHERE rowid = ?", (encoded, rowid))
            changed += 1
    return changed


def _checkpoint_digest(connection: sqlite3.Connection) -> str:
    if not connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'checkpoints'").fetchone():
        return hashlib.sha256(b"[]").hexdigest()
    rows = connection.execute(
        "SELECT thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, type, checkpoint "
        "FROM checkpoints ORDER BY thread_id, checkpoint_ns, checkpoint_id"
    ).fetchall()
    payload = json.dumps(
        [tuple(_normalize(value) for value in row) for row in rows],
        ensure_ascii=False,
        separators=(",", ":"),
        default=repr,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _backup_database(source: Path, destination: Path) -> None:
    source_connection = _connect_read_only(source)
    destination_connection = _connect(destination)
    try:
        source_connection.backup(destination_connection)
        destination_connection.commit()
    finally:
        destination_connection.close()
        source_connection.close()


def copy_runtime_database(
    source: Path,
    destination: Path,
    *,
    old_runtime_id: str,
    new_runtime_id: str,
    old_namespace: str,
    new_namespace: str,
    expected_threads: set[str],
    owner_by_thread: dict[str, str],
    expected_owner: str,
) -> dict[str, Any]:
    """复制一个 runtime SQLite，并完成 namespace 映射、checkpoint 校验与完整性检查。"""
    if not source.is_file():
        _fail(f"runtime 数据库不存在: {source.name}")
    if destination.exists():
        _fail(f"staging 数据库已存在: {destination.name}")
    _backup_database(source, destination)
    os.chmod(destination, 0o600)
    source_sha256 = hashlib.sha256(destination.read_bytes()).hexdigest()
    source_size = destination.stat().st_size
    source_threads: set[str]
    source_checkpoint_digest: str
    source_namespace_digest: dict[str, str] | None = None
    source_checkpoint_namespaces: dict[str, str] = {}
    source_connection = _connect_read_only(destination)
    try:
        _check_sqlite(source_connection, "复制副本")
        _reject_legacy_checkpoint_namespaces(source_connection, old_runtime_id, old_namespace)
        source_threads = _checkpoint_threads(source_connection)
        source_checkpoint_digest = _checkpoint_digest(source_connection)
        source_checkpoint_namespaces = _checkpoint_namespaces(source_connection)
        source_namespace_digest, _schemas = _namespace_digest(source_connection, old_namespace)
    finally:
        source_connection.close()

    connection = _connect(destination)
    try:
        connection.execute("BEGIN IMMEDIATE")
        _map_namespace(connection, old_namespace, new_namespace)
        rewritten = _rewrite_checkpoint_metadata(connection, old_runtime_id, new_runtime_id)
        connection.commit()
        os.chmod(destination, 0o600)
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    connection = _connect(destination)
    try:
        _check_sqlite(connection, source.name)
        target_namespace_digest, target_schemas = _namespace_digest(connection, new_namespace)
        if target_namespace_digest != source_namespace_digest:
            _fail("memory namespace 行数据与复制前不一致")
        if old_namespace != new_namespace and any(old_namespace in schema for schema in target_schemas.values()):
            _fail("memory namespace schema 仍引用旧前缀")
        _validate_fts(connection, new_namespace)
        target_threads = _checkpoint_threads(connection)
        if target_threads != source_threads:
            _fail("checkpoint thread 集合在复制后发生变化")
        if _checkpoint_digest(connection) != source_checkpoint_digest:
            _fail("checkpoint 非 metadata 数据在复制后发生变化")
        if _checkpoint_namespaces(connection) != source_checkpoint_namespaces:
            _fail("checkpoint_ns 在复制后发生变化")
        for thread_id in target_threads:
            if thread_id in expected_threads:
                continue
            owner = owner_by_thread.get(thread_id)
            if owner is None:
                _fail(f"checkpoint thread {thread_id} 未关联 Host Conversation")
            if owner != expected_owner:
                _fail(f"checkpoint thread {thread_id} 属于其他运行作用域")
        target_sha256 = hashlib.sha256(destination.read_bytes()).hexdigest()
        row_digest = hashlib.sha256(
            json.dumps(source_namespace_digest or {}, sort_keys=True).encode("utf-8")
        ).hexdigest()
        return {
            "source_size": source_size,
            "source_sha256": source_sha256,
            "target_size": destination.stat().st_size,
            "target_sha256": target_sha256,
            "row_digest": row_digest,
            "checkpoint_threads": sorted(target_threads),
            "checkpoint_count": len(target_threads),
            "checkpoint_namespaces": source_checkpoint_namespaces,
            "metadata_rewritten": rewritten,
            "namespace": new_namespace,
            "namespace_tables": sorted((source_namespace_digest or {}).keys()),
        }
    finally:
        connection.close()
