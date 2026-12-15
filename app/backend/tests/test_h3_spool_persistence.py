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
from migration_revisions import FUNCTIONAL_HEAD, REVISION_0029, REVISION_0031
from migrations_runner import current_migration_revision, downgrade_migrations, run_migrations
from store import WorkbenchStore


def test_spool_migration_extends_0029_without_reclassifying_legacy_artifacts(tmp_path):
    url = f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}"
    initialize_empty_contract(url, tmp_path)
    run_migrations(url, REVISION_0029)
    import sqlite3

    database = tmp_path / "workbench.db"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO workspaces (id, name, root_path, kind, last_opened_at, created_at, updated_at) "
            "VALUES ('workspace-legacy', 'legacy', ?, 'user', ?, ?, ?)",
            (
                tmp_path.as_posix(),
                "2026-12-14T00:00:00+00:00",
                "2026-12-14T00:00:00+00:00",
                "2026-12-14T00:00:00+00:00",
            ),
        )
        connection.execute(
            "INSERT INTO conversations (id, workspace_id, expert_owner_id, title, title_source, provider_id, "
            "model, thinking, reasoning_level, archived_at, created_at, updated_at) "
            "VALUES ('conversation-legacy', 'workspace-legacy', NULL, 'legacy', 'manual', NULL, NULL, "
            "NULL, NULL, NULL, ?, ?)",
            ("2026-12-14T00:00:00+00:00", "2026-12-14T00:00:00+00:00"),
        )
        connection.execute(
            "INSERT INTO runs (id, conversation_id, operation_id, status, seq, created_at, updated_at) "
            "VALUES ('run-legacy', 'conversation-legacy', 'operation-legacy', 'failed', 0, ?, ?)",
            ("2026-12-14T00:00:00+00:00", "2026-12-14T00:00:00+00:00"),
        )
        connection.execute(
            "INSERT INTO execution_snapshots (id, run_id, scope_kind, scope_id, runtime_id, model, created_at) "
            "VALUES ('snapshot-legacy', 'run-legacy', 'workspace', 'workspace-legacy', 'runtime-legacy', "
            "'model', ?)",
            ("2026-12-14T00:00:00+00:00",),
        )
        connection.execute(
            "INSERT INTO artifacts (id, workspace_id, run_id, name, root_kind, relative_path, "
            "content_type, size, created_at) VALUES ('legacy', 'workspace-legacy', 'run-legacy', "
            "'legacy', 'workspace', 'legacy', 'text/plain', 4, '2026-12-14T00:00:00+00:00')"
        )
        connection.commit()
    store = WorkbenchStore(url, tmp_path)
    try:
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


def test_0030_partial_ddl_recovers_only_to_new_directory_and_reupgrade_is_noop(tmp_path):
    import sqlite3

    from sqlalchemy.exc import OperationalError

    from backup import backup_host_database, restore_backup, verify_backup

    database = tmp_path / "host.db"
    url = f"sqlite:///{database.as_posix()}"
    initialize_empty_contract(url, tmp_path)
    run_migrations(url, REVISION_0029)
    store = WorkbenchStore(url, tmp_path)
    try:
        store.ensure_default("model", tmp_path / "workspace")
        owner = store.list_conversations()[0].id
    finally:
        store.engine.dispose()
    backup = backup_host_database(database, tmp_path / "backups")
    verify_backup(backup.backup_dir)
    # 模拟 DDL 已部分应用、alembic_version 尚未推进的副本；不得直接重放。
    with sqlite3.connect(database) as connection:
        connection.execute("ALTER TABLE artifacts ADD COLUMN execution_id VARCHAR(128)")
    with pytest.raises(OperationalError, match="duplicate column name"):
        run_migrations(url, "head")
    recovered = restore_backup(backup.backup_dir, target_dir=tmp_path / "recovered")
    assert recovered.integrity_check == "ok" and recovered.foreign_key_violations == 0
    copy_url = f"sqlite:///{recovered.database_path.as_posix()}"
    assert current_migration_revision(copy_url) == REVISION_0029
    for _ in range(2):
        run_migrations(copy_url, "head")
        assert current_migration_revision(copy_url) == FUNCTIONAL_HEAD
        with sqlite3.connect(recovered.database_path) as connection:
            assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert not connection.execute("PRAGMA foreign_key_check").fetchall()
            assert connection.execute("SELECT id FROM conversations").fetchall() == [(owner,)]
    assert current_migration_revision(url) == REVISION_0029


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
        # 0032 是新增表，可先安全降到 0031；0030 的产物守卫随后阻断更早降级。
        assert current_migration_revision(url) == REVISION_0031
    finally:
        restored.engine.dispose()


