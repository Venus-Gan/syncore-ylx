from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import authorized_client, create_test_app, operation_id
from sqlalchemy import select

from db_models import ExecutionSnapshotRecord, RunAttemptRecord

NOW = "2026-12-10T00:00:00+00:00"


def test_run_composition_is_canonical_hashed_and_strict():
    from domain.run_composition import RunComposition

    composition = RunComposition.create(
        primary_kind="workspace_expert",
        primary_id="we-primary",
        participant_workspace_expert_ids=["we-primary", "we-other", "we-primary"],
        requested_revision=3,
        created_at=NOW,
    )
    assert composition.participant_workspace_expert_ids == ("we-primary", "we-other")
    assert len(composition.hash) == 64
    payload = composition.to_dict()
    assert payload == {
        "primary_kind": "workspace_expert",
        "primary_id": "we-primary",
        "participant_workspace_expert_ids": ["we-primary", "we-other"],
        "requested_revision": 3,
        "created_at": NOW,
        "hash": composition.hash,
    }
    assert RunComposition.from_dict(payload) == composition

    tampered = dict(payload)
    tampered["participant_workspace_expert_ids"] = ["we-primary"]
    with pytest.raises(ValueError, match="hash"):
        RunComposition.from_dict(tampered)

    with pytest.raises(ValueError, match="主执行者"):
        RunComposition.create(
            primary_kind="workspace_expert",
            primary_id="we-primary",
            participant_workspace_expert_ids=["we-other"],
            requested_revision=1,
            created_at=NOW,
        )
    with pytest.raises(ValueError, match="revision"):
        RunComposition.create(
            primary_kind="workspace",
            primary_id="ws-1",
            participant_workspace_expert_ids=[],
            requested_revision=0,
            created_at=NOW,
        )


def test_legacy_composition_has_scope_identity_and_no_participants():
    from domain.run_composition import RunComposition

    composition = RunComposition.legacy(
        scope_kind="workspace_expert",
        scope_id="we-legacy",
        requested_revision=2,
        created_at=NOW,
    )
    assert composition.primary_kind == "workspace_expert"
    assert composition.primary_id == "we-legacy"
    assert composition.participant_workspace_expert_ids == ()
    assert len(composition.hash) == 64
    assert RunComposition.from_dict(composition.to_dict()) == composition


def _events(client, run_id: str, stop: str = "run.completed"):
    events = []
    with client.stream("GET", f"/api/workbench/runs/{run_id}/events?after=0") as response:
        assert response.status_code == 200, response.text
        event_type = ""
        for line in response.iter_lines():
            if line.startswith("event: "):
                event_type = line[7:]
            elif line.startswith("data: "):
                event = json.loads(line[6:])
                events.append(event)
                if event_type == stop:
                    return events
    return events


