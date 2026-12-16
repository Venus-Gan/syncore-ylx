from __future__ import annotations

import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect

from contract_gate import initialize_empty_contract
from migration_revisions import (
    FUNCTIONAL_HEAD,
    REVISION_0021,
    REVISION_0022,
    REVISION_0024,
    REVISION_0025,
    REVISION_0026,
    REVISION_0027,
    REVISION_0028,
    REVISION_0029,
    REVISION_0030,
    REVISION_0031,
    REVISION_0032,
    REVISION_0033,
    REVISION_0034,
    REVISION_0035,
    REVISION_0036,
    REVISION_0037,
    revision_includes_memory_commits,
    revision_includes_participants,
    revision_rank,
)
from migrations_runner import current_migration_revision, downgrade_migrations, run_migrations
from store import WorkbenchStore

NOW = "2026-12-10T00:00:00+00:00"


def _insert_commit(connection: sqlite3.Connection, commit_id: str, **overrides) -> None:
    content = overrides.pop("content", f"记忆 {commit_id}")
    row = {
        "id": commit_id,
        "owner_kind": "workspace",
        "owner_id": "ws-1",
        "source_conversation_id": "conv-1",
        "source_run_id": "run-1",
        "source_attempt_id": "attempt-1",
        "actor_kind": "user",
        "actor_id": "local-user",
        "content": content,
        "content_hash": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        "revision": 1,
        "review_status": "pending",
        "created_at": NOW,
    }
    row.update(overrides)
    columns = ", ".join(row)
    placeholders = ", ".join("?" for _ in row)
    connection.execute(
        f"INSERT INTO memory_commits ({columns}) VALUES ({placeholders})",
        tuple(row.values()),
    )


def _migration_script() -> ScriptDirectory:
    root = Path(__file__).resolve().parents[1]
    config = Config()
    config.set_main_option("script_location", str(root / "migrations"))
    return ScriptDirectory.from_config(config)


def test_migration_graph_has_single_0025_merge_head_and_no_0023():
    script = _migration_script()
    assert script.get_heads() == [REVISION_0037]
    assert script.get_revision(REVISION_0037).down_revision == REVISION_0036
    assert script.get_revision(REVISION_0036).down_revision == REVISION_0035
    assert script.get_revision(REVISION_0034).down_revision == REVISION_0033
    assert script.get_revision(REVISION_0033).down_revision == REVISION_0032
    assert script.get_revision(REVISION_0031).down_revision == REVISION_0030
    assert script.get_revision(REVISION_0030).down_revision == REVISION_0029
    assert script.get_revision(REVISION_0029).down_revision == REVISION_0028
    assert script.get_revision(REVISION_0024).down_revision == REVISION_0021
    assert script.get_revision(REVISION_0022).down_revision == REVISION_0021
    assert script.get_revision(REVISION_0025).down_revision == (REVISION_0022, REVISION_0024)
    revisions = {revision.revision for revision in script.walk_revisions()}
    assert REVISION_0021 in revisions
    assert REVISION_0022 in revisions
    assert REVISION_0024 in revisions
    assert REVISION_0025 in revisions
    assert not any(revision.startswith("0023") for revision in revisions)
    assert revision_rank(REVISION_0021) < revision_rank(REVISION_0022)
    assert revision_rank(REVISION_0022) < revision_rank(REVISION_0024) < revision_rank(REVISION_0025)
    assert (
        revision_rank(REVISION_0025)
        < revision_rank(REVISION_0026)
        < revision_rank(REVISION_0027)
        < revision_rank(REVISION_0028)
        < revision_rank(REVISION_0029)
        < revision_rank(REVISION_0030)
        < revision_rank(REVISION_0031)
    )
    assert revision_includes_participants(REVISION_0022) is True
    assert revision_includes_memory_commits(REVISION_0022) is False
    assert revision_includes_participants(REVISION_0024) is False
    assert revision_includes_memory_commits(REVISION_0024) is True
    assert revision_includes_participants(REVISION_0025) is True
    assert revision_includes_memory_commits(REVISION_0025) is True


