from __future__ import annotations

import asyncio

import pytest
from conftest import authorized_client, create_test_app, operation_id

from application.runs.admission import RunAdmission
from application.runs.ports import AskExpertContext
from db_models import RunRecord
from errors import WorkbenchError


class _ObservedLock(asyncio.Lock):
    """可观察的 asyncio.Lock：attempted 由 acquire 在等待前设置，不依赖 sleep 推断状态。"""

    def __init__(self):
        super().__init__()
        self.attempted = asyncio.Event()

    async def acquire(self):
        self.attempted.set()
        return await super().acquire()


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
        for key in ("a", "z"):
            locks[key] = _ObservedLock()
        blocker = locks["z"]
        await blocker.acquire()
        blocker.attempted.clear()
        task = asyncio.create_task(_enter_locks(admission, method_name, ["a", "z"]))
        try:
            await asyncio.wait_for(blocker.attempted.wait(), timeout=1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

            async def probe():
                async with getattr(admission, method_name)(["a"]):
                    return True

            assert await asyncio.wait_for(probe(), timeout=1)
        finally:
            blocker.release()

    asyncio.run(scenario())


async def _enter_locks(admission, method_name, ids):
    async with getattr(admission, method_name)(ids):
        await asyncio.Event().wait()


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
            first_lock = admission.runtime_locks[first["id"]] = _ObservedLock()
            second_lock = admission.runtime_locks[second["id"]] = _ObservedLock()
            await first_lock.acquire()
            await second_lock.acquire()
            first_lock.attempted.clear()
            second_lock.attempted.clear()
            task = asyncio.create_task(
                admission.admit_run(conversation["id"], operation_id("h4-p1-lock-change"), "short")
            )
            try:
                await asyncio.wait_for(first_lock.attempted.wait(), timeout=1)
                app.state.conversations.update_next_composition(
                    conversation["id"],
                    {
                        "primary_workspace_expert_id": second["id"],
                        "participant_workspace_expert_ids": [second["id"]],
                    },
                )
                first_lock.release()
                await asyncio.wait_for(second_lock.attempted.wait(), timeout=1)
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
        store.create_invocation(
            run_id=run.id,
            attempt_id=attempt.id,
            invocation_thread_id="h4-p1-invocation-thread",
            workspace_expert_id=instance["id"],
            status="running",
        )
        store.transition(run.id, "pending", "cancelled")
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
        assert client.post(f"/api/workbench/workspace-experts/{instance['id']}/archive").status_code == 200
        run, _ = store.create_run(conversation["id"], operation_id("h4-p1-delete"), "short")
        attempt = store.attempts_for_run(run.id)[0]
        store.create_invocation(
            run_id=run.id,
            attempt_id=attempt.id,
            invocation_thread_id="h4-p1-delete-thread",
            workspace_expert_id=instance["id"],
            status="running",
        )
        store.transition(run.id, "pending", "cancelled")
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
        store.create_invocation(
            run_id=run.id,
            attempt_id=attempt.id,
            invocation_thread_id="h4-p1-expert-thread",
            workspace_expert_id=instance["id"],
            status="running",
        )
        store.transition(run.id, "pending", "cancelled")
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
            lock = admission.runtime_locks[instance["id"]] = _ObservedLock()
            await lock.acquire()
            lock.attempted.clear()
            task = asyncio.create_task(
                app.state.coordinator.ask_expert.invoke(
                    context=context, workspace_expert_id=instance["id"], task="复核"
                )
            )
            try:
                await asyncio.wait_for(lock.attempted.wait(), timeout=1)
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


def test_concurrent_workspace_expert_main_admissions_have_one_winner(settings):
    from runtime_fake import FakeRuntime

    app = create_test_app(settings, runtime=FakeRuntime(settings))
    with authorized_client(app) as client:
        workspace_id = client.get("/api/workbench/bootstrap").json()["current_workspace_id"]
        instance = _add_instance(client, workspace_id, _create_expert(client)["id"])
        first = _create_conversation(client, workspace_id)
        second = _create_conversation(client, workspace_id)
        _attach_and_compose(client, first["id"], [instance["id"]])
        _attach_and_compose(client, second["id"], [instance["id"]])
        admission = app.state.coordinator.admission

        async def scenario():
            return await asyncio.gather(
                admission.admit_run(first["id"], operation_id("h4-p1-race-first"), "第一条"),
                admission.admit_run(second["id"], operation_id("h4-p1-race-second"), "第二条"),
                return_exceptions=True,
            )

        results = asyncio.run(scenario())
        winners = [item for item in results if not isinstance(item, BaseException)]
        errors = [item for item in results if isinstance(item, BaseException)]
        assert len(winners) == 1
        assert len(errors) == 1
        assert isinstance(errors[0], WorkbenchError)
        assert errors[0].code == "workspace_expert_busy"
        app.state.store.transition(winners[0][0].id, "pending", "cancelled")


def test_child_invocation_blocks_other_conversation_main_admission_and_retry(settings):
    from runtime_fake import FakeRuntime

    app = create_test_app(settings, runtime=FakeRuntime(settings))
    with authorized_client(app) as client:
        workspace_id = client.get("/api/workbench/bootstrap").json()["current_workspace_id"]
        instance = _add_instance(client, workspace_id, _create_expert(client)["id"])
        first = _create_conversation(client, workspace_id)
        second = _create_conversation(client, workspace_id)
        _attach_and_compose(client, first["id"], [instance["id"]])
        _attach_and_compose(client, second["id"], [instance["id"]])
        store = app.state.store
        run, _ = store.create_run(first["id"], operation_id("h4-p1-child-owner"), "short")
        attempt = store.attempts_for_run(run.id)[0]
        store.create_invocation(
            run_id=run.id,
            attempt_id=attempt.id,
            invocation_thread_id="h4-p1-child-active",
            workspace_expert_id=instance["id"],
            status="running",
        )
        store.transition(run.id, "pending", "cancelled")

        with pytest.raises(WorkbenchError) as admitted:
            asyncio.run(
                app.state.coordinator.admission.admit_run(second["id"], operation_id("h4-p1-child-blocked"), "short")
            )
        assert admitted.value.code == "workspace_expert_busy"
        with pytest.raises(WorkbenchError) as retried:
            asyncio.run(app.state.coordinator.admission.retry_run(run.id))
        assert retried.value.code == "workspace_expert_busy"


def test_active_main_attempt_blocks_ask_expert(settings):
    from runtime_fake import FakeRuntime

    app = create_test_app(settings, runtime=FakeRuntime(settings))
    with authorized_client(app) as client:
        workspace_id = client.get("/api/workbench/bootstrap").json()["current_workspace_id"]
        instance = _add_instance(client, workspace_id, _create_expert(client)["id"])
        conversation = _create_conversation(client, workspace_id)
        _attach_and_compose(client, conversation["id"], [instance["id"]])
        store = app.state.store
        run, _ = asyncio.run(
            app.state.coordinator.admission.admit_run(conversation["id"], operation_id("h4-p1-main-holds"), "short")
        )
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
        with pytest.raises(WorkbenchError) as blocked:
            asyncio.run(
                app.state.coordinator.ask_expert.invoke(
                    context=context, workspace_expert_id=instance["id"], task="复核"
                )
            )
        assert blocked.value.code == "workspace_expert_busy"
        store.transition(run.id, "pending", "cancelled")


def test_retry_waits_for_shared_instance_lock(settings):
    from runtime_fake import FakeRuntime

    app = create_test_app(settings, runtime=FakeRuntime(settings))
    with authorized_client(app) as client:
        workspace_id = client.get("/api/workbench/bootstrap").json()["current_workspace_id"]
        instance = _add_instance(client, workspace_id, _create_expert(client)["id"])
        conversation = _create_conversation(client, workspace_id)
        _attach_and_compose(client, conversation["id"], [instance["id"]])
        store = app.state.store
        run, _ = store.create_run(conversation["id"], operation_id("h4-p1-retry-lock"), "short")
        store.transition(run.id, "pending", "cancelled")
        admission = app.state.coordinator.admission

        async def scenario():
            lock = admission.runtime_locks[instance["id"]] = _ObservedLock()
            await lock.acquire()
            lock.attempted.clear()
            task = asyncio.create_task(admission.retry_run(run.id))
            try:
                await asyncio.wait_for(lock.attempted.wait(), timeout=1)
                assert not task.done()
                lock.release()
                return await asyncio.wait_for(task, timeout=5)
            finally:
                if lock.locked():
                    lock.release()

        retried, _ = asyncio.run(scenario())
        assert retried.status == "pending"
        assert [item.attempt_no for item in store.attempts_for_run(run.id)] == [1, 2]


def test_settled_attempt_rejects_invocation_update(settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        conversation = _create_conversation(
            client, client.get("/api/workbench/bootstrap").json()["current_workspace_id"]
        )
        store = app.state.store
        run, _ = store.create_run(conversation["id"], operation_id("h4-p1-stale-invocation"), "short")
        attempt = store.attempts_for_run(run.id)[0]
        invocation = store.create_invocation(
            run_id=run.id,
            attempt_id=attempt.id,
            invocation_thread_id="h4-p1-stale-invocation-thread",
            status="running",
        )
        store.transition(run.id, "pending", "cancelled")
        with pytest.raises(WorkbenchError) as rejected:
            store.update_invocation(invocation.id, status="succeeded", ended=True)
        assert rejected.value.code == "execution_identity_stale"
        assert store.invocations_for_run(run.id)[0].status == "running"


def test_old_attempt_payload_cannot_attach_to_new_attempt(settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        conversation = _create_conversation(
            client, client.get("/api/workbench/bootstrap").json()["current_workspace_id"]
        )
        store = app.state.store
        run, _ = store.create_run(conversation["id"], operation_id("h4-p1-cross-retry"), "short")
        first = store.attempts_for_run(run.id)[0]
        store.transition(run.id, "pending", "cancelled")
        store.retry_run(run.id)
        current = store.get_run(run.id)
        with pytest.raises(ValueError):
            asyncio.run(
                app.state.coordinator.journal.emit(
                    current,
                    "invocation.failed",
                    {"attempt_id": first.id, "invocation_id": "late-child", "error_code": "late"},
                )
            )
        assert [event for event in store.durable_events(run.id, 0) if event.type == "invocation.failed"] == []


def test_same_attempt_execution_exit_rejects_late_output(settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        conversation = _create_conversation(
            client, client.get("/api/workbench/bootstrap").json()["current_workspace_id"]
        )
        store = app.state.store
        run, _ = store.create_run(conversation["id"], operation_id("h4-p1-late-output"), "short")
        attempt = store.attempts_for_run(run.id)[0]
        ids = {"execution_id": "exec-late-output", "tool_call_id": "call-late-output"}
        store.append_event(run.id, "execution.started", {**ids, "identity": None}, attempt_id=attempt.id)
        store.append_event(
            run.id,
            "execution.exited",
            {
                **ids,
                "exit_code": 0,
                "duration_ms": 0,
                "timed_out": False,
                "cancelled": False,
                "unknown_side_effects": False,
                "output_truncated": False,
                "output_limit_reached": False,
                "artifact_ids": [],
            },
            attempt_id=attempt.id,
        )
        before = store.get_run(run.id).seq
        with pytest.raises(WorkbenchError) as rejected:
            store.append_event(
                run.id,
                "execution.stdout",
                {**ids, "sequence": 1, "data": "late"},
                durable=False,
                attempt_id=attempt.id,
            )
        assert rejected.value.code == "execution_already_exited"
        assert store.get_run(run.id).seq == before


def test_active_direct_expert_attempt_blocks_update_after_run_projection_drift(settings):
    from runtime_fake import FakeRuntime

    app = create_test_app(settings, runtime=FakeRuntime(settings))
    with authorized_client(app) as client:
        expert = _create_expert(client)
        store = app.state.store
        conversation = store.create_conversation(None, "直属专家会话", expert_owner_id=expert["id"])
        run, _ = store.create_run(conversation.id, operation_id("h4-p1-direct-expert"), "short")
        with store.sessions.begin() as session:
            session.get(RunRecord, run.id).status = "succeeded"
        response = client.patch(f"/api/workbench/experts/{expert['id']}", json={"prompt": "不能修改"})
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "expert_busy"


def test_startup_interrupt_settles_active_invocations(settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        workspace_id = client.get("/api/workbench/bootstrap").json()["current_workspace_id"]
        instance = _add_instance(client, workspace_id, _create_expert(client)["id"])
        conversation = _create_conversation(client, workspace_id)
        store = app.state.store
        run, _ = store.create_run(conversation["id"], operation_id("h4-p1-startup-invocation"), "short")
        attempt = store.attempts_for_run(run.id)[0]
        store.transition(run.id, "pending", "running")
        invocation = store.create_invocation(
            run_id=run.id,
            attempt_id=attempt.id,
            invocation_thread_id="h4-p1-startup-invocation-thread",
            workspace_expert_id=instance["id"],
            status="running",
        )

        assert store.interrupt_active_runs() == 1
        settled = next(row for row in store.invocations_for_run(run.id) if row.id == invocation.id)
        assert settled.id == invocation.id
        assert settled.status == "interrupted"
        assert settled.ended_at is not None
        assert store.has_active_execution_for_workspace_expert(instance["id"]) is False
        response = client.patch(
            f"/api/workbench/workspace-experts/{instance['id']}",
            json={"config_overrides": {"thinking": False}},
        )
        assert response.status_code == 200, response.text


def test_ask_expert_serializes_same_instance_calls(settings):
    from runtime_fake import FakeRuntime
    from runtime_request import RuntimeRequest

    class BlockingChildRuntime(FakeRuntime):
        def __init__(self, settings):
            super().__init__(settings)
            self.started = asyncio.Event()
            self.release = asyncio.Event()
            self.blocked = False

        async def stream(self, expert, conversation_id, run_id, message, resume_decision):
            if isinstance(expert, RuntimeRequest) and not expert.allow_ask_expert and not self.blocked:
                self.blocked = True
                self.started.set()
                await self.release.wait()
            async for event in super().stream(expert, conversation_id, run_id, message, resume_decision):
                yield event

    settings.stream_delay = 0
    runtime = BlockingChildRuntime(settings)
    app = create_test_app(settings, runtime=runtime)
    with authorized_client(app) as client:
        workspace_id = client.get("/api/workbench/bootstrap").json()["current_workspace_id"]
        instance = _add_instance(client, workspace_id, _create_expert(client)["id"])
        conversation = _create_conversation(client, workspace_id)
        store = app.state.store
        run, _ = store.create_run(conversation["id"], operation_id("h4-p1-serial-ask"), "short")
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
        service = app.state.coordinator.ask_expert

        async def scenario():
            first = asyncio.create_task(service.invoke(context=context, workspace_expert_id=instance["id"], task="一"))
            await asyncio.wait_for(runtime.started.wait(), timeout=1)
            second = asyncio.create_task(
                service.invoke(context=context, workspace_expert_id=instance["id"], task="二")
            )
            for _ in range(20):
                await asyncio.sleep(0)
            assert not second.done(), "同实例的第二个子调用应串行等待，而不是立即冲突"
            runtime.release.set()
            return await asyncio.wait_for(asyncio.gather(first, second), timeout=5)

        assert len(asyncio.run(scenario())) == 2
