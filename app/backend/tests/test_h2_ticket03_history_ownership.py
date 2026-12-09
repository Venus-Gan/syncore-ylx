from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest
from conftest import authorized_client

from config import Settings
from contract_gate import apply_contract_upgrade
from main import create_app
from migrations_runner import downgrade_migrations, run_migrations

NOW = "2026-12-09T00:00:00+00:00"


def _database(tmp_path: Path) -> tuple[Path, str]:
    data_dir = tmp_path / "app-data"
    data_dir.mkdir()
    path = data_dir / "workbench.db"
    return path, f"sqlite:///{path.as_posix()}"


def _insert_workspace(connection: sqlite3.Connection, workspace_id: str, root: Path) -> None:
    connection.execute(
        "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
        "VALUES (?, ?, ?, 'user', ?, ?, ?)",
        (workspace_id, root.name, str(root), NOW, NOW, NOW),
    )


def _insert_legacy_profile(
    connection: sqlite3.Connection,
    profile_id: str,
    workspace_id: str,
    *,
    kind: str,
    agent_home: Path,
) -> None:
    connection.execute(
        "INSERT INTO agent_profiles "
        "(id, workspace_id, kind, name, model, prompt, agent_home, created_at, updated_at, "
        "provider_id, thinking, runtime_revision, reasoning_level) "
        "VALUES (?, ?, ?, ?, 'deepseek-chat', ?, ?, ?, ?, NULL, NULL, 1, NULL)",
        (
            profile_id,
            workspace_id,
            kind,
            f"名称-{profile_id}",
            f"提示词-{profile_id}",
            str(agent_home),
            NOW,
            NOW,
        ),
    )


def _insert_conversation(connection: sqlite3.Connection, conversation_id: str, profile_id: str) -> None:
    connection.execute(
        "INSERT INTO conversations "
        "(id, profile_id, title, created_at, updated_at, title_source, archived_at) "
        "VALUES (?, ?, ?, ?, ?, 'auto', NULL)",
        (conversation_id, profile_id, f"会话-{conversation_id}", NOW, NOW),
    )


def _insert_run_with_message_and_artifact(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    conversation_id: str,
    legacy_profile_id: str,
    workspace_id: str,
    artifact_id: str,
    relative_path: str,
) -> None:
    connection.execute(
        "INSERT INTO runs "
        "(id, conversation_id, operation_id, status, seq, created_at, updated_at, workspace_id, runtime_id, "
        "provider_id, model, thinking, runtime_revision, config_hash, reasoning_level) "
        "VALUES (?, ?, ?, 'succeeded', 1, ?, ?, ?, ?, NULL, NULL, NULL, 1, '', NULL)",
        (run_id, conversation_id, f"operation-{run_id}", NOW, NOW, workspace_id, legacy_profile_id),
    )
    connection.execute(
        "INSERT INTO messages (id, conversation_id, run_id, role, content, status, created_at) "
        "VALUES (?, ?, ?, 'user', ?, 'completed', ?)",
        (f"message-{run_id}", conversation_id, run_id, f"历史消息-{run_id}", NOW),
    )
    connection.execute(
        "INSERT INTO artifacts "
        "(id, profile_id, run_id, name, relative_path, content_type, size, created_at, root_kind, content_hash) "
        "VALUES (?, ?, ?, ?, ?, 'text/plain', 1, ?, 'agent_home', NULL)",
        (artifact_id, legacy_profile_id, run_id, f"{artifact_id}.txt", relative_path, NOW),
    )


def _seed_runtime_checkpoint(home: Path, thread_id: str, content: str) -> None:
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    artifact = home / "artifacts" / "history.txt"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text(content, encoding="utf-8")
    octop = home / ".octop"
    octop.mkdir(mode=0o700, exist_ok=True)
    with sqlite3.connect(octop / "memory.sqlite") as connection:
        connection.execute(
            "CREATE TABLE checkpoints ("
            "thread_id TEXT NOT NULL, checkpoint_ns TEXT NOT NULL DEFAULT '', "
            "checkpoint_id TEXT NOT NULL, parent_checkpoint_id TEXT, type TEXT, "
            "checkpoint BLOB, metadata BLOB, PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id))"
        )
        connection.execute(
            "INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id, metadata) "
            "VALUES (?, '', 'checkpoint-1', ?)",
            (thread_id, b"{}"),
        )
        connection.commit()


