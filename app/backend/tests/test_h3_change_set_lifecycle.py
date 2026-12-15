from __future__ import annotations

import asyncio
import json
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
from conftest import POSIX_ONLY, authorized_client
from sqlalchemy import select
from sqlalchemy.orm import undefer
from test_h3_host_shell import _context, _grant, _host, needs_bwrap
from test_h3_host_shell import _request as _shell_request

from application.artifacts.ports import ArtifactRead
from application.runs.journal import EventJournal
from application.runs.loop import ExecutionLoop
from composition.adapters import ArtifactAdapter, SpoolCleanupAdapter
from composition.change_set import HostChangeSetManager
from composition.host_shell import HostShellError, HostShellExecutor
from config import Settings
from db_models import ArtifactRecord, ExecutionSnapshotRecord
from domain.execution import ExecutionRequest
from domain.ownership import RuntimeScope
from domain.policy import workspace_sandbox_policy
from domain.shell import ShellApprovalError
from errors import ConflictError, WorkbenchError
from execution.change_set import ChangeSetRecorder
from execution.change_set_store import ChangeSetPatchStore
from main import create_app
from migrations_runner import run_contract_migrations, run_migrations
from store import WorkbenchStore

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="需要 git")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_AUTHOR_NAME": "tests",
            "GIT_AUTHOR_EMAIL": "tests@example.invalid",
            "GIT_COMMITTER_NAME": "tests",
            "GIT_COMMITTER_EMAIL": "tests@example.invalid",
        },
    ).stdout


def _setup(tmp_path: Path) -> tuple[WorkbenchStore, object, object, RuntimeScope]:
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}")
    store.create_all()
    workspace = tmp_path / "workspace"
    store.ensure_default("deepseek-chat", workspace)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "change-set-operation-12345678", "hello")
    context = store.execution_context_for_run(run.id)
    snapshot = context["snapshot"]
    scope = RuntimeScope.workspace(
        workspace_id=snapshot.scope_id,
        working_root=Path(snapshot.working_root),
        runtime_home=Path(snapshot.runtime_home),
        policy=workspace_sandbox_policy(Path(snapshot.working_root)),
    )
    return store, conversation, run, scope


def _request(store: WorkbenchStore, run, scope: RuntimeScope, *, execution_id: str = "execution-1") -> ExecutionRequest:
    context = store.execution_context_for_run(run.id)
    return ExecutionRequest(
        execution_id=execution_id,
        execution_snapshot_id=context["snapshot"].id,
        scope=scope,
        command="true",
        cwd=str(scope.working_root),
        env={},
        operation_id=run.operation_id,
        run_id=run.id,
        attempt_id=context["attempt"].id,
        tool_call_id=f"call-{execution_id}",
        timeout_seconds=1,
    )


def _init_repo(workspace: Path) -> None:
    workspace.mkdir(exist_ok=True)
    _git(workspace, "init", "-q")
    _git(workspace, "config", "user.email", "tests@example.invalid")
    _git(workspace, "config", "user.name", "tests")
    (workspace / "tracked.txt").write_text("before\n", encoding="utf-8")
    (workspace / ".gitignore").write_text(".env\n", encoding="utf-8")
    _git(workspace, "add", ".")
    _git(workspace, "commit", "-qm", "base")


def _artifacts(store: WorkbenchStore, run_id: str) -> list[ArtifactRecord]:
    with store.sessions() as session:
        return list(
            session.scalars(
                select(ArtifactRecord)
                .where(ArtifactRecord.run_id == run_id, ArtifactRecord.root_kind == "change_set_patch")
                .order_by(ArtifactRecord.created_at)
                .options(
                    undefer(ArtifactRecord.attempt_id),
                    undefer(ArtifactRecord.execution_id),
                    undefer(ArtifactRecord.tool_call_id),
                    undefer(ArtifactRecord.change_set_metadata),
                )
            )
        )