def test_execution_is_reserved_across_concurrent_stores_and_restart(host):
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from application.runs.record_execution import execute_tool
    from errors import ConflictError
    from execution.fake import FakeExecutionBackend

    request = make_request(host)
    url = str(host.engine.url)
    barrier = Barrier(2, timeout=10)
    starts = []

    class CountingBackend(FakeExecutionBackend):
        async def start(self, req):
            starts.append(req.execution_id)
            return await super().start(req)

    def submit(req, *, concurrent=False):
        store = WorkbenchStore(url, host.data_dir)
        try:
            journal = EventJournal(store, snapshot_provider=lambda _: {})
            if concurrent:
                barrier.wait()
            return asyncio.run(execute_tool(req, backend=CountingBackend(), journal=journal))
        except ConflictError as exc:
            return exc.code
        finally:
            store.engine.dispose()

    # 旧版没有 execution_id 的工具调用不参与占用。
    host.append_event(request.run_id, "tool.started", {"tool_call_id": "legacy"})
    original_seq = host.get_run(request.run_id).seq
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(submit, request, concurrent=True) for _ in range(2)]
        results = [job.result(timeout=15) for job in jobs]
    assert results.count("execution_already_started") == 1
    assert next(value for value in results if isinstance(value, dict))["exit_code"] == 0
    host.engine.dispose()
    assert submit(replace(request, tool_call_id="retry")) == "execution_already_started"
    assert starts == [request.execution_id]
    assert host.get_run(request.run_id).seq == original_seq + 4
    assert [e.type for e in host.durable_events(request.run_id, original_seq)] == [
        "tool.started",
        "execution.started",
        "execution.exited",
        "tool.completed",
    ]


async def test_crash_after_tool_reservation_never_replays_an_unsettled_execution(host):
    from application.runs.record_execution import execute_tool
    from errors import ConflictError
    from execution.fake import FakeExecutionBackend

    request = make_request(host)
    journal = EventJournal(host, snapshot_provider=lambda _: {})
    await journal.emit(
        host.get_run(request.run_id),
        "tool.started",
        {"execution_id": request.execution_id, "tool_call_id": request.tool_call_id},
        attempt_id=request.attempt_id,
    )
    url = str(host.engine.url)
    host.engine.dispose()
    restored = WorkbenchStore(url, host.data_dir)
    try:
        restarted = EventJournal(restored, snapshot_provider=lambda _: {})
        with pytest.raises(ConflictError) as rejected:
            await execute_tool(request, backend=FakeExecutionBackend(), journal=restarted)
        assert rejected.value.code == "execution_already_started"
        assert not restarted.buffers[request.run_id]
        # 新的、明确授权的另一次执行不受影响。
        another = replace(request, execution_id="execution-2", tool_call_id="tool-2")
        assert (await execute_tool(another, backend=FakeExecutionBackend(), journal=restarted))["exit_code"] == 0
    finally:
        restored.engine.dispose()


@pytest.mark.parametrize("cancel_reader", [False, True])
async def test_cancel_drains_late_spool_failures_and_preserves_unknown(host, cancel_reader):
    import asyncio

    from application.runs.record_execution import execute_tool
    from domain.execution import ProcessEvent

    request = make_request(host)
    journal = EventJournal(host, snapshot_provider=lambda _: {})
    suspended = asyncio.Event()
    queue = asyncio.Queue()
    ids = {"execution_id": request.execution_id, "tool_call_id": request.tool_call_id}
    result = ProcessResult(None, 1, cancelled=True, unknown_side_effects=True)

    class ControlledHandle:
        async def start(self, req):
            queue.put_nowait(ProcessEvent(1, "started", **ids))
            return self

        async def events(self):
            while True:
                if queue.empty():
                    suspended.set()
                    if cancel_reader:
                        raise asyncio.CancelledError()
                event = await queue.get()
                if event is None:
                    return
                yield event

        async def cancel(self, *, grace_seconds):
            queue.put_nowait(ProcessEvent(2, "failed", data="spool_no_space:stdout", **ids))
            queue.put_nowait(ProcessEvent(3, "failed", data="spool_io_error:stderr", **ids))
            queue.put_nowait(ProcessEvent(4, "exited", cancelled=True, **ids))
            queue.put_nowait(None)
            return result

        async def wait(self):
            return result

    task = asyncio.create_task(execute_tool(request, backend=ControlledHandle(), journal=journal))
    await asyncio.wait_for(suspended.wait(), timeout=2)
    if not cancel_reader:
        task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=2)
    exited, failed = host.durable_events(request.run_id, 0)[-2:]
    assert failed.type == "tool.failed" and failed.payload["error"] == "execution_cancelled"
    assert failed.payload["spool_errors"] == ["spool_io_error:stderr", "spool_no_space:stdout"]
    assert exited.type == "execution.exited" and exited.payload["cancelled"]
    assert exited.payload["unknown_side_effects"] and failed.payload["unknown_side_effects"]
    assert queue.empty()


