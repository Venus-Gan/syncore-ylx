from __future__ import annotations

import sqlite3

import pytest

from errors import ValidationError
from migrations_runner import downgrade_migrations, run_migrations
from providers import (
    DEFAULT_CONTEXT_WINDOW,
    DEFAULT_MAX_OUTPUT_TOKENS,
    DEFAULT_REASONING_LEVEL,
    DEFAULT_REASONING_LEVELS,
    PRESETS,
    ProviderModel,
    ProviderService,
    merge_discovered_models,
)


def test_presets_are_service_presets_with_icons():
    ids = {item["id"] for item in PRESETS}
    assert {"deepseek", "minimax", "kimi", "alibaba-bailian", "zhipu", "volcengine", "siliconflow"} <= ids
    assert all(item.get("icon") for item in PRESETS)
    assert all(item["protocol"] in {"openai-chat", "openai-responses", "anthropic-messages"} for item in PRESETS)


def test_reasoning_levels_are_ordered_and_default_must_be_supported():
    model = ProviderModel(
        id="m1",
        reasoning_levels=["high", "off", "medium", "medium"],
        default_reasoning_level="medium",
    )
    assert model.reasoning_levels == ["off", "medium", "high"]
    with pytest.raises(ValidationError):
        ProviderModel(id="m2", reasoning_levels=["low"], default_reasoning_level="high")
    with pytest.raises(ValidationError):
        ProviderModel(id="m3", reasoning_levels=["turbo"])


def test_discovery_applies_defaults_and_marks_each_field():
    model = ProviderService._discovered_model({"id": "model-a", "name": "Model A"})
    assert model.context_window == DEFAULT_CONTEXT_WINDOW
    assert model.max_output_tokens == DEFAULT_MAX_OUTPUT_TOKENS
    assert model.input_modalities == ["text"]
    assert model.reasoning_levels == DEFAULT_REASONING_LEVELS
    assert model.default_reasoning_level == DEFAULT_REASONING_LEVEL
    assert model.metadata_sources["context_window"] == "default"
    assert model.metadata_sources["reasoning_levels"] == "default"
    assert model.metadata_source == "discovered"


def test_discovery_parses_reasoning_aliases_and_default():
    model = ProviderService._discovered_model(
        {
            "id": "model-b",
            "context_length": 32000,
            "max_tokens": 4096,
            "input_modalities": ["text", "image"],
            "reasoning_efforts": {"none": 0, "minimum": 1, "medium": 2, "extra-high": 3},
            "default_reasoning_effort": "extra-high",
        }
    )
    assert model.context_window == 32000
    assert model.max_output_tokens == 4096
    assert model.reasoning_levels == ["off", "minimal", "medium", "xhigh"]
    assert model.default_reasoning_level == "xhigh"
    assert model.metadata_sources["reasoning_levels"] == "discovered"


def test_merge_preserves_manual_field_only():
    previous = ProviderModel(
        id="m1",
        context_window=12345,
        input_modalities=["text"],
        reasoning_levels=["off", "low"],
        default_reasoning_level="low",
        metadata_source="manual",
        metadata_sources={"context_window": "manual"},
    )
    found = ProviderModel(
        id="m1",
        context_window=64000,
        input_modalities=["text", "image"],
        reasoning_levels=["off", "medium", "high"],
        default_reasoning_level="medium",
        metadata_source="discovered",
        metadata_sources={"context_window": "discovered", "input_modalities": "discovered"},
    )
    merged = merge_discovered_models([previous], [found])[0]
    assert merged.context_window == 12345
    assert merged.input_modalities == ["text", "image"]
    assert merged.reasoning_levels == ["off", "medium", "high"]
    assert merged.metadata_sources["context_window"] == "manual"


def test_reasoning_migration_upgrades_and_rolls_back(tmp_path):
    url = f"sqlite:///{(tmp_path / 'reasoning.db').as_posix()}"
    run_migrations(url, "0014_workspace_conversation_archive")
    run_migrations(url, "0017_h2_rewrite_history_ownership")

    with sqlite3.connect(tmp_path / "reasoning.db") as connection:
        for table in ("agent_profiles", "conversations", "runs"):
            columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
            assert "reasoning_level" in columns

    downgrade_migrations(url, "0014_workspace_conversation_archive")
    with sqlite3.connect(tmp_path / "reasoning.db") as connection:
        for table in ("agent_profiles", "conversations", "runs"):
            columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
            assert "reasoning_level" not in columns


