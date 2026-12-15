from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest
from conftest import authorized_client, create_test_app, operation_id

from config import Settings
from coordinator import RunCoordinator
from execution.toolchain import (
    ToolchainExecutable,
    ToolchainGrant,
    ToolchainRoot,
    ToolchainUnavailable,
)
from runtime_adapter import FakeRuntime
from store import WorkbenchStore

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Toolchain doctor 的首发信任规则只适用于 POSIX")


def _grant(tmp_path: Path, *, marker: str = "a") -> ToolchainGrant:
    root = tmp_path / f"toolchain-{marker}"
    executable = root / "bin" / "python"
    executable.parent.mkdir(parents=True, exist_ok=True)
    return ToolchainGrant.create(
        grant_id=f"grant-{marker}",
        created_at="2026-12-14T00:00:00Z",
        toolchain_version=f"test-{marker}",
        declared={"python": "3.13.18"},
        executables=(
            ToolchainExecutable(
                name="python",
                host_realpath=executable,
                mount_path=executable,
                version="3.13.18",
                sha256=hashlib.sha256(marker.encode("utf-8")).hexdigest(),
            ),
        ),
        roots=(ToolchainRoot(host_realpath=root, mount_path=root),),
        path=(root / "bin",),
        env={"LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
    )


class _Resolver:
    def __init__(self, grant: ToolchainGrant | None):
        self.grant = grant

    def resolve(self, *, working_root, readable_roots, writable_roots):
        return self.grant


def _store(tmp_path: Path) -> WorkbenchStore:
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}")
    store.create_all()
    store.ensure_default("deepseek-chat", tmp_path / "workspace")
    return store


def _snapshot(store: WorkbenchStore, run_id: str):
    with store.sessions() as session:
        from db_models import ExecutionSnapshotRecord

        attempt = store.active_attempt_for_run(run_id)
        if attempt is None:
            attempts = store.attempts_for_run(run_id)
            attempt = attempts[-1]
        return session.get(ExecutionSnapshotRecord, attempt.execution_snapshot_id)


async def test_admission_persists_toolchain_grant_and_config_hash(tmp_path):
    store = _store(tmp_path)
    grant = _grant(tmp_path)
    runtime = FakeRuntime(Settings(data_dir=tmp_path, runtime="fake", stream_delay=0))
    coordinator = RunCoordinator(store, runtime, toolchain_resolver=_Resolver(grant))
    conversation = store.list_conversations()[0]

    run, replay = await coordinator.admit_run(conversation.id, operation_id("b2-admission"), "hello")
    snapshot = _snapshot(store, run.id)
    context = store.execution_context_for_run(run.id)

    assert replay is False
    assert snapshot is not None
    assert snapshot.toolchain_manifest_hash == grant.manifest_hash
    assert snapshot.toolchain == grant.to_dict()
    assert snapshot.config_hash == run.config_hash
    assert context["toolchain"].to_dict() == grant.to_dict()
    assert snapshot.policy["additional_toolchain_roots"] == [root.host_realpath.as_posix() for root in grant.roots]

    expert = store.get_runtime_identity(
        run.runtime_id,
        scope_kind=run.scope_kind,
        scope_id=run.scope_id,
        workspace_id=run.workspace_id,
    )
    without_grant = await runtime.prepare_request(expert)
    with_grant = await runtime.prepare_request(expert, toolchain_manifest_hash=grant.manifest_hash)
    assert without_grant.config_hash != with_grant.config_hash
    assert snapshot.config_hash == with_grant.config_hash