@POSIX_ONLY
@needs_git
@pytest.mark.asyncio
async def test_standing_commands_reuse_attempt_baseline_and_persist_downloadable_patch(tmp_path: Path):
    store, conversation, run, scope = _setup(tmp_path)
    _init_repo(scope.working_root)
    manager = HostChangeSetManager(store)
    first = _request(store, run, scope, execution_id="execution-1")
    await manager.ensure_baseline(first)
    (scope.working_root / "tracked.txt").write_text("after\n", encoding="utf-8")
    (scope.working_root / ".env").write_text("SECRET=ignored\n", encoding="utf-8")
    await manager.ensure_baseline(_request(store, run, scope, execution_id="execution-2"))

    await manager.finalize_run(run, first.attempt_id, "succeeded")

    artifacts = _artifacts(store, run.id)
    assert len(artifacts) == 1
    artifact = artifacts[0]
    assert artifact.attempt_id == first.attempt_id
    assert artifact.execution_id == "execution-2"
    assert artifact.change_set_metadata["complete"] is False
    assert "ignored_shell_writes" in artifact.change_set_metadata["limitations"]
    assert artifact.change_set_metadata["summary"]["files"] == 1
    assert [item["path"] for item in artifact.change_set_metadata["files"]] == ["tracked.txt"]
    assert ".env" not in json.dumps(artifact.change_set_metadata["files"])
    patch = ArtifactAdapter(store).resolve(artifact.id, ArtifactRead(conversation.id))
    assert b"tracked.txt" in patch.content and b"SECRET" not in patch.content
    assert artifact.size == len(patch.content)
    with pytest.raises(WorkbenchError) as denied:
        ArtifactAdapter(store).resolve(artifact.id, ArtifactRead("other-conversation"))
    assert denied.value.code == "artifact_forbidden"
    with pytest.raises(WorkbenchError) as missing_conversation:
        ArtifactAdapter(store).resolve(artifact.id)
    assert missing_conversation.value.code == "artifact_forbidden"
    patch_path = (
        store.change_set_runtime_home(run.id, artifact.attempt_id) / "change_set_patch" / f"{artifact.id}.patch"
    )
    assert patch_path.is_file()
    assert stat.S_IMODE(patch_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(patch_path.parent.stat().st_mode) == 0o700
    before = patch_path.read_bytes()
    store.append_event(
        run.id,
        "tool.started",
        {"name": "shell", "execution_id": "execution-2", "tool_call_id": "call-2"},
        attempt_id=artifact.attempt_id,
    )
    await HostChangeSetManager(store).finalize_run(run, artifact.attempt_id, "succeeded")
    assert patch_path.read_bytes() == before
    SpoolCleanupAdapter(store).delete_conversation(conversation.id)
    assert not patch_path.exists()


@POSIX_ONLY
@needs_git
@pytest.mark.asyncio
async def test_retry_creates_independent_artifact_and_cross_restart_is_incomplete(tmp_path: Path):
    store, conversation, run, scope = _setup(tmp_path)
    _init_repo(scope.working_root)
    manager = HostChangeSetManager(store)
    first = _request(store, run, scope, execution_id="execution-1")
    await manager.ensure_baseline(first)
    (scope.working_root / "tracked.txt").write_text("first\n", encoding="utf-8")
    await manager.finalize_run(run, first.attempt_id, "succeeded")
    store.transition(run.id, ("pending",), "running")
    store.transition(run.id, ("running",), "succeeded")

    retried, _message = store.retry_run(run.id)
    retry_context = store.execution_context_for_run(retried.id)
    retry_scope = RuntimeScope.workspace(
        workspace_id=retry_context["snapshot"].scope_id,
        working_root=Path(retry_context["snapshot"].working_root),
        runtime_home=Path(retry_context["snapshot"].runtime_home),
        policy=workspace_sandbox_policy(Path(retry_context["snapshot"].working_root)),
    )
    retry_request = _request(store, retried, retry_scope, execution_id="execution-3")
    await manager.ensure_baseline(retry_request)
    (retry_scope.working_root / "tracked.txt").write_text("second\n", encoding="utf-8")
    await manager.finalize_run(retried, retry_request.attempt_id, "failed")
    store.transition(retried.id, ("pending",), "running")
    store.transition(retried.id, ("running",), "failed")

    artifacts = _artifacts(store, run.id)
    assert {item.attempt_id for item in artifacts} == {first.attempt_id, retry_request.attempt_id}
    assert [item.change_set_metadata["outcome"] for item in artifacts] == ["succeeded", "failed"]
    second_artifact = next(item for item in artifacts if item.attempt_id == retry_request.attempt_id)
    assert len(second_artifact.change_set_metadata["attempts"]) == 2
    second_patch = ArtifactAdapter(store).resolve(second_artifact.id, ArtifactRead(conversation.id)).content
    assert b"-before" in second_patch and b"+second" in second_patch
    assert b"-first" not in second_patch

    second_run, _ = store.create_run(conversation.id, "change-set-operation-restart-1234", "restart")
    second_context = store.execution_context_for_run(second_run.id)
    store.append_event(
        second_run.id,
        "tool.started",
        {
            "name": "shell",
            "execution_id": "execution-lost",
            "tool_call_id": "call-lost",
            "command_display": "true",
        },
        attempt_id=second_context["attempt"].id,
    )
    restarted = HostChangeSetManager(store)
    await restarted.finalize_run(second_run, second_context["attempt"].id, "interrupted")

    lost = _artifacts(store, second_run.id)
    assert len(lost) == 1
    assert lost[0].change_set_metadata["complete"] is False
    assert "baseline_lost" in lost[0].change_set_metadata["limitations"]
    assert lost[0].change_set_metadata["files"] == []


@POSIX_ONLY
@pytest.mark.asyncio
async def test_non_git_and_patch_limit_are_persisted_as_incomplete(tmp_path: Path):
    store, conversation, run, scope = _setup(tmp_path)
    manager = HostChangeSetManager(store)
    request = _request(store, run, scope, execution_id="execution-1")
    await manager.ensure_baseline(request)
    (scope.working_root / "note.txt").write_text("note\n", encoding="utf-8")
    await manager.finalize_run(run, request.attempt_id, "succeeded")

    artifact = _artifacts(store, run.id)[0]
    assert artifact.change_set_metadata["complete"] is False
    assert "non_git_workspace" in artifact.change_set_metadata["limitations"]
    store.transition(run.id, ("pending",), "running")
    store.transition(run.id, ("running",), "succeeded")

    capped_run, _ = store.create_run(conversation.id, "change-set-operation-capped-1234", "capped")
    capped_context = store.execution_context_for_run(capped_run.id)
    capped_scope = RuntimeScope.workspace(
        workspace_id=capped_context["snapshot"].scope_id,
        working_root=Path(capped_context["snapshot"].working_root),
        runtime_home=Path(capped_context["snapshot"].runtime_home),
        policy=workspace_sandbox_policy(Path(capped_context["snapshot"].working_root)),
    )
    _init_repo(capped_scope.working_root)
    capped = HostChangeSetManager(store, max_patch_bytes=0)
    capped_request = _request(store, capped_run, capped_scope, execution_id="execution-4")
    await capped.ensure_baseline(capped_request)
    (capped_scope.working_root / "capped.txt").write_text("content\n", encoding="utf-8")
    await capped.finalize_run(capped_run, capped_request.attempt_id, "succeeded")
    capped_artifact = _artifacts(store, capped_run.id)[0]
    assert capped_artifact.change_set_metadata["complete"] is False
    assert "patch_oversized" in capped_artifact.change_set_metadata["limitations"]
    assert capped_artifact.size == 0


@POSIX_ONLY
@needs_git
@pytest.mark.asyncio
async def test_host_shell_establishes_baseline_before_execution(tmp_path: Path, monkeypatch):
    from composition import host_shell as host_shell_module

    class Manager:
        def __init__(self):
            self.calls: list[str] = []

        async def ensure_baseline(self, request):
            self.calls.append("baseline")

        async def finalize_run(self, run, attempt_id, outcome):
            self.calls.append("finalize")

    class Backend:
        toolchain_manifest_hash = None

        async def close(self):
            return None

    class Tool:
        @staticmethod
        async def execute_tool(request, *, backend, journal, include_preview=False):
            manager.calls.append("execute")
            return {"exit_code": 0}

    store, run, journal, _unused_host = _host(tmp_path, _grant(tmp_path))
    context = _context(store, run, tool_call_id="call-baseline")
    request = _shell_request(context, "true")
    manager = Manager()
    Backend.toolchain_manifest_hash = context.snapshot.toolchain.manifest_hash
    host = HostShellExecutor(store, lambda _grant: Backend(), journal, change_sets=manager)
    monkeypatch.setattr(host_shell_module, "execute_tool", Tool.execute_tool)
    summary = await host.execute(request, context)
    assert summary["exit_code"] == 0
    assert manager.calls == ["baseline", "execute"]


@pytest.mark.asyncio
async def test_execution_loop_finalizes_change_set_before_terminal_event():
    from types import SimpleNamespace

    class Store:
        def transition(self, *args, **kwargs):
            return None

        def current_attempt_id(self, run_id):
            return "attempt-1"

        def cancel_pending_approvals(self, run_id):
            return None

        def cancel_shell_approvals(self, run_id):
            return None

        def resolve_approval(self, run_id, success):
            return None

    class Journal:
        def __init__(self):
            self.events: list[str] = []

        async def emit(self, run, event_type, payload, *, attempt_id=None, allow_historical_attempt=False):
            self.events.append(event_type)

    class Manager:
        def __init__(self):
            self.calls: list[tuple[str, str]] = []

        async def ensure_baseline(self, request):
            return None

        async def finalize_run(self, run, attempt_id, outcome):
            self.calls.append((attempt_id, outcome))

    journal = Journal()
    manager = Manager()
    loop = ExecutionLoop(
        Store(), runtime=None, journal=journal, normalize_hitl_event=lambda event: event, change_sets=manager
    )
    run = SimpleNamespace(id="run-1")
    assert await loop._settle_terminal(run, "failed", None, {"status": "failed"}) is True
    assert manager.calls == [("attempt-1", "failed")]
    assert journal.events == ["run.failed"]

    cancelled_manager = Manager()
    cancelled_journal = Journal()
    cancelled_loop = ExecutionLoop(
        Store(),
        runtime=None,
        journal=cancelled_journal,
        normalize_hitl_event=lambda event: event,
        change_sets=cancelled_manager,
    )
    assert await cancelled_loop._settle_cancel(run, "approval_rejected", "cancelled") is True
    assert cancelled_manager.calls == [("attempt-1", "cancelled")]
    assert cancelled_journal.events == ["run.cancelled"]


@needs_bwrap
@pytest.mark.asyncio
async def test_real_shell_with_bwrap_persists_change_set_patch(tmp_path: Path):
    from execution.bwrap import BwrapExecutionBackend

    store, run, journal, _unused_host = _host(tmp_path, _grant(tmp_path))
    context = _context(store, run, tool_call_id="call-bwrap")
    _init_repo(context.scope.working_root)
    manager = HostChangeSetManager(store)
    host = HostShellExecutor(
        store,
        lambda grant: BwrapExecutionBackend(toolchain=grant, require_toolchain=True),
        journal,
        change_sets=manager,
    )
    request = _shell_request(context, "printf 'bwrap-change\\n' > tracked.txt")
    summary = await host.execute(request, context)
    assert summary["exit_code"] == 0
    await manager.finalize_run(run, context.attempt_id, "succeeded")
    artifacts = _artifacts(store, run.id)
    assert len(artifacts) == 1
    artifact = artifacts[0]
    assert artifact.change_set_metadata["files"][0]["path"] == "tracked.txt"
    patch = ArtifactAdapter(store).resolve(artifact.id, ArtifactRead(run.conversation_id))
    assert b"bwrap-change" in patch.content


def _seed_interrupted_shell(tmp_path: Path) -> tuple[Settings, str, str]:
    data_dir = tmp_path / "agent"
    workspace = tmp_path / "workspace"
    data_dir.mkdir()
    url = f"sqlite:///{(data_dir / 'workbench.db').as_posix()}"
    run_contract_migrations(url)
    run_migrations(url, "head")
    store = WorkbenchStore(url, data_dir)
    try:
        store.ensure_default("deepseek-chat", workspace)
        conversation = store.list_conversations()[0]
        run, _ = store.create_run(conversation.id, "restart-shell-operation-1234", "restart")
        context = store.execution_context_for_run(run.id)
        store.transition(run.id, ("pending",), "running")
        store.append_event(
            run.id,
            "tool.started",
            {"name": "shell", "execution_id": "restart-execution", "tool_call_id": "restart-call"},
            attempt_id=context["attempt"].id,
        )
        store.append_event(
            run.id,
            "tool.started",
            {"name": "read_file", "execution_id": "restart-read", "tool_call_id": "restart-read-call"},
            attempt_id=context["attempt"].id,
        )
        return (
            Settings(
                data_dir=data_dir,
                workspace_dir=workspace,
                database_url=url,
                runtime="fake",
                secret_store="file",
                stream_delay=0,
            ),
            run.id,
            context["attempt"].id,
        )
    finally:
        store.engine.dispose()


def test_real_create_app_lifespan_recovers_interrupted_shell_change_set(tmp_path: Path):
    settings, run_id, attempt_id = _seed_interrupted_shell(tmp_path)
    with authorized_client(create_app(settings)) as client:
        store = client.app.state.store
        assert store.get_run(run_id).status == "interrupted"
        artifacts = _artifacts(store, run_id)
        assert len(artifacts) == 1
        artifact = artifacts[0]
        assert artifact.attempt_id == attempt_id
        assert artifact.change_set_metadata["complete"] is False
        assert "baseline_lost" in artifact.change_set_metadata["limitations"]
        assert artifact.change_set_metadata["files"] == []


@pytest.mark.asyncio
async def test_terminal_finalization_blocks_retry_until_old_attempt_evidence_and_event(tmp_path: Path):
    store, conversation, run, scope = _setup(tmp_path)
    context = store.execution_context_for_run(run.id)
    store.transition(run.id, ("pending",), "running")
    started = asyncio.Event()
    release = asyncio.Event()

    class BlockingManager:
        async def ensure_baseline(self, request):
            return None

        async def discard_baseline(self, request):
            return None

        async def finalize_run(self, current_run, attempt_id, outcome):
            started.set()
            await release.wait()

        async def close(self):
            return None

    journal = EventJournal(store, snapshot_provider=store.snapshot)
    loop = ExecutionLoop(
        store,
        runtime=None,
        journal=journal,
        normalize_hitl_event=lambda event: event,
        change_sets=BlockingManager(),
    )
    task = asyncio.create_task(loop._settle_terminal(run, "succeeded", None, {"status": "succeeded"}))
    await asyncio.wait_for(started.wait(), timeout=2)
    with pytest.raises(ConflictError) as rejected:
        store.retry_run(run.id)
    assert rejected.value.code == "run_retry_active"
    assert store.get_run(run.id).status == "running"
    release.set()
    assert await asyncio.wait_for(task, timeout=2) is True
    assert store.get_run(run.id).status == "succeeded"
    retried, _ = store.retry_run(run.id)
    new_attempt = store.current_attempt_id(retried.id)
    assert new_attempt != context["attempt"].id
    terminal = [event for event in store.durable_events(run.id, 0) if event.type == "run.completed"]
    assert terminal and terminal[-1].attempt_id == context["attempt"].id


@POSIX_ONLY
@pytest.mark.asyncio
async def test_patch_write_failure_persists_finalize_failed_artifact_and_event(tmp_path: Path, monkeypatch):
    store, conversation, run, scope = _setup(tmp_path)
    manager = HostChangeSetManager(store)
    request = _request(store, run, scope, execution_id="execution-fail-write")
    await manager.ensure_baseline(request)
    (scope.working_root / "note.txt").write_text("note\n", encoding="utf-8")

    def broken_write(self, artifact_id, content):
        raise OSError("disk full")

    monkeypatch.setattr(ChangeSetPatchStore, "write", broken_write)
    await manager.finalize_run(run, request.attempt_id, "failed")

    artifacts = _artifacts(store, run.id)
    assert len(artifacts) == 1
    assert "finalize_failed" in artifacts[0].change_set_metadata["limitations"]
    assert artifacts[0].change_set_metadata["failure_code"] == "change_set_patch_write_failed"
    events = [event for event in store.durable_events(run.id, 0) if event.type == "change_set.finalize_failed"]
    assert len(events) == 1
    assert events[0].payload["error_code"] == "change_set_patch_write_failed"
    assert events[0].payload["limitation"] == "finalize_failed"
    await manager.finalize_run(run, request.attempt_id, "failed")
    assert len([event for event in store.durable_events(run.id, 0) if event.type == "change_set.finalize_failed"]) == 1


@POSIX_ONLY
@pytest.mark.asyncio
async def test_database_registration_failure_emits_stable_failure_event(tmp_path: Path, monkeypatch):
    store, conversation, run, scope = _setup(tmp_path)
    manager = HostChangeSetManager(store)
    request = _request(store, run, scope, execution_id="execution-fail-db")
    await manager.ensure_baseline(request)
    (scope.working_root / "note.txt").write_text("note\n", encoding="utf-8")

    def broken_register(*args, **kwargs):
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(store, "save_change_set_patch", broken_register)
    await manager.finalize_run(run, request.attempt_id, "failed")

    assert _artifacts(store, run.id) == []
    events = [event for event in store.durable_events(run.id, 0) if event.type == "change_set.finalize_failed"]
    assert len(events) == 1
    assert events[0].payload["error_code"] == "change_set_artifact_register_failed"
    assert events[0].payload["limitation"] == "finalize_failed"


@POSIX_ONLY
@pytest.mark.asyncio
async def test_missing_runtime_home_persists_failure_fact_or_event(tmp_path: Path, monkeypatch):
    store, conversation, run, scope = _setup(tmp_path)
    store.transition(run.id, ("pending",), "running")
    store.transition(run.id, ("running",), "succeeded")
    restarted_run, _ = store.create_run(conversation.id, "change-set-operation-home-1234", "home")
    context = store.execution_context_for_run(restarted_run.id)
    store.append_event(
        restarted_run.id,
        "tool.started",
        {"name": "shell", "execution_id": "execution-fail-home", "tool_call_id": "call-fail-home"},
        attempt_id=context["attempt"].id,
    )

    def broken_home(run_id, attempt_id):
        raise ValueError("home missing")

    monkeypatch.setattr(store, "change_set_runtime_home", broken_home)
    manager = HostChangeSetManager(store)
    await manager.finalize_run(restarted_run, context["attempt"].id, "failed")

    artifacts = _artifacts(store, restarted_run.id)
    assert len(artifacts) == 1
    assert artifacts[0].change_set_metadata["failure_code"] == "change_set_runtime_home_missing"
    events = [
        event for event in store.durable_events(restarted_run.id, 0) if event.type == "change_set.finalize_failed"
    ]
    assert len(events) == 1
    assert events[0].payload["error_code"] == "change_set_runtime_home_missing"


@pytest.mark.asyncio
async def test_cancel_path_finalizes_before_terminal_transition():
    from types import SimpleNamespace

    calls: list[str] = []

    class Store:
        def transition(self, *args, **kwargs):
            calls.append("transition")

        def current_attempt_id(self, run_id):
            return "attempt-cancel"

        def cancel_pending_approvals(self, run_id):
            return None

        def cancel_shell_approvals(self, run_id):
            return None

        def resolve_approval(self, run_id, success):
            return None

    class Journal:
        async def emit(self, *args, **kwargs):
            calls.append("event")

    class Manager:
        async def ensure_baseline(self, request):
            return None

        async def discard_baseline(self, request):
            return None

        async def finalize_run(self, run, attempt_id, outcome):
            calls.append("finalize")

        async def close(self):
            return None

    loop = ExecutionLoop(
        Store(),
        runtime=None,
        journal=Journal(),
        normalize_hitl_event=lambda event: event,
        change_sets=Manager(),
    )
    assert await loop._settle_cancel(SimpleNamespace(id="run-cancel"), "approval_rejected", "cancelled") is True
    assert calls[:3] == ["finalize", "transition", "event"]


@pytest.mark.asyncio
async def test_discard_baseline_prevents_old_attempt_from_polluting_retry(tmp_path: Path):
    store, conversation, run, scope = _setup(tmp_path)
    manager = HostChangeSetManager(store)
    first = _request(store, run, scope, execution_id="execution-old")
    await manager.ensure_baseline(first)
    await manager.discard_baseline(first)
    store.transition(run.id, ("pending",), "running")
    store.transition(run.id, ("running",), "succeeded")
    retried, _ = store.retry_run(run.id)
    second = _request(store, retried, scope, execution_id="execution-new")
    await manager.ensure_baseline(second)
    (scope.working_root / "retry.txt").write_text("retry\n", encoding="utf-8")
    await manager.finalize_run(retried, second.attempt_id, "failed")

    artifacts = _artifacts(store, run.id)
    assert len(artifacts) == 1
    assert artifacts[0].attempt_id == second.attempt_id
    assert [item["attempt_id"] for item in artifacts[0].change_set_metadata["attempts"]] == [second.attempt_id]


@POSIX_ONLY
@needs_git
@pytest.mark.asyncio
async def test_consume_failure_discards_old_baseline_before_retry(tmp_path: Path, monkeypatch):
    store, run, journal, base_host = _host(tmp_path, _grant(tmp_path))
    context = _context(store, run, tool_call_id="call-consume")
    request = _shell_request(context, "true", git_write=True)

    class Manager:
        def __init__(self):
            self.calls = []

        async def ensure_baseline(self, execution):
            self.calls.append("ensure")

        async def discard_baseline(self, execution):
            self.calls.append("discard")

        async def finalize_run(self, run, attempt_id, outcome):
            self.calls.append("finalize")

        async def close(self):
            return None

    manager = Manager()
    host = HostShellExecutor(store, base_host.backend_factory, journal, change_sets=manager)
    host.request_approval(request, context)
    host.approve(request, context)

    def broken_consume(*args, **kwargs):
        raise ShellApprovalError("shell_approval_consumed", "already consumed")

    monkeypatch.setattr(store, "consume_shell_approval_for_spawn", broken_consume)
    with pytest.raises(HostShellError) as failed:
        await host.execute(request, context)
    assert failed.value.code == "shell_approval_consumed"
    assert manager.calls == ["ensure", "discard"]


@POSIX_ONLY
@needs_git
@pytest.mark.asyncio
async def test_manager_close_cleans_recorder_scratch_and_state(tmp_path: Path):
    store, conversation, run, scope = _setup(tmp_path)
    _init_repo(scope.working_root)
    manager = HostChangeSetManager(store)
    await manager.ensure_baseline(_request(store, run, scope, execution_id="execution-close"))
    state = manager._states[run.id]
    scratch = state.recorder._scratch
    assert scratch is not None and scratch.is_dir()
    await manager.close()
    assert manager._states == {}
    assert not scratch.exists()


@pytest.mark.asyncio
async def test_manager_exception_leaves_failure_event_before_terminal(tmp_path: Path):
    store, conversation, run, scope = _setup(tmp_path)
    store.transition(run.id, ("pending",), "running")
    attempt_id = store.current_attempt_id(run.id)

    class BrokenManager:
        async def ensure_baseline(self, request):
            return None

        async def discard_baseline(self, request):
            return None

        async def finalize_run(self, current_run, current_attempt, outcome):
            raise RuntimeError("manager unavailable")

        async def close(self):
            return None

    loop = ExecutionLoop(
        store,
        runtime=None,
        journal=EventJournal(store, snapshot_provider=store.snapshot),
        normalize_hitl_event=lambda event: event,
        change_sets=BrokenManager(),
    )
    assert await loop._settle_terminal(run, "succeeded", None, {"status": "succeeded"}) is True
    assert store.get_run(run.id).status == "succeeded"
    events = [event for event in store.durable_events(run.id, 0) if event.type == "change_set.finalize_failed"]
    assert len(events) == 1
    assert events[0].attempt_id == attempt_id
    assert events[0].payload["error_code"] == "change_set_lifecycle_exception"


@POSIX_ONLY
@pytest.mark.asyncio
async def test_ensure_begin_failure_cleans_state_and_allows_retry(tmp_path: Path, monkeypatch):
    store, conversation, run, scope = _setup(tmp_path)
    manager = HostChangeSetManager(store)
    original = ChangeSetRecorder.begin

    async def broken_begin(self, **kwargs):
        raise RuntimeError("snapshot failed")

    monkeypatch.setattr(ChangeSetRecorder, "begin", broken_begin)
    with pytest.raises(RuntimeError, match="snapshot failed"):
        await manager.ensure_baseline(_request(store, run, scope, execution_id="execution-broken"))
    assert manager._states == {}

    monkeypatch.setattr(ChangeSetRecorder, "begin", original)
    await manager.ensure_baseline(_request(store, run, scope, execution_id="execution-retry"))
    assert run.id in manager._states
    await manager.close()


@POSIX_ONLY
@pytest.mark.asyncio
async def test_change_set_patch_http_full_and_paged_download(tmp_path: Path, client):
    store = client.app.state.store
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "http-change-set-operation-1234", "http")
    context = store.execution_context_for_run(run.id)
    scope = RuntimeScope.workspace(
        workspace_id=context["snapshot"].scope_id,
        working_root=Path(context["snapshot"].working_root),
        runtime_home=Path(context["snapshot"].runtime_home),
        policy=workspace_sandbox_policy(Path(context["snapshot"].working_root)),
    )
    _init_repo(scope.working_root)
    manager = HostChangeSetManager(store)
    request = _request(store, run, scope, execution_id="execution-http")
    await manager.ensure_baseline(request)
    (scope.working_root / "tracked.txt").write_text("http-change\n", encoding="utf-8")
    await manager.finalize_run(run, request.attempt_id, "succeeded")
    artifact = _artifacts(store, run.id)[0]
    patch = scope.runtime_home / "change_set_patch" / f"{artifact.id}.patch"
    assert patch.is_file()
    full = client.get(
        f"/api/workbench/artifacts/{artifact.id}",
        params={"conversation_id": conversation.id},
    )
    assert full.status_code == 200
    assert full.headers["content-type"].startswith("text/x-diff")
    assert full.headers["x-artifact-size"] == str(artifact.size)
    assert b"http-change" in full.content
    page = client.get(
        f"/api/workbench/artifacts/{artifact.id}",
        params={"conversation_id": conversation.id, "offset": 0, "limit": 1},
    )
    assert page.status_code == 200 and page.content == full.content[:1]
    assert (
        client.get(
            f"/api/workbench/artifacts/{artifact.id}",
            params={"conversation_id": conversation.id, "offset": artifact.size, "limit": 1},
        ).content
        == b""
    )
    assert (
        client.get(
            f"/api/workbench/artifacts/{artifact.id}",
            params={"conversation_id": conversation.id, "offset": artifact.size + 1},
        ).status_code
        == 416
    )
    assert client.get(f"/api/workbench/artifacts/{artifact.id}").status_code == 403
    other = store.create_conversation(conversation.workspace_id, "other-http")
    assert (
        client.get(
            f"/api/workbench/artifacts/{artifact.id}",
            params={"conversation_id": other.id},
        ).status_code
        == 403
    )