def _seed_legacy_two_workspaces(tmp_path: Path, database: Path, database_url: str) -> dict[str, Path]:
    run_migrations(database_url, "0015_reasoning_level")
    first_root = tmp_path / "workspace-one"
    second_root = tmp_path / "workspace-two"
    first_root.mkdir()
    second_root.mkdir()
    old_homes = {
        "legacy-default-1": database.parent / "agents" / "legacy-default-1",
        "legacy-expert-1": database.parent / "agents" / "legacy-expert-1",
        "legacy-default-2": database.parent / "agents" / "legacy-default-2",
        "legacy-expert-2": database.parent / "agents" / "legacy-expert-2",
    }
    for profile_id, home in old_homes.items():
        _seed_runtime_checkpoint(
            home,
            {
                "legacy-default-1": "conversation-default-1",
                "legacy-expert-1": "conversation-expert-1",
                "legacy-default-2": "conversation-default-2",
                "legacy-expert-2": "conversation-expert-2",
            }[profile_id],
            "expert-from-legacy-legacy_profile" if "expert" in profile_id else "default-from-legacy-legacy_profile",
        )
    with sqlite3.connect(database) as connection:
        _insert_workspace(connection, "workspace-1", first_root)
        _insert_workspace(connection, "workspace-2", second_root)
        for workspace_id, profile_id in (
            ("workspace-1", "legacy-default-1"),
            ("workspace-1", "legacy-expert-1"),
            ("workspace-2", "legacy-default-2"),
            ("workspace-2", "legacy-expert-2"),
        ):
            _insert_legacy_profile(
                connection,
                profile_id,
                workspace_id,
                kind="default" if "default" in profile_id else "expert",
                agent_home=old_homes[profile_id],
            )
        _insert_conversation(connection, "conversation-default-1", "legacy-default-1")
        _insert_conversation(connection, "conversation-expert-1", "legacy-expert-1")
        _insert_conversation(connection, "conversation-expert-2", "legacy-expert-2")
        _insert_conversation(connection, "conversation-default-2", "legacy-default-2")
        _insert_run_with_message_and_artifact(
            connection,
            run_id="run-default-1",
            conversation_id="conversation-default-1",
            legacy_profile_id="legacy-default-1",
            workspace_id="workspace-1",
            artifact_id="artifact-default-1",
            relative_path="artifacts/history.txt",
        )
        _insert_run_with_message_and_artifact(
            connection,
            run_id="run-expert-1",
            conversation_id="conversation-expert-1",
            legacy_profile_id="legacy-expert-1",
            workspace_id="workspace-1",
            artifact_id="artifact-expert-1",
            relative_path="artifacts/history.txt",
        )
        _insert_run_with_message_and_artifact(
            connection,
            run_id="run-expert-2",
            conversation_id="conversation-expert-2",
            legacy_profile_id="legacy-expert-2",
            workspace_id="workspace-2",
            artifact_id="artifact-expert-2",
            relative_path="artifacts/history.txt",
        )
    return old_homes