def test_memory_commit_indexes_match_create_all_and_migration(tmp_path: Path):
    expected = {
        "ix_memory_commits_copied_from_id",
        "ix_memory_commits_owner_created",
        "ix_memory_commits_owner_review",
        "ix_memory_commits_source_attempt_id",
        "ix_memory_commits_source_conversation_id",
        "ix_memory_commits_source_run_id",
        "ix_memory_commits_supersedes_id",
        "uq_memory_commits_copy_target",
        "uq_memory_commits_idempotency",
    }

    orm_dir = tmp_path / "orm"
    orm_dir.mkdir()
    orm_store = WorkbenchStore(f"sqlite:///{(orm_dir / 'workbench.db').as_posix()}")
    orm_store.create_all()
    try:
        orm_indexes = {index["name"] for index in inspect(orm_store.engine).get_indexes("memory_commits")}
    finally:
        orm_store.engine.dispose()

    migration_dir = tmp_path / "migration"
    migration_dir.mkdir()
    database_url = f"sqlite:///{(migration_dir / 'workbench.db').as_posix()}"
    initialize_empty_contract(database_url, migration_dir)
    run_migrations(database_url, "head")
    engine = create_engine(database_url)
    try:
        migrated_indexes = {index["name"] for index in inspect(engine).get_indexes("memory_commits")}
    finally:
        engine.dispose()

    assert orm_indexes == expected
    assert migrated_indexes == expected


def test_0018_upgrades_to_0025_with_memory_commit_and_participant_constraints(tmp_path: Path):
    database = tmp_path / "agent" / "workbench.db"
    data_dir = tmp_path / "agent"
    data_dir.mkdir()
    database_url = f"sqlite:///{database.as_posix()}"
    initialize_empty_contract(database_url, data_dir)
    run_migrations(database_url, "head")
    assert current_migration_revision(database_url) == FUNCTIONAL_HEAD == REVISION_0037

    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"memory_commits", "conversation_participants"} <= tables
        assert "next_composition" in {row[1] for row in connection.execute("PRAGMA table_info(conversations)")}
        columns = {row[1] for row in connection.execute("PRAGMA table_info(memory_commits)")}
        assert {
            "owner_kind",
            "owner_id",
            "source_conversation_id",
            "source_run_id",
            "source_attempt_id",
            "actor_kind",
            "actor_id",
            "content",
            "content_hash",
            "revision",
            "review_status",
            "created_at",
            "supersedes_id",
            "revoked_at",
            "deleted_at",
        } <= columns

        with pytest.raises(sqlite3.IntegrityError):
            _insert_commit(connection, "bad-owner", owner_kind="workspace_expert")
        with pytest.raises(sqlite3.IntegrityError):
            _insert_commit(connection, "bad-actor", actor_kind="system")
        with pytest.raises(sqlite3.IntegrityError):
            _insert_commit(connection, "bad-review", review_status="unknown")
        with pytest.raises(sqlite3.IntegrityError):
            _insert_commit(connection, "bad-revision", revision=0)

        _insert_commit(connection, "commit-1", idempotency_key="idem-1")
        with pytest.raises(sqlite3.IntegrityError):
            _insert_commit(connection, "commit-2", revision=1)
        with pytest.raises(sqlite3.IntegrityError):
            _insert_commit(connection, "commit-3", revision=2, idempotency_key="idem-1")

        # 软删除保留来源链，并允许同一来源重新复制到该 owner。
        _insert_commit(
            connection,
            "copy-1",
            revision=2,
            copied_from_id="commit-1",
            deleted_at=NOW,
        )
        _insert_commit(
            connection,
            "copy-2",
            revision=3,
            copied_from_id="commit-1",
        )
        connection.commit()


def _database(tmp_path: Path, name: str) -> tuple[str, Path]:
    directory = tmp_path / name
    directory.mkdir()
    database = directory / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    initialize_empty_contract(database_url, directory)
    return database_url, database


