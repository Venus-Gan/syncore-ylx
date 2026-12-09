from __future__ import annotations

from types import SimpleNamespace

import pytest
from conftest import make_provider_service

from config import Settings
from observability import DisabledObservability
from providers import ProviderModel, ProviderRecord
from runtime_adapter import FakeRuntime, OctopRuntime


@pytest.mark.asyncio
async def test_fake_runtime_never_writes_before_approval(tmp_path):
    runtime = FakeRuntime(Settings(data_dir=tmp_path, runtime="fake", stream_delay=0))

    class Profile:
        workspace = str(tmp_path)

    events = []
    async for event in runtime.stream(Profile(), "conversation-1", "run-1", "写入报告", None):
        events.append(event)
    assert events[-1]["type"] == "hitl_required"
    assert not list(tmp_path.rglob("*.md"))

    resumed = []
    async for event in runtime.stream(Profile(), "conversation-1", "run-1", None, "reject"):
        resumed.append(event)
    assert "拒绝" in resumed[-1]["content"]
    assert not list(tmp_path.rglob("*.md"))


def test_provider_binding_maps_protocols_and_reads_secret_reference(tmp_path):
    service = make_provider_service(tmp_path)
    service.create(
        ProviderRecord(
            id="custom",
            name="Custom",
            protocol="openai-responses",
            base_url="https://example.test/v1",
            models=[
                ProviderModel(
                    id="model-a",
                    context_window=128000,
                    max_output_tokens=8192,
                    input_modalities=["text", "image"],
                )
            ],
        ),
        "secret-value",
    )
    runtime = OctopRuntime(Settings(data_dir=tmp_path, runtime="octop"), service, DisabledObservability())
    profile = SimpleNamespace(provider_id="custom", model="model-a", thinking=False)
    provider, model_id = runtime._provider_spec(profile)
    assert provider.id == "custom"
    assert provider.protocol == "openai"
    assert provider.api_key == "secret-value"
    assert provider.models[0].api_mode == "responses"
    assert provider.models[0].input == ["text", "image"]
    assert model_id == "model-a"