async def test_active_attempt_grant_is_frozen_and_retry_reuses_it(tmp_path):
    store = _store(tmp_path)
    grant_a = _grant(tmp_path, marker="a")
    grant_b = _grant(tmp_path, marker="b")
    runtime = FakeRuntime(Settings(data_dir=tmp_path, runtime="fake", stream_delay=0))
    resolver = _Resolver(grant_a)
    coordinator = RunCoordinator(store, runtime, toolchain_resolver=resolver)
    first_conversation = store.list_conversations()[0]

    run, _ = await coordinator.admit_run(first_conversation.id, operation_id("b2-freeze-a"), "hello")
    first_snapshot = _snapshot(store, run.id)
    first_hash = first_snapshot.toolchain_manifest_hash

    resolver.grant = grant_b
    second_conversation = store.create_conversation(first_conversation.workspace_id, "B")
    second_run, _ = await coordinator.admit_run(second_conversation.id, operation_id("b2-freeze-b"), "hello")
    second_snapshot = _snapshot(store, second_run.id)

    assert first_snapshot.toolchain_manifest_hash == first_hash
    assert second_snapshot.toolchain_manifest_hash == grant_b.manifest_hash
    assert second_snapshot.toolchain_manifest_hash != first_snapshot.toolchain_manifest_hash

    store.transition(run.id, ("pending", "running"), "running")
    store.transition(run.id, "running", "succeeded")
    retried, _ = store.retry_run(run.id)
    retry_snapshot = _snapshot(store, retried.id)
    assert retry_snapshot.toolchain_manifest_hash == first_hash
    assert retry_snapshot.toolchain == first_snapshot.toolchain
    assert retry_snapshot.config_hash == first_snapshot.config_hash


def test_retry_rejects_tampered_frozen_grant(tmp_path):
    from db_models import ExecutionSnapshotRecord

    store = _store(tmp_path)
    grant = _grant(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, operation_id("b2-tampered-retry"), "hello", toolchain=grant)
    store.transition(run.id, ("pending", "running"), "running")
    store.transition(run.id, "running", "succeeded")
    attempt = store.attempts_for_run(run.id)[0]
    with store.sessions.begin() as session:
        snapshot = session.get(ExecutionSnapshotRecord, attempt.execution_snapshot_id)
        snapshot.toolchain_manifest_hash = "0" * 64

    with pytest.raises(ValueError, match="hash"):
        store.retry_run(run.id)


@pytest.mark.parametrize("raw_toolchain", [None, {}])
def test_execution_context_rejects_manifest_hash_without_grant(tmp_path, raw_toolchain):
    from db_models import ExecutionSnapshotRecord
    from errors import WorkbenchError

    store = _store(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, operation_id("b2-hash-without-grant"), "hello")
    attempt = store.attempts_for_run(run.id)[0]
    with store.sessions.begin() as session:
        snapshot = session.get(ExecutionSnapshotRecord, attempt.execution_snapshot_id)
        snapshot.toolchain = raw_toolchain
        snapshot.toolchain_manifest_hash = "a" * 64

    with pytest.raises(WorkbenchError) as caught:
        store.execution_context_for_run(run.id)
    assert caught.value.code == "execution_snapshot_toolchain_invalid"


async def test_old_snapshot_without_grant_stays_fail_closed_for_shell(tmp_path):
    store = _store(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, operation_id("b2-old-snapshot"), "hello")
    snapshot = _snapshot(store, run.id)

    assert snapshot.toolchain is None
    assert snapshot.toolchain_manifest_hash == ""
    assert store.execution_context_for_run(run.id)["toolchain"] is None

    from execution.bwrap import BwrapExecutionBackend, SandboxExecutionError

    with pytest.raises(SandboxExecutionError) as caught:
        await BwrapExecutionBackend(require_toolchain=True).start(_request_for_old_snapshot(tmp_path, conversation.id))
    assert caught.value.code == "toolchain_unavailable"


def _request_for_old_snapshot(tmp_path: Path, conversation_id: str):
    from test_h3_execution_bwrap import _request

    return _request(tmp_path)


