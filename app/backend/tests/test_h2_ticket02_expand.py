from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from conftest import authorized_client

from config import Settings
from db_models import (
    ArtifactRecord,
    ConversationRecord,
    ExpertRecord,
    LegacyProfileExpertMapRecord,
    LegacyProfileRecord,
    RunRecord,
)
from main import create_app
from migrations_runner import run_migrations
from store import WorkbenchStore


def _database(tmp_path: Path) -> tuple[Path, str]:
    path = tmp_path / "legacy.db"
    return path, f"sqlite:///{path.as_posix()}"


def _insert_workspace(connection: sqlite3.Connection, workspace_id: str, root: Path) -> None:
    connection.execute(
        "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
        "VALUES (?, ?, ?, 'user', ?, ?, ?)",
        (
            workspace_id,
            root.name,
            str(root),
            "2026-12-09T00:00:00+00:00",
            "2026-12-09T00:00:00+00:00",
            "2026-12-09T00:00:00+00:00",
        ),
    )


def _insert_legacy_profile(
    connection: sqlite3.Connection,
    profile_id: str,
    workspace_id: str,
    *,
    kind: str,
    agent_home: Path,
    runtime_revision: int = 1,
) -> None:
    connection.execute(
        "INSERT INTO agent_profiles "
        "(id, workspace_id, kind, name, model, prompt, agent_home, created_at, updated_at, "
        "provider_id, thinking, runtime_revision, reasoning_level) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            profile_id,
            workspace_id,
            kind,
            f"名称-{profile_id}",
            "deepseek-chat",
            f"提示词-{profile_id}",
            str(agent_home),
            "2026-12-09T00:00:00+00:00",
            "2026-12-09T00:00:00+00:00",
            "provider-1",
            1,
            runtime_revision,
            "high",
        ),
    )


def _insert_conversation(
    connection: sqlite3.Connection,
    conversation_id: str,
    profile_id: str,
) -> None:
    connection.execute(
        "INSERT INTO conversations "
        "(id, profile_id, title, created_at, updated_at, title_source, archived_at) "
        "VALUES (?, ?, ?, ?, ?, 'auto', NULL)",
        (
            conversation_id,
            profile_id,
            f"会话-{conversation_id}",
            "2026-12-09T00:00:00+00:00",
            "2026-12-09T00:00:00+00:00",
        ),
    )


def _insert_run_and_artifact(
    connection: sqlite3.Connection,
    run_id: str,
    conversation_id: str,
    artifact_id: str,
    profile_id: str,
) -> None:
    connection.execute(
        "INSERT INTO runs "
        "(id, conversation_id, operation_id, status, seq, created_at, updated_at, workspace_id, runtime_id, "
        "provider_id, model, thinking, runtime_revision, config_hash, reasoning_level) "
        "VALUES (?, ?, ?, 'succeeded', 1, ?, ?, NULL, ?, NULL, NULL, NULL, 1, '', NULL)",
        (
            run_id,
            conversation_id,
            f"operation-{run_id}",
            "2026-12-09T00:00:00+00:00",
            "2026-12-09T00:00:00+00:00",
            profile_id,
        ),
    )
    connection.execute(
        "INSERT INTO artifacts "
        "(id, profile_id, run_id, name, relative_path, content_type, size, created_at, root_kind, content_hash) "
        "VALUES (?, ?, ?, ?, ?, 'text/plain', 1, ?, 'agent_home', NULL)",
        (
            artifact_id,
            profile_id,
            run_id,
            "报告",
            "report.txt",
            "2026-12-09T00:00:00+00:00",
        ),
    )


