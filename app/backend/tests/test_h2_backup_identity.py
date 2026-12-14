from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest
from conftest import authorized_client, create_test_app, operation_id
from test_h2_ticket09_acceptance import _seed_pre_h2

from backup import BackupError, backup_host_database, create_migration_baseline, remove_restore
from contract_gate import prepare_runtime_migration
from migration_revisions import FUNCTIONAL_HEAD, REVISION_0017, REVISION_0026, REVISION_0028
from migrations_runner import downgrade_migrations


def _workspace_expert_run(settings, *, delete=False):
    with authorized_client(create_test_app(settings)) as client:
        data = client.get("/api/workbench/bootstrap").json()
        workspace_id = data["current_workspace_id"]
        conversation_id = data["snapshot"]["conversation"]["id"]
        conversation = f"/api/workbench/conversations/{conversation_id}"
        expert = client.post("/api/workbench/experts", json={"name": "备份专家", "prompt": "执行测试", "model": "fake"})
        assert expert.status_code == 201, expert.text
        instance = client.post(
            "/api/workbench/workspace-experts", json={"workspace_id": workspace_id, "expert_id": expert.json()["id"]}
        )
        assert instance.status_code == 201, instance.text
        instance_id = instance.json()["id"]
        assert client.post(f"{conversation}/participants", json={"workspace_expert_id": instance_id}).status_code == 200
        draft = client.patch(
            f"{conversation}/next-composition",
            json={"primary_workspace_expert_id": instance_id, "participant_workspace_expert_ids": [instance_id]},
        )
        assert draft.status_code == 200, draft.text
        started = client.post(
            f"{conversation}/runs", json={"message": "short", "operation_id": operation_id("backup-main")}
        )
        assert started.status_code == 202, started.text
        run_id = started.json()["run"]["id"]
        events = client.get(f"/api/workbench/runs/{run_id}/events")
        assert "event: run.completed" in events.text
        if delete:
            path = f"/api/workbench/workspace-experts/{instance_id}"
            assert client.post(f"{path}/archive").status_code == 200
            assert client.delete(path).status_code == 204
    return run_id, conversation_id, workspace_id, instance_id


@pytest.mark.parametrize("revision", [REVISION_0026, REVISION_0028, FUNCTIONAL_HEAD])
@pytest.mark.parametrize("delete", [False, True], ids=["live", "deleted"])
def test_workspace_expert_main_backup_round_trip(tmp_path, settings, revision, delete):
    run_id, conversation_id, workspace_id, instance_id = _workspace_expert_run(settings, delete=delete)
    if revision != FUNCTIONAL_HEAD:
        downgrade_migrations(settings.resolved_database_url, revision)
    result = create_migration_baseline(settings.resolved_database_path, tmp_path / "backups", temp_parent=tmp_path)
    try:
        assert result.baseline["schema_version"] == revision
        assert result.baseline["runtime_id_mapping"] == [
            {
                "run_id": run_id,
                "conversation_id": conversation_id,
                "runtime_id": instance_id,
                "runtime_kind": "workspace_expert",
                "runtime_owner_id": instance_id,
                "conversation_owner_kind": "workspace",
                "conversation_owner_id": workspace_id,
            }
        ]
        assert result.baseline["ownership"]["runs"]["by_runtime_kind"] == {"workspace_expert": 1}
        assert result.restore.integrity_check == "ok"
        assert result.restore.foreign_key_violations == 0
        with closing(sqlite3.connect(result.restore.database_path)) as db:
            assert db.execute("SELECT COUNT(*) FROM workspace_experts").fetchone() == (0 if delete else 1,)
            assert db.execute(
                "SELECT s.scope_kind, s.scope_id, s.workspace_id, s.runtime_id FROM run_attempts a "
                "JOIN execution_snapshots s ON s.id = a.execution_snapshot_id AND s.run_id = a.run_id "
                "WHERE a.run_id = ?",
                (run_id,),
            ).fetchall() == [("workspace_expert", instance_id, workspace_id, instance_id)]
    finally:
        remove_restore(result.restore)


def test_legacy_0017_backup_without_scope_columns(tmp_path):
    data_dir, _ = _seed_pre_h2(tmp_path)
    database = data_dir / "workbench.db"
    prepare_runtime_migration(f"sqlite:///{database.as_posix()}", data_dir)
    with closing(sqlite3.connect(database)) as db:
        db.executescript(
            "DROP INDEX ix_runs_scope;ALTER TABLE runs DROP COLUMN scope_id;ALTER TABLE runs DROP COLUMN scope_kind;"
        )
    result = create_migration_baseline(database, tmp_path / "backups", temp_parent=tmp_path)
    try:
        assert result.baseline["schema_version"] == REVISION_0017
        assert result.baseline["ownership"]["runs"]["by_runtime_kind"] == {"workspace": 1, "expert": 1}
        assert result.restore.integrity_check == "ok"
        assert result.restore.foreign_key_violations == 0
    finally:
        remove_restore(result.restore)


@pytest.mark.parametrize(
    ("delete", "mutation"),
    [
        (False, "UPDATE runs SET scope_kind = 'workspace'"),
        (False, "UPDATE runs SET scope_id = 'wrong'"),
        (False, "UPDATE runs SET workspace_id = NULL"),
        (False, "UPDATE runs SET scope_id = 'missing', runtime_id = 'missing'"),
        (False, "UPDATE conversations SET workspace_id = NULL, expert_owner_id = (SELECT id FROM experts)"),
        (True, "UPDATE runs SET status = 'running'"),
        (True, "UPDATE execution_snapshots SET scope_id = 'wrong'"),
        (True, "UPDATE execution_snapshots SET workspace_id = 'wrong'"),
        (True, "UPDATE execution_snapshots SET runtime_id = 'wrong'"),
        (True, "DELETE FROM run_attempts"),
    ],
)
def test_backup_rejects_invalid_workspace_expert_identity(tmp_path, settings, delete, mutation):
    _workspace_expert_run(settings, delete=delete)
    with closing(sqlite3.connect(settings.resolved_database_path)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        assert db.execute(mutation).rowcount == 1
        db.commit()
    with pytest.raises(BackupError) as error:
        backup_host_database(settings.resolved_database_path, tmp_path / "backups")
    assert error.value.code == "runtime_mapping_missing"


def test_backup_rejects_instance_in_another_workspace(tmp_path, settings):
    _workspace_expert_run(settings)
    with authorized_client(create_test_app(settings)) as client:
        other = client.post(
            "/api/workbench/workspaces", json={"name": "其他工作区", "root_path": str(tmp_path / "other")}
        ).json()
    with closing(sqlite3.connect(settings.resolved_database_path)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        assert db.execute("UPDATE workspace_experts SET workspace_id = ?", (other["id"],)).rowcount == 1
        db.commit()
    with pytest.raises(BackupError) as error:
        backup_host_database(settings.resolved_database_path, tmp_path / "backups")
    assert error.value.code == "runtime_mapping_missing"