def test_conversation_reasoning_level_is_validated_and_persisted_into_run(client):
    created = client.post(
        "/api/workbench/providers",
        json={
            "id": "reasoning-provider",
            "name": "Reasoning Provider",
            "protocol": "openai-chat",
            "base_url": "https://api.example.com/v1",
            "credential": "sk-test",
            "models": [
                {
                    "id": "model-a",
                    "display_name": "Model A",
                    "reasoning_levels": ["low", "high"],
                    "default_reasoning_level": "low",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    bootstrap = client.get("/api/workbench/bootstrap").json()
    conversation_id = bootstrap["snapshot"]["conversation"]["id"]

    rejected = client.patch(
        f"/api/workbench/conversations/{conversation_id}/model",
        json={"provider_id": "reasoning-provider", "model": "model-a", "reasoning_level": "max"},
    )
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["error"]["code"] == "reasoning_level_unsupported"

    updated = client.patch(
        f"/api/workbench/conversations/{conversation_id}/model",
        json={"provider_id": "reasoning-provider", "model": "model-a", "reasoning_level": "high"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["reasoning_level"] == "high"

    admitted = client.post(
        f"/api/workbench/conversations/{conversation_id}/runs",
        json={"message": "hello", "operation_id": "reasoning-level-run-0001"},
    )
    assert admitted.status_code == 202, admitted.text
    run = client.get(f"/api/workbench/runs/{admitted.json()['run']['id']}")
    assert run.json()["reasoning_level"] == "high"


def _prepare_provider_for_delete(client, provider_id="delete-provider"):
    created = client.post(
        "/api/workbench/providers",
        json={
            "id": provider_id,
            "name": "Delete Provider",
            "protocol": "openai-chat",
            "base_url": "https://api.example.com/v1",
            "credential": "sk-test",
            "models": [{"id": "model-a", "display_name": "Model A"}],
        },
    )
    assert created.status_code == 201, created.text
    bootstrap = client.get("/api/workbench/bootstrap").json()
    workspace_id = bootstrap["current_workspace_id"]
    bound = client.patch(
        f"/api/workbench/workspaces/{workspace_id}/runtime-config",
        json={"provider_id": provider_id, "model": "model-a"},
    )
    assert bound.status_code == 200, bound.text
    conversation_id = bootstrap["snapshot"]["conversation"]["id"]
    selected = client.patch(
        f"/api/workbench/conversations/{conversation_id}/model",
        json={"provider_id": provider_id, "model": "model-a"},
    )
    assert selected.status_code == 200, selected.text
    return conversation_id


def test_delete_provider_detaches_current_bindings_and_preserves_history(client, monkeypatch):
    conversation_id = _prepare_provider_for_delete(client)
    store = client.app.state.store
    historical, _ = store.create_run(conversation_id, "delete-history-0001", "hello")
    store.transition(historical.id, ["pending"], "running")
    store.transition(historical.id, ["running"], "succeeded")
    workspace_id = client.get("/api/workbench/bootstrap").json()["current_workspace_id"]
    runtime_id = store.get_workspace_runtime_config(workspace_id).runtime_id
    invalidated = []

    async def invalidate(runtime_ids):
        invalidated.append(set(runtime_ids))

    monkeypatch.setattr(client.app.state.coordinator.runtime, "invalidate_runtimes", invalidate)

    denied = client.delete("/api/workbench/providers/delete-provider")
    assert denied.status_code == 409, denied.text
    assert denied.json()["error"]["code"] == "provider_in_use"

    cleared = client.patch(
        f"/api/workbench/workspaces/{workspace_id}/runtime-config",
        json={"provider_id": None},
    )
    assert cleared.status_code == 200, cleared.text
    deleted = client.delete("/api/workbench/providers/delete-provider")

    assert deleted.status_code == 204, deleted.text
    assert client.get("/api/workbench/providers").json() == []
    bootstrap = client.get("/api/workbench/bootstrap").json()
    assert bootstrap["snapshot"]["conversation"]["provider_id"] is None
    assert bootstrap["snapshot"]["conversation"]["model"] is None
    assert bootstrap["snapshot"]["conversation"]["reasoning_level"] is None
    assert store.get_run(historical.id).provider_id == "delete-provider"
    assert store.get_run(historical.id).model == "model-a"
    assert invalidated == [{runtime_id}]


def test_delete_provider_is_rejected_only_for_active_run(client):
    conversation_id = _prepare_provider_for_delete(client)
    store = client.app.state.store
    store.create_run(conversation_id, "delete-active-0001", "hello")

    deleted = client.delete("/api/workbench/providers/delete-provider")

    assert deleted.status_code == 409, deleted.text
    assert deleted.json()["error"]["code"] == "provider_in_use"
    assert "活动 Run" in deleted.json()["error"]["message"]
    assert len(client.get("/api/workbench/providers").json()) == 1
    conversation = client.get("/api/workbench/bootstrap").json()["snapshot"]["conversation"]
    assert conversation["provider_id"] == "delete-provider"


def test_provider_api_roundtrips_reasoning_capabilities(client):
    created = client.post(
        "/api/workbench/providers",
        json={
            "id": "capability-provider",
            "name": "Capability",
            "protocol": "openai-chat",
            "base_url": "https://api.example.com",
            "models": [
                {
                    "id": "model-a",
                    "display_name": "Model A",
                    "context_window": 512000,
                    "max_output_tokens": 128000,
                    "input_modalities": ["text", "image"],
                    "reasoning_levels": ["off", "medium", "high"],
                    "default_reasoning_level": "medium",
                    "metadata_source": "default",
                    "metadata_sources": {"context_window": "default", "reasoning_levels": "default"},
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    model = created.json()["models"][0]
    assert model["reasoning_levels"] == ["off", "medium", "high"]
    assert model["default_reasoning_level"] == "medium"
    assert model["metadata_sources"]["reasoning_levels"] == "default"


@pytest.mark.asyncio
async def test_discovery_ignores_ambient_proxy_settings(monkeypatch):
    import providers as provider_module

    captured: dict = {}

    class FakeResponse:
        status_code = 200
        content = b'{"data":[{"id":"model-a"}]}'
        headers = {"content-type": "application/json"}

        @staticmethod
        def json():
            return {"data": [{"id": "model-a"}]}

    class FakeClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, _url, headers):
            captured["headers"] = headers
            return FakeResponse()

    monkeypatch.setenv("ALL_PROXY", "socks://127.0.0.1:7897")
    monkeypatch.setattr(provider_module.httpx, "AsyncClient", FakeClient)

    models, warning = await ProviderService.discover(
        ProviderService.__new__(ProviderService),
        provider_id=None,
        protocol="openai-chat",
        base_url="https://api.example.com",
        models_path="/models",
        default_headers={},
        api_key="discover-secret",
    )

    assert captured["trust_env"] is False
    assert captured["headers"]["Authorization"] == "Bearer discover-secret"
    assert [model["id"] for model in models] == ["model-a"]
    assert warning is None


@pytest.mark.asyncio
async def test_discovery_maps_client_construction_errors_to_validation(monkeypatch):
    import providers as provider_module

    class BrokenClient:
        def __init__(self, **_kwargs):
            raise ValueError("Unknown scheme for proxy URL")

    monkeypatch.setattr(provider_module.httpx, "AsyncClient", BrokenClient)

    with pytest.raises(ValidationError) as caught:
        await ProviderService.discover(
            ProviderService.__new__(ProviderService),
            provider_id=None,
            protocol="openai-chat",
            base_url="https://api.example.com",
            models_path="/models",
            default_headers={},
            api_key=None,
        )

    assert caught.value.code == "provider_discovery_failed"
    assert "socks" not in caught.value.message.lower()


def test_run_trace_endpoint_returns_404_for_unknown_run(client):
    response = client.get("/api/workbench/runs/not-a-run/trace")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "run_not_found"
