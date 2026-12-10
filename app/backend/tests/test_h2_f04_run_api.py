from __future__ import annotations

import json

from conftest import authorized_client, create_test_app, operation_id

from config import Settings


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
