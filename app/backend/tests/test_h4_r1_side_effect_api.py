"""Run 逐调用对账的授权 HTTP 边界。"""

from conftest import operation_id
from test_h3_shell_approval_persistence import _grant, _request


def test_reconcile_only_one_unknown_per_request(client, tmp_path):
    store = client.app.state.store
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, operation_id("ledger"), "hello", toolchain=_grant(tmp_path))
    base = f"/api/workbench/runs/{run.id}"
    path = f"{base}/side-effects"
    for call in ("first", "second"):
        context = store.shell_context_for_approval(run.id, call)
        request = _request(context, command=f"echo {context.scope.working_root}")
        row = store.record_shell_side_effect_accepted(request, context)
        store.start_shell_side_effect(row["id"])
    assert store.interrupt_active_runs() == 1
    response = client.get(path)
    assert response.status_code == 200, response.text
    assert str(context.scope.working_root) not in response.text
    first, second = response.json()
    assert first["unknown_reason"] == "host_restart_without_result"
    assert first["status"] == second["status"] == "unknown"
    body = {"actor": "reviewer", "result": "handled", "note": "已核实"}
    assert client.post(f"{base}/settle-unknown", json=body).status_code == 409
    settle = f"{path}/{first['id']}/settle"
    other, _ = store.create_run(conversation.id, operation_id("other"), "hello")
    assert client.post(settle.replace(run.id, other.id), json=body).status_code == 404
    assert client.post(settle, json={**body, "actor": " "}).status_code == 422
    settled = client.post(settle, json=body)
    assert settled.status_code == 200, settled.text
    assert settled.json()["settlement"]["actor"] == "reviewer"
    assert settled.json()["status"] == "unknown"
    assert client.post(settle, json=body).status_code == 409
    assert client.get(base).json()["attempts"][0]["unknown_side_effects"] is True
    assert client.get(path).json()[1]["settlement"] is None
    assert client.post(f"{path}/{second['id']}/settle", json=body).status_code == 200
    assert client.get(base).json()["attempts"][0]["unknown_side_effects"] is False
    assert client.get(path).json()[1]["settlement"]["note"] == "已核实"


def test_cancel_reports_interrupted_when_shell_release_has_no_result(client, tmp_path):
    store = client.app.state.store
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, operation_id("cancel-ledger"), "hello", toolchain=_grant(tmp_path))
    context = store.shell_context_for_approval(run.id, "unfinished")
    row = store.record_shell_side_effect_accepted(_request(context), context)
    store.start_shell_side_effect(row["id"])
    base = f"/api/workbench/runs/{run.id}"
    response = client.post(f"{base}/cancel")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "interrupted"
    assert response.json()["attempts"][0]["unknown_side_effects"]
    assert client.get(f"{base}/side-effects").json()[0]["status"] == "unknown"
    terminal = store.durable_events(run.id, 0)[-1]
    assert terminal.type == "run.interrupted" and terminal.payload["unknown_side_effects"]
