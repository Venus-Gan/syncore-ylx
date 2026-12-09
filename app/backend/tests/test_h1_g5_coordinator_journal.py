from __future__ import annotations

import ast
import asyncio
from pathlib import Path

from config import Settings
from coordinator import RunCoordinator
from runtime_adapter import FakeRuntime
from store import WorkbenchStore


def make_coordinator(tmp_path) -> tuple[WorkbenchStore, RunCoordinator]:
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}")
    store.create_all()
    store.ensure_default("deepseek-chat", tmp_path)
    runtime = FakeRuntime(Settings(data_dir=tmp_path, runtime="fake", stream_delay=0.0))
    return store, RunCoordinator(store, runtime)


def test_coordinator_facade_delegates_to_admission_loop_and_journal(tmp_path):
    from application.runs.admission import RunAdmission
    from application.runs.journal import EventJournal
    from application.runs.loop import ExecutionLoop
    from approval_actions import normalize_hitl_event

    _store, coordinator = make_coordinator(tmp_path)

    assert isinstance(coordinator.admission, RunAdmission)
    assert isinstance(coordinator.loop, ExecutionLoop)
    assert isinstance(coordinator.journal, EventJournal)
    assert coordinator.loop.normalize_hitl_event is normalize_hitl_event
    # 所有权必须可由 facade 观察，但每类状态只归一个组件。
    assert coordinator.runtime_locks is coordinator.admission.runtime_locks
    assert coordinator.tasks is coordinator.loop.tasks
    assert coordinator.drafts is coordinator.loop.drafts
    assert coordinator.pending_tool_calls is coordinator.loop.pending_tool_calls
    assert coordinator.buffers is coordinator.journal.buffers
    assert coordinator.subscribers is coordinator.journal.subscribers


async def test_admission_refreshes_expert_after_waiting_for_runtime_lock(tmp_path):
    store, coordinator = make_coordinator(tmp_path)
    config = store.runtime_config_for_workspace(store.current_workspace_id())
    identity = store.get_runtime_identity(
        config.runtime_id,
        scope_kind="workspace",
        scope_id=config.workspace_id,
    )
    conversation = store.list_conversations(workspace_id=config.workspace_id)[0]
    stale_request = await coordinator.runtime.prepare_request(identity)

    async with coordinator.locked_runtimes({identity.id}):
        admission = asyncio.create_task(coordinator.admit_run(conversation.id, "operation-legacy-race", "hello"))
        await asyncio.sleep(0)
        store.update_workspace_runtime_config(
            config.workspace_id,
            prompt="锁内刷新后的提示词",
            provider_id=None,
            provider_id_set=False,
            model="new-model-from-lock",
            thinking=None,
            thinking_set=False,
            reasoning_level=None,
            reasoning_level_set=False,
            expected_revision=None,
        )
    run, replay = await admission

    assert replay is False
    assert store.get_run(run.id).model == "new-model-from-lock"
    assert run.config_hash != stale_request.config_hash


def test_application_ports_are_use_case_owned_and_store_satisfies_them(tmp_path):
    from typing import get_protocol_members

    from application.runs.admission import AdmissionStore
    from application.runs.journal import JournalStore
    from application.runs.loop import ExecutionLoopStore

    store, _coordinator = make_coordinator(tmp_path)
    protocols = (AdmissionStore, ExecutionLoopStore, JournalStore)
    assert len(set(protocols)) == 3
    for protocol in protocols:
        missing = set(get_protocol_members(protocol)) - set(dir(store))
        assert missing == set(), f"{protocol.__name__} missing {sorted(missing)}"


def test_application_runs_core_does_not_import_http_or_api_schemas():
    source_root = Path(__file__).resolve().parents[1] / "src"
    expected = {
        "admission.py",
        "journal.py",
        "loop.py",
        "ports.py",
    }
    application_root = source_root / "application"
    assert expected <= {path.name for path in (application_root / "runs").glob("*.py")}

    forbidden_roots = {
        "approval_actions",
        "db_models",
        "fastapi",
        "persistence",
        "runtime",
        "runtime_adapter",
        "runtime_backend",
        "runtime_events",
        "runtime_fake",
        "runtime_port",
        "schemas",
        "starlette",
        "store",
    }
    violations: list[str] = []
    for path in application_root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                if root in forbidden_roots:
                    violations.append(f"{path.relative_to(source_root)}:{node.lineno}:{node.module}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] in forbidden_roots:
                        violations.append(f"{path.relative_to(source_root)}:{node.lineno}:{alias.name}")
    assert violations == []
