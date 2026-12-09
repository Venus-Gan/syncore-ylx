from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from conftest import operation_id


def bootstrap(client):
    response = client.get("/api/workbench/bootstrap")
    assert response.status_code == 200, response.text
    return response.json()


def test_workspace_lifecycle_archive_and_conversation_cascade(client, tmp_path):
    initial = bootstrap(client)
    initial_id = initial["current_workspace_id"]

    created = client.post(
        "/api/workbench/workspaces",
        json={"name": "第二个工作区", "root_path": str(tmp_path / "second-workspace")},
    )
    assert created.status_code == 201, created.text
    workspace = created.json()
    assert workspace["name"] == "第二个工作区"
    assert workspace["root_path"] == str((tmp_path / "second-workspace").resolve())
    assert bootstrap(client)["current_workspace_id"] == workspace["id"]

    duplicate = client.post(
        "/api/workbench/workspaces",
        json={"name": "重复", "root_path": workspace["root_path"]},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "workspace_exists"

    conversation = client.post(
        "/api/workbench/conversations",
        json={"title": "第二个工作区会话", "workspace_id": workspace["id"]},
    )
    assert conversation.status_code == 200, conversation.text

    activated = client.post(f"/api/workbench/workspaces/{initial_id}/activate")
    assert activated.status_code == 200, activated.text
    assert bootstrap(client)["current_workspace_id"] == initial_id

    renamed = client.patch(f"/api/workbench/workspaces/{workspace['id']}", json={"name": "重命名工作区"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "重命名工作区"

    denied = client.delete(f"/api/workbench/workspaces/{workspace['id']}")
    assert denied.status_code == 409
    assert denied.json()["error"]["code"] == "workspace_not_archived"

    archived = client.post(f"/api/workbench/workspaces/{workspace['id']}/archive")
    assert archived.status_code == 200, archived.text
    assert archived.json()["archived_at"]
    active = bootstrap(client)
    assert workspace["id"] not in {item["id"] for item in active["workspaces"]}
    archive = client.get("/api/workbench/archive").json()
    assert workspace["id"] in {item["id"] for item in archive["workspaces"]}
    assert conversation.json()["id"] not in {item["id"] for item in client.get("/api/workbench/conversations").json()}

    restored = client.post(f"/api/workbench/workspaces/{workspace['id']}/unarchive")
    assert restored.status_code == 200, restored.text
    assert restored.json()["archived_at"] is None
    assert workspace["id"] in {item["id"] for item in bootstrap(client)["workspaces"]}

    assert client.post(f"/api/workbench/workspaces/{workspace['id']}/archive").status_code == 200
    deleted = client.delete(f"/api/workbench/workspaces/{workspace['id']}")
    assert deleted.status_code == 204, deleted.text
    remaining = bootstrap(client)
    assert [item["id"] for item in remaining["workspaces"]] == [initial_id]
    assert Path(workspace["root_path"]).is_dir()
    assert client.get(f"/api/workbench/conversations/{conversation.json()['id']}/snapshot").status_code == 404


def test_archived_conversation_is_hidden_and_cannot_start_a_run(client):
    data = bootstrap(client)
    workspace_id = data["current_workspace_id"]
    created = client.post(
        "/api/workbench/conversations",
        json={"title": "待归档会话", "workspace_id": workspace_id},
    ).json()

    archived = client.post(f"/api/workbench/conversations/{created['id']}/archive")
    assert archived.status_code == 200, archived.text
    assert archived.json()["archived_at"]
    assert created["id"] not in {item["id"] for item in client.get("/api/workbench/conversations").json()}
    assert created["id"] in {item["id"] for item in client.get("/api/workbench/archive").json()["conversations"]}

    blocked = client.post(
        f"/api/workbench/conversations/{created['id']}/runs",
        json={"message": "不应运行", "operation_id": operation_id("archived-run")},
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "conversation_archived"

    restored = client.post(f"/api/workbench/conversations/{created['id']}/unarchive")
    assert restored.status_code == 200, restored.text
    assert restored.json()["archived_at"] is None
    assert created["id"] in {item["id"] for item in client.get("/api/workbench/conversations").json()}


def test_last_active_workspace_cannot_be_archived(client):
    workspace_id = bootstrap(client)["current_workspace_id"]
    response = client.post(f"/api/workbench/workspaces/{workspace_id}/archive")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "workspace_last_active"


def test_workspace_archive_blocks_an_active_run(client, tmp_path):
    initial = bootstrap(client)
    initial_id = initial["current_workspace_id"]
    conversation_id = initial["snapshot"]["conversation"]["id"]
    client.post(
        "/api/workbench/workspaces",
        json={"name": "另一个工作区", "root_path": str(tmp_path / "another-workspace")},
    )
    client.post(f"/api/workbench/workspaces/{initial_id}/activate")

    store = client.app.state.store
    run, _ = store.create_run(conversation_id, operation_id("workspace-busy"), "hold")
    blocked = client.post(f"/api/workbench/workspaces/{initial_id}/archive")
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "workspace_busy"
    store.transition(run.id, "pending", "cancelled")


def test_conversation_rename_is_manual_and_delete_removes_history(client):
    workspace_id = bootstrap(client)["current_workspace_id"]
    created = client.post(
        "/api/workbench/conversations",
        json={"title": "自动标题", "workspace_id": workspace_id},
    ).json()
    renamed = client.patch(
        f"/api/workbench/conversations/{created['id']}",
        json={"title": "手动标题"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["title"] == "手动标题"
    assert renamed.json()["title_source"] == "manual"

    run = client.post(
        f"/api/workbench/conversations/{created['id']}/runs",
        json={"message": "这条消息不应覆盖手动标题", "operation_id": operation_id("manual-title")},
    )
    assert run.status_code == 202, run.text
    snapshot = client.get(f"/api/workbench/conversations/{created['id']}/snapshot").json()
    assert snapshot["conversation"]["title"] == "手动标题"

    # 先归档再永久删除；未归档会话的 DELETE 必须被拒绝。
    client.post(f"/api/workbench/runs/{run.json()['run']['id']}/cancel")
    denied = client.delete(f"/api/workbench/conversations/{created['id']}")
    assert denied.status_code == 409
    assert denied.json()["error"]["code"] == "conversation_not_archived"
    assert client.post(f"/api/workbench/conversations/{created['id']}/archive").status_code == 200
    deleted = client.delete(f"/api/workbench/conversations/{created['id']}")
    assert deleted.status_code == 204, deleted.text
    assert client.get(f"/api/workbench/conversations/{created['id']}/snapshot").status_code == 404


def test_missing_model_limits_stay_unknown_instead_of_fake_defaults(client):
    created = client.post(
        "/api/workbench/providers",
        json={
            "id": "limits-default",
            "name": "Limits Default",
            "protocol": "openai-chat",
            "base_url": "https://example.test/v1",
            "models": [{"id": "unknown-model", "display_name": "Unknown"}],
        },
    )
    assert created.status_code == 201, created.text
    model = created.json()["models"][0]
    assert model["context_window"] == 0
    assert model["max_output_tokens"] == 0
    assert model["thinking"] is None
    assert model["input_modalities"] == []


def test_workspace_runtime_thinking_can_be_set_and_cleared(client):
    workspace_id = bootstrap(client)["current_workspace_id"]
    path = f"/api/workbench/workspaces/{workspace_id}/runtime-config"
    enabled = client.patch(path, json={"thinking": True})
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["thinking"] is True
    cleared = client.patch(path, json={"thinking": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["thinking"] is None


def test_conversation_model_selection_is_isolated_and_context_is_reported(client):
    created = client.post(
        "/api/workbench/providers",
        json={
            "id": "conversation-model",
            "name": "Conversation Model",
            "protocol": "openai-chat",
            "base_url": "https://example.test/v1",
            "models": [{"id": "model-a", "display_name": "Model A"}],
        },
    )
    assert created.status_code == 201, created.text
    boot = bootstrap(client)
    first = boot["snapshot"]["conversation"]["id"]
    selected = client.patch(
        f"/api/workbench/conversations/{first}/model",
        json={"provider_id": "conversation-model", "model": "model-a", "thinking": True},
    )
    assert selected.status_code == 200, selected.text
    assert selected.json()["provider_id"] == "conversation-model"
    assert selected.json()["thinking"] is True
    second = client.post("/api/workbench/conversations", json={"title": "另一个会话"}).json()
    assert second["model"] is None
    snap = client.get(f"/api/workbench/conversations/{first}/snapshot").json()
    assert snap["conversation"]["model"] == "model-a"
    usage = client.get(f"/api/workbench/conversations/{first}/context-usage")
    assert usage.status_code == 200
    assert usage.json()["available"] is False


def test_reveal_workspace_calls_host_opener(client, monkeypatch, tmp_path):
    import composition.adapters as adapter_module

    workspace = client.get("/api/workbench/workspaces").json()[0]
    captured: list[str] = []
    monkeypatch.setattr(adapter_module, "reveal_directory", lambda path: captured.append(str(path)))
    response = client.post(f"/api/workbench/workspaces/{workspace['id']}/reveal")
    assert response.status_code == 204
    assert captured == [workspace["root_path"]]


def test_pick_workspace_creates_from_native_directory_and_uses_folder_name(client, monkeypatch, tmp_path):
    import composition.adapters as adapter_module

    picked = tmp_path / "picked-project"
    picked.mkdir()
    monkeypatch.setattr(adapter_module, "choose_directory", lambda: picked)

    response = client.post("/api/workbench/workspaces/pick")
    assert response.status_code == 201, response.text
    workspace = response.json()
    assert workspace["name"] == "picked-project"
    assert workspace["root_path"] == str(picked.resolve())
    assert bootstrap(client)["current_workspace_id"] == workspace["id"]

    duplicate = client.post("/api/workbench/workspaces/pick")
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "workspace_exists"


def test_pick_workspace_cancel_is_a_noop(client, monkeypatch):
    import composition.adapters as adapter_module

    before = client.get("/api/workbench/workspaces").json()
    monkeypatch.setattr(adapter_module, "choose_directory", lambda: None)

    response = client.post("/api/workbench/workspaces/pick")
    assert response.status_code == 204
    assert response.content == b""
    assert client.get("/api/workbench/workspaces").json() == before


def test_pick_workspace_reports_picker_failure(client, monkeypatch):
    import composition.adapters as adapter_module

    def fail():
        raise OSError("cannot open display")

    monkeypatch.setattr(adapter_module, "choose_directory", fail)
    response = client.post("/api/workbench/workspaces/pick")
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "workspace_picker_failed"
    assert "文件管理器" in error["message"]


def test_provider_base_url_gets_v1_only_for_openai_root(client):
    root = client.post(
        "/api/workbench/providers",
        json={
            "id": "root-openai",
            "name": "Root OpenAI",
            "protocol": "openai-responses",
            "base_url": "https://example.test",
        },
    )
    assert root.status_code == 201, root.text
    assert root.json()["base_url"] == "https://example.test/v1"

    custom = client.post(
        "/api/workbench/providers",
        json={
            "id": "custom-openai",
            "name": "Custom OpenAI",
            "protocol": "openai-chat",
            "base_url": "https://example.test/custom",
        },
    )
    assert custom.status_code == 201, custom.text
    assert custom.json()["base_url"] == "https://example.test/custom"

    anthropic = client.post(
        "/api/workbench/providers",
        json={
            "id": "root-anthropic",
            "name": "Root Anthropic",
            "protocol": "anthropic-messages",
            "base_url": "https://example.test",
        },
    )
    assert anthropic.status_code == 201, anthropic.text
    assert anthropic.json()["base_url"] == "https://example.test"


def test_provider_models_path_can_be_cleared(client):
    created = client.post(
        "/api/workbench/providers",
        json={
            "id": "path-test",
            "name": "Path Test",
            "protocol": "openai-chat",
            "base_url": "https://example.test",
            "models_path": "/models",
            "models": [],
        },
    )
    assert created.status_code == 201
    cleared = client.patch("/api/workbench/providers/path-test", json={"models_path": None})
    assert cleared.status_code == 200
    assert cleared.json()["models_path"] is None


def test_bootstrap_recovers_an_archived_workspace_with_a_new_conversation(client):
    data = bootstrap(client)
    workspace_id = data["current_workspace_id"]
    for conversation in data["conversations"]:
        if conversation["workspace_id"] == workspace_id:
            assert client.post(f"/api/workbench/conversations/{conversation['id']}/archive").status_code == 200
    recovered = bootstrap(client)
    assert recovered["conversations"]
    assert recovered["snapshot"]["conversation"]["workspace_id"] == workspace_id
    assert recovered["snapshot"]["conversation"]["title"] == "新的会话"


def test_provider_crud_credential_and_profile_binding(client, tmp_path):
    created = client.post(
        "/api/workbench/providers",
        json={
            "id": "local-deepseek",
            "name": "本地 DeepSeek",
            "protocol": "openai-chat",
            "base_url": "https://api.deepseek.com",
            "credential": "sk-test-secret-value",
            "models": [
                {
                    "id": "deepseek-chat",
                    "display_name": "DeepSeek Chat",
                    "context_window": 128000,
                    "max_output_tokens": 8192,
                    "input_modalities": ["text"],
                    "thinking": True,
                    "metadata_source": "manual",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["secret_configured"] is True
    assert body["models"][0]["thinking"] is True
    assert "credential" not in body
    assert "sk-test-secret-value" not in json.dumps(body)
    database = (tmp_path / "agent" / "workbench.db").read_bytes()
    assert b"sk-test-secret-value" not in database
    assert not (tmp_path / "agent" / "providers.yaml").exists()
    assert not (tmp_path / "agent" / "credentials.json").exists()

    listed = client.get("/api/workbench/providers")
    assert listed.status_code == 200
    assert "sk-test-secret-value" not in listed.text
    assert listed.json()[0]["secret_configured"] is True

    data = bootstrap(client)
    workspace_id = data["current_workspace_id"]
    runtime_path = f"/api/workbench/workspaces/{workspace_id}/runtime-config"
    bound = client.patch(
        runtime_path,
        json={"provider_id": "local-deepseek", "model": "deepseek-chat"},
    )
    assert bound.status_code == 200, bound.text
    assert bound.json()["provider_id"] == "local-deepseek"
    assert bound.json()["model"] == "deepseek-chat"

    bad_model = client.patch(
        runtime_path,
        json={"provider_id": "local-deepseek", "model": "missing-model"},
    )
    assert bad_model.status_code == 422
    assert bad_model.json()["error"]["code"] == "model_not_found"

    conversation_id = client.get("/api/workbench/bootstrap").json()["snapshot"]["conversation"]["id"]
    active, _ = client.app.state.store.create_run(conversation_id, "local-deepseek-active-0001", "hello")
    in_use = client.delete("/api/workbench/providers/local-deepseek")
    assert in_use.status_code == 409
    assert in_use.json()["error"]["code"] == "provider_in_use"

    client.app.state.store.transition(active.id, ["pending"], "running")
    client.app.state.store.transition(active.id, ["running"], "succeeded")
    cleared = client.patch(runtime_path, json={"provider_id": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["provider_id"] is None

    credential = client.delete("/api/workbench/providers/local-deepseek/credential")
    assert credential.status_code == 200
    assert credential.json()["secret_configured"] is False

    removed = client.delete("/api/workbench/providers/local-deepseek")
    assert removed.status_code == 204


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 不支持 POSIX 权限位，文件权限由 NTFS ACL 决定")
def test_secret_store_file_is_owner_only_on_posix(client, tmp_path):
    created = client.post(
        "/api/workbench/providers",
        json={
            "id": "private-credential",
            "name": "私有凭据",
            "protocol": "openai-chat",
            "base_url": "https://example.test",
            "credential": "sk-private-secret",
        },
    )
    assert created.status_code == 201, created.text
    secret_file = tmp_path / "agent" / "secrets.json"
    assert oct(secret_file.stat().st_mode & 0o777) == "0o600"


def test_provider_model_discovery_uses_one_time_key_without_saving(client, monkeypatch):
    import providers as provider_module

    captured: dict = {}

    class FakeResponse:
        status_code = 200
        content = b'{"data":[{"id":"model-a","name":"Model A"},{"id":"model-b"}]}'

        def json(self):
            return json.loads(self.content)

    class FakeClient:
        def __init__(self, **kwargs):
            captured["kwargs"] = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, headers):
            captured["url"] = url
            captured["headers"] = headers
            return FakeResponse()

    monkeypatch.setattr(provider_module.httpx, "AsyncClient", FakeClient)
    response = client.post(
        "/api/workbench/providers/discover-models",
        json={
            "protocol": "anthropic-messages",
            "base_url": "https://api.anthropic.com",
            "api_key": "one-time-secret",
        },
    )
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()["models"]] == ["model-a", "model-b"]
    assert captured["url"] == "https://api.anthropic.com/v1/models"
    assert captured["headers"]["x-api-key"] == "one-time-secret"
    assert client.get("/api/workbench/providers").json() == []


class _StaticDiscoveryResponse:
    def __init__(self, status_code: int, content: bytes):
        self.status_code = status_code
        self.content = content

    def json(self):
        return json.loads(self.content)


def _install_discovery_client(monkeypatch, *, response=None, error=None):
    import providers as provider_module

    class FakeClient:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, headers):
            if error is not None:
                raise error
            return response

    monkeypatch.setattr(provider_module.httpx, "AsyncClient", FakeClient)
    return provider_module


def _discover(client):
    return client.post(
        "/api/workbench/providers/discover-models",
        json={
            "protocol": "openai-chat",
            "base_url": "https://provider.example/v1",
            "api_key": "one-time-secret",
        },
    )


def test_provider_discovery_reports_401_without_saving_credential(client, monkeypatch):
    _install_discovery_client(
        monkeypatch,
        response=_StaticDiscoveryResponse(401, b'{"error":"unauthorized"}'),
    )
    response = _discover(client)
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "provider_discovery_failed"
    assert "HTTP 401" in error["message"]
    assert client.get("/api/workbench/providers").json() == []


def test_provider_discovery_maps_timeout_to_visible_error(client, monkeypatch):
    import providers as provider_module

    _install_discovery_client(
        monkeypatch,
        error=provider_module.httpx.ConnectTimeout("upstream timed out"),
    )
    response = _discover(client)
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "provider_discovery_failed"
    assert "无法连接模型服务" in error["message"]
    assert "ConnectTimeout" in error["message"]


def test_provider_discovery_rejects_empty_response_body(client, monkeypatch):
    _install_discovery_client(
        monkeypatch,
        response=_StaticDiscoveryResponse(200, b""),
    )
    response = _discover(client)
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "provider_discovery_failed"
    assert "不是有效 JSON" in error["message"]
