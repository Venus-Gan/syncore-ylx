from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from conftest import authorized_client
from fastapi.testclient import TestClient

from config import Settings
from contract_gate import ContractGateError, initialize_empty_contract
from main import create_app
from migration_revisions import CONTRACT_REVISION, FUNCTIONAL_HEAD, PRECONTRACT_REVISION
from migrations_runner import ContractMigrationNotAuthorized, current_migration_revision, run_migrations

NOW = "2026-12-10T00:00:00+00:00"


def _database(tmp_path: Path) -> tuple[Path, str, Path]:
    data_dir = tmp_path / "agent"
    data_dir.mkdir()
    database = data_dir / "workbench.db"
    return database, f"sqlite:///{database.as_posix()}", data_dir


def _settings(tmp_path: Path, data_dir: Path) -> Settings:
    return Settings(
        data_dir=data_dir,
        workspace_dir=tmp_path / "workspace",
        runtime="fake",
        stream_delay=0.001,
        event_buffer_size=256,
        secret_store="file",
    )


def _seed_0018_rows(database: Path) -> None:
    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(
            "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
            "VALUES ('workspace-1', '升级前工作区', ?, 'user', ?, ?, ?)",
            ((database.parent.parent / "workspace").resolve().as_posix(), NOW, NOW, NOW),
        )
        connection.execute(
            "INSERT INTO experts "
            "(id, kind, name, description, prompt, provider_id, model, thinking, reasoning_level, "
            "runtime_revision, agent_home, source_workspace_id, working_root, archived_at, created_at, updated_at) "
            "VALUES ('expert-before-0019', 'custom', '升级前专家', '保留描述', '保留提示词', NULL, "
            "'deepseek-chat', NULL, NULL, 3, ?, 'workspace-1', ?, NULL, ?, ?)",
            (
                (database.parent / "experts" / "expert-before-0019").as_posix(),
                (database.parent.parent / "workspace").resolve().as_posix(),
                NOW,
                NOW,
            ),
        )
        connection.execute(
            "INSERT INTO conversations "
            "(id, workspace_id, expert_owner_id, title, title_source, provider_id, model, thinking, "
            "reasoning_level, archived_at, created_at, updated_at) "
            "VALUES ('conversation-before-0019', NULL, 'expert-before-0019', '升级前直属会话', 'manual', "
            "NULL, NULL, NULL, NULL, NULL, ?, ?)",
            (NOW, NOW),
        )
        connection.commit()


def test_normal_startup_upgrades_contracted_0018_database_to_functional_head(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    initialize_empty_contract(database_url, data_dir)
    _seed_0018_rows(database)
    assert current_migration_revision(database_url) == CONTRACT_REVISION

    app = create_app(_settings(tmp_path, data_dir))
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap")
        assert bootstrap.status_code == 200, bootstrap.text
        experts = client.get("/api/workbench/experts")
        assert experts.status_code == 200, experts.text
        assert [item["id"] for item in experts.json()] == ["expert-before-0019"]
        assert experts.json()[0]["runtime_revision"] == 3
        direct = client.get("/api/workbench/conversations?expert_owner_id=expert-before-0019")
        assert direct.status_code == 200, direct.text
        assert [item["id"] for item in direct.json()] == ["conversation-before-0019"]

    assert current_migration_revision(database_url) == FUNCTIONAL_HEAD


def test_0017_database_stays_behind_contract_gate_on_normal_startup(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    run_migrations(database_url, PRECONTRACT_REVISION)
    app = create_app(_settings(tmp_path, data_dir))

    with pytest.raises(ContractGateError) as raised, TestClient(app):
        pass
    assert raised.value.code == "h2_contract_approval_required"
    assert current_migration_revision(database_url) == PRECONTRACT_REVISION


def test_run_migrations_head_from_0017_requires_contract_but_0018_can_advance(tmp_path):
    _, database_url, data_dir = _database(tmp_path)
    run_migrations(database_url, PRECONTRACT_REVISION)
    with pytest.raises(ContractMigrationNotAuthorized):
        run_migrations(database_url, "head")

    initialize_contract = initialize_empty_contract(database_url, data_dir)
    assert initialize_contract["revision_after"] == CONTRACT_REVISION
    run_migrations(database_url, "head")
    assert current_migration_revision(database_url) == FUNCTIONAL_HEAD


def test_0019_adds_expert_checks_and_direct_conversation_index(tmp_path):
    database, database_url, data_dir = _database(tmp_path)
    initialize_empty_contract(database_url, data_dir)
    run_migrations(database_url, "head")

    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        indexes = {row[1] for row in connection.execute("PRAGMA index_list('conversations')")}
        assert "ix_conversations_expert_owner_updated" in indexes
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO experts "
                "(id, kind, name, prompt, model, agent_home, source_workspace_id, working_root, "
                "created_at, updated_at) VALUES ('bad-kind', 'default', '坏类型', '提示词', 'm', "
                "'/tmp/home', NULL, NULL, ?, ?)",
                (NOW, NOW),
            )
        connection.execute(
            "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
            "VALUES ('workspace-1', '来源', '/tmp/workspace', 'user', ?, ?, ?)",
            (NOW, NOW, NOW),
        )
        # 0028 起允许来源 Workspace 已删除的独立 Expert：来源为空但保留工作根。
        connection.execute(
            "INSERT INTO experts "
            "(id, kind, name, prompt, model, agent_home, source_workspace_id, working_root, "
            "created_at, updated_at) VALUES ('detached-root', 'custom', '独立工作根', '提示词', 'm', "
            "'/tmp/home', NULL, '/tmp/workspace', ?, ?)",
            (NOW, NOW),
        )
        # 有来源但缺工作根仍违反受控来源语义。
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO experts "
                "(id, kind, name, prompt, model, agent_home, source_workspace_id, working_root, "
                "created_at, updated_at) VALUES ('bad-root', 'custom', '缺工作根', '提示词', 'm', "
                "'/tmp/home', 'workspace-1', NULL, ?, ?)",
                (NOW, NOW),
            )
