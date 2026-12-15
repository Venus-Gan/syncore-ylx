from __future__ import annotations

import asyncio

import pytest
from conftest import authorized_client, create_test_app, operation_id

from application.runs.admission import RunAdmission
from application.runs.ports import AskExpertContext
from db_models import RunRecord
from errors import WorkbenchError


def _create_expert(client, *, name="实例专家", prompt="你是实例专家。"):
    response = client.post(
        "/api/workbench/experts",
        json={"name": name, "prompt": prompt, "model": "fake-model"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _add_instance(client, workspace_id, expert_id):
    response = client.post(
        "/api/workbench/workspace-experts",
        json={"workspace_id": workspace_id, "expert_id": expert_id},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_conversation(client, workspace_id):
    response = client.post(
        "/api/workbench/conversations",
        json={"title": "H4-P1 实例准入", "workspace_id": workspace_id},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _attach_and_compose(client, conversation_id, workspace_expert_ids):
    for workspace_expert_id in workspace_expert_ids:
        response = client.post(
            f"/api/workbench/conversations/{conversation_id}/participants",
            json={"workspace_expert_id": workspace_expert_id},
        )
        assert response.status_code == 200, response.text
    response = client.patch(
        f"/api/workbench/conversations/{conversation_id}/next-composition",
        json={
            "primary_workspace_expert_id": workspace_expert_ids[0],
            "participant_workspace_expert_ids": workspace_expert_ids,
        },
    )
    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    ("collection", "method_name"),
    [
        ("runtime_locks", "locked_runtimes"),
        ("conversation_locks", "locked_conversations"),
    ],
)
def test_multi_lock_acquisition_cancellation_releases_acquired_locks(collection, method_name):
    admission = RunAdmission(None, None)

    async def scenario():
        locks = getattr(admission, collection)
        blocker = locks["z"]
        await blocker.acquire()
        task = asyncio.create_task(_enter_locks(admission, method_name, ["a", "z"]))
        try:
            await asyncio.sleep(0.05)
            assert locks["a"].locked()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert not locks["a"].locked()
            await asyncio.wait_for(locks["a"].acquire(), timeout=0.1)
            locks["a"].release()
        finally:
            blocker.release()

    asyncio.run(scenario())


async def _enter_locks(admission, method_name, ids):
    async with getattr(admission, method_name)(ids):
        await asyncio.sleep(60)


def test_admission_reacquires_after_lock_target_changes(settings):
    from runtime_fake import FakeRuntime

    app = create_test_app(settings, runtime=FakeRuntime(settings))
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        first = _add_instance(client, workspace_id, _create_expert(client, name="第一专家")["id"])
        second = _add_instance(client, workspace_id, _create_expert(client, name="第二专家")["id"])
        conversation = _create_conversation(client, workspace_id)
        _attach_and_compose(client, conversation["id"], [first["id"], second["id"]])

        admission = app.state.coordinator.admission

        async def scenario():
            first_lock = admission.runtime_locks[first["id"]]
            second_lock = admission.runtime_locks[second["id"]]
            await first_lock.acquire()
            await second_lock.acquire()
            task = asyncio.create_task(
                admission.admit_run(conversation["id"], operation_id("h4-p1-lock-change"), "short")
            )
            try:
                await asyncio.sleep(0.05)
                assert not task.done()
                app.state.conversations.update_next_composition(
                    conversation["id"],
                    {
                        "primary_workspace_expert_id": second["id"],
                        "participant_workspace_expert_ids": [second["id"]],
                    },
                )
                first_lock.release()
                await asyncio.sleep(0.05)
                assert not task.done(), "准入必须释放旧锁集合并等待新的实例锁"
                second_lock.release()
                return await asyncio.wait_for(task, timeout=5)
            finally:
                for lock in (first_lock, second_lock):
                    if lock.locked():
                        lock.release()

        run, replay = asyncio.run(scenario())
        assert replay is False
        assert run.scope_id == second["id"]
        app.state.store.transition(run.id, "pending", "cancelled")


@pytest.mark.parametrize("mutation", ["update_config", "sync", "archive"])
def test_active_invocation_blocks_workspace_expert_mutations(settings, mutation):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        instance = _add_instance(client, workspace_id, _create_expert(client)["id"])
        conversation = _create_conversation(client, workspace_id)
        store = app.state.store
        run, _ = store.create_run(conversation["id"], operation_id("h4-p1-invocation"), "short")
        attempt = store.attempts_for_run(run.id)[0]
        store.transition(run.id, "pending", "cancelled")
        store.create_invocation(
            run_id=run.id,
            attempt_id=attempt.id,
            invocation_thread_id="h4-p1-invocation-thread",
            workspace_expert_id=instance["id"],
            status="running",
        )
        path = f"/api/workbench/workspace-experts/{instance['id']}"
        if mutation == "update_config":
            response = client.patch(path, json={"config_overrides": {"thinking": False}})
        else:
            response = client.post(f"{path}/{mutation}")
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "workspace_expert_busy"


def test_active_invocation_blocks_workspace_expert_delete(settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        instance = _add_instance(client, workspace_id, _create_expert(client)["id"])
        conversation = _create_conversation(client, workspace_id)
        store = app.state.store
        run, _ = store.create_run(conversation["id"], operation_id("h4-p1-delete"), "short")
        attempt = store.attempts_for_run(run.id)[0]
        store.transition(run.id, "pending", "cancelled")
        assert client.post(f"/api/workbench/workspace-experts/{instance['id']}/archive").status_code == 200
        store.create_invocation(
            run_id=run.id,
            attempt_id=attempt.id,
            invocation_thread_id="h4-p1-delete-thread",
            workspace_expert_id=instance["id"],
            status="running",
        )
        response = client.delete(f"/api/workbench/workspace-experts/{instance['id']}")
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "workspace_expert_busy"


def test_active_invocation_blocks_owner_expert_changes(settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        expert = _create_expert(client)
        instance = _add_instance(client, workspace_id, expert["id"])
        conversation = _create_conversation(client, workspace_id)
        store = app.state.store
        run, _ = store.create_run(conversation["id"], operation_id("h4-p1-expert-busy"), "short")
        attempt = store.attempts_for_run(run.id)[0]
        store.transition(run.id, "pending", "cancelled")
        store.create_invocation(
            run_id=run.id,
            attempt_id=attempt.id,
            invocation_thread_id="h4-p1-expert-thread",
            workspace_expert_id=instance["id"],
            status="running",
        )
        response = client.patch(f"/api/workbench/experts/{expert['id']}", json={"prompt": "不允许"})
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "expert_busy"


def test_active_attempt_blocks_workspace_expert_mutation_after_run_projection_drift(settings):
    from runtime_fake import FakeRuntime

    app = create_test_app(settings, runtime=FakeRuntime(settings))
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        instance = _add_instance(client, workspace_id, _create_expert(client)["id"])
        conversation = _create_conversation(client, workspace_id)
        _attach_and_compose(client, conversation["id"], [instance["id"]])
        run, _ = asyncio.run(
            app.state.coordinator.admission.admit_run(conversation["id"], operation_id("h4-p1-active-attempt"), "short")
        )
        with app.state.store.sessions.begin() as session:
            session.get(RunRecord, run.id).status = "succeeded"
        response = client.patch(
            f"/api/workbench/workspace-experts/{instance['id']}",
            json={"config_overrides": {"thinking": False}},
        )
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "workspace_expert_busy"


def test_ask_expert_waits_for_shared_instance_lock(settings):
    from runtime_fake import FakeRuntime

    settings.stream_delay = 0
    runtime = FakeRuntime(settings)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        workspace_id = bootstrap["current_workspace_id"]
        instance = _add_instance(client, workspace_id, _create_expert(client)["id"])
        conversation = _create_conversation(client, workspace_id)
        store = app.state.store
        run, _ = store.create_run(conversation["id"], operation_id("h4-p1-ask-lock"), "short")
        context = AskExpertContext(
            run_id=run.id,
            attempt_id=store.current_attempt_id(run.id) or "",
            conversation_id=conversation["id"],
            workspace_id=workspace_id,
            operation_id=run.operation_id,
            memory_namespace="workspace:h4-p1",
            scope_kind="workspace",
            main_agent=True,
        )
        admission = app.state.coordinator.admission

        async def scenario():
            lock = admission.runtime_locks[instance["id"]]
            await lock.acquire()
            task = asyncio.create_task(
                app.state.coordinator.ask_expert.invoke(
                    context=context, workspace_expert_id=instance["id"], task="复核"
                )
            )
            try:
                await asyncio.sleep(0.05)
                assert not task.done(), "ask_expert 必须等待同一实例的共享准入锁"
                lock.release()
                return await asyncio.wait_for(task, timeout=5)
            finally:
                if lock.locked():
                    lock.release()

        assert asyncio.run(scenario())


def test_stale_attempt_and_invocation_writes_are_rejected(settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        bootstrap = client.get("/api/workbench/bootstrap").json()
        conversation = _create_conversation(client, bootstrap["current_workspace_id"])
        store = app.state.store
        run, _ = store.create_run(conversation["id"], operation_id("h4-p1-stale"), "short")
        first = store.attempts_for_run(run.id)[0]
        store.transition(run.id, "pending", "cancelled")
        store.retry_run(run.id)
        second = store.attempts_for_run(run.id)[1]

        with pytest.raises((ValueError, WorkbenchError)):
            store.transition(run.id, ("pending", "running"), "succeeded", expected_attempt_id=first.id)
        assert store.get_run(run.id).status == "pending"
        assert store.active_attempt_for_run(run.id).id == second.id

        with pytest.raises((ValueError, WorkbenchError)):
            store.append_event(run.id, "message.completed", {"text": "旧回调"}, attempt_id=first.id)
        assert [event for event in store.durable_events(run.id, 0) if event.type == "message.completed"] == []

        invocation = store.create_invocation(
            run_id=run.id,
            attempt_id=second.id,
            invocation_thread_id="h4-p1-stale-invocation",
            status="running",
        )
        store.update_invocation(invocation.id, status="succeeded", ended=True)
        with pytest.raises((ValueError, WorkbenchError)):
            store.update_invocation(invocation.id, status="failed", error="late")
        records = store.invocations_for_run(run.id)
        assert next(item.id for item in records if item.id == invocation.id) == invocation.id
        assert next(item.status for item in records if item.id == invocation.id) == "succeeded"
