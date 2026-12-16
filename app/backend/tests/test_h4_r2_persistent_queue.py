"""H4-R2-C1：持久 Queue 与 Steer 不可用回执。"""

import asyncio

import pytest
from conftest import authorized_client, create_test_app, operation_id
from httpx2 import ASGITransport, AsyncClient
from test_h2_ticket04_runtime_data import _wait_terminal
from test_h4_r1_side_effect_api import _request_entry
from test_host_logging import OPERATION, _logs

from migration_revisions import REVISION_0036, REVISION_0037
from migrations_runner import current_migration_revision, downgrade_migrations, run_migrations


def _active_run(client):
    store = client.app.state.store
    conversation = store.list_conversations()[0]
    record, _ = store.create_run(conversation.id, operation_id("h4-queue-parent"), "first")
    store.transition(record.id, "pending", "running")
    return (
        client.get(f"/api/workbench/conversations/{conversation.id}/snapshot").json()["conversation"],
        client.get(f"/api/workbench/runs/{record.id}").json(),
    )


def _input(run, operation, *, kind="queue", message="next"):
    return {
        "kind": kind,
        "operation_id": operation,
        "message": message,
        "target_run_id": run["id"],
        "target_attempt_id": run["active_attempt_id"],
        "expected_run_seq": run["seq"],
        "source": "web",
    }


def test_queue_receipt_is_persistent_idempotent_and_steer_never_queues(client, settings):
    conversation, run = _active_run(client)
    path = f"/api/workbench/conversations/{conversation['id']}/inputs"
    body = _input(run, OPERATION, message="private-queued-text")
    queued = client.post(path, json=body)
    assert queued.status_code == 202, queued.text
    receipt = queued.json()
    assert receipt["kind"] == "queue"
    assert receipt["status"] == "queued"
    assert receipt["sequence"] == 1
    assert receipt["source"] == "web"
    assert receipt["target_run_id"] == run["id"]
    assert receipt["target_attempt_id"] == run["active_attempt_id"]
    assert receipt["operation_id"] == body["operation_id"]
    assert receipt["consumed_run_id"] is None
    assert receipt["idempotent_replay"] is False

    replay = client.post(path, json=body)
    assert replay.status_code == 202
    assert replay.json() == {**receipt, "idempotent_replay": True}
    for patch in ({"message": "different"}, {"target_attempt_id": "0" * 32}):
        conflict = client.post(path, json={**body, **patch})
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "operation_id_conflict"

    logs = _logs(settings, body["message"], "different")
    for response in (queued, replay, conflict):
        entry = _request_entry(logs, response)
        assert entry["operation_id"] == body["operation_id"]
        assert entry["conversation_id"] == conversation["id"]
        assert entry["run_id"] == run["id"]
    assert _request_entry(logs, queued)["attempt_id"] == body["target_attempt_id"]
    current_run = client.get(f"/api/workbench/runs/{run['id']}").json()
    steer = client.post(
        path,
        json=_input(current_run, operation_id("h4-steer-one"), kind="steer", message="change direction"),
    )
    assert steer.status_code == 202, steer.text
    assert steer.json()["status"] == "unavailable"
    assert steer.json()["error_code"] == "steer_unavailable"
    assert steer.json()["sequence"] == 2
    assert client.app.state.store.active_run_for_conversation(conversation["id"]).id == run["id"]
    listed = client.get(path)
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()] == [receipt["id"], steer.json()["id"]]
    assert listed.json()[1]["kind"] == "steer"
    explicit = _input(current_run, operation_id("explicit-queue"), message="change direction")
    stale = client.post(path, json={**explicit, "expected_run_seq": current_run["seq"] + 1})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "control_target_conflict"
    assert client.post(path, json=explicit).json()["status"] == "queued"
    assert [item["status"] for item in client.get(path).json()] == ["queued", "unavailable", "queued"]