def test_host_boundary_reads_history_through_workspace_runtime_config_and_expert_homes(tmp_path):
    database, database_url = _database(tmp_path)
    _seed_legacy_two_workspaces(tmp_path, database, database_url)

    settings = Settings(
        data_dir=database.parent,
        workspace_dir=tmp_path / "workspace-one",
        runtime="fake",
        secret_store="file",
        stream_delay=0.001,
    )
    apply_contract_upgrade(database_url, database.parent, require_evidence=False)
    app = create_app(settings)
    with authorized_client(app) as client:
        with sqlite3.connect(database) as connection:
            default_config = connection.execute(
                "SELECT runtime_id, runtime_home FROM workspace_runtime_configs WHERE workspace_id = 'workspace-1'"
            ).fetchone()
            assert default_config is not None
            default_runtime_id, _runtime_home = default_config
            assert default_runtime_id == "legacy-default-1"
            expert_one = connection.execute(
                "SELECT id, agent_home FROM experts WHERE source_workspace_id = 'workspace-1' "
                "AND name = '名称-legacy-expert-1'"
            ).fetchone()
            expert_two = connection.execute(
                "SELECT id, agent_home FROM experts WHERE source_workspace_id = 'workspace-2' "
                "AND name = '名称-legacy-expert-2'"
            ).fetchone()
            assert expert_one is not None and expert_two is not None
            assert expert_one[0] != "legacy-expert-1"
            assert expert_two[0] != "legacy-expert-2"

        default_artifact = client.get("/api/workbench/artifacts/artifact-default-1")
        assert default_artifact.status_code == 200, default_artifact.text
        assert default_artifact.text == "default-from-legacy-legacy_profile"

        expert_one_artifact = client.get("/api/workbench/artifacts/artifact-expert-1")
        assert expert_one_artifact.status_code == 200, expert_one_artifact.text
        assert expert_one_artifact.text == "expert-from-legacy-legacy_profile"

        expert_two_artifact = client.get("/api/workbench/artifacts/artifact-expert-2")
        assert expert_two_artifact.status_code == 200, expert_two_artifact.text
        assert expert_two_artifact.text == "expert-from-legacy-legacy_profile"

        for run_id in ("run-default-1", "run-expert-1", "run-expert-2"):
            run = client.get(f"/api/workbench/runs/{run_id}")
            assert run.status_code == 200, run.text
            assert run.json()["status"] == "succeeded"

        default_snapshot = client.get("/api/workbench/conversations/conversation-default-1/snapshot")
        assert default_snapshot.status_code == 200
        assert [item["content"] for item in default_snapshot.json()["messages"]] == ["历史消息-run-default-1"]
        assert {item["id"] for item in default_snapshot.json()["artifacts"]} == {"artifact-default-1"}

        expert_snapshot = client.get("/api/workbench/conversations/conversation-expert-1/snapshot")
        assert expert_snapshot.status_code == 200
        assert [item["content"] for item in expert_snapshot.json()["messages"]] == ["历史消息-run-expert-1"]
        assert {item["id"] for item in expert_snapshot.json()["artifacts"]} == {"artifact-expert-1"}

        created = client.post(
            "/api/workbench/conversations/conversation-expert-1/runs",
            json={"operation_id": "after-history-rewrite", "message": "继续历史专家会话"},
        )
        assert created.status_code == 202, created.text
        new_run_id = created.json()["run"]["id"]
        for _ in range(200):
            new_run = client.get(f"/api/workbench/runs/{new_run_id}")
            assert new_run.status_code == 200, new_run.text
            if new_run.json()["status"] in {"succeeded", "failed", "cancelled", "interrupted"}:
                break
            time.sleep(0.01)
        assert new_run.json()["status"] == "succeeded", new_run.text

    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT runtime_id, workspace_id FROM runs WHERE id = 'run-default-1'"
        ).fetchone() == ("legacy-default-1", "workspace-1")
        assert connection.execute("SELECT runtime_id, workspace_id FROM runs WHERE id = 'run-expert-1'").fetchone() == (
            expert_one[0],
            "workspace-1",
        )
        assert connection.execute("SELECT runtime_id, workspace_id FROM runs WHERE id = 'run-expert-2'").fetchone() == (
            expert_two[0],
            "workspace-2",
        )
        assert connection.execute(
            "SELECT runtime_id FROM runs WHERE conversation_id = 'conversation-expert-1' "
            "AND operation_id = 'after-history-rewrite'"
        ).fetchone() == (expert_one[0],)
        assert connection.execute(
            "SELECT workspace_id, expert_owner_id FROM conversations WHERE id = 'conversation-expert-1'"
        ).fetchone() == (None, expert_one[0])
        assert connection.execute(
            "SELECT workspace_id, expert_owner_id FROM conversations WHERE id = 'conversation-default-1'"
        ).fetchone() == ("workspace-1", None)
        assert connection.execute(
            "SELECT workspace_id, expert_owner_id FROM artifacts WHERE id = 'artifact-expert-1'"
        ).fetchone() == (None, expert_one[0])
        assert connection.execute(
            "SELECT workspace_id, expert_owner_id FROM artifacts WHERE id = 'artifact-default-1'"
        ).fetchone() == ("workspace-1", None)
        assert connection.execute("SELECT scope_kind, scope_id FROM runs WHERE id = 'run-default-1'").fetchone() == (
            "workspace",
            "workspace-1",
        )
        assert connection.execute("SELECT scope_kind, scope_id FROM runs WHERE id = 'run-expert-1'").fetchone() == (
            "expert",
            expert_one[0],
        )
        assert connection.execute(
            "SELECT scope_kind, scope_id FROM runs WHERE conversation_id = 'conversation-expert-1' "
            "AND operation_id = 'after-history-rewrite'"
        ).fetchone() == ("expert", expert_one[0])