def test_legacy_default_profile_becomes_workspace_runtime_config_without_entering_experts(tmp_path):
    database, database_url = _database(tmp_path)
    run_migrations(database_url, "0015_reasoning_level")
    workspace_root = tmp_path / "workspace-one"
    workspace_root.mkdir()
    old_home = tmp_path / "data-root" / "agents" / "legacy-default"
    with sqlite3.connect(database) as connection:
        _insert_workspace(connection, "workspace-1", workspace_root)
        _insert_legacy_profile(
            connection,
            "legacy-default",
            "workspace-1",
            kind="default",
            agent_home=old_home,
            runtime_revision=7,
        )
        _insert_conversation(connection, "conversation-1", "legacy-default")
        _insert_run_and_artifact(connection, "run-1", "conversation-1", "artifact-1", "legacy-default")

    run_migrations(database_url)

    with sqlite3.connect(database) as connection:
        configs = connection.execute(
            "SELECT id, workspace_id, legacy_profile_id, runtime_id, runtime_revision, name, model, prompt, "
            "provider_id, thinking, reasoning_level, runtime_home, legacy_agent_home "
            "FROM workspace_runtime_configs"
        ).fetchall()
        assert len(configs) == 1
        config = configs[0]
        assert config[0] != "legacy-default"
        assert config[1] == "workspace-1"
        assert config[2] == "legacy-default"
        assert config[3] == "legacy-default"
        assert config[4] == 7
        assert config[5] == "名称-legacy-default"
        assert config[6] == "deepseek-chat"
        assert config[7] == "提示词-legacy-default"
        assert config[8] == "provider-1"
        assert config[9] == 1
        assert config[10] == "high"
        assert config[11] == str(old_home)
        assert config[12] == str(old_home)

        assert connection.execute("SELECT COUNT(*) FROM experts").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM legacy_profile_expert_map").fetchone() == (0,)

        conversation = connection.execute(
            "SELECT profile_id, workspace_id, expert_owner_id FROM conversations WHERE id = 'conversation-1'"
        ).fetchone()
        assert conversation == ("legacy-default", "workspace-1", None)

        artifact = connection.execute(
            "SELECT profile_id, workspace_id, expert_owner_id FROM artifacts WHERE id = 'artifact-1'"
        ).fetchone()
        assert artifact == ("legacy-default", "workspace-1", None)

        assert connection.execute(
            "SELECT kind, agent_home FROM agent_profiles WHERE id = 'legacy-default'"
        ).fetchone() == ("default", str(old_home))
        assert connection.execute("SELECT COUNT(*) FROM agent_profiles").fetchone() == (1,)


