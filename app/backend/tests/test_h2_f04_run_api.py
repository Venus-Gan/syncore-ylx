from __future__ import annotations

import json

from conftest import authorized_client, create_test_app, operation_id
from sqlalchemy import select

from config import Settings
from db_models import RunEventRecord


def _events(client, run_id: str, after: int = 0, stop: str = "run.completed"):
    events = []
    with client.stream("GET", f"/api/workbench/runs/{run_id}/events?after={after}") as response:
        assert response.status_code == 200
        event_type = ""
        for line in response.iter_lines():
            if line.startswith("event: "):
                event_type = line[7:]
            elif line.startswith("data: "):
                event = json.loads(line[6:])
                events.append(event)
                if event_type == stop:
                    break
    return events


def test_run_api_exposes_attempts_and_retry_starts_a_second_attempt(settings: Settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        conversation = client.get("/api/workbench/bootstrap").json()["snapshot"]["conversation"]
        created = client.post(
            f"/api/workbench/conversations/{conversation['id']}/runs",
            json={"message": "short", "operation_id": operation_id("f04-api")},
        )
        assert created.status_code == 202, created.text
        run = created.json()["run"]
        assert [attempt["attempt_no"] for attempt in run["attempts"]] == [1]
        assert run["active_attempt_id"] == run["attempts"][0]["id"]
        assert run["attempts"][0]["snapshot"]["model"]
        first_events = _events(client, run["id"])
        last_seq = first_events[-1]["seq"]
        assert {event.get("attempt_id") for event in first_events} == {run["attempts"][0]["id"]}

        snapshot = client.get(f"/api/workbench/conversations/{conversation['id']}/snapshot").json()
        projected = next(item for item in snapshot["runs"] if item["id"] == run["id"])
        assert projected["attempts"][0]["status"] == "succeeded"

        retried = client.post(f"/api/workbench/runs/{run['id']}/retry")
        assert retried.status_code == 202, retried.text
        body = retried.json()
        assert [attempt["attempt_no"] for attempt in body["attempts"]] == [1, 2]
        assert body["attempts"][1]["parent_attempt_id"] == body["attempts"][0]["id"]
        assert body["attempts"][1]["execution_snapshot_id"] != body["attempts"][0]["execution_snapshot_id"]
        second_events = _events(client, run["id"], after=last_seq)
        assert second_events[-1]["type"] == "run.completed"
        assert {event.get("attempt_id") for event in second_events} == {body["attempts"][1]["id"]}
        assert [event["seq"] for event in second_events] == sorted(event["seq"] for event in second_events)


def test_settle_unknown_api_unblocks_retry_without_replaying_old_tool(settings: Settings):
    app = create_test_app(settings)
    with authorized_client(app) as client:
        conversation = client.get("/api/workbench/bootstrap").json()["snapshot"]["conversation"]
        store = client.app.state.store
        run, _ = store.create_run(conversation["id"], operation_id("f04-settle"), "short")
        store.transition(run.id, "pending", "running")
        attempt = store.active_attempt_for_run(run.id)
        assert attempt is not None
        store.append_event(
            run.id,
            "tool.started",
            {"tool_call_id": "call-old", "name": "write_file", "status": "started"},
            attempt_id=attempt.id,
        )
        assert store.interrupt_active_runs() == 1

        rejected = client.post(f"/api/workbench/runs/{run.id}/retry")
        assert rejected.status_code == 409, rejected.text
        assert rejected.json()["error"]["code"] == "run_unknown_side_effects"

        settled = client.post(
            f"/api/workbench/runs/{run.id}/settle-unknown",
            json={
                "actor": "reviewer-api",
                "result": "no_effect",
                "note": "persisted tool.started has no completed result; workspace checked",
            },
        )
        assert settled.status_code == 200, settled.text
        settled_body = settled.json()
        assert settled_body["status"] == "interrupted"
        assert settled_body["attempts"][0]["unknown_side_effects"] is False
        assert settled_body["attempts"][0]["unknown_settled_by"] == "reviewer-api"
        assert settled_body["attempts"][0]["unknown_settlement_result"] == "no_effect"
        assert settled_body["attempts"][0]["unknown_settled_at"]
        with store.sessions() as session:
            settlement = session.scalar(
                select(RunEventRecord).where(
                    RunEventRecord.run_id == run.id,
                    RunEventRecord.type == "run.unknown_side_effects_settled",
                )
            )
            assert settlement is not None
            assert settlement.payload["actor"] == "reviewer-api"
            assert settlement.payload["result"] == "no_effect"
            settlement_seq = settlement.seq

        retried = client.post(f"/api/workbench/runs/{run.id}/retry")
        assert retried.status_code == 202, retried.text
        retried_body = retried.json()
        assert [item["attempt_no"] for item in retried_body["attempts"]] == [1, 2]
        new_attempt_id = retried_body["attempts"][1]["id"]
        new_events = _events(client, run.id, after=settlement_seq)
        assert new_events[-1]["type"] == "run.completed"
        assert {event.get("attempt_id") for event in new_events} == {new_attempt_id}
        assert all(event["payload"].get("tool_call_id") != "call-old" for event in new_events)
        assert all(event["type"] != "tool.started" for event in new_events)