@pytest.mark.parametrize(
    ("case", "failure"),
    [
        ("once", "execution_cancelled"),
        ("twice", "execution_cancelled"),
        ("missing", "execution_terminal_missing"),
        ("exit_code", "execution_terminal_mismatch"),
        ("timed_out", "execution_terminal_mismatch"),
        ("cancelled", "execution_terminal_mismatch"),
        ("timeout", "execution_drain_timeout"),
    ],
)
async def test_cancel_commits_only_verified_artifacts_and_one_terminal(host, case, failure):
    import asyncio
    from dataclasses import asdict

    from application.runs.record_execution import execute_tool
    from domain.execution import ProcessEvent
    from errors import ConflictError

    request = make_request(host)
    journal = EventJournal(host, snapshot_provider=lambda _: {})
    ids = {"execution_id": request.execution_id, "tool_call_id": request.tool_call_id}
    stdout = SpoolMetadata("stdout", 9, 3, True, hashlib.sha256(b"abc").hexdigest(), "a" * 32)
    stderr = SpoolMetadata("stderr", 2, 2, False, hashlib.sha256(b"xy").hexdigest(), "b" * 32)
    result = ProcessResult(None, 1, cancelled=True, stdout_spool=stdout, stderr_spool=stderr, output_truncated=True)
    started, stopping, exited, release = (asyncio.Event() for _ in range(4))
    calls = []

    class Backend:
        async def start(self, req):
            calls.append("start")
            return self

        async def events(self):
            yield ProcessEvent(1, "started", **ids)
            started.set()
            await stopping.wait()
            if case == "missing":
                return
            yield ProcessEvent(
                2,
                "exited",
                exit_code=7 if case == "exit_code" else None,
                timed_out=case == "timed_out",
                cancelled=case != "cancelled",
                **ids,
            )
            exited.set()
            if case == "timeout":
                await release.wait()

        async def cancel(self, *, grace_seconds):
            calls.append("cancel")
            stopping.set()
            if case == "twice":
                await release.wait()
            return result

        async def wait(self):
            return result

    backend = Backend()
    task = asyncio.create_task(execute_tool(request, backend=backend, journal=journal))
    await asyncio.wait_for(started.wait(), timeout=2)
    task.cancel()
    if case == "twice":
        await asyncio.wait_for(exited.wait(), timeout=2)
        task.cancel()
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=3)
    with pytest.raises(ConflictError):
        await execute_tool(request, backend=backend, journal=journal)
    assert calls == ["start", "cancel"]
    facts = host.durable_events(request.run_id, 0)[1:]
    assert [e.type for e in facts] == ["tool.started", "execution.started", "execution.exited", "tool.failed"]
    terminal, tool = facts[-2].payload, facts[-1].payload
    trusted = case in {"once", "twice"}
    expected_ids = [stdout.artifact_id, stderr.artifact_id] if trusted else []
    assert terminal["artifact_ids"] == tool["artifact_ids"] == expected_ids
    assert terminal["unknown_side_effects"] == tool["unknown_side_effects"] == (not trusted)
    assert terminal["cancelled"] and not terminal["timed_out"] and terminal["exit_code"] is None
    assert tool["error"] == failure
    assert tool["streams"] == [
        asdict(stream if trusted else replace(stream, artifact_id=None)) for stream in (stdout, stderr)
    ]
    artifacts = host.snapshot(facts[0].conversation_id)["artifacts"]
    assert {item.id for item in artifacts} == set(expected_ids)
    if not trusted:
        encoded = json.dumps([event.payload for event in facts])
        assert stdout.artifact_id not in encoded and stderr.artifact_id not in encoded


