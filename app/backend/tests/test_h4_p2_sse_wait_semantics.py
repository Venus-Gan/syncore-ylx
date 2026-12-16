from __future__ import annotations

import asyncio
import sqlite3
import threading

import pytest

from application.runs.journal import EventJournal
from application.runs.loop import ExecutionLoop
from application.sqlite_write_worker import SQLiteWriteWorker
from store import WorkbenchStore


def _store(tmp_path) -> WorkbenchStore:
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}", tmp_path)
    store.create_all()
    store.ensure_default("deepseek-chat", tmp_path / "workspace")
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
    journal = EventJournal(store, heartbeat_seconds=0, snapshot_provider=lambda _: {}, write_worker=worker)
    before_seq = store.get_run(blocked_run.id).seq
    entered = threading.Event()
    original_append = store.append_event

    def notice_append(*args, **kwargs):
        entered.set()
        return original_append(*args, **kwargs)

    store.append_event = notice_append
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
    waiting_stream = journal.events(waiting.id, 0)
    blocked_stream = journal.events(blocked_run.id, before_seq)
    try:
        assert await asyncio.to_thread(entered.wait, 1)
        assert worker.pending_count > 0
        assert not blocked.done()

        backlog = await asyncio.wait_for(anext(waiting_stream), timeout=1)
        assert backlog["type"] == "run.composition_selected"
        heartbeat = await asyncio.wait_for(anext(waiting_stream), timeout=1)
        assert heartbeat == {"type": "heartbeat"}
        assert await asyncio.wait_for(anext(blocked_stream), timeout=1) == {"type": "heartbeat"}

        blocker.rollback()
        blocker.close()
        blocker = None
        event = await asyncio.wait_for(blocked, timeout=1)
        assert event["seq"] == before_seq + 1
        assert event["type"] == "message.completed"
        assert await asyncio.wait_for(anext(blocked_stream), timeout=1) == event
        assert store.get_run(blocked_run.id).seq == before_seq + 1
    finally:
        if blocker is not None:
            blocker.rollback()
            blocker.close()
        if not blocked.done():
            blocked.cancel()
        await waiting_stream.aclose()
        await blocked_stream.aclose()
        await worker.close()


@pytest.mark.asyncio
async def test_event_journal_publishes_concurrent_durable_events_in_seq_order(tmp_path):
    store = _store(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "h4-p2-order-12345678", "排序")
    worker = SQLiteWriteWorker(max_workers=2, max_pending=8)
    journal = EventJournal(store, heartbeat_seconds=0, snapshot_provider=lambda _: {}, write_worker=worker)
    start_seq = store.get_run(run.id).seq
    entered = threading.Event()
    release = threading.Event()
    original = store.append_event

    def delayed(run_id, event_type, payload, *args, **kwargs):
        if payload.get("order") == 0:
            entered.set()
            assert release.wait(5)
        return original(run_id, event_type, payload, *args, **kwargs)

    store.append_event = delayed
    first = asyncio.create_task(journal.emit(run, "message.completed", {"order": 0}))
    assert await asyncio.to_thread(entered.wait, 1)
    second = asyncio.create_task(journal.emit(run, "message.completed", {"order": 1}))
    await asyncio.sleep(0)
    assert not second.done()
    release.set()
    one, two = await asyncio.gather(first, second)
    assert [one["seq"], two["seq"]] == [start_seq + 1, start_seq + 2]
    stream = journal.events(run.id, start_seq)
    assert [await asyncio.wait_for(anext(stream), timeout=1) for _ in range(2)] == [one, two]
    await stream.aclose()
    await worker.close()


@pytest.mark.asyncio
async def test_slow_subscriber_disconnect_reconnects_without_seq_gap(tmp_path, caplog):
    store = _store(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "h4-p2-slow-12345678", "慢消费者")
    worker = SQLiteWriteWorker(max_workers=1, max_pending=8)
    journal = EventJournal(
        store,
        heartbeat_seconds=0,
        snapshot_provider=lambda _: {},
        write_worker=worker,
        subscriber_queue_size=1,
    )
    events = journal.events(run.id, 0)
    first = await anext(events)
    assert first["seq"] == 1
    await journal.emit(run, "message.completed", {"text": "一"})
    await journal.emit(run, "message.completed", {"text": "二"})
    assert not journal.subscribers.get(run.id)
    assert any("slow SSE subscriber disconnected" in record.message for record in caplog.records)
    await events.aclose()

    # 断连后不是继续读原生成器，而是从最后已交付游标建立新订阅补齐 backlog。
    reconnected = journal.events(run.id, first["seq"])
    replay = [await asyncio.wait_for(anext(reconnected), timeout=1) for _ in range(2)]
    assert [item["seq"] for item in replay] == [2, 3]
    assert replay[-1]["type"] == "message.completed"
    await journal.emit(run, "message.completed", {"text": "三"})
    live = await asyncio.wait_for(anext(reconnected), timeout=1)
    assert live["seq"] == 4
    assert live["type"] == "message.completed"
    await reconnected.aclose()
    await worker.close()