def test_old_0024_schema_backfills_participants_and_next_composition_at_0025(tmp_path: Path):
    database_url, database = _database(tmp_path, "old-0024")
    run_migrations(database_url, REVISION_0024)
    assert current_migration_revision(database_url) == REVISION_0024
    with sqlite3.connect(database) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        conversation_columns = {row[1] for row in connection.execute("PRAGMA table_info(conversations)")}
    assert "memory_commits" in tables
    assert "conversation_participants" not in tables
    assert "next_composition" not in conversation_columns

    run_migrations(database_url, "head")
    assert current_migration_revision(database_url) == REVISION_0037
    with sqlite3.connect(database) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        conversation_columns = {row[1] for row in connection.execute("PRAGMA table_info(conversations)")}
    assert {"memory_commits", "conversation_participants"} <= tables
    assert "next_composition" in conversation_columns
    assert _migration_script().get_heads() == [REVISION_0037]


def test_0021_to_0022_to_0025_then_head_contains_both_branches(tmp_path: Path):
    database_url, database = _database(tmp_path, "old-0022")
    run_migrations(database_url, REVISION_0022)
    assert current_migration_revision(database_url) == REVISION_0022
    with sqlite3.connect(database) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "conversation_participants" in tables
    assert "memory_commits" not in tables

    run_migrations(database_url, "head")
    assert current_migration_revision(database_url) == REVISION_0037
    with sqlite3.connect(database) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"memory_commits", "conversation_participants"} <= tables
    assert _migration_script().get_heads() == [REVISION_0037]


def test_0025_downgrade_to_0024_leaves_both_branch_heads_and_remerges(tmp_path: Path):
    database_url, database = _database(tmp_path, "downgrade")
    run_migrations(database_url, "head")
    downgrade_migrations(database_url, REVISION_0024)
    # merge revision 无自有 DDL；Alembic 降级到父分支后同时保留 0022/0024
    # 两个版本行。两者都仍需存在，重新升级到 0025 才会恢复单 head。
    with sqlite3.connect(database) as connection:
        versions = {row[0] for row in connection.execute("SELECT version_num FROM alembic_version")}
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert versions == {REVISION_0022, REVISION_0024}
    assert {"memory_commits", "conversation_participants"} <= tables
    run_migrations(database_url, "head")
    assert current_migration_revision(database_url) == REVISION_0037
    with sqlite3.connect(database) as connection:
        versions = {row[0] for row in connection.execute("SELECT version_num FROM alembic_version")}
    assert versions == {REVISION_0037}
    assert _migration_script().get_heads() == [REVISION_0037]


def test_0031_backfills_old_snapshots_and_downgrade_requires_review(tmp_path: Path):
    database_url, database = _database(tmp_path, "toolchain-0031")
    run_migrations(database_url, REVISION_0030)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
            "VALUES ('workspace-0031', 'W', ?, 'user', ?, ?, ?)",
            ((tmp_path / "workspace-0031").as_posix(), NOW, NOW, NOW),
        )
        connection.execute(
            "INSERT INTO conversations (id, workspace_id, expert_owner_id, title, title_source, provider_id, "
            "model, thinking, reasoning_level, archived_at, created_at, updated_at) "
            "VALUES ('conversation-0031', 'workspace-0031', NULL, 'C', 'manual', NULL, NULL, NULL, NULL, NULL, ?, ?)",
            (NOW, NOW),
        )
        connection.execute(
            "INSERT INTO runs (id, conversation_id, operation_id, status, seq, created_at, updated_at) "
            "VALUES ('run-0031', 'conversation-0031', 'operation-0031', 'failed', 0, ?, ?)",
            (NOW, NOW),
        )
        connection.execute(
            "INSERT INTO execution_snapshots (id, run_id, scope_kind, scope_id, runtime_id, model, created_at) "
            "VALUES ('snapshot-0031', 'run-0031', 'workspace', 'workspace-0031', 'runtime-0031', 'model-0031', ?)",
            (NOW,),
        )
        connection.commit()
        columns = {row[1] for row in connection.execute("PRAGMA table_info(execution_snapshots)")}
        assert "toolchain" not in columns
        assert "toolchain_manifest_hash" not in columns

    run_migrations(database_url, REVISION_0031)
    with sqlite3.connect(database) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(execution_snapshots)")}
        assert {"toolchain", "toolchain_manifest_hash"} <= columns
        row = connection.execute(
            "SELECT toolchain, toolchain_manifest_hash FROM execution_snapshots WHERE id='snapshot-0031'"
        ).fetchone()
        assert row == (None, "")
        connection.execute("UPDATE execution_snapshots SET toolchain='{}' WHERE id='snapshot-0031'")
        connection.commit()

    with pytest.raises(RuntimeError, match="0031_downgrade_requires_review"):
        downgrade_migrations(database_url, REVISION_0030)


