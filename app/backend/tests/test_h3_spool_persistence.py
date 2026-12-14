from __future__ import annotations

import hashlib
import json
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from sqlalchemy import inspect

from application.runs.journal import EventJournal
from contract_gate import initialize_empty_contract
from domain.execution import ExecutionRequest, ProcessResult, SpoolMetadata
from domain.ownership import RuntimeScope
from domain.policy import workspace_sandbox_policy
from migration_revisions import FUNCTIONAL_HEAD, REVISION_0029
from migrations_runner import current_migration_revision, downgrade_migrations, run_migrations
from store import WorkbenchStore


def test_spool_migration_extends_0029_without_reclassifying_legacy_artifacts(tmp_path):
    url = f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}"
    initialize_empty_contract(url, tmp_path)
    run_migrations(url, REVISION_0029)
    store = WorkbenchStore(url, tmp_path)
    try:
        store.ensure_default("model", tmp_path)
        run, _ = store.create_run(store.list_conversations()[0].id, "operation-legacy", "legacy")
        with store.engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO artifacts (id, workspace_id, run_id, name, root_kind, relative_path, "
                "content_type, size, created_at) VALUES ('legacy', ?, ?, 'legacy', 'workspace', 'legacy', "
                "'text/plain', 4, ?)",
                (run.workspace_id, run.id, run.created_at),
            )
        run_migrations(url, "head")
        assert current_migration_revision(url) == FUNCTIONAL_HEAD != REVISION_0029
        fields = {"execution_id", "tool_call_id", "stream", "observed_bytes", "artifact_truncated"}
        assert fields <= {c["name"] for c in inspect(store.engine).get_columns("artifacts") if c["nullable"]}
        with store.engine.connect() as connection:
            row = connection.exec_driver_sql("SELECT * FROM artifacts WHERE id='legacy'").mappings().one()
            assert row["relative_path"] == "legacy" and all(row[key] is None for key in fields)
        downgrade_migrations(url, REVISION_0029)
        assert fields.isdisjoint(c["name"] for c in inspect(store.engine).get_columns("artifacts"))
    finally:
        store.engine.dispose()


def run_event_validator():
    schema = Path(__file__).resolve().parents[3] / "packages/contracts/workbench/run-event.schema.json"
    return Draft202012Validator(json.loads(schema.read_text(encoding="utf-8")))


@pytest.fixture
def host(tmp_path):
    url = f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}"
    initialize_empty_contract(url, tmp_path)
    run_migrations(url, "head")
    store = WorkbenchStore(url, tmp_path)
    try:
        store.ensure_default("model", tmp_path / "workspace")
        yield store
    finally:
        store.engine.dispose()


def make_request(store, conversation_id=None):
    run, _ = store.create_run(conversation_id or store.list_conversations()[0].id, "operation-h3-host", "output")
    context = store.execution_context_for_run(run.id)
    snapshot = context["snapshot"]
    root, home = Path(snapshot.working_root), Path(snapshot.runtime_home)
    root.mkdir(exist_ok=True, parents=True)
    home.mkdir(exist_ok=True, parents=True)
    scope = RuntimeScope(
        snapshot.scope_kind,
        snapshot.scope_id,
        root,
        home,
        workspace_sandbox_policy(root),
        None if snapshot.scope_kind == "expert" else snapshot.workspace_id,
    )
    return ExecutionRequest(
        "execution-1",
        snapshot.id,
        scope,
        "printf ok",
        str(root),
        {},
        run.operation_id,
        run.id,
        context["attempt"].id,
        "tool-1",
    )


async def test_output_only_uses_bounded_live_buffer_with_pinned_attempt(host):
    request = make_request(host)
    run = host.get_run(request.run_id)
    journal = EventJournal(host, buffer_size=3, snapshot_provider=lambda _: {})
    for i in range(10):
        payload = {
            "execution_id": request.execution_id,
            "tool_call_id": request.tool_call_id,
            "sequence": i + 1,
            "data": str(i),
        }
        await journal.emit(
            run, "execution.stdout" if i % 2 else "execution.stderr", payload, attempt_id=request.attempt_id
        )
    assert [e["payload"]["data"] for e in journal.buffers[run.id]] == ["7", "8", "9"]
    assert [e.type for e in host.durable_events(run.id, 0)] == ["run.composition_selected"]
    assert host.get_run(run.id).seq == run.seq + 10
    with pytest.raises(ValueError):
        await journal.emit(run, "execution.stdout", payload, attempt_id="foreign-attempt")
    assert host.get_run(run.id).seq == run.seq + 10