@pytest.mark.asyncio
async def test_events_wait_for_inflight_committed_event_before_terminal_return(tmp_path):
    store = _store(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "h4-p2-inflight-12345678", "过渡")
    worker = SQLiteWriteWorker(max_workers=1, max_pending=8)
    journal = EventJournal(store, heartbeat_seconds=0, snapshot_provider=lambda _: {}, write_worker=worker)
    events = journal.events(run.id, 0)
    first_seq = (await asyncio.wait_for(anext(events), timeout=1))["seq"]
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
    assert await asyncio.wait_for(anext(events), timeout=1) == {"type": "heartbeat"}
    release.set()
    await asyncio.wait_for(pending, timeout=1)
    event = await asyncio.wait_for(anext(events), timeout=1)
    assert event["seq"] == first_seq + 1
    assert event["type"] == "message.delta"
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(anext(events), timeout=1)
    await pending
    await events.aclose()
    await worker.close()


@pytest.mark.asyncio
async def test_event_journal_repeated_cancellation_keeps_committed_event_publishable(tmp_path):
    store = _store(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "h4-p2-cancel-publish-12345678", "取消发布")
    worker = SQLiteWriteWorker(max_workers=1, max_pending=8)
    journal = EventJournal(store, heartbeat_seconds=3600, snapshot_provider=lambda _: {}, write_worker=worker)
    before_seq = store.get_run(run.id).seq
    stream = journal.events(run.id, before_seq)
    waiter = asyncio.create_task(anext(stream))
    original = store.append_event
    committed = threading.Event()
    release = threading.Event()

    def delayed(run_id, event_type, payload, *args, **kwargs):
        result = original(run_id, event_type, payload, *args, **kwargs)
        committed.set()
        assert release.wait(5)
        return result

    store.append_event = delayed
    task = asyncio.create_task(journal.emit(run, "message.completed", {"text": "仍要发布"}))
    assert await asyncio.to_thread(committed.wait, 1)
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=1)
    published = await asyncio.wait_for(waiter, timeout=1)
    assert published["seq"] == before_seq + 1
    assert published["type"] == "message.completed"
    await stream.aclose()
    await worker.close()


@pytest.mark.asyncio
async def test_terminal_event_survives_cancellation_during_post_commit_cleanup(tmp_path, settings):
    from runtime_fake import FakeRuntime

    store = _store(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "h4-p2-terminal-12345678", "hello")
    worker = SQLiteWriteWorker(max_workers=1, max_pending=8)
    journal = EventJournal(store, heartbeat_seconds=0, snapshot_provider=lambda _: {}, write_worker=worker)
    loop = ExecutionLoop(
        store,
        runtime=FakeRuntime(settings),
        journal=journal,
        normalize_hitl_event=lambda event: event,
        write_worker=worker,
    )
    events = journal.events(run.id, 0)
    assert (await anext(events))["seq"] == 1
    # 授权回收已合入状态事务。在同一提交后窗口阻塞终态事件写入。
    original_append = store.append_event
    entered = threading.Event()
    release = threading.Event()

    def blocked_terminal(run_id, event_type, *args, **kwargs):
        if event_type == "run.completed":
            entered.set()
            assert release.wait(5)
        return original_append(run_id, event_type, *args, **kwargs)

    store.append_event = blocked_terminal
    loop.start_run(run.id, "hello")
    execution = loop.tasks[run.id]
    try:
        assert await asyncio.to_thread(entered.wait, 1)
        assert store.get_run(run.id).status == "succeeded"
        while True:
            ready = await asyncio.wait_for(anext(events), timeout=1)
            if ready.get("type") == "heartbeat":
                break
        execution.cancel()
        await asyncio.sleep(0)
        assert not execution.done()
        assert await asyncio.wait_for(anext(events), timeout=1) == {"type": "heartbeat"}
        release.set()
        await asyncio.wait_for(execution, timeout=1)
        terminal = await asyncio.wait_for(anext(events), timeout=1)
        assert terminal["type"] == "run.completed"
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(anext(events), timeout=1)
    finally:
        release.set()
        if not execution.done():
            await asyncio.wait_for(execution, timeout=1)
        await events.aclose()
        await worker.close()
