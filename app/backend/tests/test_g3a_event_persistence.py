from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError, StatementError

from config import Settings
from coordinator import RunCoordinator
from db_models import ApprovalRecord, RunRecord
from migrations_runner import run_contract_migrations, run_migrations
from runtime_adapter import FakeRuntime
from store import WorkbenchStore


def make_store(tmp_path, buffer_size=256, heartbeat_seconds=15.0):
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}")
    store.create_all()
    store.ensure_default("deepseek-chat", tmp_path)
    runtime = FakeRuntime(Settings(data_dir=tmp_path, runtime="fake", stream_delay=0.001))
    return store, RunCoordinator(store, runtime, buffer_size, heartbeat_seconds)


async def collect(generator):
    return [event async for event in generator]


async def run_to_waiting(store, coordinator, operation="approval-12345678"):
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, operation, "请求审批并写入报告")
    coordinator.start_run(run.id, "请求审批并写入报告")
    await asyncio.gather(*list(coordinator.tasks.values()))
    assert store.get_run(run.id).status == "waiting_for_approval"
    return run


def db_pragmas(store):
    with store.engine.connect() as connection:
        return {
            "foreign_keys": connection.exec_driver_sql("PRAGMA foreign_keys").scalar(),
            "journal_mode": connection.exec_driver_sql("PRAGMA journal_mode").scalar(),
            "busy_timeout": connection.exec_driver_sql("PRAGMA busy_timeout").scalar(),
        }


def test_every_runtime_connection_applies_sqlite_pragmas(tmp_path):
    store, _ = make_store(tmp_path)
    assert db_pragmas(store) == {"foreign_keys": 1, "journal_mode": "wal", "busy_timeout": 15000}
    store.engine.dispose()
    assert db_pragmas(store) == {"foreign_keys": 1, "journal_mode": "wal", "busy_timeout": 15000}


def test_foreign_keys_are_enforced_on_real_database(tmp_path):
    store, _ = make_store(tmp_path)
    with pytest.raises(IntegrityError), store.sessions.begin() as session:
        session.add(RunRecord(conversation_id="missing-conversation", operation_id="orphan-12345678"))


def test_event_seq_rolls_back_with_failed_payload(tmp_path):
    store, _ = make_store(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "atomic-12345678", "atomic")
    before = run.seq
    with pytest.raises(StatementError):
        store.append_event(run.id, "tool.started", {"bad": object()})
    assert store.get_run(run.id).seq == before
    assert [event.type for event in store.durable_events(run.id, 0)] == ["run.composition_selected"]

    seq, conversation_id, operation_id = store.append_event(run.id, "tool.started", {"ok": True})
    assert seq == before + 1
    assert (conversation_id, operation_id) == (run.conversation_id, run.operation_id)
    assert [event.seq for event in store.durable_events(run.id, 0)] == [before, seq]


def test_concurrent_event_writers_get_contiguous_sequences(tmp_path):
    store, _ = make_store(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "concurrent-12345678", "concurrent")
    barrier = threading.Barrier(8)

    def write(index):
        barrier.wait()
        return store.append_event(run.id, "tool.started", {"index": index})[0]

    with ThreadPoolExecutor(max_workers=8) as pool:
        sequences = list(pool.map(write, range(8)))

    assert sorted(sequences) == list(range(2, 10))
    events = list(store.durable_events(run.id, 0))
    assert [event.seq for event in events] == list(range(1, 10))
    assert store.get_run(run.id).seq == 9


def test_failed_migration_rolls_back_version_and_rerun_succeeds(tmp_path):
    database = tmp_path / "migration.db"
    database_url = f"sqlite:///{database.as_posix()}"
    run_migrations(database_url, "0006_run_runtime_snapshot")
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE approvals (id TEXT PRIMARY KEY)")

    with pytest.raises(OperationalError):
        run_contract_migrations(database_url)

    with sqlite3.connect(database) as connection:
        version = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        indexes = {row[1] for row in connection.execute("PRAGMA index_list('approvals')")}
    assert version == "0006_run_runtime_snapshot"
    assert "ix_approvals_pending_run" not in indexes

    with sqlite3.connect(database) as connection:
        connection.execute("DROP TABLE approvals")
    run_contract_migrations(database_url)
    run_contract_migrations(database_url)
    with sqlite3.connect(database) as connection:
        version = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert version == "0018_h2_contract_cleanup"
    assert "approvals" in tables


