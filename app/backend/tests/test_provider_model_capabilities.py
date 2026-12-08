from __future__ import annotations

import pytest

from errors import ValidationError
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
