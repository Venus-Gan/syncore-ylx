from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy.engine import Connection

from contract_gate import ContractGateError, assert_precontract_schema, initialize_empty_contract
from migrations_runner import (
    ContractMigrationNotAuthorized,
    current_migration_revision,
    run_contract_migrations,
    run_migrations,
)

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
        connection.execute(
            "INSERT INTO workspace_retention_records "
            "(id, workspace_id, workspace_name, workspace_root, profile_id, agent_home, reason, detail, created_at) "
            "VALUES (?, 'workspace-1', '项目一', ?, ?, ?, 'agent_home_delete_failed', NULL, ?)",
            (
                f"retention-{profile_id}",
                str(workspace_root),
                profile_id,
                str(home),
                NOW,
            ),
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

    run_contract_migrations(database_url, data_dir=data_root)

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
        assert connection.execute(
            "SELECT runtime_id FROM workspace_retention_records WHERE id = 'retention-legacy-expert'"
        ).fetchone() == (expert_owner_id,)
        assert connection.execute(
            "SELECT runtime_id FROM workspace_retention_records WHERE id = 'retention-legacy-default'"
        ).fetchone() == ("legacy-default",)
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
        run_contract_migrations(database_url, data_dir=tmp_path / "data-root")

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
        run_contract_migrations(database_url, data_dir=tmp_path / "data-root")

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
        run_contract_migrations(database_url, data_dir=data_root)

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


def test_direct_alembic_head_is_blocked_by_env_before_0018_ddl(tmp_path):
    database, database_url = _database(tmp_path)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    ini = tmp_path / "alembic.ini"
    ini.write_text(
        "[alembic]\n"
        f"script_location = {Path(__file__).resolve().parents[1] / 'migrations'}\n"
        f"sqlalchemy.url = {database_url}\n",
        encoding="utf-8",
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ini), "upgrade", "head"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert completed.returncode != 0
    assert "h2_contract_not_authorized" in completed.stderr + completed.stdout
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0017_h2_rewrite_history_ownership",
        )
        assert "agent_profiles" in _tables(connection)

    with pytest.raises(ContractMigrationNotAuthorized):
        run_migrations(database_url, "head")