def test_explicit_manifest_resolver_and_missing_manifest(tmp_path):
    from composition.toolchain import ExplicitToolchainGrantResolver, build_toolchain_resolver

    root = tmp_path / "manifest-tool"
    executable = root / "bin" / "python"
    executable.parent.mkdir(parents=True)
    executable.write_text("#!/bin/sh\nprintf 'Python 3.13.18\\n'\n", encoding="utf-8")
    executable.chmod(0o755)
    manifest = tmp_path / "toolchain.json"
    manifest.write_text(
        json.dumps(
            {
                "toolchain_version": "manifest-test",
                "requirements": [
                    {
                        "name": "python",
                        "executable": str(executable),
                        "root": str(root),
                        "declared_version": "3.13.18",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    scope = {"working_root": workspace, "readable_roots": (workspace,), "writable_roots": (workspace,)}
    grant = ExplicitToolchainGrantResolver(manifest).resolve(**scope)
    assert grant is not None
    assert grant.manifest_hash

    settings = Settings(data_dir=tmp_path, toolchain_manifest=manifest)
    assert build_toolchain_resolver(settings).resolve(**scope).manifest_hash == grant.manifest_hash
    with pytest.raises(ToolchainUnavailable):
        ExplicitToolchainGrantResolver(tmp_path / "missing.json").resolve(**scope)
    with pytest.raises(ToolchainUnavailable):
        ExplicitToolchainGrantResolver(Path("~/toolchain.json"))
    alias = tmp_path / "toolchain-alias.json"
    alias.symlink_to(manifest)
    with pytest.raises(ToolchainUnavailable):
        ExplicitToolchainGrantResolver(alias)


def test_run_api_exposes_snapshot_toolchain_manifest_hash(settings, tmp_path):
    from composition.toolchain import ExplicitToolchainGrantResolver

    root = tmp_path / "api-tool"
    executable = root / "bin" / "python"
    executable.parent.mkdir(parents=True)
    executable.write_text("#!/bin/sh\nprintf 'Python 3.13.18\\n'\n", encoding="utf-8")
    executable.chmod(0o755)
    manifest = tmp_path / "api-toolchain.json"
    manifest.write_text(
        json.dumps(
            {
                "toolchain_version": "api-test",
                "requirements": [
                    {
                        "name": "python",
                        "executable": str(executable),
                        "root": str(root),
                        "declared_version": "3.13.18",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    workspace = Path(settings.workspace_dir)
    workspace.mkdir(parents=True, exist_ok=True)
    expected = ExplicitToolchainGrantResolver(manifest).resolve(
        working_root=workspace,
        readable_roots=(workspace,),
        writable_roots=(workspace,),
    )
    assert expected is not None
    app = create_test_app(settings.model_copy(update={"toolchain_manifest": manifest}))
    with authorized_client(app) as client:
        conversation = client.get("/api/workbench/bootstrap").json()["snapshot"]["conversation"]
        response = client.post(
            f"/api/workbench/conversations/{conversation['id']}/runs",
            json={"message": "short", "operation_id": operation_id("b2-api")},
        )
        assert response.status_code == 202, response.text
        run = response.json()["run"]
        assert run["attempts"][0]["snapshot"]["toolchain_manifest_hash"] == expected.manifest_hash


def test_run_api_rejects_missing_manifest(settings, tmp_path):
    app = create_test_app(settings.model_copy(update={"toolchain_manifest": tmp_path / "missing.json"}))
    with authorized_client(app) as client:
        conversation = client.get("/api/workbench/bootstrap").json()["snapshot"]["conversation"]
        response = client.post(
            f"/api/workbench/conversations/{conversation['id']}/runs",
            json={"message": "short", "operation_id": operation_id("b2-api-missing")},
        )
        assert response.status_code == 503, response.text
        assert response.json()["error"]["code"] == "toolchain_unavailable"


def test_run_api_projects_old_snapshot_toolchain_hash_as_null(settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        conversation = client.get("/api/workbench/bootstrap").json()["snapshot"]["conversation"]
        response = client.post(
            f"/api/workbench/conversations/{conversation['id']}/runs",
            json={"message": "short", "operation_id": operation_id("b2-api-old-null")},
        )
        assert response.status_code == 202, response.text
        snapshot = response.json()["run"]["attempts"][0]["snapshot"]
        assert snapshot["toolchain_manifest_hash"] is None


def test_admission_rejects_manifest_tool_inside_workspace_before_attempt(tmp_path):
    from composition.toolchain import ExplicitToolchainGrantResolver
    from errors import WorkbenchError

    store = _store(tmp_path)
    conversation = store.list_conversations()[0]
    workspace = Path(store.get_workspace(conversation.workspace_id).root_path)
    tool_root = workspace / "declared-toolchain"
    executable = tool_root / "bin" / "python"
    executable.parent.mkdir(parents=True)
    executable.write_text("#!/bin/sh\nprintf 'Python 3.13.18\\n'\n", encoding="utf-8")
    executable.chmod(0o755)
    manifest = tmp_path / "workspace-toolchain.json"
    manifest.write_text(
        json.dumps(
            {
                "toolchain_version": "workspace-reject",
                "requirements": [
                    {
                        "name": "python",
                        "executable": str(executable),
                        "root": str(tool_root),
                        "declared_version": "3.13.18",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    runtime = FakeRuntime(Settings(data_dir=tmp_path, runtime="fake", stream_delay=0))
    coordinator = RunCoordinator(
        store,
        runtime,
        toolchain_resolver=ExplicitToolchainGrantResolver(manifest),
    )

    with pytest.raises(WorkbenchError) as caught:
        import asyncio

        asyncio.run(coordinator.admit_run(conversation.id, operation_id("b2-workspace-reject"), "hello"))

    assert caught.value.code == "toolchain_unavailable"
    assert store.find_run_by_operation(conversation.id, operation_id("b2-workspace-reject")) is None


def test_snapshot_dto_normalizes_empty_toolchain_hash_to_none():
    from schemas import ExecutionSnapshotDTO

    dto = ExecutionSnapshotDTO.model_validate(
        {
            "id": "snapshot-dto",
            "scope_kind": "workspace",
            "scope_id": "workspace-dto",
            "workspace_id": "workspace-dto",
            "runtime_id": "runtime-dto",
            "provider_id": None,
            "model": "model-dto",
            "thinking": None,
            "reasoning_level": None,
            "runtime_revision": 1,
            "config_hash": "a" * 64,
            "prompt_hash": "b" * 64,
            "policy_hash": "c" * 64,
            "toolchain_manifest_hash": "",
            "working_root": "/workspace",
            "runtime_home": "/runtime-home",
            "memory_namespace": "workspace:workspace-dto",
            "a2ui_enabled": False,
            "created_at": "2026-12-15T00:00:00+00:00",
        }
    )

    assert dto.toolchain_manifest_hash is None


def test_grant_from_dict_requires_schema_version_and_manifest_hash(tmp_path):
    grant = _grant(tmp_path)
    for field in ("schema_version", "manifest_hash"):
        payload = grant.to_dict()
        payload.pop(field)
        with pytest.raises((KeyError, ValueError)):
            ToolchainGrant.from_dict(payload)

    empty_hash = grant.to_dict()
    empty_hash["manifest_hash"] = ""
    with pytest.raises(ValueError, match="manifest_hash"):
        ToolchainGrant.from_dict(empty_hash)
    for invalid_schema in (2, "1", True, False, 1.0):
        unsupported_schema = grant.to_dict()
        unsupported_schema["schema_version"] = invalid_schema
        with pytest.raises(ValueError, match="schema_version"):
            ToolchainGrant.from_dict(unsupported_schema)


def test_octop_config_hash_binds_toolchain_manifest_hash(tmp_path):
    from types import SimpleNamespace

    from runtime.octop.provider_assembly import ProviderModelAssembly

    workspace = tmp_path / "octop-workspace"
    home = tmp_path / "octop-home"
    workspace.mkdir()
    home.mkdir()
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "octop-data",
        workspace_dir=workspace,
        runtime="octop",
        OPENAI_API_KEY="sk-test-secret",
        OPENAI_BASE_URL="https://env.example.test/v1",
        OPENAI_MODEL_NAME="env-model",
    )
    assembly = ProviderModelAssembly(settings, object())
    expert = SimpleNamespace(
        id="expert-toolchain",
        workspace_id="workspace-toolchain",
        workspace=str(workspace),
        agent_home=str(home),
        prompt="测试提示词",
        provider_id=None,
        model="env-model",
        thinking=None,
        reasoning_level=None,
        runtime_revision=1,
        a2ui_enabled=False,
    )
    without_grant = assembly.build_request(expert, a2ui_prompt_snippet="")[0]
    with_grant = assembly.build_request(
        expert,
        a2ui_prompt_snippet="",
        toolchain_manifest_hash="a" * 64,
    )[0]

    assert without_grant.config_hash != with_grant.config_hash
    assert not without_grant.allow_shell and with_grant.allow_shell