@POSIX_ONLY
@needs_git
@pytest.mark.asyncio
async def test_workspace_cleanup_removes_managed_patch_via_store(tmp_path: Path):
    store, conversation, run, scope = _setup(tmp_path)
    _init_repo(scope.working_root)
    manager = HostChangeSetManager(store)
    request = _request(store, run, scope, execution_id="execution-workspace-cleanup")
    await manager.ensure_baseline(request)
    (scope.working_root / "cleanup.txt").write_text("cleanup\n", encoding="utf-8")
    await manager.finalize_run(run, request.attempt_id, "succeeded")
    artifact = _artifacts(store, run.id)[0]
    path = scope.runtime_home / "change_set_patch" / f"{artifact.id}.patch"
    assert path.is_file()
    SpoolCleanupAdapter(store).delete_workspace(conversation.workspace_id)
    assert not path.exists()


@POSIX_ONLY
@pytest.mark.asyncio
async def test_change_set_patch_authorization_rejects_association_tampering(tmp_path: Path, client):
    store = client.app.state.store
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "http-tamper-operation-1234", "tamper")
    context = store.execution_context_for_run(run.id)
    scope = RuntimeScope.workspace(
        workspace_id=context["snapshot"].scope_id,
        working_root=Path(context["snapshot"].working_root),
        runtime_home=Path(context["snapshot"].runtime_home),
        policy=workspace_sandbox_policy(Path(context["snapshot"].working_root)),
    )
    _init_repo(scope.working_root)
    manager = HostChangeSetManager(store)
    request = _request(store, run, scope, execution_id="execution-tamper")
    await manager.ensure_baseline(request)
    (scope.working_root / "tamper.txt").write_text("tamper\n", encoding="utf-8")
    await manager.finalize_run(run, request.attempt_id, "succeeded")
    artifact = _artifacts(store, run.id)[0]
    url = f"/api/workbench/artifacts/{artifact.id}"
    params = {"conversation_id": conversation.id}

    with store.sessions.begin() as session:
        item = session.get(ArtifactRecord, artifact.id)
        metadata = dict(item.change_set_metadata)
        metadata["execution_id"] = "other-execution"
        item.change_set_metadata = metadata
    assert client.get(url, params=params).status_code == 403

    with store.sessions.begin() as session:
        item = session.get(ArtifactRecord, artifact.id)
        metadata = dict(item.change_set_metadata)
        metadata["execution_id"] = item.execution_id
        metadata["tool_call_id"] = "other-tool"
        item.change_set_metadata = metadata
    assert client.get(url, params=params).status_code == 403

    with store.sessions.begin() as session:
        item = session.get(ArtifactRecord, artifact.id)
        metadata = dict(item.change_set_metadata)
        metadata["tool_call_id"] = item.tool_call_id
        metadata["run_id"] = "other-run"
        item.change_set_metadata = metadata
    assert client.get(url, params=params).status_code == 403

    with store.sessions.begin() as session:
        item = session.get(ArtifactRecord, artifact.id)
        metadata = dict(item.change_set_metadata)
        metadata["run_id"] = item.run_id
        item.change_set_metadata = metadata
        snapshot = session.get(ExecutionSnapshotRecord, context["snapshot"].id)
        original_home = snapshot.runtime_home
        snapshot.runtime_home = str(scope.runtime_home / "other")
    assert client.get(url, params=params).status_code == 403
    with store.sessions.begin() as session:
        session.get(ExecutionSnapshotRecord, context["snapshot"].id).runtime_home = original_home
    assert client.get(url, params=params).status_code == 200
