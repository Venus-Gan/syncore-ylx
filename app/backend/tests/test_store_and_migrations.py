from __future__ import annotations

import sqlite3

from config import Settings
from db_models import RunRecord
from migrations_runner import downgrade_migrations, run_contract_migrations, run_migrations
from store import WorkbenchStore


def test_migrations_are_repeatable_and_active_runs_are_interrupted(tmp_path):
    database_url = f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}"
    run_contract_migrations(database_url)
    run_contract_migrations(database_url)
    run_migrations(database_url, "head")
    store = WorkbenchStore(database_url)
    legacy_profile, conversation = store.ensure_default("deepseek-chat", tmp_path)
    with store.sessions.begin() as session:
        run = RunRecord(
            conversation_id=conversation.id,
            operation_id="restart-12345678",
            status="running",
        )
        session.add(run)
        session.flush()
        run_id = run.id

    assert store.interrupt_active_runs() == 1
    recovered = store.get_run(run_id)
    assert recovered.status == "interrupted"
    assert store.interrupt_active_runs() == 0


def test_archive_migration_upgrades_and_downgrades_before_contract(tmp_path):
    database = tmp_path / "archive.db"
    database_url = f"sqlite:///{database.as_posix()}"
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")

    def columns(table: str) -> set[str]:
        with sqlite3.connect(database) as connection:
            return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}

    assert "archived_at" in columns("workspaces")
    assert "archived_at" in columns("conversations")

    downgrade_migrations(database_url, "0013_provider_model_capabilities")
    assert "archived_at" not in columns("workspaces")
    assert "archived_at" not in columns("conversations")

    run_contract_migrations(database_url)
    assert "archived_at" in columns("workspaces")
    assert "archived_at" in columns("conversations")


def test_workspace_runtime_config_cannot_change_while_run_is_active(tmp_path):
    store = WorkbenchStore(
        f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}",
        tmp_path / "data-root",
    )
    store.create_all()
    config, conversation = store.ensure_default("deepseek-chat", tmp_path / "workspace")
    run, replay = store.create_run(conversation.id, "legacy-12345678", "hello")
    assert replay is False
    try:
        store.update_workspace_runtime_config(
            config.workspace_id,
            prompt="new prompt",
            provider_id=None,
            provider_id_set=False,
            model=None,
            thinking=None,
            thinking_set=False,
            reasoning_level=None,
            reasoning_level_set=False,
            expected_revision=None,
        )
    except Exception as exc:
        assert getattr(exc, "code", None) == "runtime_config_busy"
    else:
        raise AssertionError("活动 Run 不应允许更新 Workspace 运行配置")
    store.set_run_status(run.id, "cancelled")
    updated = store.update_workspace_runtime_config(
        config.workspace_id,
        prompt="new prompt",
        provider_id=None,
        provider_id_set=False,
        model=None,
        thinking=None,
        thinking_set=False,
        reasoning_level=None,
        reasoning_level_set=False,
        expected_revision=None,
    )
    assert updated.prompt == "new prompt"


def test_legacy_0001_expert_is_backfilled_into_a_workspace(tmp_path):
    database = tmp_path / "legacy.db"
    database_url = f"sqlite:///{database.as_posix()}"
    run_migrations(database_url, "0001_initial")
    legacy_workspace = tmp_path / "legacy-workspace"
    legacy_workspace.mkdir()
    now = "2026-12-04T00:00:00+00:00"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO agent_profiles "
            "(id, name, model, prompt, workspace, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("legacy-legacy", "Syncore Studio", "deepseek-chat", "prompt", str(legacy_workspace), now, now),
        )
        connection.execute(
            "INSERT INTO conversations (id, profile_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            ("conversation-legacy", "legacy-legacy", "旧会话", now, now),
        )

    run_contract_migrations(database_url)
    store = WorkbenchStore(database_url, tmp_path / "data-root")
    store.ensure_bootstrap("deepseek-chat", legacy_workspace)
    workspaces = store.list_workspaces()
    assert len(workspaces) == 1
    assert workspaces[0].root_path == str(legacy_workspace.resolve())
    config = store.runtime_config_for_workspace(workspaces[0].id)
    assert config.workspace_id == workspaces[0].id
    assert config.runtime_home == str((tmp_path / "agents" / "legacy-legacy").resolve())
    conversation = store.get_conversation("conversation-legacy")
    assert conversation.workspace_id == workspaces[0].id
    with store.sessions() as session:
        tables = {
            str(row[0])
            for row in session.connection().exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    assert "agent_profiles" not in tables
    assert "legacy_profile_expert_map" not in tables


def test_default_data_root_is_user_home_and_can_be_overridden(tmp_path, monkeypatch):
    monkeypatch.delenv("SYNCORE_DATA_DIR", raising=False)
    default = Settings(_env_file=None)
    assert default.data_dir.name == ".syncore-ylx"
    assert default.data_dir.parent.name != "syncore-ylx"
    overridden = Settings(_env_file=None, data_dir=tmp_path / "custom")
    assert overridden.data_dir == tmp_path / "custom"


def test_each_workspace_has_one_default_expert_and_derived_conversations(tmp_path):
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}", tmp_path / "data-root")
    store.create_all()
    first = store.ensure_workspace(tmp_path / "one", "项目一")
    second = store.ensure_workspace(tmp_path / "two", "项目二")
    store.ensure_bootstrap("deepseek-chat", tmp_path / "two", "项目二")
    store.ensure_bootstrap("deepseek-chat", tmp_path / "two", "项目二")

    defaults = [store.runtime_config_for_workspace(first.id), store.runtime_config_for_workspace(second.id)]
    assert {config.workspace_id for config in defaults} == {first.id, second.id}
    assert len(defaults) == 2

    implicit = store.create_conversation(None, "当前 Workspace")
    explicit = store.create_conversation(first.id, "项目一会话")
    assert implicit.workspace_id == second.id
    assert explicit.workspace_id == first.id


def test_legacy_multiple_experts_keep_one_default_per_workspace(tmp_path):
    database = tmp_path / "legacy-many.db"
    database_url = f"sqlite:///{database.as_posix()}"
    run_migrations(database_url, "0001_initial")
    workspace = tmp_path / "shared-workspace"
    workspace.mkdir()
    now = "2026-12-04T00:00:00+00:00"
    with sqlite3.connect(database) as connection:
        for profile_id, name in (("legacy-a", "Syncore Studio"), ("legacy-b", "另一个专家")):
            connection.execute(
                "INSERT INTO agent_profiles "
                "(id, name, model, prompt, workspace, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (profile_id, name, "deepseek-chat", "prompt", str(workspace), now, now),
            )

    run_contract_migrations(database_url)
    store = WorkbenchStore(database_url, tmp_path / "data-root")
    workspaces = store.list_workspaces()
    assert len(workspaces) == 1
    configs = [store.runtime_config_for_workspace(workspaces[0].id)]
    experts = store.list_experts()
    assert len(configs) == 1
    assert len(experts) == 1
    assert experts[0].source_workspace_id == workspaces[0].id
    assert experts[0].working_root == workspaces[0].root_path