async def test_approval_survives_new_coordinator_and_is_one_time(tmp_path):
    store, first = make_store(tmp_path)
    run = await run_to_waiting(store, first)
    snapshot = first.public_snapshot(run.conversation_id)
    assert snapshot["approval"]["approval_id"] == f"approval-{run.id}"

    second = RunCoordinator(store, first.runtime)
    assert second.public_snapshot(run.conversation_id)["approval"]["approval_id"] == f"approval-{run.id}"
    with store.sessions() as session:
        record = session.scalar(select(ApprovalRecord).where(ApprovalRecord.run_id == run.id))
        assert record.status == "pending"
        assert record.config_hash == store.get_run(run.id).config_hash
        assert record.allowed_decisions == ["approve", "reject"]
        assert record.action_hash

    await second.approve(run.id, "approve")
    await asyncio.gather(*list(second.tasks.values()))
    assert store.get_run(run.id).status == "succeeded"
    with store.sessions() as session:
        record = session.scalar(select(ApprovalRecord).where(ApprovalRecord.run_id == run.id))
        assert record.status == "resolved"
        assert record.response == {"decision": "approve", "claimed_at": record.response["claimed_at"]}
        assert record.resolved_at
    with pytest.raises(Exception) as repeated:
        await second.approve(run.id, "approve")
    assert getattr(repeated.value, "status_code", None) == 409
    await second.close()


async def test_pending_approval_can_only_be_claimed_once(tmp_path):
    store, coordinator = make_store(tmp_path)
    run = await run_to_waiting(store, coordinator, "claim-once-12345678")
    assert store.claim_approval(run.id, "approve") == f"approval-{run.id}"
    with pytest.raises(Exception) as repeated:
        store.claim_approval(run.id, "approve")
    assert getattr(repeated.value, "code", None) == "approval_not_pending"
    with store.sessions() as session:
        record = session.scalar(select(ApprovalRecord).where(ApprovalRecord.run_id == run.id))
        assert record.status == "responding"
        assert record.response["decision"] == "approve"
        assert record.resolved_at is None
    store.resolve_approval(run.id, success=True)
    await coordinator.close()


async def test_reject_decision_is_recorded_and_resumes_same_run(tmp_path):
    store, coordinator = make_store(tmp_path)
    run = await run_to_waiting(store, coordinator, "reject-12345678")
    await coordinator.approve(run.id, "reject")
    await asyncio.gather(*list(coordinator.tasks.values()))
    assert store.get_run(run.id).status == "succeeded"
    with store.sessions() as session:
        record = session.scalar(select(ApprovalRecord).where(ApprovalRecord.run_id == run.id))
        assert record.status == "resolved"
        assert record.response["decision"] == "reject"
    await coordinator.close()


async def test_approval_rejects_cross_run_and_config_change(tmp_path):
    store, coordinator = make_store(tmp_path)
    first_run = await run_to_waiting(store, coordinator, "approval-a-12345678")
    other_conversation = store.create_conversation(None, "另一个会话")
    other_run, _ = store.create_run(other_conversation.id, "approval-b-12345678", "无关运行")

    with pytest.raises(Exception) as cross:
        store.claim_approval(other_run.id, "approve")
    assert getattr(cross.value, "code", None) == "approval_not_pending"
    assert store.pending_approval_payload(first_run.id) is not None

    with store.sessions.begin() as session:
        record = session.scalar(select(ApprovalRecord).where(ApprovalRecord.run_id == first_run.id))
        record.config_hash = "changed"
    with pytest.raises(Exception) as changed:
        store.claim_approval(first_run.id, "approve")
    assert getattr(changed.value, "code", None) == "approval_config_changed"
    assert store.get_run(first_run.id).status == "waiting_for_approval"
    await coordinator.close()


