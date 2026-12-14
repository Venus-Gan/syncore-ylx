from __future__ import annotations

import ast
import json
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from application.artifacts.ports import ArtifactFile
from application.artifacts.use_cases import ArtifactDownloads
from application.experts.use_cases import ExpertCommands
from application.providers.use_cases import ProviderCommands
from application.runs.api_use_cases import RunCommands
from application.views import (
    ExpertView,
    ProviderView,
    RunAdmissionResult,
    RunView,
)
from errors import ConflictError, WorkbenchError

SRC = Path(__file__).resolve().parents[1] / "src"
ROOT = Path(__file__).resolve().parents[3]
APPLICATION_DIR = SRC / "application"
API_DIR = SRC / "api"
OPENAPI_SNAPSHOT = ROOT / "packages" / "contracts" / "openapi" / "workbench-openapi.json"

APPLICATION_FORBIDDEN_MODULES = {
    "api",
    "approval_actions",
    "artifacts",
    "conversations",
    "coordinator",
    "db_models",
    "fastapi",
    "main",
    "persistence",
    "providers",
    "runtime",
    "runtime_adapter",
    "runtime_backend",
    "runtime_fake",
    "runtime_port",
    "schemas",
    "starlette",
    "store",
    "workspaces",
}
API_FORBIDDEN_MODULES = {
    "approval_actions",
    "artifacts",
    "conversations",
    "coordinator",
    "db_models",
    "persistence",
    "providers",
    "run_trace",
    "store",
    "workspaces",
}
API_FORBIDDEN_STATE_ACCESS = (
    "app.state.store",
    "app.state.coordinator",
    "app.state.providers",
    "app.state.workspaces",
    "app.state.conversations",
    "app.state.secret_store",
    "ArtifactRecord",
    "effective_expert",
    "coordinator.runtime",
    "use_cases.store",
)


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
    return modules


def _offenders(directory: Path, forbidden: set[str]) -> list[str]:
    offenders: list[str] = []
    for path in sorted(directory.rglob("*.py")):
        for module in _imported_modules(path):
            root = module.split(".", 1)[0]
            if module in forbidden or root in forbidden:
                offenders.append(f"{path.relative_to(SRC)}: {module}")
    return offenders


def test_application_depends_only_on_domain_and_owned_ports():
    offenders = _offenders(APPLICATION_DIR, APPLICATION_FORBIDDEN_MODULES)
    assert offenders == []