def test_0031_partial_ddl_recovery_backup_and_repeated_upgrade(tmp_path: Path):
    from sqlalchemy.exc import OperationalError

    from backup import backup_host_database, restore_backup, verify_backup

    database_url, database = _database(tmp_path, "toolchain-0031-recovery")
    run_migrations(database_url, REVISION_0030)
    store = WorkbenchStore(database_url, tmp_path)
    try:
        store.ensure_default("model", tmp_path / "workspace")
        conversation = store.list_conversations()[0]
        owner = conversation.id
    finally:
        store.engine.dispose()

    backup = backup_host_database(database, tmp_path / "backups")
    verify_backup(backup.backup_dir)
    # 模拟 0031 第一条 ADD COLUMN 已生效、alembic_version 仍停在 0030 的失败库。
    with sqlite3.connect(database) as connection:
        connection.execute("ALTER TABLE execution_snapshots ADD COLUMN toolchain JSON")
        connection.commit()
    with pytest.raises(OperationalError, match="duplicate column name"):
        run_migrations(database_url, "head")

    recovered = restore_backup(backup.backup_dir, target_dir=tmp_path / "recovered")
    assert recovered.integrity_check == "ok" and recovered.foreign_key_violations == 0
    copy_url = f"sqlite:///{recovered.database_path.as_posix()}"
    assert current_migration_revision(copy_url) == REVISION_0030
    legacy_config_hash = "d" * 64
    with sqlite3.connect(recovered.database_path) as connection:
        connection.execute(
            "INSERT INTO runs (id, conversation_id, operation_id, status, seq, created_at, updated_at) "
            "VALUES ('run-0031-recovery', ?, 'operation-0031-recovery', 'failed', 0, ?, ?)",
            (owner, NOW, NOW),
        )
        connection.execute(
            "INSERT INTO execution_snapshots "
            "(id, run_id, scope_kind, scope_id, runtime_id, model, config_hash, created_at) "
            "VALUES ('snapshot-0031-recovery', 'run-0031-recovery', 'workspace', ?, "
            "'runtime-0031-recovery', 'model-0031-recovery', ?, ?)",
            (conversation.workspace_id, legacy_config_hash, NOW),
        )
        connection.commit()
        assert connection.execute(
            "SELECT config_hash FROM execution_snapshots WHERE id='snapshot-0031-recovery'"
        ).fetchone() == (legacy_config_hash,)
    for _ in range(2):
        run_migrations(copy_url, "head")
        assert current_migration_revision(copy_url) == REVISION_0037
        with sqlite3.connect(recovered.database_path) as connection:
            assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert not connection.execute("PRAGMA foreign_key_check").fetchall()
            row = connection.execute(
                "SELECT toolchain, toolchain_manifest_hash, config_hash "
                "FROM execution_snapshots WHERE id='snapshot-0031-recovery'"
            ).fetchone()
            assert row == (None, "", legacy_config_hash)
    assert current_migration_revision(database_url) == REVISION_0030