def test_contract_cli_apply_failure_is_stable_json(tmp_path):
    database, database_url = _database(tmp_path)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    repo_root = Path(__file__).resolve().parents[3]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(repo_root / "app" / "backend" / "src")
    env["PYTHONIOENCODING"] = "utf-8"
    completed = subprocess.run(
        [
            sys.executable,
            str(repo_root / "scripts" / "h2_contract_apply.py"),
            "--data-dir",
            str(tmp_path),
            "--apply",
            "--backup-dir",
            str(tmp_path / "missing-backup"),
            "--acceptance-report",
            str(tmp_path / "missing-acceptance.json"),
            "--recovery-report",
            str(tmp_path / "missing-recovery.json"),
        ],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert completed.returncode == 2
    payload = json.loads(completed.stdout)
    assert payload["status"] == "failed"
    assert payload["code"] == "h2_contract_backup_invalid"


def test_explicit_empty_initialization_allows_clean_0017_and_rejects_legacy_data(tmp_path):
    clean_root = tmp_path / "clean-data"
    clean_root.mkdir(mode=0o700)
    clean_url = f"sqlite:///{(clean_root / 'workbench.db').as_posix()}"
    run_migrations(clean_url, "0017_h2_rewrite_history_ownership")
    result = initialize_empty_contract(clean_url, clean_root)
    assert result["ddl_applied"] is True
    with sqlite3.connect(clean_root / "workbench.db") as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == ("0018_h2_contract_cleanup",)
        assert "agent_profiles" not in _tables(connection)

    legacy_dir = tmp_path / "legacy-empty-check"
    legacy_dir.mkdir()
    legacy_database, legacy_url = _database(legacy_dir)
    run_migrations(legacy_url, "0015_reasoning_level")
    with sqlite3.connect(legacy_database) as connection:
        _insert_base(connection, tmp_path / "legacy-empty-check" / "data-root")
    run_migrations(legacy_url, "0017_h2_rewrite_history_ownership")
    with pytest.raises(ContractGateError) as forbidden:
        initialize_empty_contract(legacy_url, legacy_database.parent)
    assert forbidden.value.code == "h2_contract_empty_initialize_forbidden"
    assert current_migration_revision(legacy_url) == "0017_h2_rewrite_history_ownership"
    with sqlite3.connect(legacy_database) as connection:
        assert "agent_profiles" in _tables(connection)


def test_empty_initialize_cli_can_create_a_brand_new_database(tmp_path):
    data_dir = tmp_path / "new-empty"
    repo_root = Path(__file__).resolve().parents[3]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(repo_root / "app" / "backend" / "src")
    env["PYTHONIOENCODING"] = "utf-8"
    completed = subprocess.run(
        [
            sys.executable,
            str(repo_root / "scripts" / "h2_contract_apply.py"),
            "--data-dir",
            str(data_dir),
            "--initialize-empty",
        ],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout
    payload = json.loads(completed.stdout)
    assert payload["status"] == "initialized"
    assert payload["revision_after"] == "0018_h2_contract_cleanup"
    with sqlite3.connect(data_dir / "workbench.db") as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == ("0018_h2_contract_cleanup",)

    again = subprocess.run(
        [
            sys.executable,
            str(repo_root / "scripts" / "h2_contract_apply.py"),
            "--data-dir",
            str(data_dir),
            "--initialize-empty",
        ],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert again.returncode == 0, again.stderr + again.stdout
    noop = json.loads(again.stdout)
    assert noop["status"] == "noop"
    assert noop["mode"] == "initialize_empty_noop"
    assert noop["ddl_applied"] is False


def test_old_0017_without_review_columns_is_backfilled_before_0018(tmp_path):
    database, database_url = _database(tmp_path)
    data_root = tmp_path / "data-root"
    run_migrations(database_url, "0015_reasoning_level")
    with sqlite3.connect(database) as connection:
        _insert_base(connection, data_root)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        connection.executescript(
            "DROP INDEX IF EXISTS ix_runs_scope;"
            "DROP INDEX IF EXISTS ix_experts_source_workspace_id;"
            "ALTER TABLE runs DROP COLUMN scope_id;"
            "ALTER TABLE runs DROP COLUMN scope_kind;"
            "ALTER TABLE experts DROP COLUMN working_root;"
            "ALTER TABLE experts DROP COLUMN source_workspace_id;"
        )
        connection.commit()
        assert "scope_kind" not in _columns(connection, "runs")
        assert "source_workspace_id" not in _columns(connection, "experts")

    run_contract_migrations(database_url, data_dir=data_root)

    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == ("0018_h2_contract_cleanup",)
        assert {"scope_kind", "scope_id"} <= _columns(connection, "runs")
        assert {"source_workspace_id", "working_root"} <= _columns(connection, "experts")
        assert (
            connection.execute("SELECT scope_kind, scope_id FROM runs WHERE id = 'run-legacy-expert'").fetchone()[0]
            == "expert"
        )
        assert connection.execute("SELECT source_workspace_id, working_root FROM experts").fetchone() == (
            "workspace-1",
            str((tmp_path / "user-workspace").resolve()),
        )


def _empty_initialization_rejects(tmp_path, name: str, statement: str) -> None:
    data_dir = tmp_path / name / "data"
    data_dir.mkdir(parents=True)
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        connection.executescript(statement)
        connection.commit()
    with pytest.raises(ContractGateError) as forbidden:
        initialize_empty_contract(database_url, data_dir)
    assert forbidden.value.code == "h2_contract_empty_initialize_forbidden"
    assert current_migration_revision(database_url) == "0017_h2_rewrite_history_ownership"


def test_empty_initialization_rejects_only_retention_row(tmp_path):
    _empty_initialization_rejects(
        tmp_path,
        "retention-only",
        "INSERT INTO workspace_retention_records "
        "(id, workspace_id, workspace_name, workspace_root, profile_id, agent_home, reason, created_at) "
        "VALUES ('ret-1', 'ws-1', '项目', '/tmp/project', 'legacy-default', '/tmp/home', "
        "'agent_home_delete_failed', '2026-12-09T00:00:00+00:00')",
    )


def test_empty_initialization_rejects_only_provider_rows(tmp_path):
    _empty_initialization_rejects(
        tmp_path,
        "provider-only",
        "INSERT INTO provider_accounts (id, name, protocol, base_url, created_at, updated_at) "
        "VALUES ('provider-1', '本地', 'openai', 'http://127.0.0.1:9/v1', "
        "'2026-12-09T00:00:00+00:00', '2026-12-09T00:00:00+00:00');"
        "INSERT INTO provider_models (provider_id, id, display_name) "
        "VALUES ('provider-1', 'model-1', 'Model 1')",
    )


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO a2ui_messages (id, conversation_id, run_id, surface_id, payload, created_at) "
        "VALUES ('a2ui-1', 'c-1', 'r-1', 'surface-1', '{}', '2026-12-09T00:00:00+00:00')",
        "INSERT INTO approvals (id, run_id, conversation_id, interrupt_id, action_hash, allowed_decisions, "
        "created_at, updated_at) VALUES ('approval-1', 'r-1', 'c-1', 'interrupt-1', 'hash', '[]', "
        "'2026-12-09T00:00:00+00:00', '2026-12-09T00:00:00+00:00')",
        "INSERT INTO run_events (run_id, seq, conversation_id, operation_id, type, payload, created_at) "
        "VALUES ('r-1', 1, 'c-1', 'op-1', 'run.started', '{}', '2026-12-09T00:00:00+00:00')",
    ],
    ids=["a2ui-only", "approval-only", "run-events-only"],
)
def test_empty_initialization_rejects_only_runtime_child_rows(tmp_path, statement):
    _empty_initialization_rejects(tmp_path, "runtime-child", statement)


def test_empty_initialization_on_0018_noops_only_when_still_empty(tmp_path):
    data_dir = tmp_path / "already-empty"
    data_dir.mkdir()
    database_url = f"sqlite:///{(data_dir / 'workbench.db').as_posix()}"
    initialize_empty_contract(database_url, data_dir)
    second = initialize_empty_contract(database_url, data_dir)
    assert second["mode"] == "initialize_empty_noop"
    assert second["ddl_applied"] is False

    with sqlite3.connect(data_dir / "workbench.db") as connection:
        connection.execute(
            "INSERT INTO provider_accounts (id, name, protocol, base_url, created_at, updated_at) "
            "VALUES ('provider-1', '本地', 'openai', 'http://127.0.0.1:9/v1', "
            "'2026-12-09T00:00:00+00:00', '2026-12-09T00:00:00+00:00')"
        )
        connection.commit()
    with pytest.raises(ContractGateError) as forbidden:
        initialize_empty_contract(database_url, data_dir)
    assert forbidden.value.code == "h2_contract_empty_initialize_forbidden"
    assert current_migration_revision(database_url) == "0018_h2_contract_cleanup"


def test_precontract_rejects_old_0017_missing_scope_columns(tmp_path):
    database, database_url = _database(tmp_path)
    data_root = tmp_path / "data-root"
    run_migrations(database_url, "0015_reasoning_level")
    with sqlite3.connect(database) as connection:
        _insert_base(connection, data_root)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        connection.executescript(
            "DROP INDEX IF EXISTS ix_runs_scope;"
            "ALTER TABLE runs DROP COLUMN scope_id;"
            "ALTER TABLE runs DROP COLUMN scope_kind;"
        )
        connection.commit()
    with pytest.raises(ContractGateError) as blocked:
        assert_precontract_schema(database_url)
    assert blocked.value.code == "h2_precontract_schema_legacy"
    assert "pre-contract E4" in str(blocked.value)
