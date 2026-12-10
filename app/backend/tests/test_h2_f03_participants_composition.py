from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest
from conftest import operation_id

from contract_gate import initialize_empty_contract
from migration_revisions import FUNCTIONAL_HEAD, REVISION_0021, REVISION_0022
from migrations_runner import current_migration_revision, downgrade_migrations, run_migrations

NOW = "2026-12-10T00:00:00+00:00"


def _bootstrap(client) -> dict:
    response = client.get("/api/workbench/bootstrap")
    assert response.status_code == 200, response.text
    return response.json()


def _create_expert(client, name: str = "参与者专家") -> dict:
    response = client.post(
        "/api/workbench/experts",
        json={"name": name, "prompt": "你是 Workspace 参与者。"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_workspace(client, name: str, dirname: str) -> dict:
    root = client.app.state.settings.workspace_dir.parent / dirname
    response = client.post(
        "/api/workbench/workspaces",
        json={"name": name, "root_path": os.fspath(root)},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _add_instance(client, workspace_id: str, expert_id: str) -> dict:
    response = client.post(
        "/api/workbench/workspace-experts",
        json={"workspace_id": workspace_id, "expert_id": expert_id},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_conversation(client, workspace_id: str) -> dict:
    response = client.post(
        "/api/workbench/conversations",
        json={"title": "参与者会话", "workspace_id": workspace_id},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _attach(client, conversation_id: str, workspace_expert_id: str):
    return client.post(
        f"/api/workbench/conversations/{conversation_id}/participants",
        json={"workspace_expert_id": workspace_expert_id},
    )


def _participants(client, conversation_id: str):
    response = client.get(f"/api/workbench/conversations/{conversation_id}/participants")
    assert response.status_code == 200, response.text
    return response.json()


def _composition(client, conversation_id: str, body: dict):
    return client.patch(
        f"/api/workbench/conversations/{conversation_id}/next-composition",
        json=body,
    )


def test_attach_detach_is_idempotent_and_snapshot_carries_composition(client):
    data = _bootstrap(client)
    workspace_id = data["current_workspace_id"]
    expert = _create_expert(client)
    instance = _add_instance(client, workspace_id, expert["id"])
    conversation = _create_conversation(client, workspace_id)

    assert _participants(client, conversation["id"]) == []
    assert client.get(f"/api/workbench/conversations/{conversation['id']}/snapshot").status_code == 200

    first = _attach(client, conversation["id"], instance["id"])
    assert first.status_code == 200, first.text
    participant = first.json()
    assert participant["conversation_id"] == conversation["id"]
    assert participant["workspace_expert_id"] == instance["id"]
    assert participant["expert_id"] == expert["id"]
    assert participant["expert_name"] == expert["name"]
    assert participant["role"] == "participant"
    assert participant["workspace_expert_archived_at"] is None

    repeated = _attach(client, conversation["id"], instance["id"])
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["id"] == participant["id"]
    assert _participants(client, conversation["id"]) == [participant]

    listed = client.get(
        "/api/workbench/conversations",
        params={"workspace_id": workspace_id},
    ).json()
    current = next(item for item in listed if item["id"] == conversation["id"])
    assert current["participants"] == [participant]
    assert current["next_composition"] == {
        "primary_workspace_expert_id": instance["id"],
        "participant_workspace_expert_ids": [instance["id"]],
    }

    snapshot = client.get(f"/api/workbench/conversations/{conversation['id']}/snapshot").json()
    assert snapshot["conversation"]["participants"] == [participant]
    assert snapshot["conversation"]["next_composition"] == current["next_composition"]

    cleared = _composition(
        client,
        conversation["id"],
        {"primary_workspace_expert_id": None, "participant_workspace_expert_ids": []},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["next_composition"] is None
    assert _participants(client, conversation["id"]) == [participant]

    restored = _composition(
        client,
        conversation["id"],
        {
            "primary_workspace_expert_id": instance["id"],
            "participant_workspace_expert_ids": [instance["id"], instance["id"]],
        },
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["next_composition"]["participant_workspace_expert_ids"] == [instance["id"]]

    detached = client.delete(f"/api/workbench/conversations/{conversation['id']}/participants/{instance['id']}")
    assert detached.status_code == 204, detached.text
    assert (
        client.delete(f"/api/workbench/conversations/{conversation['id']}/participants/{instance['id']}").status_code
        == 204
    )
    assert _participants(client, conversation["id"]) == []
    snapshot = client.get(f"/api/workbench/conversations/{conversation['id']}/snapshot").json()
    assert snapshot["conversation"]["participants"] == []
    assert snapshot["conversation"]["next_composition"] is None


def test_participant_boundaries_reject_wrong_owner_workspace_and_archived_instance(client):
    data = _bootstrap(client)
    workspace_id = data["current_workspace_id"]
    other_workspace = _create_workspace(client, "另一个工作区", "f03-other-workspace")
    expert = _create_expert(client)
    instance = _add_instance(client, workspace_id, expert["id"])
    other_instance = _add_instance(client, other_workspace["id"], expert["id"])
    conversation = _create_conversation(client, workspace_id)

    direct = client.post(
        f"/api/workbench/experts/{expert['id']}/conversations",
        json={"title": "直属会话"},
    )
    assert direct.status_code == 200, direct.text
    wrong_owner = _attach(client, direct.json()["id"], instance["id"])
    assert wrong_owner.status_code == 409
    assert wrong_owner.json()["error"]["code"] == "conversation_not_workspace"

    wrong_workspace = _attach(client, conversation["id"], other_instance["id"])
    assert wrong_workspace.status_code == 409
    assert wrong_workspace.json()["error"]["code"] == "workspace_expert_workspace_mismatch"

    missing_conversation = _attach(client, "missing-conversation", instance["id"])
    assert missing_conversation.status_code == 404
    assert missing_conversation.json()["error"]["code"] == "conversation_not_found"

    missing_instance = _attach(client, conversation["id"], "missing-instance")
    assert missing_instance.status_code == 404
    assert missing_instance.json()["error"]["code"] == "workspace_expert_not_found"

    assert client.post(f"/api/workbench/workspace-experts/{instance['id']}/archive").status_code == 200
    archived_instance = _attach(client, conversation["id"], instance["id"])
    assert archived_instance.status_code == 409
    assert archived_instance.json()["error"]["code"] == "workspace_expert_archived"

    replacement = _add_instance(client, workspace_id, expert["id"])
    assert _attach(client, conversation["id"], replacement["id"]).status_code == 200
    invalid_member = _composition(
        client,
        conversation["id"],
        {
            "primary_workspace_expert_id": instance["id"],
            "participant_workspace_expert_ids": [replacement["id"]],
        },
    )
    assert invalid_member.status_code == 422
    assert invalid_member.json()["error"]["code"] == "next_composition_invalid"

    invalid_primary = _composition(
        client,
        conversation["id"],
        {
            "primary_workspace_expert_id": instance["id"],
            "participant_workspace_expert_ids": [replacement["id"]],
        },
    )
    assert invalid_primary.status_code == 422

    assert client.post(f"/api/workbench/conversations/{conversation['id']}/archive").status_code == 200
    archived_conversation = _attach(client, conversation["id"], replacement["id"])
    assert archived_conversation.status_code == 409
    assert archived_conversation.json()["error"]["code"] == "conversation_archived"


def test_active_run_blocks_changes_but_noop_attach_remains_idempotent(client):
    data = _bootstrap(client)
    workspace_id = data["current_workspace_id"]
    first_expert = _create_expert(client, "第一位")
    second_expert = _create_expert(client, "第二位")
    first = _add_instance(client, workspace_id, first_expert["id"])
    second = _add_instance(client, workspace_id, second_expert["id"])
    conversation = _create_conversation(client, workspace_id)
    assert _attach(client, conversation["id"], first["id"]).status_code == 200

    store = client.app.state.store
    run, _ = store.create_run(conversation["id"], operation_id("f03-active"), "hold")

    blocked_attach = _attach(client, conversation["id"], second["id"])
    assert blocked_attach.status_code == 409
    assert blocked_attach.json()["error"]["code"] == "conversation_busy"
    blocked_detach = client.delete(f"/api/workbench/conversations/{conversation['id']}/participants/{first['id']}")
    assert blocked_detach.status_code == 409
    assert blocked_detach.json()["error"]["code"] == "conversation_busy"
    blocked_composition = _composition(
        client,
        conversation["id"],
        {"primary_workspace_expert_id": None, "participant_workspace_expert_ids": [first["id"]]},
    )
    assert blocked_composition.status_code == 409
    assert blocked_composition.json()["error"]["code"] == "conversation_busy"

    # 已存在的参与关系是无操作，不因活动 Run 变成失败，避免重试产生歧义。
    assert _attach(client, conversation["id"], first["id"]).status_code == 200

    store.transition(run.id, "pending", "cancelled")
    assert _attach(client, conversation["id"], second["id"]).status_code == 200


def test_archiving_and_deleting_instance_preserve_history_but_clear_draft(client):
    data = _bootstrap(client)
    workspace_id = data["current_workspace_id"]
    expert = _create_expert(client)
    instance = _add_instance(client, workspace_id, expert["id"])
    conversation = _create_conversation(client, workspace_id)
    assert _attach(client, conversation["id"], instance["id"]).status_code == 200

    assert client.post(f"/api/workbench/workspace-experts/{instance['id']}/archive").status_code == 200
    snapshot = client.get(f"/api/workbench/conversations/{conversation['id']}/snapshot").json()
    participant = snapshot["conversation"]["participants"][0]
    assert participant["workspace_expert_archived_at"]
    assert snapshot["conversation"]["next_composition"] is None
    archived_read = _participants(client, conversation["id"])
    assert archived_read[0]["workspace_expert_archived_at"]

    deleted = client.delete(f"/api/workbench/workspace-experts/{instance['id']}")
    assert deleted.status_code == 204, deleted.text
    snapshot = client.get(f"/api/workbench/conversations/{conversation['id']}/snapshot").json()
    assert snapshot["conversation"]["participants"] == []
    assert snapshot["conversation"]["next_composition"] is None

    assert client.post(f"/api/workbench/conversations/{conversation['id']}/archive").status_code == 200
    assert client.delete(f"/api/workbench/conversations/{conversation['id']}").status_code == 204
    with client.app.state.store.sessions() as session:
        count = session.execute(
            sqlite3_text("SELECT COUNT(*) FROM conversation_participants"),
        ).scalar_one()
        assert count == 0


def test_0021_to_0022_adds_participants_and_cascades_cleanup(tmp_path: Path):
    data_dir = tmp_path / "agent"
    data_dir.mkdir()
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    initialize_empty_contract(database_url, data_dir)
    run_migrations(database_url, REVISION_0021)
    assert current_migration_revision(database_url) == REVISION_0021

    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(
            "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
            "VALUES ('ws-f03', 'F03', ?, 'user', ?, ?, ?)",
            ((tmp_path / "workspace").as_posix(), NOW, NOW, NOW),
        )
        connection.execute(
            "INSERT INTO experts (id, kind, name, prompt, model, agent_home, source_workspace_id, "
            "working_root, created_at, updated_at) "
            "VALUES ('expert-f03', 'custom', 'F03 专家', '提示词', 'model', '/tmp/expert-f03', "
            "'ws-f03', ?, ?, ?)",
            ((tmp_path / "workspace").as_posix(), NOW, NOW),
        )
        connection.execute(
            "INSERT INTO workspace_experts (id, workspace_id, expert_id, expert_revision, "
            "config_overrides, runtime_home, created_at, updated_at) "
            "VALUES ('instance-f03', 'ws-f03', 'expert-f03', 1, '{}', '/tmp/instance-f03', ?, ?)",
            (NOW, NOW),
        )
        connection.execute(
            "INSERT INTO conversations (id, workspace_id, expert_owner_id, title, title_source, "
            "provider_id, model, thinking, reasoning_level, archived_at, created_at, updated_at) "
            "VALUES ('conversation-f03', 'ws-f03', NULL, '历史会话', 'manual', NULL, NULL, NULL, "
            "NULL, NULL, ?, ?)",
            (NOW, NOW),
        )
        connection.commit()

    run_migrations(database_url, "head")
    assert current_migration_revision(database_url) == REVISION_0022
    assert FUNCTIONAL_HEAD == REVISION_0022
    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert "conversation_participants" in tables
        columns = {row[1] for row in connection.execute("PRAGMA table_info(conversations)")}
        assert "next_composition" in columns
        indexes = {row[1] for row in connection.execute("PRAGMA index_list('conversation_participants')")}
        assert "uq_conversation_participants_pair" in indexes
        foreign_keys = {
            (row[2], row[3], row[6])
            for row in connection.execute("PRAGMA foreign_key_list('conversation_participants')")
        }
        assert ("conversations", "conversation_id", "CASCADE") in foreign_keys
        assert ("workspace_experts", "workspace_expert_id", "CASCADE") in foreign_keys

        connection.execute(
            "INSERT INTO conversation_participants "
            "(id, conversation_id, workspace_expert_id, role, created_at) "
            "VALUES ('participant-f03', 'conversation-f03', 'instance-f03', 'participant', ?)",
            (NOW,),
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO conversation_participants "
                "(id, conversation_id, workspace_expert_id, role, created_at) "
                "VALUES ('participant-duplicate', 'conversation-f03', 'instance-f03', 'participant', ?)",
                (NOW,),
            )
        connection.execute(
            "UPDATE conversations SET next_composition = ? WHERE id = 'conversation-f03'",
            ('{"primary_workspace_expert_id": "instance-f03", "participant_workspace_expert_ids": ["instance-f03"]}',),
        )
        connection.commit()

    downgrade_migrations(database_url, REVISION_0021)
    assert current_migration_revision(database_url) == REVISION_0021
    with sqlite3.connect(database) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert "conversation_participants" not in tables
        assert "next_composition" not in {row[1] for row in connection.execute("PRAGMA table_info(conversations)")}
    run_migrations(database_url, "head")
    assert current_migration_revision(database_url) == FUNCTIONAL_HEAD


def sqlite3_text(value: str):
    from sqlalchemy import text

    return text(value)