def test_user_experts_get_new_ids_across_workspaces_and_migrate_idempotently(tmp_path):
    database, database_url = _database(tmp_path)
    run_migrations(database_url, "0015_reasoning_level")
    first_root = tmp_path / "workspace-one"
    second_root = tmp_path / "workspace-two"
    first_root.mkdir()
    second_root.mkdir()
    old_defaults = {"workspace-1": "legacy-default-1", "workspace-2": "legacy-default-2"}
    old_experts = {"workspace-1": "legacy-expert-1", "workspace-2": "legacy-expert-2"}
    old_homes = {
        "legacy-default-1": tmp_path / "old-home" / "default-1",
        "legacy-default-2": tmp_path / "old-home" / "default-2",
        "legacy-expert-1": tmp_path / "old-home" / "expert-1",
        "legacy-expert-2": tmp_path / "old-home" / "expert-2",
    }
    with sqlite3.connect(database) as connection:
        _insert_workspace(connection, "workspace-1", first_root)
        _insert_workspace(connection, "workspace-2", second_root)
        for workspace_id, profile_id in old_defaults.items():
            _insert_legacy_profile(
                connection,
                profile_id,
                workspace_id,
                kind="default",
                agent_home=old_homes[profile_id],
            )
        for workspace_id, profile_id in old_experts.items():
            _insert_legacy_profile(
                connection,
                profile_id,
                workspace_id,
                kind="expert",
                agent_home=old_homes[profile_id],
                runtime_revision=3,
            )
        _insert_conversation(connection, "conversation-default-1", "legacy-default-1")
        _insert_conversation(connection, "conversation-expert-1", "legacy-expert-1")
        _insert_conversation(connection, "conversation-expert-2", "legacy-expert-2")
        _insert_run_and_artifact(
            connection,
            "run-expert-1",
            "conversation-expert-1",
            "artifact-expert-1",
            "legacy-expert-1",
        )
        _insert_run_and_artifact(
            connection,
            "run-expert-2",
            "conversation-expert-2",
            "artifact-expert-2",
            "legacy-expert-2",
        )

    run_migrations(database_url)
    with sqlite3.connect(database) as connection:
        counts = {
            table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("workspace_runtime_configs", "experts", "legacy_profile_expert_map")
        }
        assert counts == {
            "workspace_runtime_configs": 2,
            "experts": 2,
            "legacy_profile_expert_map": 2,
        }
        per_workspace = connection.execute(
            "SELECT workspace_id, COUNT(*) FROM workspace_runtime_configs GROUP BY workspace_id ORDER BY workspace_id"
        ).fetchall()
        assert per_workspace == [("workspace-1", 1), ("workspace-2", 1)]

        experts = {
            row[0]: row
            for row in connection.execute(
                "SELECT id, kind, name, model, prompt, provider_id, thinking, "
                "reasoning_level, runtime_revision, agent_home "
                "FROM experts ORDER BY id"
            )
        }
        mapping = {
            row[0]: row
            for row in connection.execute(
                "SELECT legacy_profile_id, expert_id, source_workspace_id, legacy_agent_home "
                "FROM legacy_profile_expert_map"
            )
        }
        assert set(mapping) == set(old_experts.values())
        assert len({row[1] for row in mapping.values()}) == 2
        for old_expert_id in old_experts.values():
            expert_id, source_workspace_id, legacy_agent_home = mapping[old_expert_id][1:]
            assert expert_id not in old_defaults.values()
            assert expert_id != old_expert_id
            assert source_workspace_id in old_experts
            assert legacy_agent_home == str(old_homes[old_expert_id])
            expert = experts[expert_id]
            assert expert[1] == "custom"
            assert expert[2] == f"名称-{old_expert_id}"
            assert expert[3] == "deepseek-chat"
            assert expert[4] == f"提示词-{old_expert_id}"
            assert expert[5] == "provider-1"
            assert expert[6] == 1
            assert expert[7] == "high"
            assert expert[8] == 3
            assert expert[9] == str(tmp_path / "experts" / expert_id)
            assert not Path(expert[9]).exists()

        for conversation_id, workspace_id, expert_owner_id in connection.execute(
            "SELECT id, workspace_id, expert_owner_id FROM conversations ORDER BY id"
        ):
            if conversation_id == "conversation-default-1":
                assert workspace_id == "workspace-1"
                assert expert_owner_id is None
            else:
                assert workspace_id is None
                assert expert_owner_id is not None
                assert expert_owner_id in experts

        expert_artifacts = connection.execute(
            "SELECT id, workspace_id, expert_owner_id FROM artifacts ORDER BY id"
        ).fetchall()
        assert {row[0] for row in expert_artifacts} == {"artifact-expert-1", "artifact-expert-2"}
        for _artifact_id, workspace_id, expert_owner_id in expert_artifacts:
            assert workspace_id is None
            assert expert_owner_id in experts

        assert connection.execute("SELECT COUNT(*) FROM agent_profiles WHERE kind = 'expert'").fetchone() == (2,)
        assert connection.execute(
            "SELECT id, agent_home FROM agent_profiles WHERE kind = 'expert' ORDER BY id"
        ).fetchall() == [
            (old_experts["workspace-1"], str(old_homes["legacy-expert-1"])),
            (old_experts["workspace-2"], str(old_homes["legacy-expert-2"])),
        ]

    # Alembic 已到 head 后再次运行不重复生成映射或配置。
    run_migrations(database_url)
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM workspace_runtime_configs").fetchone() == (2,)
        assert connection.execute("SELECT COUNT(*) FROM experts").fetchone() == (2,)
        assert connection.execute("SELECT COUNT(*) FROM legacy_profile_expert_map").fetchone() == (2,)


def test_missing_mapping_rolls_back_the_whole_expand_migration(tmp_path):
    database, database_url = _database(tmp_path)
    run_migrations(database_url, "0015_reasoning_level")
    workspace_root = tmp_path / "workspace-with-unknown-kind"
    workspace_root.mkdir()
    with sqlite3.connect(database) as connection:
        _insert_workspace(connection, "workspace-1", workspace_root)
        _insert_legacy_profile(
            connection,
            "legacy-default",
            "workspace-1",
            kind="default",
            agent_home=tmp_path / "old-home" / "default",
        )
        _insert_legacy_profile(
            connection,
            "legacy-expert",
            "workspace-1",
            kind="expert",
            agent_home=tmp_path / "old-home" / "expert",
        )
        _insert_legacy_profile(
            connection,
            "legacy-unknown",
            "workspace-1",
            kind="mystery",
            agent_home=tmp_path / "old-home" / "unknown",
        )
        _insert_conversation(connection, "conversation-1", "legacy-default")

    with pytest.raises(RuntimeError, match="h2_expand_validation_failed"):
        run_migrations(database_url)

    with sqlite3.connect(database) as connection:
        version = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        assert version == ("0015_reasoning_level",)
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN "
                "('workspace_runtime_configs', 'experts', 'legacy_profile_expert_map')"
            )
        }
        assert tables == set()
        conversation_columns = {row[1] for row in connection.execute("PRAGMA table_info(conversations)")}
        artifact_columns = {row[1] for row in connection.execute("PRAGMA table_info(artifacts)")}
        assert "workspace_id" not in conversation_columns
        assert "expert_owner_id" not in conversation_columns
        assert "workspace_id" not in artifact_columns
        assert "expert_owner_id" not in artifact_columns
        assert connection.execute("SELECT COUNT(*) FROM agent_profiles").fetchone() == (3,)
        assert connection.execute("SELECT COUNT(*) FROM conversations").fetchone() == (1,)