def test_api_routes_do_not_bypass_application_use_cases():
    assert API_DIR.is_dir(), "HTTP 路由应位于 api/ 包并按资源拆分"
    routes = API_DIR / "routes"
    assert routes.is_dir(), "HTTP 路由应位于 api/routes/"
    offenders = _offenders(routes, API_FORBIDDEN_MODULES)
    for path in sorted(routes.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        for marker in API_FORBIDDEN_STATE_ACCESS:
            if marker in source:
                offenders.append(f"{path.relative_to(SRC)}: 直接访问 {marker}")
    assert offenders == []


def test_application_services_do_not_expose_store_or_shell():
    from composition.services import ApplicationServices

    fields = set(ApplicationServices.__dataclass_fields__)
    assert "store" not in fields
    assert "shell" not in fields


def test_generated_openapi_is_byte_identical_to_snapshot():
    from main import create_app

    expected = OPENAPI_SNAPSHOT.read_text(encoding="utf-8")
    actual = json.dumps(create_app().openapi(), ensure_ascii=False, indent=2) + "\n"
    assert actual == expected


class _Locks:
    def __init__(self):
        self.entered: list[set[str]] = []

    @asynccontextmanager
    async def locked_runtimes(self, runtime_ids):
        self.entered.append(set(runtime_ids))
        yield


class _ArtifactResolver:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error

    def resolve(self, artifact_id: str):
        if self.error is not None:
            raise self.error
        return self.result


def test_artifact_download_returns_resolver_file_and_propagates_errors(tmp_path):
    path = tmp_path / "report.md"
    path.write_text("body", encoding="utf-8")
    with path.open("rb") as file:
        download = ArtifactFile(file=file, info=path.stat(), content_type="text/markdown", filename="report.md")
        service = ArtifactDownloads(_ArtifactResolver(download))

        assert service.download("artifact-1") == download

    denied = ArtifactDownloads(_ArtifactResolver(error=WorkbenchError("artifact_forbidden", "不可读取", 403)))
    with pytest.raises(WorkbenchError) as exc:
        denied.download("artifact-1")
    assert exc.value.code == "artifact_forbidden"


def _expert(name: str = "old", *, model: str = "old-model", provider_id: str | None = "provider-1") -> ExpertView:
    return ExpertView(
        id="expert-1",
        kind="custom",
        name=name,
        description=None,
        prompt="prompt",
        provider_id=provider_id,
        model=model,
        thinking=None,
        reasoning_level=None,
        runtime_revision=1,
        agent_home="/tmp/agent",
        archived_at=None,
        created_at="2026-01-01T00:00:00Z",
        updated_at="2026-01-01T00:00:00Z",
    )


class _ExpertReader:
    def __init__(self, expert):
        self.expert = expert

    def get(self, expert_id: str):
        return self.expert

    def list(self):
        return [self.expert]


class _ExpertWriter:
    def __init__(self):
        self.calls = []

    def update(self, *args):
        self.calls.append(args)
        return _expert("new")


class _ExpertRuntime:
    def __init__(self):
        self.reconfigured = []

    async def reconfigure(self, expert_id):
        self.reconfigured.append(expert_id)


class _Bindings:
    def __init__(self):
        self.binding_calls = []
        self.reasoning_calls = []

    def validate_binding(self, provider_id, model_id):
        self.binding_calls.append((provider_id, model_id))

    def validate_reasoning_level(self, provider_id, model_id, level):
        self.reasoning_calls.append((provider_id, model_id, level))


async def test_expert_update_uses_port_and_reconfigures_only_for_material_change():
    reader = _ExpertReader(_expert())
    writer = _ExpertWriter()
    runtime = _ExpertRuntime()
    bindings = _Bindings()
    locks = _Locks()
    service = ExpertCommands(reader, writer, runtime, bindings, locks, "default-model")

    updated = await service.update(
        "expert-1",
        name="new",
        description=None,
        description_set=False,
        prompt=None,
        provider_id=None,
        provider_set=False,
        model=None,
        thinking=None,
        thinking_set=False,
        reasoning_level=None,
        reasoning_level_set=False,
    )

    assert updated.name == "new"
    assert writer.calls and writer.calls[0][0] == "expert-1"
    assert runtime.reconfigured == ["expert-1"]
    assert locks.entered == [{"expert-1"}]

    runtime.reconfigured.clear()
    await service.update(
        "expert-1",
        name=None,
        description=None,
        description_set=False,
        prompt=None,
        provider_id="provider-1",
        provider_set=False,
        model="new-model",
        thinking=None,
        thinking_set=False,
        reasoning_level=None,
        reasoning_level_set=False,
    )
    assert runtime.reconfigured == []


class _ProviderCatalog:
    def get(self, provider_id: str):
        return _provider()

    def list(self):
        return []


def _provider() -> ProviderView:
    return ProviderView(
        id="provider-1",
        name="Provider",
        protocol="openai-chat",
        base_url="https://example.test/v1",
        models_path=None,
        default_headers={},
        enabled=True,
        secret_ref=None,
        secret_configured=False,
        models=[],
        created_at="2026-01-01T00:00:00Z",
        updated_at="2026-01-01T00:00:00Z",
    )


class _ProviderWriter:
    def __init__(self):
        self.calls = []

    def update(self, provider_id, patch, models=None):
        self.calls.append((provider_id, patch, models))
        return _provider()


class _ProviderReferences:
    def __init__(self, *, active=False):
        self.runtime_ids = {"profile-1"}
        self.active = active
        self.bumped = []

    def runtime_ids_for_provider(self, provider_id):
        return self.runtime_ids

    def active_runtime_ids(self, runtime_ids=None):
        return self.runtime_ids if self.active else set()

    def bump_runtime_revisions(self, runtime_ids):
        self.bumped.append(set(runtime_ids))


class _ProviderRuntime:
    def __init__(self):
        self.invalidated = []

    async def invalidate_runtimes(self, runtime_ids):
        self.invalidated.append(set(runtime_ids))


async def test_provider_update_checks_active_runs_and_invalidates_runtime_generation():
    writer = _ProviderWriter()
    references = _ProviderReferences()
    runtime = _ProviderRuntime()
    locks = _Locks()
    service = ProviderCommands(_ProviderCatalog(), writer, references, runtime, locks)

    await service.update("provider-1", {"name": "renamed"}, None, False)

    assert writer.calls == [("provider-1", {"name": "renamed"}, None)]
    assert references.bumped == [{"profile-1"}]
    assert runtime.invalidated == [{"profile-1"}]
    assert locks.entered == [{"profile-1"}]

    conflict = ProviderCommands(_ProviderCatalog(), writer, _ProviderReferences(active=True), runtime, _Locks())
    with pytest.raises(ConflictError) as exc:
        await conflict.update("provider-1", {"name": "blocked"}, None, False)
    assert exc.value.code == "provider_busy"


class _RunAdmission:
    def __init__(self, replay: bool):
        self.replay = replay
        self.admitted = []
        self.started = []

    async def admit(self, conversation_id, operation_id, message):
        self.admitted.append((conversation_id, operation_id, message))
        return RunAdmissionResult(
            run=RunView(
                id="run-1",
                conversation_id=conversation_id,
                operation_id=operation_id,
                status="pending",
                seq=0,
                error=None,
                a2ui_enabled=True,
                reasoning_level=None,
                usage=None,
                created_at="2026-01-01T00:00:00Z",
                updated_at="2026-01-01T00:00:00Z",
            ),
            idempotent_replay=self.replay,
        )

    def start(self, run_id, message):
        self.started.append((run_id, message))


class _RunControl:
    async def cancel(self, run_id):
        return None

    async def approve(self, *args, **kwargs):
        return None


def test_provider_model_read_and_write_share_one_value_object():
    from dataclasses import fields

    from application.views import ProviderModelInput, ProviderModelView

    assert ProviderModelInput is ProviderModelView
    assert [item.name for item in fields(ProviderModelInput)] == [
        "id",
        "display_name",
        "context_window",
        "max_output_tokens",
        "application_context_window",
        "application_max_output_tokens",
        "input_modalities",
        "thinking",
        "reasoning_levels",
        "default_reasoning_level",
        "metadata_source",
        "metadata_sources",
        "fetched_at",
    ]


async def test_run_commands_start_only_new_admission_and_keep_action_payload():
    admission = _RunAdmission(False)
    service = RunCommands(admission, _RunControl())
    created = await service.create("conversation-1", "operation-0001", "hello")
    assert created.run.id == "run-1"
    assert admission.started == [("run-1", "hello")]

    replay = _RunAdmission(True)
    service = RunCommands(replay, _RunControl())
    await service.action("conversation-1", "operation-0002", {"kind": "submit", "value": 2})
    assert replay.started == []
    assert replay.admitted[0][2] == '请处理这个 A2UI action：{"kind": "submit", "value": 2}'