def test_0033_nullable_metadata_repeat_upgrade_partial_ddl_restore_and_downgrade_guard(tmp_path: Path):
    import sqlite3

    from sqlalchemy.exc import OperationalError

    from backup import backup_host_database, restore_backup, verify_backup

    database_url, database = _database(tmp_path, "change-set-0033")
    run_migrations(database_url, REVISION_0032)
    store = WorkbenchStore(database_url, tmp_path)
    try:
        store.ensure_default("model", tmp_path / "workspace-0033")
        conversation = store.list_conversations()[0]
        run, _ = store.create_run(conversation.id, "operation-0033-12345678", "legacy")
        workspace_id, run_id = conversation.workspace_id, run.id
    finally:
        store.engine.dispose()
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO artifacts (id, workspace_id, run_id, name, root_kind, relative_path, "
            "content_type, size, created_at) VALUES ('legacy-0033', ?, ?, "
            "'legacy', 'workspace', 'legacy.txt', 'text/plain', 4, ?)",
            (workspace_id, run_id, NOW),
        )
        connection.commit()
        columns = {row[1] for row in connection.execute("PRAGMA table_info(artifacts)")}
        assert "change_set_metadata" not in columns

    backup = backup_host_database(database, tmp_path / "backups-0033")
    verify_backup(backup.backup_dir)
    with sqlite3.connect(database) as connection:
        connection.execute("ALTER TABLE artifacts ADD COLUMN change_set_metadata JSON")
        connection.commit()
    with pytest.raises(OperationalError, match="duplicate column name"):
        run_migrations(database_url, "head")

    recovered = restore_backup(backup.backup_dir, target_dir=tmp_path / "recovered-0033")
    copy_url = f"sqlite:///{recovered.database_path.as_posix()}"
    for _ in range(2):
        run_migrations(copy_url, "head")
        assert current_migration_revision(copy_url) == REVISION_0037
        with sqlite3.connect(recovered.database_path) as connection:
            assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert not connection.execute("PRAGMA foreign_key_check").fetchall()
            columns = {row[1] for row in connection.execute("PRAGMA table_info(artifacts)")}
            assert "change_set_metadata" in columns
            assert connection.execute(
                "SELECT change_set_metadata FROM artifacts WHERE id='legacy-0033'"
            ).fetchone() == (None,)

    with sqlite3.connect(recovered.database_path) as connection:
        connection.execute(
            "INSERT INTO artifacts (id, workspace_id, run_id, name, root_kind, relative_path, "
            "content_type, size, change_set_metadata, created_at) VALUES "
            "('patch-0033', ?, ?, 'change_set.patch', 'change_set_patch', '', "
            "'text/x-diff', 0, '{}', ?)",
            (workspace_id, run_id, NOW),
        )
        connection.commit()
    with pytest.raises(RuntimeError, match="0033_downgrade_requires_review"):
        downgrade_migrations(copy_url, REVISION_0032)


def test_0037_partial_ddl_recovery_preserves_existing_runs(tmp_path: Path):
    from sqlalchemy.exc import OperationalError

    from backup import backup_host_database, restore_backup, verify_backup

    url, database = _database(tmp_path, "queue-recovery")
    run_migrations(url, REVISION_0036)
    store = WorkbenchStore(url, tmp_path)
    try:
        _, conversation = store.ensure_default("model", tmp_path / "workspace")
        run, _ = store.create_run(conversation.id, "before-queue", "original")
    finally:
        store.engine.dispose()
    backup = backup_host_database(database, tmp_path / "backups")
    verify_backup(backup.backup_dir)
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("CREATE TABLE queued_inputs (id TEXT PRIMARY KEY)")
    with pytest.raises(OperationalError, match="already exists"):
        run_migrations(url, REVISION_0037)
    assert current_migration_revision(url) == REVISION_0036
    restored = restore_backup(backup.backup_dir, target_dir=tmp_path / "recovered")
    assert restored.interrupted_runs == 1  # 恢复副本先结算活动 Run，0037 不得重启它。
    copy_url = f"sqlite:///{restored.database_path.as_posix()}"
    run_migrations(copy_url, REVISION_0037)
    assert current_migration_revision(copy_url) == REVISION_0037
    with closing(sqlite3.connect(restored.database_path)) as db:
        assert db.execute("SELECT id, status FROM runs").fetchall() == [(run.id, "interrupted")]
        assert db.execute("SELECT count(*) FROM queued_inputs").fetchone() == (0,)
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
