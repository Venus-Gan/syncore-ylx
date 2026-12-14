from __future__ import annotations

import asyncio
import os
import sqlite3
from pathlib import Path

import pytest
from conftest import POSIX_ONLY, assert_private_mode, authorized_client, create_test_app, operation_id

from application.workspace_experts.use_cases import validate_config_overrides
from contract_gate import initialize_empty_contract
from errors import ValidationError, WorkbenchError
from migration_revisions import FUNCTIONAL_HEAD
from migrations_runner import current_migration_revision, run_migrations
from schemas import WorkspaceExpertUpdate

NOW = "2026-12-10T00:00:00+00:00"


def _bootstrap(client) -> dict:
    response = client.get("/api/workbench/bootstrap")
    assert response.status_code == 200, response.text
    return response.json()


def _create_expert(client, name: str = "工作区专家") -> dict:
    response = client.post(
        "/api/workbench/experts",
        json={"name": name, "prompt": "你是工作区协作专家。"},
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


def _add_instance(
    client,
    workspace_id: str,
    expert_id: str,
    config_overrides: dict | None = None,
) -> dict:
    body: dict = {"workspace_id": workspace_id, "expert_id": expert_id}
    if config_overrides is not None:
        body["config_overrides"] = config_overrides
    response = client.post("/api/workbench/workspace-experts", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _create_workspace_conversation(client, workspace_id: str) -> dict:
    response = client.post(
        "/api/workbench/conversations",
        json={"title": "工作区会话", "workspace_id": workspace_id},
    )
    assert response.status_code == 200, response.text
    return response.json()


@POSIX_ONLY
def test_add_workspace_expert_fixes_revision_and_creates_private_runtime_home(client):
    data = _bootstrap(client)
    workspace_id = data["current_workspace_id"]
    expert = _create_expert(client)
    instance = _add_instance(
        client,
        workspace_id,
        expert["id"],
        config_overrides={"prompt": "实例覆盖提示词"},
    )

    assert instance["workspace_id"] == workspace_id
    assert instance["expert_id"] == expert["id"]
    assert instance["expert_revision"] == expert["runtime_revision"]
    assert instance["config_overrides"] == {"prompt": "实例覆盖提示词"}
    assert instance["archived_at"] is None
    expected_home = (
        client.app.state.settings.data_dir / "workspaces" / workspace_id / "runtime" / "participants" / instance["id"]
    )
    assert Path(instance["runtime_home"]) == expected_home.resolve()
    assert_private_mode(instance["runtime_home"])

    loaded = client.get(f"/api/workbench/workspace-experts/{instance['id']}")
    assert loaded.status_code == 200, loaded.text
    assert loaded.json()["id"] == instance["id"]
    listed = client.get(
        "/api/workbench/workspace-experts",
        params={"workspace_id": workspace_id},
    )
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()] == [instance["id"]]

    updated_expert = client.patch(
        f"/api/workbench/experts/{expert['id']}",
        json={"prompt": "Expert 新提示词"},
    )
    assert updated_expert.status_code == 200, updated_expert.text
    assert updated_expert.json()["runtime_revision"] > expert["runtime_revision"]
    unchanged = client.get(f"/api/workbench/workspace-experts/{instance['id']}").json()
    assert unchanged["expert_revision"] == instance["expert_revision"]

    synced = client.post(f"/api/workbench/workspace-experts/{instance['id']}/sync")
    assert synced.status_code == 200, synced.text
    assert synced.json()["expert_revision"] == updated_expert.json()["runtime_revision"]
    assert synced.json()["config_overrides"] == {"prompt": "实例覆盖提示词"}


OVERRIDE_FIELDS = ("prompt", "model", "provider_id", "thinking", "reasoning_level")


@pytest.mark.parametrize("field", OVERRIDE_FIELDS)
def test_validate_config_overrides_omits_explicit_null(field):
    assert validate_config_overrides({field: None}) == {}


@pytest.mark.parametrize(
    "invalid",
    [{"unknown": None}, {"prompt": ""}, {"model": "  "}, {"prompt": 123}, {"thinking": "false"}],
)
def test_validate_config_overrides_rejects_invalid_values(invalid):
    with pytest.raises(ValidationError) as error:
        validate_config_overrides(invalid)
    assert error.value.code == "workspace_expert_config_invalid"


def test_workspace_expert_commands_persist_only_explicit_values(client):
    services = client.app.state.services
    commands = services.workspace_expert_commands
    workspace_id = _bootstrap(client)["current_workspace_id"]
    expert = _create_expert(client)
    cleared = dict.fromkeys(OVERRIDE_FIELDS)
    instance = client.portal.call(
        lambda: commands.create(workspace_id=workspace_id, expert_id=expert["id"], config_overrides=cleared)
    )
    assert services.workspace_experts.get(instance.id).config_overrides == {}
    overrides = {**cleared, "thinking": False}
    assert validate_config_overrides(overrides) == {"thinking": False}
    client.portal.call(commands.update_config, instance.id, overrides)
    assert services.workspace_experts.get(instance.id).config_overrides == {"thinking": False}
    client.portal.call(commands.update_config, instance.id, cleared)
    assert services.workspace_experts.get(instance.id).config_overrides == {}


def test_request_dump_preserves_explicit_null_for_application_validation():
    body = WorkspaceExpertUpdate.model_validate({"config_overrides": {"model": None}})
    assert body.config_overrides.model_dump(exclude_unset=True) == {"model": None}


def test_http_rejects_string_thinking_override(client):
    response = client.patch("/api/workbench/workspace-experts/unused", json={"config_overrides": {"thinking": "false"}})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "workspace_expert_config_invalid"


def test_create_workspace_expert_ignores_explicit_null_overrides_from_legacy_clients(client):
    workspace_id = _bootstrap(client)["current_workspace_id"]
    expert = _create_expert(client)
    instance = _add_instance(
        client,
        workspace_id,
        expert["id"],
        config_overrides=dict.fromkeys(OVERRIDE_FIELDS),
    )
    assert instance["config_overrides"] == {}
    assert client.get(f"/api/workbench/workspace-experts/{instance['id']}").json()["config_overrides"] == {}


def test_add_rejects_archived_or_missing_resources_and_duplicate_active_instance(client):
    data = _bootstrap(client)
    workspace_id = data["current_workspace_id"]
    expert = _create_expert(client)

    missing_workspace = client.post(
        "/api/workbench/workspace-experts",
        json={"workspace_id": "missing-workspace", "expert_id": expert["id"]},
    )
    assert missing_workspace.status_code == 404
    assert missing_workspace.json()["error"]["code"] == "workspace_not_found"

    missing_expert = client.post(
        "/api/workbench/workspace-experts",
        json={"workspace_id": workspace_id, "expert_id": "missing-expert"},
    )
    assert missing_expert.status_code == 404
    assert missing_expert.json()["error"]["code"] == "expert_not_found"

    instance = _add_instance(client, workspace_id, expert["id"])
    duplicate = client.post(
        "/api/workbench/workspace-experts",
        json={"workspace_id": workspace_id, "expert_id": expert["id"]},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "workspace_expert_exists"

    assert client.post(f"/api/workbench/experts/{expert['id']}/archive").status_code == 200
    other = _create_expert(client, "另一个专家")
    archived_reference = client.post(
        "/api/workbench/workspace-experts",
        json={"workspace_id": workspace_id, "expert_id": expert["id"]},
    )
    assert archived_reference.status_code == 409
    assert archived_reference.json()["error"]["code"] == "expert_archived"

    archived_workspace = _create_workspace(client, "待归档工作区", "f02-archived-workspace")
    assert client.post(f"/api/workbench/workspaces/{archived_workspace['id']}/archive").status_code == 200
    rejected = client.post(
        "/api/workbench/workspace-experts",
        json={"workspace_id": archived_workspace["id"], "expert_id": other["id"]},
    )
    assert rejected.status_code == 409
    assert rejected.json()["error"]["code"] == "workspace_archived"

    assert client.get(f"/api/workbench/workspace-experts/{instance['id']}").status_code == 200


@pytest.mark.parametrize("mutation", ["update_config", "sync", "archive"])
def test_runtime_closes_once_after_committed_instance_change(client, monkeypatch, mutation):
    workspace_id = _bootstrap(client)["current_workspace_id"]
    expert = _create_expert(client)
    instance = _add_instance(client, workspace_id, expert["id"])
    instance_id = instance["id"]
    path = f"/api/workbench/workspace-experts/{instance_id}"
    if mutation == "sync":
        assert client.patch(f"/api/workbench/experts/{expert['id']}", json={"prompt": "新版"}).status_code == 200
    closed = []

    async def close_runtime(runtime_id):
        closed.append(client.app.state.services.workspace_experts.get(runtime_id))

    monkeypatch.setattr(client.app.state.coordinator.runtime, "close_runtime", close_runtime)
    for _ in range(2):
        if mutation == "update_config":
            response = client.patch(path, json={"config_overrides": {"thinking": False, "model": None}})
        else:
            response = client.post(f"{path}/{mutation}")
        assert response.status_code == 200, response.text
        assert closed == [client.app.state.services.workspace_experts.get(instance_id)]
        if mutation == "update_config":
            assert closed[0].config_overrides == {"thinking": False}
        elif mutation == "sync":
            assert closed[0].expert_revision > instance["expert_revision"]
        else:
            assert closed[0].archived_at is not None


def test_config_update_is_whitelisted_and_active_run_blocks_mutations(client, monkeypatch):
    store = client.app.state.store
    data = _bootstrap(client)
    workspace_id = data["current_workspace_id"]
    expert = _create_expert(client)
    instance = _add_instance(client, workspace_id, expert["id"])

    invalid_key = client.patch(
        f"/api/workbench/workspace-experts/{instance['id']}",
        json={"config_overrides": {"filesystem_scope": "/"}},
    )
    assert invalid_key.status_code == 422
    assert invalid_key.json()["error"]["code"] == "workspace_expert_config_invalid"
    invalid_type = client.patch(
        f"/api/workbench/workspace-experts/{instance['id']}",
        json={"config_overrides": {"prompt": 123}},
    )
    assert invalid_type.status_code == 422
    assert invalid_type.json()["error"]["code"] == "workspace_expert_config_invalid"

    updated = client.patch(
        f"/api/workbench/workspace-experts/{instance['id']}",
        json={"config_overrides": {"prompt": "更新后的覆盖", "thinking": False}},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["config_overrides"] == {"prompt": "更新后的覆盖", "thinking": False}
    assert updated.json()["expert_revision"] == instance["expert_revision"]

    conversation = _create_workspace_conversation(client, workspace_id)
    run, _ = store.create_run(conversation["id"], operation_id("f02-active"), "hold")
    closed = []

    async def close_runtime(runtime_id):
        closed.append(runtime_id)

    monkeypatch.setattr(client.app.state.coordinator.runtime, "close_runtime", close_runtime)
    blocked_update = client.patch(
        f"/api/workbench/workspace-experts/{instance['id']}",
        json={"config_overrides": {"prompt": "活动中禁止"}},
    )
    assert blocked_update.status_code == 409
    assert blocked_update.json()["error"]["code"] == "workspace_expert_busy"
    blocked_sync = client.post(f"/api/workbench/workspace-experts/{instance['id']}/sync")
    assert blocked_sync.status_code == 409
    assert blocked_sync.json()["error"]["code"] == "workspace_expert_busy"
    blocked_archive = client.post(f"/api/workbench/workspace-experts/{instance['id']}/archive")
    assert blocked_archive.status_code == 409
    assert blocked_archive.json()["error"]["code"] == "workspace_expert_busy"
    assert closed == []
    assert client.get(f"/api/workbench/workspace-experts/{instance['id']}").json() == updated.json()

    store.transition(run.id, "pending", "cancelled")
    archived = client.post(f"/api/workbench/workspace-experts/{instance['id']}/archive")
    assert archived.status_code == 200, archived.text
    assert archived.json()["archived_at"]
    active = client.get(
        "/api/workbench/workspace-experts",
        params={"workspace_id": workspace_id},
    )
    assert active.json() == []
    history = client.get(
        "/api/workbench/workspace-experts",
        params={"workspace_id": workspace_id, "archived": True},
    )
    assert [item["id"] for item in history.json()] == [instance["id"]]
    assert client.get(f"/api/workbench/workspace-experts/{instance['id']}").status_code == 200

    delete_run, _ = store.create_run(
        conversation["id"],
        operation_id("f02-delete-active"),
        "hold",
    )
    blocked_delete = client.delete(f"/api/workbench/workspace-experts/{instance['id']}")
    assert blocked_delete.status_code == 409
    assert blocked_delete.json()["error"]["code"] == "workspace_expert_busy"
    store.transition(delete_run.id, "pending", "cancelled")

    # 归档释放活跃唯一键：同一 Expert 可以创建新实例，旧实例仍可读取。
    replacement = _add_instance(client, workspace_id, expert["id"])
    assert replacement["id"] != instance["id"]
    assert replacement["archived_at"] is None
    assert client.get(f"/api/workbench/workspace-experts/{instance['id']}").status_code == 200


def test_workspace_expert_is_isolated_by_workspace_and_expert_can_be_shared(client):
    data = _bootstrap(client)
    first_workspace = data["current_workspace_id"]
    second_workspace = _create_workspace(client, "第二工作区", "f02-second-workspace")["id"]
    expert = _create_expert(client)

    first = _add_instance(client, first_workspace, expert["id"])
    second = _add_instance(client, second_workspace, expert["id"])
    assert first["id"] != second["id"]
    assert first["runtime_home"] != second["runtime_home"]
    assert Path(first["runtime_home"]).is_dir()
    assert Path(second["runtime_home"]).is_dir()

    first_list = client.get(
        "/api/workbench/workspace-experts",
        params={"workspace_id": first_workspace},
    ).json()
    second_list = client.get(
        "/api/workbench/workspace-experts",
        params={"workspace_id": second_workspace},
    ).json()
    assert [item["id"] for item in first_list] == [first["id"]]
    assert [item["id"] for item in second_list] == [second["id"]]


def test_delete_requires_archive_and_only_removes_instance_owned_state(client):
    data = _bootstrap(client)
    workspace_id = data["current_workspace_id"]
    workspace_root = Path(data["workspaces"][0]["root_path"])
    expert = _create_expert(client)
    instance = _add_instance(client, workspace_id, expert["id"])
    runtime_home = Path(instance["runtime_home"])
    expert_home = Path(expert["agent_home"])
    workspace_runtime = runtime_home.parents[1]
    (runtime_home / "checkpoint.txt").write_text("instance-only", encoding="utf-8")
    (workspace_root / "user-file.txt").write_text("keep", encoding="utf-8")

    not_archived = client.delete(f"/api/workbench/workspace-experts/{instance['id']}")
    assert not_archived.status_code == 409
    assert not_archived.json()["error"]["code"] == "workspace_expert_not_archived"

    assert client.post(f"/api/workbench/workspace-experts/{instance['id']}/archive").status_code == 200
    deleted = client.delete(f"/api/workbench/workspace-experts/{instance['id']}")
    assert deleted.status_code == 204, deleted.text
    assert client.get(f"/api/workbench/workspace-experts/{instance['id']}").status_code == 404
    assert not runtime_home.exists()
    assert workspace_runtime.is_dir()
    assert expert_home.is_dir()
    assert (workspace_root / "user-file.txt").read_text(encoding="utf-8") == "keep"
    assert client.get(f"/api/workbench/experts/{expert['id']}").status_code == 200


def test_delete_transaction_failure_restores_runtime_home(client, monkeypatch):
    from persistence.workspace_expert_service import WorkspaceExpertService

    data = _bootstrap(client)
    workspace_id = data["current_workspace_id"]
    expert = _create_expert(client)
    instance = _add_instance(client, workspace_id, expert["id"])
    runtime_home = Path(instance["runtime_home"])
    assert client.post(f"/api/workbench/workspace-experts/{instance['id']}/archive").status_code == 200

    original_delete_row = WorkspaceExpertService._delete_row

    def fail_delete_row(self, session, record):
        raise RuntimeError("forced delete failure")

    monkeypatch.setattr(WorkspaceExpertService, "_delete_row", fail_delete_row)
    with pytest.raises(RuntimeError, match="forced delete failure"):
        client.delete(f"/api/workbench/workspace-experts/{instance['id']}")
    monkeypatch.setattr(WorkspaceExpertService, "_delete_row", original_delete_row)

    assert client.get(f"/api/workbench/workspace-experts/{instance['id']}").status_code == 200
    assert runtime_home.is_dir()
    assert not any(path.name.startswith(".deleting-") for path in runtime_home.parent.iterdir())


def test_0018_database_upgrades_to_0020_and_enforces_active_uniqueness(tmp_path: Path):
    database = tmp_path / "agent" / "workbench.db"
    data_dir = tmp_path / "agent"
    data_dir.mkdir()
    database_url = f"sqlite:///{database.as_posix()}"
    initialize_empty_contract(database_url, data_dir)
    run_migrations(database_url, "head")
    assert current_migration_revision(database_url) == FUNCTIONAL_HEAD

    workspace_root = tmp_path / "workspace"
    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(
            "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
            "VALUES ('ws-1', '工作区', ?, 'user', ?, ?, ?)",
            (workspace_root.resolve().as_posix(), NOW, NOW, NOW),
        )
        connection.execute(
            "INSERT INTO experts "
            "(id, kind, name, prompt, model, agent_home, source_workspace_id, working_root, created_at, updated_at) "
            "VALUES ('expert-1', 'custom', '专家', '提示词', 'm', '/tmp/expert-home', 'ws-1', ?, ?, ?)",
            (workspace_root.resolve().as_posix(), NOW, NOW),
        )
        connection.execute(
            "INSERT INTO workspace_experts "
            "(id, workspace_id, expert_id, expert_revision, config_overrides, runtime_home, created_at, updated_at) "
            "VALUES ('instance-1', 'ws-1', 'expert-1', 1, '{}', '/tmp/instance-1', ?, ?)",
            (NOW, NOW),
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO workspace_experts "
                "(id, workspace_id, expert_id, expert_revision, config_overrides, "
                "runtime_home, created_at, updated_at) "
                "VALUES ('instance-2', 'ws-1', 'expert-1', 1, '{}', '/tmp/instance-2', ?, ?)",
                (NOW, NOW),
            )
        connection.execute("UPDATE workspace_experts SET archived_at = ? WHERE id = 'instance-1'", (NOW,))
        connection.execute(
            "INSERT INTO workspace_experts "
            "(id, workspace_id, expert_id, expert_revision, config_overrides, runtime_home, created_at, updated_at) "
            "VALUES ('instance-2', 'ws-1', 'expert-1', 1, '{}', '/tmp/instance-2', ?, ?)",
            (NOW, NOW),
        )
        connection.commit()


def test_delete_returns_busy_when_runtime_home_stays_locked(client, monkeypatch):
    """Windows 上目录被长期占用时应返回可重试 409，而不是 500。"""
    from persistence import workspace_expert_service as module

    data = _bootstrap(client)
    workspace_id = data["current_workspace_id"]
    expert = _create_expert(client)
    instance = _add_instance(client, workspace_id, expert["id"])
    assert client.post(f"/api/workbench/workspace-experts/{instance['id']}/archive").status_code == 200

    def raise_busy(*_args, **_kwargs):
        raise PermissionError("locked")

    monkeypatch.setattr(module, "_RENAME_RETRY_SECONDS", 0.01)
    monkeypatch.setenv("SYNCORE_DELETE_RETRY_SECONDS", "0.01")
    monkeypatch.setattr(module.os, "replace", raise_busy)
    response = client.delete(f"/api/workbench/workspace-experts/{instance['id']}")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "workspace_expert_runtime_busy"


def test_quarantine_cleanup_is_retried_on_application_restart(settings, monkeypatch):
    from persistence import workspace_expert_service as module

    app = create_test_app(settings)
    home = None
    original_rmtree = module.shutil.rmtree
    failed = False

    def fail_once(path):
        nonlocal failed
        candidate = Path(path)
        if candidate.name.startswith(".deleting-") and not failed:
            failed = True
            raise PermissionError("injected cleanup lock")
        return original_rmtree(path)

    monkeypatch.setattr(module.shutil, "rmtree", fail_once)
    with authorized_client(app) as client:
        data = _bootstrap(client)
        expert = _create_expert(client)
        instance = _add_instance(client, data["current_workspace_id"], expert["id"])
        home = Path(instance["runtime_home"])
        assert client.post(f"/api/workbench/workspace-experts/{instance['id']}/archive").status_code == 200
        response = client.delete(f"/api/workbench/workspace-experts/{instance['id']}")
        assert response.status_code == 204, response.text
        assert failed is True
        assert not home.exists()
        assert len(tuple(home.parent.glob(".deleting-*"))) == 1

    restarted = create_test_app(settings)
    with authorized_client(restarted):
        pass

    assert not home.exists()
    assert tuple(home.parent.glob(".deleting-*")) == ()


def test_delete_close_failure_preserves_instance_and_runtime_home(settings, monkeypatch):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        data = _bootstrap(client)
        expert = _create_expert(client)
        instance = _add_instance(client, data["current_workspace_id"], expert["id"])
        home = Path(instance["runtime_home"])
        assert client.post(f"/api/workbench/workspace-experts/{instance['id']}/archive").status_code == 200

        async def fail_close(_runtime_id):
            raise WorkbenchError("runtime_close_failed", "injected close failure", 409)

        monkeypatch.setattr(app.state.coordinator.runtime, "close_runtime", fail_close)
        response = client.delete(f"/api/workbench/workspace-experts/{instance['id']}")

        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "runtime_close_failed"
        assert client.get(f"/api/workbench/workspace-experts/{instance['id']}").status_code == 200
        assert home.is_dir()
        assert tuple(home.parent.glob(".deleting-*")) == ()


def test_delete_closes_runtime_before_runtime_home_quarantine(settings, monkeypatch):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        data = _bootstrap(client)
        expert = _create_expert(client)
        instance = _add_instance(client, data["current_workspace_id"], expert["id"])
        assert client.post(f"/api/workbench/workspace-experts/{instance['id']}/archive").status_code == 200
        home = Path(instance["runtime_home"])
        closed = []

        async def close_runtime(runtime_id):
            home_existed = await asyncio.to_thread(home.exists)
            closed.append({"runtime_id": runtime_id, "home_existed_before_close": home_existed})

        monkeypatch.setattr(app.state.coordinator.runtime, "close_runtime", close_runtime)
        response = client.delete(f"/api/workbench/workspace-experts/{instance['id']}")

        assert response.status_code == 204, response.text
        assert closed == [{"runtime_id": instance["id"], "home_existed_before_close": True}]
        assert not home.exists()