def test_old_api_bootstrap_and_conversation_creation_still_work_after_expand(tmp_path):
    data_dir = tmp_path / "app-data"
    data_dir.mkdir()
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    workspace_root = tmp_path / "legacy-workspace"
    workspace_root.mkdir()
    old_home = data_dir / "agents" / "legacy-default"
    old_expert_home = data_dir / "agents" / "legacy-expert"
    old_home.mkdir(mode=0o700, parents=True)
    old_expert_home.mkdir(mode=0o700, parents=True)
    run_migrations(database_url, "0015_reasoning_level")
    with sqlite3.connect(database) as connection:
        _insert_workspace(connection, "workspace-1", workspace_root)
        _insert_legacy_profile(
            connection,
            "legacy-default",
            "workspace-1",
            kind="default",
            agent_home=old_home,
        )
        _insert_legacy_profile(
            connection,
            "legacy-expert",
            "workspace-1",
            kind="expert",
            agent_home=old_expert_home,
        )
        _insert_conversation(connection, "conversation-legacy", "legacy-default")
        _insert_conversation(connection, "conversation-expert", "legacy-expert")
        connection.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = 'conversation-expert'",
            ("2026-12-09T01:00:00+00:00",),
        )

    settings = Settings(
        data_dir=data_dir,
        workspace_dir=workspace_root,
        runtime="fake",
        secret_store="file",
        stream_delay=0.001,
    )
    app = create_app(settings)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap")
        assert bootstrap.status_code == 200, bootstrap.text
        body = bootstrap.json()
        # Bootstrap 打开当前 Workspace 的默认会话；Expert 直属会话通过统一列表保留入口。
        assert body["snapshot"]["conversation"]["id"] == "conversation-legacy"
        assert body["snapshot"]["owner"]["kind"] == "workspace"
        assert body["snapshot"]["owner"]["workspace_id"] == "workspace-1"
        expert_id = body["experts"][0]["id"]
        listed = {item["id"]: item for item in body["conversations"]}
        assert listed["conversation-expert"]["workspace_id"] is None
        assert listed["conversation-expert"]["expert_owner_id"] == expert_id
        assert listed["conversation-legacy"]["workspace_id"] == "workspace-1"
        assert listed["conversation-legacy"]["expert_owner_id"] is None

        conversations = client.get("/api/workbench/conversations")
        assert conversations.status_code == 200, conversations.text
        dto = {item["id"]: item for item in conversations.json()}
        assert dto["conversation-expert"]["workspace_id"] is None
        assert dto["conversation-expert"]["expert_owner_id"] == expert_id
        assert dto["conversation-legacy"]["workspace_id"] == "workspace-1"

        snapshot = client.get("/api/workbench/conversations/conversation-expert/snapshot")
        assert snapshot.status_code == 200, snapshot.text
        assert snapshot.json()["owner"]["kind"] == "expert"
        assert snapshot.json()["owner"]["expert_owner_id"] == expert_id
        assert snapshot.json()["owner"]["workspace_id"] is None

        experts = client.get("/api/workbench/experts")
        assert experts.status_code == 200, experts.text
        assert {item["id"] for item in experts.json()} == {expert_id}
        assert client.get("/api/workbench/legacy_profiles").status_code == 404

        created = client.post(
            "/api/workbench/conversations",
            json={"title": "迁移后新会话", "workspace_id": "workspace-1"},
        )
        assert created.status_code == 200, created.text
        conversation_id = created.json()["id"]
        assert created.json()["workspace_id"] == "workspace-1"

        expert_run, replay = client.app.state.store.create_run(
            "conversation-expert",
            "legacy-expert-operation",
            "历史专家会话",
        )
        assert replay is False
        assert expert_run.workspace_id == "workspace-1"
        # 0017 起 Expert Run 的身份是新 Expert ID，旧 Profile ID 只用于迁移校验。
        assert expert_run.runtime_id != "legacy-expert"

    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM workspace_runtime_configs").fetchone() == (1,)
        assert connection.execute("SELECT COUNT(*) FROM experts").fetchone() == (1,)
        expert_id = connection.execute(
            "SELECT expert_id FROM legacy_profile_expert_map WHERE legacy_profile_id = 'legacy-expert'"
        ).fetchone()[0]
        expert_ownership = connection.execute(
            "SELECT workspace_id, expert_owner_id FROM conversations WHERE id = 'conversation-expert'"
        ).fetchone()
        assert expert_ownership == (None, expert_id)
        assert connection.execute(
            "SELECT runtime_id FROM runs WHERE conversation_id = 'conversation-expert' "
            "AND operation_id = 'legacy-expert-operation'"
        ).fetchone() == (expert_id,)
        ownership = connection.execute(
            "SELECT workspace_id, expert_owner_id FROM conversations WHERE id = ?",
            (conversation_id,),
        ).fetchone()
        assert ownership == ("workspace-1", None)