async def test_invalid_execution_events_fail_before_sequence_or_broadcast(host):
    request = make_request(host)
    journal = EventJournal(host, snapshot_provider=lambda _: {})
    run = host.get_run(request.run_id)
    ids = {"execution_id": request.execution_id, "tool_call_id": request.tool_call_id}
    output = {**ids, "data": "ok", "sequence": 1}
    for kind, payload in (
        ("execution.stdout", {**output, "attempt_id": "foreign"}),
        ("execution.stderr", {**output, "data": "x" * 65537}),
        ("execution.stdout", {**output, "sequence": True}),
        ("execution.stdout", {**output, "path": "/private"}),
        ("execution.started", {**ids, "identity": {"pid": 1}}),
        ("execution.started", {"identity": None}),
        ("execution.exited", {**ids, "exit_code": 0}),
        ("execution.unknown", ids),
    ):
        with pytest.raises(ValueError):
            await journal.emit(run, kind, payload, attempt_id=request.attempt_id)
    with pytest.raises(ValueError):
        host.append_event(run.id, "execution.stdout", output, durable=True, attempt_id=request.attempt_id)
    with pytest.raises(ValueError):
        host.append_event(run.id, "execution.started", {**ids, "identity": None}, attempt_id="foreign")
    assert not journal.buffers[run.id] and host.get_run(run.id).seq == run.seq


async def test_mismatched_execution_is_rejected_before_launch_or_registration(host):
    from application.runs.record_execution import execute_tool
    from execution.fake import FakeExecutionBackend

    request = make_request(host)
    journal = EventJournal(host, snapshot_provider=lambda _: {})
    backend = FakeExecutionBackend()
    original_seq = host.get_run(request.run_id).seq
    for invalid in (
        replace(request, attempt_id="another"),
        replace(request, operation_id="another"),
        replace(request, execution_snapshot_id="another"),
        replace(request, tool_call_id="/private"),
        replace(request, execution_id="x" * 129),
        replace(request, scope=replace(request.scope, runtime_home=request.scope.runtime_home / "other")),
        replace(request, scope=replace(request.scope, policy=replace(request.policy, env_allowlist=("HOME",)))),
    ):
        with pytest.raises(ValueError):
            await execute_tool(invalid, backend=backend, journal=journal)
        with pytest.raises(ValueError):
            host.save_execution_spools(invalid, ProcessResult(exit_code=0, duration_seconds=0))
    assert host.get_run(request.run_id).seq == original_seq and backend.active_execution_count == 0


def test_bad_second_stream_does_not_register_either_artifact(host):
    request = make_request(host)
    run = host.get_run(request.run_id)
    spool = SpoolMetadata("stdout", 3, 3, False, hashlib.sha256(b"abc").hexdigest(), "a" * 32)
    invalid = replace(spool, stream="stderr", artifact_id="/private")
    with pytest.raises(ValueError):
        host.save_execution_spools(request, ProcessResult(0, 1, stdout_spool=spool, stderr_spool=invalid))
    with pytest.raises(ValueError):
        host.save_artifact(run, run.runtime_id, "forged", "forged", "text/plain", 1, root_kind="execution_spool")
    assert not host.snapshot(run.conversation_id)["artifacts"]


@pytest.mark.parametrize("expert", [False, True])
def test_execution_artifacts_follow_conversation_and_survive_restart(host, expert):
    from test_h2_ticket07_expert_api import _seed_expert_conversation

    workspace_id = host.list_conversations()[0].workspace_id
    expert_id = conversation_id = None
    if expert:
        expert_id, _, conversation_id = _seed_expert_conversation(host, workspace_id)
    request = make_request(host, conversation_id)
    run = host.get_run(request.run_id)
    raw = b"log"
    spool = SpoolMetadata("stdout", 9, len(raw), True, hashlib.sha256(raw).hexdigest(), "a" * 32)
    result = ProcessResult(exit_code=1, duration_seconds=1, stdout_spool=spool, output_truncated=True)
    host.save_execution_spools(request, result)
    url = str(host.engine.url)
    host.engine.dispose()
    restored = WorkbenchStore(url, host.data_dir)
    try:
        (artifact,) = restored.snapshot(run.conversation_id)["artifacts"]
        assert artifact.id == spool.artifact_id and artifact.root_kind == "execution_spool"
        assert artifact.workspace_id == (None if expert else workspace_id)
        assert artifact.expert_owner_id == expert_id
        assert artifact.run_id == request.run_id and artifact.attempt_id == request.attempt_id
        assert artifact.execution_id == request.execution_id and artifact.tool_call_id == request.tool_call_id
        assert artifact.relative_path == "" and artifact.stream == "stdout"
        assert artifact.content_hash == spool.sha256 and artifact.size == 3
        assert artifact.observed_bytes == 9 and artifact.artifact_truncated and not artifact.complete
        with pytest.raises(RuntimeError, match="0030_downgrade_requires_review"):
            downgrade_migrations(url, REVISION_0029)
        assert current_migration_revision(url) == FUNCTIONAL_HEAD
    finally:
        restored.engine.dispose()