async def test_restart_reconciliation_leaves_no_pending_approval(tmp_path):
    store, coordinator = make_store(tmp_path)
    run = await run_to_waiting(store, coordinator, "restart-g3a-12345678")
    assert store.pending_approval_payload(run.id) is not None

    assert store.interrupt_active_runs() == 1
    assert store.get_run(run.id).status == "interrupted"
    assert store.pending_approval_payload(run.id) is None
    with store.sessions() as session:
        record = session.scalar(select(ApprovalRecord).where(ApprovalRecord.run_id == run.id))
        assert record.status == "cancelled"
        assert record.resolved_at
    assert coordinator.apply_snapshot(store.snapshot(run.conversation_id))["approval"] is None
    await coordinator.close()


async def test_sse_replays_from_zero_middle_and_last(tmp_path):
    store, coordinator = make_store(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "replay-12345678", "short")
    coordinator.start_run(run.id, "short")
    await asyncio.gather(*list(coordinator.tasks.values()))

    all_events = await asyncio.wait_for(collect(coordinator.events(run.id, 0)), timeout=1)
    assert all_events[-1]["type"] == "run.completed"
    assert [event["seq"] for event in all_events] == list(range(1, len(all_events) + 1))
    middle = all_events[len(all_events) // 2]["seq"]
    remainder = await asyncio.wait_for(collect(coordinator.events(run.id, middle)), timeout=1)
    assert remainder[0]["seq"] == middle + 1
    assert remainder[-1]["type"] == "run.completed"
    tail = await asyncio.wait_for(collect(coordinator.events(run.id, all_events[-1]["seq"])), timeout=0.5)
    assert tail == []
    await coordinator.close()


async def test_delta_gap_sends_reset_snapshot_and_continues_live(tmp_path):
    store, coordinator = make_store(tmp_path, buffer_size=3)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "gap-12345678", "gap")
    for index in range(5):
        await coordinator.emit(run, "message.delta", {"text": str(index)})

    generator = coordinator.events(run.id, 0)
    selected = await asyncio.wait_for(anext(generator), timeout=1)
    assert selected["type"] == "run.composition_selected"
    reset = await asyncio.wait_for(anext(generator), timeout=1)
    assert reset["type"] == "run.reset"
    assert reset["seq"] == 6
    assert reset["payload"]["reason"] == "delta_gap"
    assert reset["payload"]["latest_seq"] == 6
    assert reset["payload"]["snapshot"]["conversation"]["id"] == conversation.id
    assert reset["payload"]["snapshot"]["runs"][0]["id"] == run.id
    assert reset["payload"]["snapshot"]["last_seq"] == 6

    await coordinator.emit(run, "message.delta", {"text": "5"})
    follow = await asyncio.wait_for(anext(generator), timeout=1)
    assert follow["seq"] == 7
    assert follow["type"] == "message.delta"
    await generator.aclose()
    await coordinator.close()


async def test_heartbeat_keeps_connection_alive_and_cleans_up(tmp_path):
    store, coordinator = make_store(tmp_path, heartbeat_seconds=0.01)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "heartbeat-12345678", "wait")
    generator = coordinator.events(run.id, 0)
    selected = await asyncio.wait_for(anext(generator), timeout=1)
    assert selected["type"] == "run.composition_selected"
    heartbeat = await asyncio.wait_for(anext(generator), timeout=1)
    assert heartbeat == {"type": "heartbeat"}
    assert coordinator.subscribers[run.id]
    await generator.aclose()
    assert not coordinator.subscribers[run.id]
    await coordinator.close()


async def test_100k_deltas_keep_buffer_bounded_and_sequence_contiguous(tmp_path):
    store, coordinator = make_store(tmp_path, buffer_size=256)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "stress-12345678", "stress")
    slow_queue = asyncio.Queue(maxsize=1)
    slow_queue.put_nowait({"seq": 0})
    coordinator.subscribers[run.id].add(slow_queue)

    started = time.perf_counter()
    for index in range(100_000):
        await coordinator.emit(run, "message.delta", {"text": str(index)})
    elapsed = time.perf_counter() - started

    buffered = list(coordinator.buffers[run.id])
    assert len(buffered) == 256
    assert [event["seq"] for event in buffered] == list(range(100_001 - 255, 100_002))
    assert store.get_run(run.id).seq == 100_001
    assert slow_queue not in coordinator.subscribers[run.id]
    print(f"100k deltas elapsed={elapsed:.3f}s")
    await coordinator.close()
