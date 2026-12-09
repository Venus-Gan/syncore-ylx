from __future__ import annotations

from conftest import operation_id

from db_models import (
    ConversationRecord,
    ExpertRecord,
    LegacyProfileExpertMapRecord,
    LegacyProfileRecord,
    new_id,
)


def _bootstrap(client) -> dict:
    response = client.get("/api/workbench/bootstrap")
    assert response.status_code == 200, response.text
    return response.json()


def _seed_expert(store, workspace_id: str, *, name: str = "旧用户专家") -> tuple[str, str]:
    expert_id = new_id()
    legacy_id = new_id()
    home = store.data_dir / "experts" / expert_id
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    with store.sessions.begin() as session:
        expert = ExpertRecord(
            id=expert_id,
            kind="custom",
            name=name,
            description="迁移前的用户专家",
            prompt="你是迁移后的专家",
            model="fake-model",
            agent_home=str(home),
        )
        legacy = LegacyProfileRecord(
            id=legacy_id,
            workspace_id=workspace_id,
            kind="expert",
            name=name,
            model="fake-model",
            prompt="旧提示词",
            agent_home=str(home),
        )
        session.add_all([expert, legacy])
        session.flush()
        session.add(
            LegacyProfileExpertMapRecord(
                legacy_profile_id=legacy_id,
                expert_id=expert_id,
                source_workspace_id=workspace_id,
                legacy_agent_home=str(home),
            )
        )
    return expert_id, legacy_id


def _seed_expert_conversation(store, workspace_id: str, *, title: str = "专家直属会话") -> tuple[str, str, str]:
    expert_id, legacy_id = _seed_expert(store, workspace_id)
    conversation_id = new_id()
    with store.sessions.begin() as session:
        session.add(
            ConversationRecord(
                id=conversation_id,
                legacy_profile_id=legacy_id,
                workspace_id=None,
                expert_owner_id=expert_id,
                title=title,
            )
        )
    return expert_id, legacy_id, conversation_id


