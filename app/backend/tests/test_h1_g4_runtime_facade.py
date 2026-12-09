from __future__ import annotations

import pytest


def test_runtime_port_is_owned_by_application_and_reexported_for_compatibility():
    from application.runs import ports as application_ports
    from coordinator import RuntimeAdapter as coordinator_port
    from runtime_port import RuntimeAdapter as compatibility_port

    assert coordinator_port is application_ports.RuntimeAdapter
    assert compatibility_port is application_ports.RuntimeAdapter


@pytest.mark.asyncio
async def test_explicit_attempt_id_is_projected_on_runtime_events(tmp_path):
    from types import SimpleNamespace

    from config import Settings
    from observability import DisabledObservability
    from runtime_adapter import OctopRuntime, _RuntimeEntry
    from runtime_request import RuntimeRequest

    class Agent:
        def pop_file_changes(self, thread_id):
            return []

        def discard_file_changes(self, thread_id):
            return None

    class Manager:
        def stream(self, agent_id, chat_request):
            async def chunks():
                yield {"type": "token", "content": "hello"}
                yield {"type": "usage", "usage": {"input_tokens": 2, "output_tokens": 1, "total_tokens": 3}}

            return chunks()

        def get_agent(self, agent_id):
            return SimpleNamespace(agent=Agent())

    def runtime() -> OctopRuntime:
        instance = OctopRuntime(
            Settings(data_dir=tmp_path / "data", runtime="octop"), object(), DisabledObservability()
        )
        instance._provider_configs = lambda request: ([], {}, None, request.model)
        instance._manager_instance = lambda: Manager()
        return instance

    async def collect(request: RuntimeRequest):
        instance = runtime()

        async def ensure_agent(_request, _providers, _fingerprints):
            return _RuntimeEntry(
                agent_id="agent-a",
                config_hash=_request.config_hash,
                runtime_revision=1,
                provider_fingerprints={},
            )

        instance._ensure_agent = ensure_agent
        return [event async for event in instance.stream(request, "conversation-a", "run-a", "hi", None)]

    attributed = await collect(
        RuntimeRequest(
            runtime_id="profile-a",
            workspace_id="workspace-a",
            workspace_dir=str(tmp_path / "workspace"),
            agent_home=str(tmp_path / "agent"),
            system_prompt="prompt",
            provider_id=None,
            model="model-a",
            thinking=None,
            runtime_revision=1,
            config_hash="a" * 64,
            a2ui_enabled=False,
            attempt_id="attempt-g4",
        )
    )
    assert attributed
    assert {event["attempt_id"] for event in attributed} == {"attempt-g4"}

    context_attributed = await collect(
        RuntimeRequest(
            runtime_id="profile-a",
            workspace_id="workspace-a",
            workspace_dir=str(tmp_path / "workspace"),
            agent_home=str(tmp_path / "agent"),
            system_prompt="prompt",
            provider_id=None,
            model="model-a",
            thinking=None,
            runtime_revision=1,
            config_hash="a" * 64,
            a2ui_enabled=False,
            run_context={"attempt_id": "attempt-context"},
        )
    )
    assert {event["attempt_id"] for event in context_attributed} == {"attempt-context"}

    unattributed = await collect(
        RuntimeRequest(
            runtime_id="profile-a",
            workspace_id="workspace-a",
            workspace_dir=str(tmp_path / "workspace"),
            agent_home=str(tmp_path / "agent"),
            system_prompt="prompt",
            provider_id=None,
            model="model-a",
            thinking=None,
            runtime_revision=1,
            config_hash="a" * 64,
            a2ui_enabled=False,
        )
    )
    assert unattributed
    assert all("attempt_id" not in event for event in unattributed)


def test_private_octop_capture_access_is_confined_to_one_adapter():
    from pathlib import Path

    source_root = Path(__file__).resolve().parents[1] / "src"
    touching = set()
    for path in source_root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if '"_file_capture"' in text or '"_workspace"' in text or "._workspace = " in text:
            touching.add(path.relative_to(source_root).as_posix())
    assert touching == {"runtime/octop/private_access.py"}


def test_runtime_does_not_import_host_records_or_store():
    import ast
    from pathlib import Path

    source_root = Path(__file__).resolve().parents[1] / "src"
    runtime_files = list((source_root / "runtime").rglob("*.py")) + [
        source_root / "runtime_adapter.py",
        source_root / "runtime_request.py",
        source_root / "runtime_events.py",
        source_root / "runtime_backend.py",
        source_root / "runtime_fake.py",
    ]
    forbidden = {"store", "db_models"}
    violations = []
    for path in runtime_files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module.split(".")[0] in forbidden:
                    violations.append(f"{path.name}:{node.lineno}:{node.module}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] in forbidden:
                        violations.append(f"{path.name}:{node.lineno}:{alias.name}")
    assert violations == []


@pytest.mark.parametrize(
    ("protocol", "expected_protocol", "api_mode"),
    [
        ("openai-chat", "openai", "chat_completions"),
        ("openai-responses", "openai", "responses"),
        ("anthropic-messages", "anthropic", "chat_completions"),
    ],
)
def test_provider_assembly_preserves_all_supported_protocols(tmp_path, protocol, expected_protocol, api_mode):
    from types import SimpleNamespace

    from conftest import make_provider_service

    from config import Settings
    from observability import DisabledObservability
    from providers import ProviderModel, ProviderRecord
    from runtime_adapter import OctopRuntime

    service = make_provider_service(tmp_path, name=f"providers-{protocol}")
    service.create(
        ProviderRecord(
            id="provider-a",
            name="Provider A",
            protocol=protocol,
            base_url="https://example.test/v1",
            models=[ProviderModel(id="model-a")],
        ),
        "secret-a",
    )
    runtime = OctopRuntime(Settings(data_dir=tmp_path / "data", runtime="octop"), service, DisabledObservability())
    profile = SimpleNamespace(provider_id="provider-a", model="model-a", thinking=False)

    provider, model_id = runtime._provider_spec(profile)

    assert provider.protocol == expected_protocol
    assert provider.models[0].api_mode == api_mode
    assert model_id == "model-a"
