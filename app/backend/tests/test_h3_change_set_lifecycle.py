from __future__ import annotations

import json
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
from conftest import POSIX_ONLY
from sqlalchemy import select
from sqlalchemy.orm import undefer
from test_h3_host_shell import _context, _grant, _host, needs_bwrap
from test_h3_host_shell import _request as _shell_request

from application.artifacts.ports import ArtifactRead
from application.runs.loop import ExecutionLoop
from composition.adapters import ArtifactAdapter, SpoolCleanupAdapter
from composition.change_set import HostChangeSetManager
from composition.host_shell import HostShellExecutor
from db_models import ArtifactRecord
from domain.execution import ExecutionRequest
from domain.ownership import RuntimeScope
from domain.policy import workspace_sandbox_policy
from errors import WorkbenchError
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

        async def emit(self, run, event_type, payload, *, attempt_id=None):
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
