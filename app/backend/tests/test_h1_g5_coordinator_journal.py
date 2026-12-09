from __future__ import annotations

import ast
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

    _store, coordinator = make_coordinator(tmp_path)

    assert isinstance(coordinator.admission, RunAdmission)
    assert isinstance(coordinator.loop, ExecutionLoop)
    assert isinstance(coordinator.journal, EventJournal)
    # 所有权必须可由 facade 观察，但每类状态只归一个组件。
    assert coordinator.profile_locks is coordinator.admission.profile_locks
    assert coordinator.tasks is coordinator.loop.tasks
    assert coordinator.drafts is coordinator.loop.drafts
    assert coordinator.pending_tool_calls is coordinator.loop.pending_tool_calls
    assert coordinator.buffers is coordinator.journal.buffers
    assert coordinator.subscribers is coordinator.journal.subscribers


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

    forbidden_roots = {"fastapi", "starlette", "schemas"}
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