def _create_expert(client, name: str = "F09 专家") -> dict:
    response = client.post(
        "/api/workbench/experts",
        json={"name": name, "prompt": "你是 F09 专家。", "model": "fake-model"},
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


def _conversation(client, workspace_id: str, title: str) -> dict:
    response = client.post(
        "/api/workbench/conversations",
        json={"title": title, "workspace_id": workspace_id},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _attach(client, conversation_id: str, instance_id: str) -> None:
    response = client.post(
        f"/api/workbench/conversations/{conversation_id}/participants",
        json={"workspace_expert_id": instance_id},
    )
    assert response.status_code == 200, response.text


def _set_composition(client, conversation_id: str, primary: str | None, participants: list[str]):
    return client.patch(
        f"/api/workbench/conversations/{conversation_id}/next-composition",
        json={
            "primary_workspace_expert_id": primary,
            "participant_workspace_expert_ids": participants,
        },
    )


def _run(client, conversation_id: str, operation: str):
    response = client.post(
        f"/api/workbench/conversations/{conversation_id}/runs",
        json={"message": "short", "operation_id": operation_id(operation)},
    )
    assert response.status_code == 202, response.text
    payload = response.json()["run"]
    events = _events(client, payload["id"])
    return payload, events


def _attempt_and_snapshot(store, run_id: str):
    with store.sessions() as session:
        attempt = session.scalar(select(RunAttemptRecord).where(RunAttemptRecord.run_id == run_id))
        assert attempt is not None
        snapshot = session.get(ExecutionSnapshotRecord, attempt.execution_snapshot_id)
        assert snapshot is not None
    return attempt, snapshot


def test_run_admission_freezes_workspace_composition_and_old_run_is_immutable(settings):
    from db_models import RunEventRecord

    app = create_test_app(settings)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        conversation = _conversation(client, workspace_id, "普通组合")
        run, events = _run(client, conversation["id"], "f09-plain")

        composition = run["composition"]
        assert composition["primary_kind"] == "workspace"
        assert composition["primary_id"] == workspace_id
        assert composition["participant_workspace_expert_ids"] == []
        assert composition["requested_revision"] >= 1
        assert composition["created_at"]
        assert len(composition["hash"]) == 64

        attempt, snapshot = _attempt_and_snapshot(app.state.store, run["id"])
        assert snapshot.composition_json == composition
        selected = [event for event in events if event["type"] == "run.composition_selected"]
        assert len(selected) == 1
        assert selected[0]["run_id"] == run["id"]
        assert selected[0]["attempt_id"] == attempt.id
        assert selected[0]["payload"]["run_id"] == run["id"]
        assert selected[0]["payload"]["attempt_id"] == attempt.id
        assert selected[0]["payload"]["composition_hash"] == composition["hash"]

        expert = _create_expert(client)
        instance = _add_instance(client, workspace_id, expert["id"])
        _attach(client, conversation["id"], instance["id"])
        changed = _set_composition(client, conversation["id"], instance["id"], [instance["id"]])
        assert changed.status_code == 200, changed.text

        old = client.get(f"/api/workbench/runs/{run['id']}").json()
        assert old["composition"] == composition
        assert old["attempts"][0]["snapshot"]["composition"] == composition
        with app.state.store.sessions() as session:
            stored = session.scalar(
                select(RunEventRecord).where(
                    RunEventRecord.run_id == run["id"],
                    RunEventRecord.type == "run.composition_selected",
                )
            )
            assert stored is not None
            assert stored.attempt_id == attempt.id


def test_workspace_expert_composition_and_participant_roster_are_frozen(settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        conversation = _conversation(client, workspace_id, "专家组合")
        first_expert = _create_expert(client, "第一位专家")
        second_expert = _create_expert(client, "第二位专家")
        first = _add_instance(client, workspace_id, first_expert["id"])
        second = _add_instance(client, workspace_id, second_expert["id"])
        _attach(client, conversation["id"], first["id"])
        _attach(client, conversation["id"], second["id"])

        assert _set_composition(client, conversation["id"], None, [first["id"], second["id"]]).status_code == 200
        owner_run, _ = _run(client, conversation["id"], "f09-roster")
        owner = owner_run["composition"]
        assert owner["primary_kind"] == "workspace"
        assert owner["primary_id"] == workspace_id
        assert owner["participant_workspace_expert_ids"] == [first["id"], second["id"]]

        assert _set_composition(client, conversation["id"], first["id"], [first["id"], second["id"]]).status_code == 200
        expert_run, _ = _run(client, conversation["id"], "f09-expert")
        frozen = expert_run["composition"]
        assert frozen["primary_kind"] == "workspace_expert"
        assert frozen["primary_id"] == first["id"]
        assert frozen["participant_workspace_expert_ids"] == [first["id"], second["id"]]
        attempt, snapshot = _attempt_and_snapshot(app.state.store, expert_run["id"])
        assert snapshot.scope_kind == "workspace_expert"
        assert snapshot.scope_id == first["id"]
        assert snapshot.composition_json == frozen
        assert attempt.execution_snapshot_id

        # 草稿切到另一位专家后，旧 Run 的 Run/Snapshot 组合仍不变。
        assert (
            _set_composition(client, conversation["id"], second["id"], [first["id"], second["id"]]).status_code == 200
        )
        old_run = client.get(f"/api/workbench/runs/{expert_run['id']}").json()
        assert old_run["composition"] == frozen
        assert old_run["attempts"][0]["snapshot"]["composition"] == frozen

        next_run, _ = _run(client, conversation["id"], "f09-switched")
        assert next_run["composition"]["primary_id"] == second["id"]


def test_ask_expert_parent_run_keeps_its_request_level_composition(settings):
    from test_h2_f05_ask_expert import AskExpertRuntime

    runtime = AskExpertRuntime(settings)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        conversation = bootstrap["snapshot"]["conversation"]
        expert = _create_expert(client, "父 Run 子调用专家")
        instance = _add_instance(client, workspace_id, expert["id"])
        runtime.workspace_expert_id = instance["id"]

        response = client.post(
            f"/api/workbench/conversations/{conversation['id']}/runs",
            json={"message": "ASK_EXPERT", "operation_id": operation_id("f09-ask-parent")},
        )
        assert response.status_code == 202, response.text
        run = response.json()["run"]
        _events(client, run["id"])

        parent = client.get(f"/api/workbench/runs/{run['id']}").json()
        assert parent["composition"]["primary_kind"] == "workspace"
        assert parent["composition"]["participant_workspace_expert_ids"] == []
        assert parent["attempts"][0]["snapshot"]["composition"] == parent["composition"]


def _migration_script():
    from pathlib import Path

    from alembic.config import Config
    from alembic.script import ScriptDirectory

    root = Path(__file__).resolve().parents[1]
    config = Config()
    config.set_main_option("script_location", str(root / "migrations"))
    return ScriptDirectory.from_config(config)


def _seed_0026_run(database) -> None:
    import sqlite3

    now = "2026-12-10T00:00:00+00:00"
    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(
            "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
            "VALUES ('workspace-f09', 'F09', '/tmp/f09', 'user', ?, ?, ?)",
            (now, now, now),
        )
        connection.execute(
            "INSERT INTO conversations (id, workspace_id, expert_owner_id, title, title_source, "
            "provider_id, model, thinking, reasoning_level, archived_at, created_at, updated_at) "
            "VALUES ('conversation-f09', 'workspace-f09', NULL, '迁移会话', 'manual', "
            "NULL, NULL, NULL, NULL, NULL, ?, ?)",
            (now, now),
        )
        connection.execute(
            "INSERT INTO runs (id, conversation_id, operation_id, status, seq, error, workspace_id, "
            "runtime_id, scope_kind, scope_id, provider_id, model, thinking, reasoning_level, "
            "a2ui_enabled, usage, runtime_revision, config_hash, created_at, updated_at) "
            "VALUES ('run-f09', 'conversation-f09', 'operation-f09-12345678', 'succeeded', 2, NULL, "
            "'workspace-f09', 'runtime-f09', 'workspace', 'workspace-f09', NULL, 'model-f09', NULL, "
            "NULL, 1, NULL, 4, 'config-f09', ?, ?)",
            (now, now),
        )
        connection.execute(
            "INSERT INTO execution_snapshots (id, run_id, scope_kind, scope_id, workspace_id, runtime_id, "
            "provider_id, model, thinking, reasoning_level, runtime_revision, config_hash, policy_hash, "
            "policy, resolved_capabilities, working_root, runtime_home, memory_namespace, a2ui_enabled, "
            "created_at) VALUES ('snapshot-f09', 'run-f09', 'workspace', 'workspace-f09', 'workspace-f09', "
            "'runtime-f09', NULL, 'model-f09', NULL, NULL, 4, 'config-f09', '', '{}', '{}', '', '', '', 1, ?)",
            (now,),
        )
        connection.execute(
            "INSERT INTO run_attempts (id, run_id, execution_snapshot_id, attempt_no, parent_attempt_id, "
            "status, error, usage, unknown_side_effects, created_at, started_at, ended_at, updated_at) "
            "VALUES ('attempt-f09', 'run-f09', 'snapshot-f09', 1, NULL, 'succeeded', NULL, NULL, 0, ?, ?, ?, ?)",
            (now, now, now, now),
        )
        connection.commit()


def test_0027_backfills_legacy_composition_and_roundtrips_migration(tmp_path):
    import sqlite3

    from contract_gate import initialize_empty_contract
    from domain.run_composition import RunComposition
    from migration_revisions import REVISION_0026, REVISION_0027, REVISION_0028
    from migrations_runner import current_migration_revision, downgrade_migrations, run_migrations

    data_dir = tmp_path / "agent"
    data_dir.mkdir()
    database = data_dir / "workbench.db"
    database_url = f"sqlite:///{database.as_posix()}"
    initialize_empty_contract(database_url, data_dir)
    run_migrations(database_url, REVISION_0026)
    _seed_0026_run(database)

    run_migrations(database_url, "head")
    assert current_migration_revision(database_url) == REVISION_0028
    script = _migration_script()
    assert script.get_heads() == [REVISION_0028]
    assert script.get_revision(REVISION_0027).down_revision == REVISION_0026

    with sqlite3.connect(database) as connection:
        raw_run = connection.execute("SELECT composition_json FROM runs WHERE id = 'run-f09'").fetchone()[0]
        raw_snapshot = connection.execute(
            "SELECT composition_json FROM execution_snapshots WHERE id = 'snapshot-f09'"
        ).fetchone()[0]
    assert raw_run == raw_snapshot
    composition = RunComposition.from_dict(json.loads(raw_run))
    assert composition.primary_kind == "workspace"
    assert composition.primary_id == "workspace-f09"
    assert composition.participant_workspace_expert_ids == ()
    assert composition.requested_revision == 4
    assert composition.created_at == "2026-12-10T00:00:00+00:00"

    downgrade_migrations(database_url, REVISION_0026)
    assert current_migration_revision(database_url) == REVISION_0026
    with sqlite3.connect(database) as connection:
        run_columns = {row[1] for row in connection.execute("PRAGMA table_info('runs')")}
        snapshot_columns = {row[1] for row in connection.execute("PRAGMA table_info('execution_snapshots')")}
    assert "composition_json" not in run_columns
    assert "composition_json" not in snapshot_columns
    assert "system_prompt" not in snapshot_columns

    run_migrations(database_url, "head")
    with sqlite3.connect(database) as connection:
        raw_run_again = connection.execute("SELECT composition_json FROM runs WHERE id = 'run-f09'").fetchone()[0]
    assert RunComposition.from_dict(json.loads(raw_run_again)) == composition


def test_archived_expert_replay_returns_original_run_before_resolving_composition(settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        conversation = _conversation(client, workspace_id, "归档后重放")
        expert = _create_expert(client, "重放专家")
        instance = _add_instance(client, workspace_id, expert["id"])
        _attach(client, conversation["id"], instance["id"])
        assert _set_composition(client, conversation["id"], instance["id"], [instance["id"]]).status_code == 200

        operation = operation_id("f09-replay")
        first = client.post(
            f"/api/workbench/conversations/{conversation['id']}/runs",
            json={"message": "short", "operation_id": operation},
        )
        assert first.status_code == 202, first.text
        original = first.json()["run"]
        _events(client, original["id"])
        assert original["composition"]["primary_kind"] == "workspace_expert"
        original_composition = original["composition"]

        assert client.post(f"/api/workbench/experts/{expert['id']}/archive").status_code == 200
        replay = client.post(
            f"/api/workbench/conversations/{conversation['id']}/runs",
            json={"message": "short", "operation_id": operation},
        )
        assert replay.status_code == 202, replay.text
        body = replay.json()
        assert body["idempotent_replay"] is True
        assert body["run"]["id"] == original["id"]
        assert body["run"]["composition"] == original_composition
        assert body["run"]["attempts"][0]["snapshot"]["composition"] == original_composition

        stored = client.get(f"/api/workbench/runs/{original['id']}").json()
        assert stored["composition"] == original_composition
        assert stored["attempts"][0]["snapshot"]["composition"] == original_composition


def test_corrupt_composition_does_not_silently_fall_back_to_legacy(settings):
    import sqlite3

    app = create_test_app(settings)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        conversation = _conversation(client, bootstrap["current_workspace_id"], "损坏组合")
        run, _ = _run(client, conversation["id"], "f09-corrupt")
        database = Path(app.state.settings.resolved_database_url.removeprefix("sqlite:///"))
        with sqlite3.connect(database) as connection:
            connection.execute(
                "UPDATE runs SET composition_json = ? WHERE id = ?",
                ('{"primary_kind": "workspace"}', run["id"]),
            )
            connection.execute(
                "UPDATE execution_snapshots SET composition_json = ? WHERE run_id = ?",
                ('{"primary_kind": "workspace"}', run["id"]),
            )
            connection.commit()

        stored = client.get(f"/api/workbench/runs/{run['id']}").json()
        assert stored["composition"] is None
        assert stored["attempts"][0]["snapshot"]["composition"] is None
        # 失败关闭不是回退 legacy：损坏行没有合法的 primary_id/hash，不再派生可用组合。
        assert stored["composition"] != {"primary_kind": "workspace", "primary_id": bootstrap["current_workspace_id"]}


def test_retry_and_cancel_keep_run_and_attempt_composition(settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        conversation = _conversation(client, workspace_id, "重试取消组合")
        run, _ = _run(client, conversation["id"], "f09-retry")
        store = app.state.store
        frozen = run["composition"]

        retried, _ = store.retry_run(run["id"])
        retry_snapshot = store.get_run_with_attempts(retried.id)
        attempts = retry_snapshot._attempts
        assert len(attempts) == 2
        assert retry_snapshot.composition_json == frozen
        assert all(attempt._snapshot.composition_json == frozen for attempt in attempts)
        assert store.get_run(run["id"]).composition_json == frozen

        cancel_conversation = _conversation(client, workspace_id, "取消组合")
        pending, _ = store.create_run(cancel_conversation["id"], operation_id("f09-cancel"), "hold")
        cancel_composition = pending.composition_json
        assert cancel_composition is not None
        cancelled = client.post(f"/api/workbench/runs/{pending.id}/cancel")
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["status"] == "cancelled"
        assert store.get_run(pending.id).composition_json == cancel_composition
        cancel_attempt = store.get_run_with_attempts(pending.id)._attempts[0]
        assert cancel_attempt._snapshot.composition_json == cancel_composition
