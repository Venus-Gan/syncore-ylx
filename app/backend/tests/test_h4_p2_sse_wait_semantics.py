from __future__ import annotations

import asyncio
import sqlite3
import threading
import time

import pytest

from application.runs.journal import EventJournal
from application.sqlite_write_worker import SQLiteWriteWorker
from store import WorkbenchStore


def _store(tmp_path) -> WorkbenchStore:
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}", tmp_path)
    store.create_all()
    store.ensure_default("deepseek-chat", tmp_path)
    return store


@pytest.mark.asyncio
async def test_external_write_lock_keeps_heartbeat_and_committed_backlog_flowing(tmp_path, monkeypatch):
    import sqlite_config

    monkeypatch.setattr(sqlite_config, "BUSY_TIMEOUT_MS", 1000)
    store = _store(tmp_path)
    first = store.list_conversations()[0]
    waiting, _ = store.create_run(first.id, "h4-p2-wait-12345678", "等待")
    other = store.create_conversation(None, "另一个会话")
    blocked_run, _ = store.create_run(other.id, "h4-p2-blocked-12345678", "被锁")
    worker = SQLiteWriteWorker(max_workers=1, max_pending=8)
    journal = EventJournal(
        store,
        heartbeat_seconds=0.01,
        snapshot_provider=lambda _: {},
        write_worker=worker,
    )
    before_seq = store.get_run(blocked_run.id).seq
    queue: asyncio.Queue = asyncio.Queue(maxsize=100)
    journal.subscribers[blocked_run.id].add(queue)
    blocker = sqlite3.connect(tmp_path / "workbench.db", timeout=0.05, isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    blocked = asyncio.create_task(
        journal.emit(
            blocked_run,
            "message.completed",
            {"text": "提交后可见"},
            attempt_id=store.current_attempt_id(blocked_run.id),
        )
    )
    try:
        for _ in range(1000):
            if worker.pending_count:
                break
            await asyncio.sleep(0.001)
        assert worker.pending_count > 0
        await asyncio.sleep(0.05)
        assert not blocked.done()
        assert queue.empty()

        events = journal.events(waiting.id, 0)
        backlog = await asyncio.wait_for(anext(events), timeout=1)
        assert backlog["type"] == "run.composition_selected"
        heartbeat = await asyncio.wait_for(anext(events), timeout=1)
        assert heartbeat == {"type": "heartbeat"}
        await events.aclose()

        blocker.rollback()
        blocker.close()
        blocker = None
        event = await asyncio.wait_for(blocked, timeout=1)
        assert event["seq"] == before_seq + 1
        assert event["type"] == "message.completed"
        assert queue.get_nowait() == event
        assert store.get_run(blocked_run.id).seq == before_seq + 1
    finally:
        if blocker is not None:
            blocker.rollback()
            blocker.close()
        if not blocked.done():
            blocked.cancel()
        await worker.close()


@pytest.mark.asyncio
async def test_event_journal_publishes_concurrent_durable_events_in_seq_order(tmp_path):
    store = _store(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "h4-p2-order-12345678", "排序")
    worker = SQLiteWriteWorker(max_workers=2, max_pending=8)
    journal = EventJournal(store, heartbeat_seconds=1.0, snapshot_provider=lambda _: {}, write_worker=worker)
    original = store.append_event

    def delayed(run_id, event_type, payload, *args, **kwargs):
        result = original(run_id, event_type, payload, *args, **kwargs)
        if payload.get("order") == 0:
            time.sleep(0.05)
        return result

    store.append_event = delayed
    queue: asyncio.Queue = asyncio.Queue(maxsize=100)
    journal.subscribers[run.id].add(queue)
    first = asyncio.create_task(journal.emit(run, "message.completed", {"order": 0}))
    await asyncio.sleep(0.01)
    second = asyncio.create_task(journal.emit(run, "message.completed", {"order": 1}))
    one, two = await asyncio.gather(first, second)
    assert [one["seq"], two["seq"]] == list(range(one["seq"], one["seq"] + 2))
    queued = [queue.get_nowait(), queue.get_nowait()]
    assert [item["seq"] for item in queued] == [one["seq"], two["seq"]]
    assert [item["seq"] for item in journal.buffers[run.id]] == [one["seq"], two["seq"]]
    await worker.close()


@pytest.mark.asyncio
async def test_slow_subscriber_disconnect_reconnects_without_seq_gap(tmp_path):
    store = _store(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "h4-p2-slow-12345678", "慢消费者")
    worker = SQLiteWriteWorker(max_workers=1, max_pending=8)
    journal = EventJournal(store, heartbeat_seconds=0.01, snapshot_provider=lambda _: {}, write_worker=worker)
    slow: asyncio.Queue = asyncio.Queue(maxsize=1)
    slow.put_nowait({"seq": 0})
    journal.subscribers[run.id].add(slow)
    await journal.emit(run, "message.completed", {"text": "一"})
    assert slow not in journal.subscribers[run.id]

    events = journal.events(run.id, 0)
    replay = [await asyncio.wait_for(anext(events), timeout=1) for _ in range(2)]
    assert [item["seq"] for item in replay] == [1, 2]
    assert replay[-1]["type"] == "message.completed"
    await journal.emit(run, "message.completed", {"text": "二"})
    live = await asyncio.wait_for(anext(events), timeout=1)
    assert live["seq"] == 3
    assert live["type"] == "message.completed"
    await events.aclose()
    await worker.close()


@pytest.mark.asyncio
async def test_events_wait_for_inflight_committed_event_before_terminal_return(tmp_path):
    store = _store(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "h4-p2-inflight-12345678", "过渡")
    worker = SQLiteWriteWorker(max_workers=1, max_pending=8)
    journal = EventJournal(store, heartbeat_seconds=0.01, snapshot_provider=lambda _: {}, write_worker=worker)
    events = journal.events(run.id, 0)
    assert (await asyncio.wait_for(anext(events), timeout=1))["seq"] == 1
    original = store.append_event
    committed = threading.Event()
    release = threading.Event()

    def delayed(run_id, event_type, payload, *args, **kwargs):
        result = original(run_id, event_type, payload, *args, **kwargs)
        committed.set()
        assert release.wait(5)
        return result

    store.append_event = delayed
    pending = asyncio.create_task(journal.emit(run, "message.delta", {"text": "过渡中"}))
    assert await asyncio.to_thread(committed.wait, 1)
    store.transition(run.id, ("pending",), "cancelled")
    waiting = asyncio.create_task(anext(events))
    await asyncio.sleep(0.05)
    assert waiting.done()
    assert waiting.result() == {"type": "heartbeat"}
    release.set()
    event = await asyncio.wait_for(anext(events), timeout=1)
    assert event["seq"] == 2
    assert event["type"] == "message.delta"
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(anext(events), timeout=1)
    await pending
    await events.aclose()
    await worker.close()
