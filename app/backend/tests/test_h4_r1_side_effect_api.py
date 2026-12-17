"""Run 逐调用对账的授权 HTTP 边界。"""

from conftest import operation_id
from test_h3_shell_approval_persistence import _grant, _request
from test_h4_r1_shell_side_effect_windows import _release_before_spawn
from test_host_logging import OPERATION, _logs


def _request_entry(logs, response):
    [entry] = [
        item
        for item in logs
        if item.get("request_id") == response.headers["x-request-id"] and item["event"] == "http.request_completed"
    ]
    assert entry["context"]["status"] == response.status_code
    assert entry["trace_id"] == response.headers["x-trace-id"]
    return entry


def test_reconcile_only_one_unknown_per_request(client, tmp_path, settings):
    store = client.app.state.store
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, OPERATION, "hello", toolchain=_grant(tmp_path))
    base = f"/api/workbench/runs/{run.id}"
    path = f"{base}/side-effects"
    for call in ("first", "second"):
        context = store.shell_context_for_approval(run.id, call)
        request = _request(context, command=f"echo {context.scope.working_root}")
        _release_before_spawn(store, context, request)
    assert store.interrupt_active_runs() == 1
    listing = client.get(path)
    assert listing.status_code == 200, listing.text
    assert str(context.scope.working_root) not in listing.text
    first, second = listing.json()
    assert first["unknown_reason"] == "host_restart_without_result"
    assert first["status"] == second["status"] == "unknown"
    body = {"actor": "reviewer", "result": "handled", "note": "private-reconciliation-note"}
    assert client.post(f"{base}/settle-unknown", json=body).status_code == 409
    settle = f"{path}/{first['id']}/settle"
    other, _ = store.create_run(conversation.id, operation_id("other"), "hello")
    foreign = client.post(settle.replace(run.id, other.id), json=body)
    assert foreign.status_code == 404
    assert foreign.json()["error"]["code"] == "side_effect_not_found"
    blank = client.post(settle, json={**body, "actor": " "})
    invalid = client.post(settle, json={**body, "result": "invalid"})
    assert blank.status_code == invalid.status_code == 422
    assert blank.json()["error"]["code"] == "side_effect_settlement_invalid"
    assert invalid.json()["detail"][0]["loc"] == ["body", "result"]
    settled = client.post(settle, json=body)
    assert settled.status_code == 200, settled.text
    assert settled.json()["settlement"]["actor"] == "reviewer"
    assert settled.json()["status"] == "unknown"
    repeated = client.post(settle, json=body, headers={"x-operation-id": "op_" + "d" * 32})
    assert repeated.status_code == 409
    assert repeated.json()["error"]["code"] == "side_effect_already_settled"
    assert client.get(base).json()["attempts"][0]["unknown_side_effects"] is True
    assert client.get(path).json()[1]["settlement"] is None
    assert client.post(f"{path}/{second['id']}/settle", json=body).status_code == 200
    assert client.get(base).json()["attempts"][0]["unknown_side_effects"] is False
    assert client.get(path).json()[1]["settlement"]["note"] == body["note"]
    logs = _logs(settings, body["note"], body["actor"], str(context.scope.working_root))
    for response, owner in ((listing, run), (foreign, other)):
        entry = _request_entry(logs, response)
        assert entry["run_id"] == owner.id
        assert entry["conversation_id"] == conversation.id
        assert "invocation_id" not in entry and "attempt_id" not in entry
    for response, operation in (
        (settled, OPERATION),
        (repeated, "op_" + "d" * 32),
        (blank, OPERATION),
        (invalid, OPERATION),
    ):
        entry = _request_entry(logs, response)
        assert entry["operation_id"] == operation
        for field in ("run_id", "attempt_id", "conversation_id", "invocation_id"):
            assert entry[field] == first[field]


def test_cancel_reports_interrupted_when_shell_release_has_no_result(client, tmp_path, settings):
    store = client.app.state.store
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, OPERATION, "private-cancel-message", toolchain=_grant(tmp_path))
    context = store.shell_context_for_approval(run.id, "unfinished")
    _release_before_spawn(store, context)
    base = f"/api/workbench/runs/{run.id}"
    response = client.post(f"{base}/cancel")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "interrupted"
    assert response.json()["attempts"][0]["unknown_side_effects"]
    assert client.get(f"{base}/side-effects").json()[0]["status"] == "unknown"
    terminal = store.durable_events(run.id, 0)[-1]
    assert terminal.type == "run.interrupted" and terminal.payload["unknown_side_effects"]
    [cancel] = [r for r in _logs(settings, "private-cancel-message") if r["event"] == "run.cancel_requested"]
    assert cancel["request_id"] == response.headers["x-request-id"]
    assert cancel["trace_id"] == response.headers["x-trace-id"]
    assert cancel["operation_id"] == response.json()["control_receipt"]["operation_id"] != OPERATION
    assert cancel["conversation_id"] == conversation.id
    assert cancel["run_id"] == run.id
    assert cancel["attempt_id"] == context.attempt_id


def test_settlement_openapi_matches_business_and_validation_errors(client):
    spec = client.app.openapi()
    base = "/api/workbench/runs/{run_id}"
    responses = spec["paths"][base + "/side-effects/{effect_id}/settle"]["post"]["responses"]
    error = {"$ref": "#/components/schemas/WorkbenchErrorResponse"}
    for response in (
        responses["404"],
        responses["409"],
        spec["paths"][base + "/side-effects"]["get"]["responses"]["404"],
        spec["paths"][base + "/settle-unknown"]["post"]["responses"]["409"],
    ):
        assert response["content"]["application/json"]["schema"] == error
    alternatives = responses["422"]["content"]["application/json"]["schema"]["anyOf"]
    assert error in alternatives
    assert {"$ref": "#/components/schemas/HTTPValidationError"} in alternatives