async def test_registration_failure_retains_stream_statistics_without_publishing_ids(host, monkeypatch):
    from application.runs.record_execution import execute_tool
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    request = make_request(host)
    journal = EventJournal(host, snapshot_provider=lambda _: {})
    private_id = "d" * 32
    backend = FakeExecutionBackend(
        FakeExecutionScenario(
            stdout="abc",
            stderr="wxyz",
            exit_code=7,
            spool_artifact=private_id,
        )
    )

    def fail_registration(*args):
        raise RuntimeError("/private")

    monkeypatch.setattr(host, "save_execution_spools", fail_registration)
    summary = await execute_tool(request, backend=backend, journal=journal)
    exited, failed = host.durable_events(request.run_id, 0)[-2:]
    assert failed.type == "tool.failed" and failed.payload["error"] == "execution_artifact_failed"
    assert exited.payload["exit_code"] == summary["exit_code"] == failed.payload["exit_code"] == 7
    assert summary["artifact_ids"] == exited.payload["artifact_ids"] == failed.payload["artifact_ids"] == []
    assert private_id not in json.dumps([summary, exited.payload, failed.payload])
    assert (
        summary["streams"]
        == failed.payload["streams"]
        == [
            {
                "stream": stream,
                "observed_bytes": len(raw),
                "stored_bytes": len(raw),
                "artifact_truncated": False,
                "sha256": hashlib.sha256(raw).hexdigest(),
                "artifact_id": None,
            }
            for stream, raw in (("stdout", b"abc"), ("stderr", b"wxyz"))
        ]
    )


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
    if fault in {"stream", "launch"}:
        assert facts[-1].payload["preview"] == {"stdout": "", "stderr": "", "truncated": False}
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
        assert len(encoded) < 5000
        assert facts[0].payload["command_display"] == request.command
        assert "head -c" in facts[0].payload["command_display"]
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


@pytest.mark.parametrize("exit_code", [0, 7])
async def test_shell_preview_is_bounded_and_redacted_only_in_durable_summary(host, exit_code):
    from application.runs.record_execution import execute_tool
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    request = make_request(host)
    request = replace(request, command=f'cat "{request.scope.runtime_home}/settings" /private/other')
    stdout = "done\nAPI_TOKEN=hidden-value\n" + str(request.scope.working_root) + "\n" + "界" * 500
    stderr = (
        "warning\nghp_exampleValue\nAuthorization: Bearer sensitive-value\nC:\\Users\\tester\\data\n/private/other\n"
    )
    journal = EventJournal(host, snapshot_provider=lambda _: {})
    backend = FakeExecutionBackend(FakeExecutionScenario(stdout=stdout, stderr=stderr, exit_code=exit_code))
    summary = await execute_tool(request, backend=backend, journal=journal, include_preview=True)
    assert summary["stdout_preview"] == stdout and summary["stderr_preview"] == stderr
    facts = host.durable_events(request.run_id, 0)[1:]
    assert [e.type for e in facts] == [
        "tool.started",
        "execution.started",
        "execution.exited",
        "tool.failed" if exit_code else "tool.completed",
    ]
    assert facts[0].payload["preview"] == {"stdout": "", "stderr": "", "truncated": False}
    assert facts[0].payload["preview_bytes"] == {"stdout": 0, "stderr": 0}
    assert "preview" not in facts[2].payload
    payload = facts[-1].payload
    assert payload["preview_bytes"] == {"stdout": len(stdout.encode()), "stderr": len(stderr.encode())}
    preview = payload["preview"]
    assert preview["stdout"].startswith("done") and preview["stderr"].startswith("warning")
    assert "界" in preview["stdout"] and preview["truncated"] and not payload["output_truncated"]
    assert max(len(preview[k].encode()) for k in ("stdout", "stderr")) <= 512
    encoded = json.dumps([e.payload for e in facts])
    for forbidden in (
        "exampleValue",
        "hidden-value",
        "sensitive-value",
        "tester",
        "/private/other",
        str(request.scope.working_root),
        str(request.scope.runtime_home),
    ):
        assert forbidden not in encoded
    assert any(
        e["type"] == "execution.stdout" and e["payload"]["data"] == stdout for e in journal.buffers[request.run_id]
    )


async def test_durable_excerpt_omits_detached_tail_and_preserves_safe_head(host):
    from application.runs.record_execution import execute_tool
    from domain.execution import OutputPolicy
    from execution.fake import FakeExecutionBackend, FakeExecutionScenario

    request = make_request(host)
    journal = EventJournal(host, snapshot_provider=lambda _: {})
    backend = FakeExecutionBackend(
        FakeExecutionScenario(
            stdout="passed\n" + "a" * 100 + "\nPASSWORD=" + "z" * 100 + "hidden-tail",
            output_policy=OutputPolicy(preview_bytes_per_stream=64, preview_bytes_total=64),
        )
    )
    result = await execute_tool(request, backend=backend, journal=journal, include_preview=True)
    assert result["stdout_preview"].endswith("hidden-tail")
    preview = host.durable_events(request.run_id, 0)[-1].payload["preview"]
    assert preview["truncated"] and preview["stdout"].startswith("passed")
    assert "hidden-tail" not in preview["stdout"]