async def test_successful_completion_atomically_promotes_only_fifo_head(client):
    conversation, run = _active_run(client)
    path = f"/api/workbench/conversations/{conversation['id']}/inputs"
    first = client.post(path, json=_input(run, operation_id("h4-fifo-one"), message="first queued"))
    second = client.post(path, json=_input(run, operation_id("h4-fifo-two"), message="second queued"))
    assert first.status_code == second.status_code == 202
    coordinator = client.app.state.coordinator
    client.app.state.store.transition(run["id"], "running", "succeeded")
    promoted = await coordinator.admission.promote_queued_input(run["id"], run["active_attempt_id"])
    assert promoted is not None
    promoted_run, message = promoted
    assert message == "first queued"
    assert promoted_run.id != run["id"]
    assert promoted_run.operation_id != first.json()["operation_id"]
    receipts = client.get(path).json()
    assert receipts[0]["status"] == "consumed"
    assert receipts[0]["consumed_run_id"] == promoted_run.id
    assert receipts[0]["claimed_at"] and receipts[0]["consumed_at"]
    assert receipts[1]["status"] == "queued"
    replay = client.post(path, json=_input(run, first.json()["operation_id"], message="first queued"))
    assert replay.json() == {**receipts[0], "idempotent_replay": True}
    assert await coordinator.admission.promote_queued_input(run["id"], run["active_attempt_id"]) is None
    assert client.app.state.store.active_run_for_conversation(conversation["id"]).id == promoted_run.id


async def test_real_terminal_completion_starts_one_queued_run_at_a_time(settings):
    settings.stream_delay = 0.005
    import json

    from conftest import LOCAL_BASE_URL, LOCAL_CLIENT, TOKEN_HEADER_NAME

    app = create_test_app(settings)
    with authorized_client(app) as client:
        store = client.app.state.store
        record, _ = store.create_run(store.list_conversations()[0].id, operation_id("h4-real-parent"), "parent")
        client.app.state.coordinator.start_run(record.id, "parent")
        run = client.get(f"/api/workbench/runs/{record.id}").json()
        assert run["status"] in {"pending", "running"}
        path = f"/api/workbench/conversations/{record.conversation_id}/inputs"
        for name in ("h4-real-one", "h4-real-two"):
            run = client.get(f"/api/workbench/runs/{record.id}").json()
            response = client.post(path, json=_input(run, operation_id(name), message=name))
            assert response.status_code == 202, response.text
        token = client.get("/api/workbench/local-token").json()["token"]
        async with AsyncClient(
            transport=ASGITransport(app=app, client=LOCAL_CLIENT),
            base_url=LOCAL_BASE_URL,
            headers={TOKEN_HEADER_NAME: token},
        ) as stream_client:

            async def events(run_id):
                collected = []
                async with stream_client.stream("GET", f"/api/workbench/runs/{run_id}/events?after=0") as response:
                    async for line in response.aiter_lines():
                        if line.startswith("data: "):
                            event = json.loads(line[6:])
                            collected.append(event)
                            if event["type"] == "run.completed":
                                return collected
                raise AssertionError("Run SSE ended without run.completed")

            first_events = await events(run["id"])
            assert first_events[-1]["type"] == "run.completed"
            for _ in range(100):
                receipts = client.get(path).json()
                if receipts[0]["status"] == "consumed":
                    break
                await asyncio.sleep(0.01)
            assert [item["status"] for item in receipts] == ["consumed", "queued"]
            next_id = receipts[0]["consumed_run_id"]
            second_events = await events(next_id)
            assert second_events[-1]["type"] == "run.completed"
            for _ in range(100):
                receipts = client.get(path).json()
                if receipts[1]["status"] == "consumed":
                    break
                await asyncio.sleep(0.01)
            assert [item["status"] for item in receipts] == ["consumed", "consumed"]
            await events(receipts[1]["consumed_run_id"])
        logs = _logs(settings, "h4-real-one", "h4-real-two")
        consumed = [item for item in logs if item["event"] == "queue.consumed"]
        assert [item["context"]["target"] for item in consumed] == [item["consumed_run_id"] for item in receipts]