@pytest.mark.parametrize("fault", ["success", "launch", "stream", "storage", "cancel", "spool"])
async def test_execution_settles_once_without_disclosing_errors(host, fault, monkeypatch):
    import asyncio

    from application.runs.record_execution import execute_tool
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    request = make_request(host)
    journal = EventJournal(host, snapshot_provider=lambda _: {})
    backend = FakeExecutionBackend(
        FakeExecutionScenario(stdout="private-output", delay_seconds=20 if fault in {"cancel", "stream"} else 0)
    )
    start = backend.start

    async def launch(req):
        if fault == "launch":
            raise RuntimeError("/private-start")
        handle = await start(req)
        events = handle.events

        async def disrupted():
            async for event in events():
                if event.type == "stdout":
                    if fault == "cancel":
                        raise asyncio.CancelledError()
                    if fault == "stream":
                        event = replace(event, tool_call_id="foreign")
                    if fault == "spool":
                        event = replace(event, type="failed", stream=None, data="/private-disk")
                yield event

        monkeypatch.setattr(handle, "events", disrupted)
        return handle

    def fail_save(*args):
        raise RuntimeError("/private-save")

    monkeypatch.setattr(backend, "start", launch)
    if fault == "storage":
        monkeypatch.setattr(host, "save_execution_spools", fail_save)
    if fault == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await execute_tool(request, backend=backend, journal=journal)
    else:
        summary = await execute_tool(request, backend=backend, journal=journal)
        assert summary["artifact_ids"] == [] and "private" not in json.dumps(summary)
    assert not backend.active_execution_count
    facts = host.durable_events(request.run_id, 0)[1:]
    lifecycle = [] if fault == "launch" else ["execution.started", "execution.exited"]
    assert [e.type for e in facts] == [
        "tool.started",
        *lifecycle,
        "tool.completed" if fault == "success" else "tool.failed",
    ]
    assert "private" not in json.dumps([e.payload for e in facts])
    if fault == "stream":
        assert not any(e["type"] == "execution.stdout" for e in journal.buffers[request.run_id])
        assert facts[-1].payload["unknown_side_effects"]
    if fault == "cancel":
        assert facts[-2].payload["cancelled"]


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("bwrap"), reason="需要 Linux bwrap")
async def test_real_execution_records_bounded_facts_and_reopens_raw_bytes(host):
    from application.runs.record_execution import execute_tool
    from execution.bwrap import BwrapExecutionBackend
    from execution.spool import ExecutionSpool

    request = replace(make_request(host), command="head -c 2097152 /dev/zero; printf private-output >&2; exit 7")
    journal = EventJournal(host, buffer_size=64, snapshot_provider=lambda _: {})
    backend = BwrapExecutionBackend()
    try:
        summary = await execute_tool(request, backend=backend, journal=journal)
    finally:
        await backend.close()
    assert summary["exit_code"] == 7 and summary["output_truncated"]
    events = list(journal.buffers[request.run_id])
    assert {e["type"] for e in events} >= {"execution.stdout", "execution.stderr"}
    assert len(summary["artifact_ids"]) == 2
    validator = run_event_validator()
    for event in events:
        validator.validate(event)
        assert event["run_id"] == request.run_id and event["operation_id"] == request.operation_id
        assert event["attempt_id"] == event["payload"]["attempt_id"] == request.attempt_id
        assert event["payload"]["execution_id"] == request.execution_id
        assert event["payload"]["tool_call_id"] == request.tool_call_id
    url = str(host.engine.url)
    host.engine.dispose()
    restored = WorkbenchStore(url, host.data_dir)
    try:
        facts = [e for e in restored.durable_events(request.run_id, 0) if e.type != "run.composition_selected"]
        assert [e.type for e in facts] == ["tool.started", "execution.started", "execution.exited", "tool.failed"]
        assert facts[1].payload["identity"]["pid"] > 0
        assert facts[-2].payload["exit_code"] == 7 and facts[-1].payload["artifact_ids"] == summary["artifact_ids"]
        assert all(e.attempt_id == request.attempt_id for e in facts)
        encoded = json.dumps([summary, *[e.payload for e in facts]])
        assert len(encoded) < 5000 and "private-output" not in encoded and "head -c" not in encoded
        assert str(request.scope.runtime_home) not in encoded and str(request.scope.working_root) not in encoded
        artifacts = restored.snapshot(facts[0].conversation_id)["artifacts"]
        assert {item.id for item in artifacts} == set(summary["artifact_ids"])
        files = ExecutionSpool(request.scope.runtime_home / "execution_spool", request.attempt_id)
        for item in artifacts:
            expected = bytes(32) if item.stream == "stdout" else b"private-output"
            assert item.complete and item.size == item.observed_bytes
            assert files.read_page(item.id, offset=0, limit=32) == expected
    finally:
        restored.engine.dispose()
