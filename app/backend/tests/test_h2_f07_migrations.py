from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

import pytest

from contract_gate import initialize_empty_contract
from migration_revisions import FUNCTIONAL_HEAD, REVISION_0024
from migrations_runner import current_migration_revision, downgrade_migrations, run_migrations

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


def test_0018_upgrades_to_0024_with_memory_commit_constraints(tmp_path: Path):
    database = tmp_path / "agent" / "workbench.db"
    data_dir = tmp_path / "agent"
    data_dir.mkdir()
    database_url = f"sqlite:///{database.as_posix()}"
    initialize_empty_contract(database_url, data_dir)
    run_migrations(database_url, "head")
    assert current_migration_revision(database_url) == FUNCTIONAL_HEAD == REVISION_0024

    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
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


def test_0024_downgrade_and_reupgrade_preserve_single_head(tmp_path: Path):
    database = tmp_path / "agent" / "workbench.db"
    data_dir = tmp_path / "agent"
    data_dir.mkdir()
    database_url = f"sqlite:///{database.as_posix()}"
    initialize_empty_contract(database_url, data_dir)
    run_migrations(database_url, "head")
    downgrade_migrations(database_url, "0021_h2_run_attempts")
    assert current_migration_revision(database_url) == "0021_h2_run_attempts"
    with sqlite3.connect(database) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "memory_commits" not in tables
    run_migrations(database_url, "head")
    assert current_migration_revision(database_url) == REVISION_0024