def test_experts_list_get_update_and_default_runtime_config_is_absent(client):
    data = _bootstrap(client)
    workspace_id = data["current_workspace_id"]
    expert_id, _ = _seed_expert(client.app.state.store, workspace_id)

    listed = client.get("/api/workbench/experts")
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()] == [expert_id]
    assert all(item["id"] != data["snapshot"]["owner"]["workspace_id"] for item in listed.json())

    loaded = client.get(f"/api/workbench/experts/{expert_id}")
    assert loaded.status_code == 200, loaded.text
    assert loaded.json()["name"] == "旧用户专家"
    assert loaded.json()["kind"] == "custom"

    updated = client.patch(
        f"/api/workbench/experts/{expert_id}",
        json={"name": "新名称", "prompt": "新的专家提示词"},
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["id"] == expert_id
    assert body["name"] == "新名称"
    assert body["prompt"] == "新的专家提示词"
    assert "profile_id" not in body

    missing = client.get("/api/workbench/experts/missing-expert")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "expert_not_found"


def test_expert_update_is_blocked_by_active_run_using_new_owner(client):
    data = _bootstrap(client)
    store = client.app.state.store
    expert_id, _, conversation_id = _seed_expert_conversation(store, data["current_workspace_id"])

    run, _ = store.create_run(conversation_id, operation_id("expert-busy"), "hold")
    blocked = client.patch(f"/api/workbench/experts/{expert_id}", json={"prompt": "活动中不能改"})
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "expert_busy"

    store.transition(run.id, "pending", "cancelled")
    allowed = client.patch(f"/api/workbench/experts/{expert_id}", json={"prompt": "活动结束后可以改"})
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["prompt"] == "活动结束后可以改"


def test_legacy_profiles_routes_are_removed_completely(client):
    for method, path, body in (
        ("get", "/api/workbench/profiles", None),
        ("patch", "/api/workbench/profiles/profile-1", {"prompt": "不应生效"}),
        ("post", "/api/workbench/profiles", {}),
        ("delete", "/api/workbench/profiles/profile-1", None),
    ):
        response = getattr(client, method)(path, json=body) if body is not None else getattr(client, method)(path)
        assert response.status_code == 404, (method, path, response.text)
    assert "/api/workbench/profiles" not in client.app.openapi()["paths"]


def test_bootstrap_snapshot_and_conversations_expose_explicit_ownership(client):
    data = _bootstrap(client)
    assert "profiles" not in data
    assert data["experts"] == []
    workspace_owner = data["snapshot"]["owner"]
    assert "profile" not in data["snapshot"]
    assert workspace_owner["kind"] == "workspace"
    assert workspace_owner["workspace_id"] == data["current_workspace_id"]
    assert workspace_owner["expert_owner_id"] is None

    conversation = data["snapshot"]["conversation"]
    assert "profile_id" not in conversation
    assert conversation["workspace_id"] == data["current_workspace_id"]
    assert conversation["expert_owner_id"] is None


def test_expert_direct_conversation_is_visible_with_owner_and_artifacts(client):
    data = _bootstrap(client)
    store = client.app.state.store
    workspace_id = data["current_workspace_id"]
    expert_id, _, conversation_id = _seed_expert_conversation(store, workspace_id)

    boot = _bootstrap(client)
    direct = next(item for item in boot["conversations"] if item["id"] == conversation_id)
    assert direct["workspace_id"] is None
    assert direct["expert_owner_id"] == expert_id
    assert "profile_id" not in direct
    assert [item["id"] for item in boot["experts"]] == [expert_id]

    snapshot = client.get(f"/api/workbench/conversations/{conversation_id}/snapshot")
    assert snapshot.status_code == 200, snapshot.text
    body = snapshot.json()
    assert "profile" not in body
    assert body["owner"]["kind"] == "expert"
    assert body["owner"]["workspace_id"] is None
    assert body["owner"]["expert_owner_id"] == expert_id
    assert body["conversation"]["expert_owner_id"] == expert_id

    run, _ = store.create_run(conversation_id, operation_id("expert-artifact"), "生成产物")
    store.save_artifact(run, expert_id, "专家报告", "report.txt", "text/plain", 4)
    refreshed = client.get(f"/api/workbench/conversations/{conversation_id}/snapshot").json()
    artifact = refreshed["artifacts"][0]
    assert "profile_id" not in artifact
    assert artifact["workspace_id"] is None
    assert artifact["expert_owner_id"] == expert_id


def test_workspace_archive_and_delete_follow_conversation_workspace_owner(client, tmp_path):
    store = client.app.state.store
    initial = _bootstrap(client)
    created = client.post(
        "/api/workbench/workspaces",
        json={"name": "待删除工作区", "root_path": str(tmp_path / "delete-workspace")},
    )
    assert created.status_code == 201, created.text
    workspace_id = created.json()["id"]
    conversation = client.post(
        "/api/workbench/conversations",
        json={"title": "待删除工作区会话", "workspace_id": workspace_id},
    ).json()

    initial_expert = store.legacy_default_profile_for_workspace(initial["current_workspace_id"])
    with store.sessions.begin() as session:
        session.get(ConversationRecord, conversation["id"]).legacy_profile_id = initial_expert.id

    run, _ = store.create_run(conversation["id"], operation_id("workspace-owner-busy"), "hold")
    blocked = client.post(f"/api/workbench/workspaces/{workspace_id}/archive")
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "workspace_busy"
    store.transition(run.id, "pending", "cancelled")

    assert client.post(f"/api/workbench/workspaces/{workspace_id}/archive").status_code == 200
    deleted = client.delete(f"/api/workbench/workspaces/{workspace_id}")
    assert deleted.status_code == 204, deleted.text
    assert client.get(f"/api/workbench/conversations/{conversation['id']}/snapshot").status_code == 404


def test_provider_references_use_experts_and_runtime_config_not_frozen_legacy_profiles(client):
    data = _bootstrap(client)
    store = client.app.state.store
    expert_id, legacy_id = _seed_expert(store, data["current_workspace_id"])
    created = client.post(
        "/api/workbench/providers",
        json={
            "id": "expert-provider",
            "name": "Expert Provider",
            "protocol": "openai-chat",
            "base_url": "https://expert.example.test/v1",
            "models": [{"id": "expert-model", "display_name": "Expert Model"}],
        },
    )
    assert created.status_code == 201, created.text

    with store.sessions.begin() as session:
        session.get(ExpertRecord, expert_id).provider_id = "expert-provider"
        session.get(ExpertRecord, expert_id).model = "expert-model"
    denied = client.delete("/api/workbench/providers/expert-provider")
    assert denied.status_code == 409
    assert denied.json()["error"]["code"] == "provider_in_use"

    with store.sessions.begin() as session:
        expert = session.get(ExpertRecord, expert_id)
        expert.provider_id = None
        legacy = session.get(LegacyProfileRecord, legacy_id)
        legacy.provider_id = "expert-provider"
        legacy.model = "expert-model"
    removed = client.delete("/api/workbench/providers/expert-provider")
    assert removed.status_code == 204, removed.text
