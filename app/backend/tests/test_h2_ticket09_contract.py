from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy.engine import Connection

from migrations_runner import run_migrations

NOW = "2026-12-09T00:00:00+00:00"


def _database(tmp_path: Path) -> tuple[Path, str]:
    path = tmp_path / "workbench.db"
    return path, f"sqlite:///{path.as_posix()}"


def _insert_base(connection: sqlite3.Connection, data_root: Path) -> None:
    workspace_root = data_root.parent / "user-workspace"
    workspace_root.mkdir()
    default_home = data_root / "agents" / "legacy-default"
    expert_home = data_root / "agents" / "legacy-expert"
    default_home.mkdir(parents=True)
    expert_home.mkdir(parents=True)
    connection.execute(
        "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
        "VALUES ('workspace-1', '项目一', ?, 'user', ?, ?, ?)",
        (str(workspace_root), NOW, NOW, NOW),
    )
    for profile_id, kind, home in (
        ("legacy-default", "default", default_home),
        ("legacy-expert", "expert", expert_home),
    ):
        connection.execute(
            "INSERT INTO agent_profiles "
            "(id, workspace_id, kind, name, model, prompt, agent_home, created_at, updated_at, "
            "provider_id, thinking, runtime_revision, reasoning_level) "
            "VALUES (?, 'workspace-1', ?, ?, 'deepseek-chat', ?, ?, ?, ?, 'provider-1', 1, 4, 'high')",
            (profile_id, kind, f"名称-{profile_id}", f"提示词-{profile_id}", str(home), NOW, NOW),
        )
    for conversation_id, profile_id in (
        ("conversation-default", "legacy-default"),
        ("conversation-expert", "legacy-expert"),
    ):
        connection.execute(
            "INSERT INTO conversations (id, profile_id, title, created_at, updated_at, title_source, archived_at) "
            "VALUES (?, ?, ?, ?, ?, 'auto', NULL)",
            (conversation_id, profile_id, f"会话-{conversation_id}", NOW, NOW),
        )
        connection.execute(
            "INSERT INTO messages (id, conversation_id, run_id, role, content, status, created_at) "
            "VALUES (?, ?, NULL, 'user', '历史消息', 'completed', ?)",
            (f"message-{profile_id}", conversation_id, NOW),
        )
        connection.execute(
            "INSERT INTO runs "
            "(id, conversation_id, operation_id, status, seq, created_at, updated_at, workspace_id, runtime_id, "
            "provider_id, model, thinking, runtime_revision, config_hash, reasoning_level) "
            "VALUES (?, ?, ?, 'succeeded', 1, ?, ?, NULL, ?, NULL, NULL, NULL, 1, '', NULL)",
            (f"run-{profile_id}", conversation_id, f"operation-{profile_id}", NOW, NOW, profile_id),
        )
        connection.execute(
            "INSERT INTO artifacts "
            "(id, profile_id, run_id, name, relative_path, content_type, size, created_at, root_kind, content_hash) "
            "VALUES (?, ?, ?, '报告', 'report.txt', 'text/plain', 5, ?, 'agent_home', NULL)",
            (f"artifact-{profile_id}", profile_id, f"run-{profile_id}", NOW),
        )


def _tables(connection: sqlite3.Connection) -> set[str]:
    return {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in connection.execute(f"PRAGMA table_info({table})")}


