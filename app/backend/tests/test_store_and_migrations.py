from __future__ import annotations

import sqlite3

from config import Settings
from db_models import RunRecord
from migrations_runner import downgrade_migrations, run_migrations
from store import WorkbenchStore


def test_migrations_are_repeatable_and_active_runs_are_interrupted(tmp_path):
    database_url = f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}"
    run_migrations(database_url)
    run_migrations(database_url)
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


def test_archive_migration_upgrades_and_downgrades(tmp_path):
    database = tmp_path / "archive.db"
    database_url = f"sqlite:///{database.as_posix()}"
    run_migrations(database_url)

    def columns(table: str) -> set[str]:
        with sqlite3.connect(database) as connection:
            return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}

    assert "archived_at" in columns("workspaces")
    assert "archived_at" in columns("conversations")

    downgrade_migrations(database_url, "0013_provider_model_capabilities")
    assert "archived_at" not in columns("workspaces")
    assert "archived_at" not in columns("conversations")

    run_migrations(database_url)
    assert "archived_at" in columns("workspaces")
    assert "archived_at" in columns("conversations")


def test_legacy_profile_cannot_change_while_run_is_active(tmp_path):
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}")
    store.create_all()
    legacy_profile, conversation = store.ensure_default("deepseek-chat", tmp_path)
    run, replay = store.create_run(conversation.id, "legacy-12345678", "hello")
    assert replay is False
    try:
        store.update_legacy_profile(legacy_profile.id, None, "new prompt")
    except Exception as exc:
        assert getattr(exc, "code", None) == "profile_busy"
    else:
        raise AssertionError("活动 Run 不应允许更新 Profile")
    store.set_run_status(run.id, "cancelled")
    updated = store.update_legacy_profile(legacy_profile.id, None, "new prompt")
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

    run_migrations(database_url)
    store = WorkbenchStore(database_url, tmp_path / "data-root")
    store.ensure_bootstrap("deepseek-chat", legacy_workspace)
    workspaces = store.list_workspaces()
    assert len(workspaces) == 1
    assert workspaces[0].root_path == str(legacy_workspace.resolve())
    legacy_profile = store.list_legacy_profiles()[0]
    assert legacy_profile.workspace_id == workspaces[0].id
    assert legacy_profile.kind == "default"
    assert legacy_profile.workspace == str(legacy_workspace.resolve())
    assert legacy_profile.agent_home == str((tmp_path / "data-root" / "agents" / legacy_profile.id).resolve())
    conversation = store.get_conversation("conversation-legacy")
    assert conversation.workspace_id == workspaces[0].id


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

    defaults = [legacy_profile for legacy_profile in store.list_legacy_profiles() if legacy_profile.kind == "default"]
    assert {legacy_profile.workspace_id for legacy_profile in defaults} == {first.id, second.id}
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

    run_migrations(database_url)
    store = WorkbenchStore(database_url, tmp_path / "data-root")
    legacy_profiles = store.list_legacy_profiles()
    assert [legacy_profile.kind for legacy_profile in legacy_profiles] == ["default", "expert"]
    assert {legacy_profile.workspace_id for legacy_profile in legacy_profiles} == {legacy_profiles[0].workspace_id}