def test_missing_expert_mapping_rolls_back_0017_without_rewriting_runs(tmp_path):
    database, database_url = _database(tmp_path)
    _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0016_h2_expert_runtime_expand")
    with sqlite3.connect(database) as connection:
        connection.execute("DELETE FROM legacy_profile_expert_map WHERE legacy_profile_id = 'legacy-expert-1'")
        connection.commit()

    with pytest.raises(RuntimeError, match="h2_history_ownership_validation_failed"):
        run_migrations(database_url)

    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0016_h2_expert_runtime_expand",
        )
        assert connection.execute("SELECT runtime_id FROM runs WHERE id = 'run-expert-1'").fetchone() == (
            "legacy-expert-1",
        )
        assert connection.execute("SELECT runtime_id FROM runs WHERE id = 'run-default-1'").fetchone() == (
            "legacy-default-1",
        )


def test_inconsistent_ownership_and_active_runs_fail_closed_before_rewrite(tmp_path):
    database, database_url = _database(tmp_path)
    _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0016_h2_expert_runtime_expand")
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE conversations SET workspace_id = NULL, expert_owner_id = NULL WHERE id = 'conversation-expert-1'"
        )
        connection.commit()
    with pytest.raises(RuntimeError, match="h2_history_ownership_validation_failed"):
        run_migrations(database_url)
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0016_h2_expert_runtime_expand",
        )
        assert connection.execute("SELECT runtime_id FROM runs WHERE id = 'run-expert-1'").fetchone() == (
            "legacy-expert-1",
        )

    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE conversations SET workspace_id = NULL, expert_owner_id = "
            "(SELECT expert_id FROM legacy_profile_expert_map WHERE legacy_profile_id = 'legacy-expert-1') "
            "WHERE id = 'conversation-expert-1'"
        )
        connection.execute("UPDATE runs SET status = 'running' WHERE id = 'run-expert-2'")
        connection.commit()
    with pytest.raises(RuntimeError, match="h2_history_ownership_validation_failed"):
        run_migrations(database_url)
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0016_h2_expert_runtime_expand",
        )
        assert connection.execute("SELECT runtime_id FROM runs WHERE id = 'run-expert-1'").fetchone() == (
            "legacy-expert-1",
        )


def test_0017_downgrade_restores_legacy_runtime_ids_and_reupgrade_is_idempotent(tmp_path):
    database, database_url = _database(tmp_path)
    _seed_legacy_two_workspaces(tmp_path, database, database_url)
    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        expert_id = connection.execute(
            "SELECT expert_id FROM legacy_profile_expert_map WHERE legacy_profile_id = 'legacy-expert-1'"
        ).fetchone()[0]
        assert connection.execute("SELECT runtime_id FROM runs WHERE id = 'run-expert-1'").fetchone() == (expert_id,)

    downgrade_migrations(database_url, "0016_h2_expert_runtime_expand")
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0016_h2_expert_runtime_expand",
        )
        assert connection.execute("SELECT runtime_id FROM runs WHERE id = 'run-expert-1'").fetchone() == (
            "legacy-expert-1",
        )
        assert connection.execute("SELECT runtime_id FROM runs WHERE id = 'run-default-1'").fetchone() == (
            "legacy-default-1",
        )

    run_migrations(database_url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0017_h2_rewrite_history_ownership",
        )
        assert connection.execute("SELECT runtime_id FROM runs WHERE id = 'run-expert-1'").fetchone() == (expert_id,)
        assert connection.execute("SELECT COUNT(*) FROM runs").fetchone() == (3,)
        assert connection.execute("SELECT COUNT(*) FROM artifacts").fetchone() == (3,)