def test_old_write_paths_fill_workspace_and_expert_ownership_columns(tmp_path):
    store = WorkbenchStore(
        f"sqlite:///{(tmp_path / 'orm.db').as_posix()}",
        tmp_path / "data-root",
    )
    store.create_all()
    workspace = store.ensure_workspace(tmp_path / "project", "项目")
    with store.sessions.begin() as session:
        default_expert = LegacyProfileRecord(
            workspace_id=workspace.id,
            kind="default",
            name="默认配置",
            model="deepseek-chat",
            prompt="prompt",
            agent_home=str(tmp_path / "old-home" / "default"),
        )
        session.add(default_expert)
        session.flush()
        default_expert_id = default_expert.id

        expert = ExpertRecord(
            id="expert-new",
            name="用户专家",
            model="deepseek-chat",
            prompt="expert prompt",
            agent_home=str(tmp_path / "experts" / "expert-new"),
        )
        session.add(expert)
        expert_expert = LegacyProfileRecord(
            workspace_id=workspace.id,
            kind="expert",
            name="用户专家",
            model="deepseek-chat",
            prompt="expert prompt",
            agent_home=str(tmp_path / "old-home" / "expert"),
        )
        session.add(expert_expert)
        session.flush()
        session.add(
            LegacyProfileExpertMapRecord(
                legacy_profile_id=expert_expert.id,
                expert_id=expert.id,
                source_workspace_id=workspace.id,
                legacy_agent_home=expert_expert.agent_home,
                created_at="2026-12-09T00:00:00+00:00",
            )
        )
        expert_expert_id = expert_expert.id

    default_conversation = store.create_conversation(workspace.id, "默认会话")
    with store.sessions.begin() as session:
        default_conversation_row = session.get(ConversationRecord, default_conversation.id)
        assert default_conversation_row.workspace_id == workspace.id
        assert default_conversation_row.ownership_workspace_id == workspace.id
        assert default_conversation_row.ownership_expert_owner_id is None
        default_run = RunRecord(
            conversation_id=default_conversation.id,
            operation_id="default-operation",
            status="running",
        )
        session.add(default_run)
        session.flush()
        default_run_id = default_run.id

    # 旧入口仍只按 Workspace 选择 default Profile；这里直接验证 expert Profile 的写路径。
    from persistence.repositories.conversation import ConversationRepository

    with store.sessions.begin() as session:
        expert_conversation = ConversationRepository().create(session, expert_expert_id, "专家直连")
    assert expert_conversation.workspace_id is None
    assert expert_conversation.ownership_workspace_id is None
    assert expert_conversation.ownership_expert_owner_id == "expert-new"

    default_run = store.get_run(default_run_id)
    store.save_artifact(default_run, default_expert_id, "默认报告", "default.txt", "text/plain", 1)
    with store.sessions.begin() as session:
        expert_run = RunRecord(
            conversation_id=expert_conversation.id,
            operation_id="expert-operation",
            status="running",
        )
        session.add(expert_run)
        session.flush()
        expert_run_id = expert_run.id
    expert_run = store.get_run(expert_run_id)
    store.save_artifact(expert_run, expert_expert_id, "专家报告", "expert.txt", "text/plain", 1)

    with store.sessions.begin() as session:
        default_artifact = session.query(ArtifactRecord).filter_by(name="默认报告").one()
        expert_artifact = session.query(ArtifactRecord).filter_by(name="专家报告").one()
        assert (default_artifact.ownership_workspace_id, default_artifact.ownership_expert_owner_id) == (
            workspace.id,
            None,
        )
        assert (expert_artifact.ownership_workspace_id, expert_artifact.ownership_expert_owner_id) == (
            None,
            "expert-new",
        )