def test_post_09_contract_removes_legacy_schema_and_preserves_owned_history(tmp_path):
    database, database_url = _database(tmp_path)
    data_root = tmp_path / "data-root"
    run_migrations(database_url, "0015_reasoning_level")
    with sqlite3.connect(database) as connection:
        _insert_base(connection, data_root)

    run_migrations(database_url)

    with sqlite3.connect(database) as connection:
        tables = _tables(connection)
        assert "agent_profiles" not in tables
        assert "legacy_profile_expert_map" not in tables
        assert "profile_id" not in _columns(connection, "conversations")
        assert "profile_id" not in _columns(connection, "artifacts")
        assert "legacy_profile_id" not in _columns(connection, "workspace_runtime_configs")
        assert "legacy_agent_home" not in _columns(connection, "workspace_runtime_configs")
        assert "profile_id" not in _columns(connection, "workspace_retention_records")
        assert "runtime_id" in _columns(connection, "workspace_retention_records")
        assert {"source_workspace_id", "working_root"}.issubset(_columns(connection, "experts"))

        workspace_root = (tmp_path / "user-workspace").resolve()
        expert = connection.execute("SELECT source_workspace_id, working_root FROM experts").fetchone()
        assert expert == ("workspace-1", str(workspace_root))

        assert connection.execute(
            "SELECT workspace_id, expert_owner_id FROM conversations WHERE id = 'conversation-default'"
        ).fetchone() == ("workspace-1", None)
        expert_owner_id = connection.execute(
            "SELECT expert_owner_id FROM conversations WHERE id = 'conversation-expert'"
        ).fetchone()[0]
        assert expert_owner_id is not None
        assert connection.execute(
            "SELECT COUNT(*) FROM conversations WHERE (workspace_id IS NULL) = (expert_owner_id IS NULL)"
        ).fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM messages").fetchone() == (2,)
        assert connection.execute("SELECT COUNT(*) FROM runs").fetchone() == (2,)
        assert connection.execute("SELECT COUNT(*) FROM artifacts").fetchone() == (2,)
        assert connection.execute(
            "SELECT COUNT(*) FROM runs WHERE conversation_id = 'conversation-expert' AND runtime_id = ?",
            (expert_owner_id,),
        ).fetchone() == (1,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_missing_legacy_mapping_aborts_0018_without_dropping_any_schema(tmp_path):
    database, database_url = _database(tmp_path)
    run_migrations(database_url, "0015_reasoning_level")
    with sqlite3.connect(database) as connection:
        _insert_base(connection, tmp_path / "data-root")
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        connection.execute("DELETE FROM legacy_profile_expert_map")
        connection.commit()

    with pytest.raises(RuntimeError, match="h2_contract_validation_failed"):
        run_migrations(database_url)

    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0017_h2_rewrite_history_ownership",
        )
        tables = _tables(connection)
        assert {"agent_profiles", "legacy_profile_expert_map"} <= tables
        assert "profile_id" in _columns(connection, "conversations")
        assert "legacy_profile_id" in _columns(connection, "workspace_runtime_configs")


def test_active_run_aborts_0018_before_contract_ddl(tmp_path):
    database, database_url = _database(tmp_path)
    run_migrations(database_url, "0015_reasoning_level")
    with sqlite3.connect(database) as connection:
        _insert_base(connection, tmp_path / "data-root")
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE runs SET status = 'running' WHERE id = 'run-legacy-default'")
        connection.commit()

    with pytest.raises(RuntimeError, match="h2_contract_validation_failed"):
        run_migrations(database_url)

    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0017_h2_rewrite_history_ownership",
        )
        assert "agent_profiles" in _tables(connection)
        assert "profile_id" in _columns(connection, "artifacts")


def test_0018_midway_failure_after_table_rebuilds_rolls_back_everything(tmp_path, monkeypatch):
    database, database_url = _database(tmp_path)
    data_root = tmp_path / "data-root"
    run_migrations(database_url, "0015_reasoning_level")
    with sqlite3.connect(database) as connection:
        _insert_base(connection, data_root)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        mapping_count = connection.execute("SELECT COUNT(*) FROM legacy_profile_expert_map").fetchone()[0]

    original = Connection.exec_driver_sql

    def fail_on_old_table_drop(self, statement, *args, **kwargs):
        if "DROP TABLE agent_profiles" in str(statement):
            raise RuntimeError("injected_0018_failure")
        return original(self, statement, *args, **kwargs)

    monkeypatch.setattr(Connection, "exec_driver_sql", fail_on_old_table_drop)
    with pytest.raises(RuntimeError, match="injected_0018_failure"):
        run_migrations(database_url)

    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0017_h2_rewrite_history_ownership",
        )
        tables = _tables(connection)
        assert {"agent_profiles", "legacy_profile_expert_map"} <= tables
        assert "conversations_new" not in tables
        assert "artifacts_new" not in tables
        assert "workspace_runtime_configs_new" not in tables
        assert "profile_id" in _columns(connection, "conversations")
        assert "profile_id" in _columns(connection, "artifacts")
        assert {"legacy_profile_id", "legacy_agent_home"} <= _columns(connection, "workspace_runtime_configs")
        assert "runtime_id" not in _columns(connection, "workspace_retention_records")
        assert connection.execute("SELECT COUNT(*) FROM legacy_profile_expert_map").fetchone()[0] == mapping_count
    assert (data_root / "agents" / "legacy-default").is_dir()
    assert (data_root / "agents" / "legacy-expert").is_dir()
