from __future__ import annotations

import asyncio

import pytest

from config import Settings
from coordinator import RunCoordinator
from runtime_adapter import FakeRuntime
from store import WorkbenchStore


async def make_coordinator(tmp_path, delay=0.01):
    store = WorkbenchStore(f"sqlite:///{(tmp_path / 'workbench.db').as_posix()}")
    store.create_all()
    store.ensure_default("deepseek-chat", tmp_path)
    runtime = FakeRuntime(Settings(data_dir=tmp_path, runtime="fake", stream_delay=delay))
    coordinator = RunCoordinator(store, runtime)
    return store, coordinator


@pytest.mark.asyncio
async def test_different_conversations_execute_in_parallel(tmp_path):
    store, coordinator = await make_coordinator(tmp_path)
    first = store.create_conversation(store.list_profiles()[0].id, "first")
    second = store.create_conversation(store.list_profiles()[0].id, "second")
    run_one, _ = store.create_run(first.id, "parallel-one-12345678", "one")
    run_two, _ = store.create_run(second.id, "parallel-two-12345678", "two")
    coordinator.start_run(run_one.id, "one")
    coordinator.start_run(run_two.id, "two")
    assert len(coordinator.tasks) == 2
    await asyncio.gather(*list(coordinator.tasks.values()))
    assert store.get_run(run_one.id).status == "succeeded"
    assert store.get_run(run_two.id).status == "succeeded"
    await coordinator.close()


@pytest.mark.asyncio
async def test_cancel_transitions_through_cancelling_to_terminal(tmp_path):
    store, coordinator = await make_coordinator(tmp_path, delay=0.05)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "cancel-12345678", "long response")
    coordinator.start_run(run.id, "long response")
    await asyncio.sleep(0.06)
    await coordinator.cancel(run.id)
    assert store.get_run(run.id).status == "cancelled"
    assert run.id not in coordinator.tasks
    await coordinator.close()


@pytest.mark.asyncio
async def test_shutdown_marks_active_run_interrupted(tmp_path):
    store, coordinator = await make_coordinator(tmp_path, delay=0.05)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "shutdown-12345678", "long response")
    coordinator.start_run(run.id, "long response")
    await asyncio.sleep(0.06)
    await coordinator.close()
    assert store.get_run(run.id).status == "interrupted"


@pytest.mark.asyncio
async def test_snapshot_contains_atomic_live_draft(tmp_path):
    store, coordinator = await make_coordinator(tmp_path, delay=0.02)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "draft-12345678", "streaming")
    coordinator.start_run(run.id, "streaming")
    await asyncio.sleep(0.12)
    snapshot = coordinator.apply_snapshot(store.snapshot(conversation.id))
    assert snapshot["active_run_id"] == run.id
    assert snapshot["draft"]
    assert snapshot["last_seq"] > 0
    await coordinator.cancel(run.id)
    await coordinator.close()
