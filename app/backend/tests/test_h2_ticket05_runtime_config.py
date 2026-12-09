from __future__ import annotations

import sqlite3

from conftest import operation_id

from db_models import AgentProfileRecord


def _bootstrap(client):
    response = client.get("/api/workbench/bootstrap")
    assert response.status_code == 200, response.text
    return response.json()


def _create_provider(client, provider_id: str = "runtime-provider") -> dict:
    response = client.post(
        "/api/workbench/providers",
        json={
            "id": provider_id,
            "name": "Runtime Provider",
            "protocol": "openai-chat",
            "base_url": "https://runtime.example.test/v1",
            "models": [
                {
                    "id": "runtime-model",
                    "display_name": "Runtime Model",
                    "reasoning_levels": ["low", "high"],
                    "default_reasoning_level": "low",
                    "metadata_source": "manual",
                }
            ],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _runtime_config(client, workspace_id: str):
    return client.get(f"/api/workbench/workspaces/{workspace_id}/runtime-config")


def test_workspace_runtime_config_roundtrip_bumps_revision_only_for_material_change(client):
    data = _bootstrap(client)
    workspace_id = data["current_workspace_id"]
    provider = _create_provider(client)

    loaded = _runtime_config(client, workspace_id)
    assert loaded.status_code == 200, loaded.text
    initial = loaded.json()
    assert initial["workspace_id"] == workspace_id
    assert "runtime_home" not in initial
    assert initial["runtime_revision"] >= 1

    patched = client.patch(
        f"/api/workbench/workspaces/{workspace_id}/runtime-config",
        json={
            "prompt": "更新后的 Workspace 提示词",
            "provider_id": provider["id"],
            "model": "runtime-model",
            "thinking": True,
            "reasoning_level": "high",
            "expected_revision": initial["runtime_revision"],
        },
    )
    assert patched.status_code == 200, patched.text
    updated = patched.json()
    assert updated["prompt"] == "更新后的 Workspace 提示词"
    assert updated["provider_id"] == provider["id"]
    assert updated["model"] == "runtime-model"
    assert updated["thinking"] is True
    assert updated["reasoning_level"] == "high"
    assert updated["runtime_revision"] == initial["runtime_revision"] + 1

    repeated = client.patch(
        f"/api/workbench/workspaces/{workspace_id}/runtime-config",
        json={
            "prompt": "更新后的 Workspace 提示词",
            "provider_id": provider["id"],
            "model": "runtime-model",
            "thinking": True,
            "reasoning_level": "high",
            "expected_revision": updated["runtime_revision"],
        },
    )
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["runtime_revision"] == updated["runtime_revision"]

    stale = client.patch(
        f"/api/workbench/workspaces/{workspace_id}/runtime-config",
        json={"prompt": "陈旧 revision 不应写入", "expected_revision": initial["runtime_revision"]},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "runtime_config_conflict"
    assert _runtime_config(client, workspace_id).json()["prompt"] == "更新后的 Workspace 提示词"


def test_new_run_uses_runtime_config_and_history_snapshot_stays_unchanged(client):
    data = _bootstrap(client)
    workspace_id = data["current_workspace_id"]
    conversation_id = data["snapshot"]["conversation"]["id"]
    provider = _create_provider(client)
    current = _runtime_config(client, workspace_id).json()

    configured = client.patch(
        f"/api/workbench/workspaces/{workspace_id}/runtime-config",
        json={
            "prompt": "配置为历史快照测试",
            "provider_id": provider["id"],
            "model": "runtime-model",
            "thinking": True,
            "reasoning_level": "high",
            "expected_revision": current["runtime_revision"],
        },
    )
    assert configured.status_code == 200, configured.text
    revision = configured.json()["runtime_revision"]

    created = client.post(
        f"/api/workbench/conversations/{conversation_id}/runs",
        json={"message": "读取 Workspace 运行配置", "operation_id": operation_id("runtime-config-run")},
    )
    assert created.status_code == 202, created.text
    run_id = created.json()["run"]["id"]
    run = client.app.state.store.get_run(run_id)
    assert run.provider_id == provider["id"]
    assert run.model == "runtime-model"
    assert run.thinking is True
    assert run.reasoning_level == "high"
    assert run.runtime_revision == revision

    cancelled = client.post(f"/api/workbench/runs/{run_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    later = client.patch(
        f"/api/workbench/workspaces/{workspace_id}/runtime-config",
        json={"prompt": "后续修改不得改写历史 Run", "expected_revision": revision},
    )
    assert later.status_code == 200, later.text
    historical = client.app.state.store.get_run(run_id)
    assert historical.provider_id == run.provider_id
    assert historical.model == run.model
    assert historical.thinking is run.thinking
    assert historical.reasoning_level == run.reasoning_level
    assert historical.runtime_revision == run.runtime_revision


def test_active_run_blocks_material_change_but_allows_noop(client):
    data = _bootstrap(client)
    workspace_id = data["current_workspace_id"]
    conversation_id = data["snapshot"]["conversation"]["id"]
    current = _runtime_config(client, workspace_id).json()
    run, _ = client.app.state.store.create_run(conversation_id, operation_id("runtime-busy"), "hold")

    blocked = client.patch(
        f"/api/workbench/workspaces/{workspace_id}/runtime-config",
        json={"prompt": "活动 Run 期间不得修改", "expected_revision": current["runtime_revision"]},
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "runtime_config_busy"

    unchanged = client.patch(
        f"/api/workbench/workspaces/{workspace_id}/runtime-config",
        json={"prompt": current["prompt"], "expected_revision": current["runtime_revision"]},
    )
    assert unchanged.status_code == 200, unchanged.text
    assert unchanged.json()["runtime_revision"] == current["runtime_revision"]

    client.app.state.store.transition(run.id, "pending", "cancelled")


def test_archived_workspace_runtime_config_read_and_write_are_rejected(client, tmp_path):
    data = _bootstrap(client)
    archived_workspace_id = data["current_workspace_id"]
    created = client.post(
        "/api/workbench/workspaces",
        json={"name": "活跃工作区", "root_path": str(tmp_path / "active-workspace")},
    )
    assert created.status_code == 201, created.text
    assert client.post(f"/api/workbench/workspaces/{archived_workspace_id}/archive").status_code == 200

    read = _runtime_config(client, archived_workspace_id)
    assert read.status_code == 409
    assert read.json()["error"]["code"] == "workspace_archived"
    write = client.patch(
        f"/api/workbench/workspaces/{archived_workspace_id}/runtime-config",
        json={"prompt": "归档 Workspace 不得修改"},
    )
    assert write.status_code == 409
    assert write.json()["error"]["code"] == "workspace_archived"


def test_unknown_workspace_runtime_config_fails_closed(client):
    response = _runtime_config(client, "missing-workspace")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "workspace_not_found"


def test_default_config_is_not_listed_as_expert_and_profiles_cannot_update_it(client):
    data = _bootstrap(client)
    profile = data["snapshot"]["profile"]
    assert profile["kind"] == "default"

    listed = client.get("/api/workbench/profiles")
    assert listed.status_code == 200, listed.text
    assert all(item["id"] != profile["id"] for item in listed.json())
    assert all(item["kind"] != "default" for item in listed.json())

    rejected = client.patch(
        f"/api/workbench/profiles/{profile['id']}",
        json={"prompt": "不能再通过 Profile 改普通 Workspace"},
    )
    assert rejected.status_code == 409
    assert rejected.json()["error"]["code"] == "profile_managed_by_workspace"


def test_provider_referenced_by_runtime_config_cannot_be_deleted(client):
    data = _bootstrap(client)
    workspace_id = data["current_workspace_id"]
    provider = _create_provider(client, "config-referenced")
    current = _runtime_config(client, workspace_id).json()
    workspace_default_model = current["model"]
    assert workspace_default_model
    configured = client.patch(
        f"/api/workbench/workspaces/{workspace_id}/runtime-config",
        json={
            "provider_id": provider["id"],
            "model": "runtime-model",
            "expected_revision": current["runtime_revision"],
        },
    )
    assert configured.status_code == 200, configured.text

    denied = client.delete(f"/api/workbench/providers/{provider['id']}")
    assert denied.status_code == 409, denied.text
    assert denied.json()["error"]["code"] == "provider_in_use"

    cleared = client.patch(
        f"/api/workbench/workspaces/{workspace_id}/runtime-config",
        json={
            "provider_id": None,
            "expected_revision": configured.json()["runtime_revision"],
        },
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["model"] == workspace_default_model
    # 旧 default Profile 是冻结投影；即使它仍保留 provider_id，也不能再阻塞 Provider 删除。
    with client.app.state.store.sessions.begin() as session:
        legacy_default = session.query(AgentProfileRecord).filter(AgentProfileRecord.kind == "default").one()
        legacy_default.provider_id = provider["id"]
    removed = client.delete(f"/api/workbench/providers/{provider['id']}")
    assert removed.status_code == 204, removed.text


def test_runtime_config_storage_is_the_only_editable_source(client):
    data = _bootstrap(client)
    workspace_id = data["current_workspace_id"]
    current = _runtime_config(client, workspace_id).json()
    with sqlite3.connect(client.app.state.settings.data_dir / "workbench.db") as connection:
        row = connection.execute(
            "SELECT runtime_revision, prompt FROM workspace_runtime_configs WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchone()
    assert row is not None
    assert row[0] == current["runtime_revision"]
    # 05 后重启/读取 bootstrap 不能把 WRC 反向覆盖回旧 Profile 的字段。
    updated = client.patch(
        f"/api/workbench/workspaces/{workspace_id}/runtime-config",
        json={"prompt": "持久化提示词", "expected_revision": current["runtime_revision"]},
    )
    assert updated.status_code == 200, updated.text
    client.get("/api/workbench/bootstrap")
    assert _runtime_config(client, workspace_id).json()["prompt"] == "持久化提示词"