async def test_cancel_interruption_unknown_and_restart_never_auto_promote(settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        store = client.app.state.store
        conversation, run = _active_run(client)
        path = f"/api/workbench/conversations/{conversation['id']}/inputs"
        assert client.post(path, json=_input(run, operation_id("h4-blocked"))).status_code == 202
        store.transition(run["id"], "running", "succeeded", unknown_side_effects=True)
        admission = client.app.state.coordinator.admission
        assert await admission.promote_queued_input(run["id"], run["active_attempt_id"]) is None
        assert store.active_run_for_conversation(conversation["id"]) is None
        assert client.get(path).json()[0]["status"] == "queued"
        for status in ("cancelled", "interrupted", "failed"):
            parent, _ = store.create_run(conversation["id"], operation_id("h4-" + status), "parent")
            store.transition(parent.id, "pending", "running")
            attempt_id = store.current_attempt_id(parent.id)
            assert await client.app.state.coordinator.admission.promote_queued_input(parent.id, attempt_id) is None
            store.transition(parent.id, "running", status, unknown_side_effects=True)
            assert await client.app.state.coordinator.admission.promote_queued_input(parent.id, attempt_id) is None
        assert store.active_run_for_conversation(conversation["id"]) is None
        assert (
            await client.app.state.coordinator.admission.promote_queued_input(run["id"], run["active_attempt_id"])
            is None
        )
        assert client.get(path).json()[0]["status"] == "queued"

        # 启动恢复只结算 interrupted，绝不领取 Queue 或创建新 Run。
        original_count = len(store.snapshot(conversation["id"])["runs"])
        assert store.interrupt_active_runs() == 0
        assert len(store.snapshot(conversation["id"])["runs"]) == original_count


async def test_atomic_rollback_and_restart_do_not_duplicate_delivery(settings, monkeypatch):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        store = client.app.state.store
        conversation, run = _active_run(client)
        path = f"/api/workbench/conversations/{conversation['id']}/inputs"
        queued = client.post(path, json=_input(run, operation_id("h4-atomic"))).json()
        store.transition(run["id"], "running", "succeeded")

        def fail_message(*args):
            raise RuntimeError("injected queue message failure")

        monkeypatch.setattr(store._conversations, "add_message", fail_message)
        with pytest.raises(RuntimeError, match="injected queue message failure"):
            await client.app.state.coordinator.admission.promote_queued_input(run["id"], run["active_attempt_id"])
        assert client.get(path).json()[0]["status"] == "queued"
        monkeypatch.undo()
        promoted = await client.app.state.coordinator.admission.promote_queued_input(
            run["id"], run["active_attempt_id"]
        )
        assert promoted is not None
        consumed_run_id = promoted[0].id
        assert client.get(path).json()[0]["consumed_run_id"] == consumed_run_id

    # 新 Host 不自动启动 pending/consumed 记录；已绑定回执不会重复投递。
    restarted = create_test_app(settings)
    with authorized_client(restarted) as client:
        store = client.app.state.store
        assert store.get_run(consumed_run_id).status == "interrupted"
        assert client.get(path).json()[0]["consumed_run_id"] == consumed_run_id
        assert len(store.snapshot(conversation["id"])["runs"]) == 2
        assert store.inputs_for_conversation(conversation["id"])[0]["operation_id"] == queued["operation_id"]


@pytest.mark.parametrize("outcome", ["cancelled", "interrupted", "failed", "succeeded"])
async def test_later_success_cannot_release_retained_queue(client, outcome):
    conversation, run = _active_run(client)
    store = client.app.state.store
    path = f"/api/workbench/conversations/{conversation['id']}/inputs"
    body = _input(run, operation_id("retained"))
    assert client.post(path, json=body).status_code == 202
    store.transition(run["id"], "running", outcome, unknown_side_effects=outcome == "succeeded")
    other, _ = store.create_run(conversation["id"], operation_id("unrelated"), "later")
    store.transition(other.id, "pending", "running")
    attempt_id = store.current_attempt_id(other.id)
    store.transition(other.id, "running", "succeeded")
    admission = client.app.state.coordinator.admission
    assert await admission.promote_queued_input(other.id, attempt_id) is None
    assert client.get(path).json()[0]["status"] == "queued"
    assert store.active_run_for_conversation(conversation["id"]) is None


def test_queue_upgrade_repeat_and_downgrade_guard(client, settings):
    url = settings.resolved_database_url
    downgrade_migrations(url, REVISION_0036)
    assert current_migration_revision(url) == REVISION_0036
    conversation, run = _active_run(client)
    for _ in range(2):
        run_migrations(url, "head")
        assert current_migration_revision(url) == REVISION_0037
    path = f"/api/workbench/conversations/{conversation['id']}/inputs"
    assert client.get(path).json() == []
    receipt = client.post(path, json=_input(run, OPERATION)).json()
    with pytest.raises(RuntimeError, match="0037_downgrade_requires_review"):
        downgrade_migrations(url, REVISION_0036)
    assert current_migration_revision(url) == REVISION_0037
    assert client.get(path).json() == [receipt]
    with client.app.state.store.engine.connect() as db:
        assert db.exec_driver_sql("PRAGMA integrity_check").scalar() == "ok"
        assert db.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []


async def test_failed_promotion_keeps_parent_success_and_redacts_exception(client, settings, monkeypatch):
    conversation, run = _active_run(client)
    path = f"/api/workbench/conversations/{conversation['id']}/inputs"
    assert client.post(path, json=_input(run, OPERATION)).status_code == 202
    store = client.app.state.store
    loop = client.app.state.coordinator.loop

    def fail(*args, **kwargs):
        raise RuntimeError("private-insert-failure")

    monkeypatch.setattr(store, "promote_queued_input", fail)
    assert await loop._settle_terminal(store.get_run(run["id"]), "succeeded", None, {"status": "succeeded"})
    assert store.get_run(run["id"]).status == "succeeded"
    assert client.get(path).json()[0]["status"] == "queued"
    logs = _logs(settings, "private-insert-failure")
    [error] = [entry for entry in logs if entry["event"] == "queue.promotion_failed"]
    assert error["run_id"] == run["id"] and error["attempt_id"] == run["active_attempt_id"]
    assert error["context"]["error_type"] == "RuntimeError"
    [retained] = client.get(path).json()
    confirm = f"{path}/{retained['id']}/confirm"
    failed = client.post(confirm)
    assert failed.status_code == 503
    assert failed.json()["error"]["code"] == "queue_promotion_failed"
    assert client.get(path).json() == [retained]
    monkeypatch.undo()
    retry = client.post(confirm)
    assert retry.status_code == 202 and retry.json()["status"] == "consumed"
    logs = _logs(settings, "private-insert-failure")
    for response in (failed, retry):
        entry = _request_entry(logs, response)
        assert entry["operation_id"] == OPERATION
        assert entry["run_id"] == run["id"] and entry["attempt_id"] == run["active_attempt_id"]


def test_permanent_conversation_deletion_removes_retained_queue(client):
    conversation, run = _active_run(client)
    path = f"/api/workbench/conversations/{conversation['id']}"
    assert client.post(path + "/inputs", json=_input(run, OPERATION)).status_code == 202
    assert client.post(f"/api/workbench/runs/{run['id']}/cancel").status_code == 200
    assert client.post(path + "/archive").status_code == 200
    assert client.get(path + "/inputs").json()[0]["status"] == "queued"
    assert client.delete(path).status_code == 204
    with client.app.state.store.engine.connect() as db:
        assert db.exec_driver_sql("SELECT count(*) FROM queued_inputs").scalar() == 0
        assert db.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []


async def test_completion_observer_cannot_overtake_queue_head(client, monkeypatch):
    from errors import WorkbenchError

    store = client.app.state.store
    coordinator = client.app.state.coordinator
    conversation_id = store.list_conversations()[0].id
    parent, _ = await coordinator.admit_run(conversation_id, operation_id("parent"), "parent")
    path = f"/api/workbench/conversations/{conversation_id}/inputs"
    run = client.get(f"/api/workbench/runs/{parent.id}").json()
    assert client.post(path, json=_input(run, OPERATION)).status_code == 202
    emit = coordinator.journal.emit
    observed = []

    async def emit_and_compete(record, event, *args, **kwargs):
        result = await emit(record, event, *args, **kwargs)
        if event == "run.completed" and record.id == parent.id:
            observed.append(client.get(path).json()[0]["status"])
            try:
                await coordinator.admit_run(conversation_id, operation_id("overtake"), "later")
            except WorkbenchError as exc:
                observed.append(exc.code)
        return result

    monkeypatch.setattr(coordinator.journal, "emit", emit_and_compete)
    coordinator.start_run(parent.id, "parent")
    await asyncio.wait_for(coordinator.tasks[parent.id], timeout=5)
    await asyncio.gather(*coordinator.tasks.values())
    assert observed == ["consumed", "run_already_active"]
    assert len(store.snapshot(conversation_id)["runs"]) == 2


@pytest.mark.parametrize("outcome", ["cancelled", "interrupted", "failed", "succeeded"])
def test_user_can_confirm_only_retained_head_once_after_later_intent(client, settings, outcome):
    conversation, run = _active_run(client)
    store = client.app.state.store
    path = f"/api/workbench/conversations/{conversation['id']}/inputs"
    first = client.post(path, json=_input(run, OPERATION, message="private-retained-input")).json()
    confirm = f"{path}/{first['id']}/confirm"
    assert client.post(confirm).status_code == 409
    store.transition(run["id"], "running", outcome)
    other, _ = store.create_run(conversation["id"], operation_id("later"), "unrelated")
    later = client.get(f"/api/workbench/runs/{other.id}").json()
    second = client.post(path, json=_input(later, operation_id("new-queue"))).json()
    store.transition(other.id, "pending", "running")
    store.transition(other.id, "running", "succeeded")
    confirm_second = f"{path}/{second['id']}/confirm"
    assert client.post(confirm_second).status_code == 409
    accepted = client.post(confirm)
    assert accepted.status_code == 202, accepted.text
    receipt = accepted.json()
    assert receipt["status"] == "consumed"
    assert receipt["consumed_run_id"]
    assert client.post(confirm).json() == {**receipt, "idempotent_replay": True}
    assert len(store.snapshot(conversation["id"])["runs"]) == 3
    assert _request_entry(_logs(settings, "private-retained-input"), accepted)["operation_id"] == OPERATION
    assert client.get(path).json()[1]["status"] == "queued"

    assert _wait_terminal(client, receipt["consumed_run_id"])["status"] == "succeeded"
    assert client.get(path).json()[1]["status"] == "queued"
    assert client.post(confirm_second).json()["status"] == "consumed"


async def test_user_must_reconcile_unknown_on_transferred_attempt_before_confirm(client):
    conversation, run = _active_run(client)
    store = client.app.state.store
    path = f"/api/workbench/conversations/{conversation['id']}/inputs"
    assert client.post(path, json=_input(run, OPERATION)).status_code == 202
    retained = client.post(path, json=_input(run, operation_id("transferred"))).json()
    store.transition(run["id"], "running", "succeeded")
    admission = client.app.state.coordinator.admission
    parent, _ = await admission.promote_queued_input(run["id"], run["active_attempt_id"])
    store.transition(parent.id, "pending", "running")
    store.transition(parent.id, "running", "interrupted", unknown_side_effects=True)
    [_, head] = client.get(path).json()
    assert head["target_attempt_id"] == run["active_attempt_id"]
    assert head["ready_after_attempt_id"] == store.current_attempt_id(parent.id)
    confirm = f"{path}/{retained['id']}/confirm"
    blocked = client.post(confirm)
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "run_unknown_side_effects"
    assert store.active_run_for_conversation(conversation["id"]) is None
    settled = client.post(
        f"/api/workbench/runs/{parent.id}/settle-unknown", json={"actor": "owner", "result": "handled"}
    )
    assert settled.status_code == 200
    assert client.get(path).json()[1]["status"] == "queued"
    assert client.post(confirm).json()["status"] == "consumed"


@pytest.mark.parametrize("kind", ["queue", "steer"])
def test_run_and_control_input_cannot_share_operation_id(client, kind):
    conversation, run = _active_run(client)
    base = f"/api/workbench/conversations/{conversation['id']}"
    conflict = client.post(base + "/inputs", json=_input(run, run["operation_id"], kind=kind))
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "operation_id_conflict"
    assert client.get(base + "/inputs").json() == []
    body = _input(run, OPERATION, kind=kind)
    receipt = client.post(base + "/inputs", json=body).json()
    assert client.post(base + "/inputs", json=body).json() == {**receipt, "idempotent_replay": True}
    for patch in ({"source": "automation"}, {"expected_run_seq": run["seq"] + 1}, {"target_run_id": "0" * 32}):
        response = client.post(base + "/inputs", json={**body, **patch})
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "operation_id_conflict"
    client.app.state.store.transition(run["id"], "running", "cancelled")
    reverse = client.post(base + "/runs", json={"operation_id": OPERATION, "message": body["message"]})
    assert reverse.status_code == 409
    assert reverse.json()["error"]["code"] == "operation_id_conflict"
    assert len(client.app.state.store.snapshot(conversation["id"])["runs"]) == 1


def test_preflight_advertises_unavailable_steer_and_only_explicit_queue(client, settings):
    conversation, run = _active_run(client)
    path = f"/api/workbench/conversations/{conversation['id']}/inputs"
    preview = client.get(path + "/capabilities")
    assert preview.status_code == 200
    assert preview.json() == {
        "target_run_id": run["id"],
        "target_attempt_id": run["active_attempt_id"],
        "expected_run_seq": run["seq"],
        "queue_available": True,
        "steer_available": False,
        "steer_error_code": "steer_unavailable",
    }
    assert client.get(path).json() == []
    steer = client.post(path, json=_input(run, OPERATION, kind="steer")).json()
    assert steer["error_code"] == preview.json()["steer_error_code"]
    assert client.post(f"{path}/{steer['id']}/confirm").status_code == 409
    assert client.get(path).json() == [steer]
    assert client.post(path, json=_input(run, operation_id("explicit"))).json()["status"] == "queued"
    client.app.state.store.transition(run["id"], "running", "cancelling")
    assert client.get(path + "/capabilities").json()["queue_available"] is False
    current = client.get(f"/api/workbench/runs/{run['id']}").json()
    assert client.post(path, json=_input(current, operation_id("late"))).status_code == 409
    assert _request_entry(_logs(settings), preview)["conversation_id"] == conversation["id"]
