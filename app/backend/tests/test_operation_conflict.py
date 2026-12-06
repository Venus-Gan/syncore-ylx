from __future__ import annotations

from conftest import operation_id


def test_operation_id_cannot_be_reused_for_a_different_message(client):
    bootstrap = client.get("/api/workbench/bootstrap").json()
    conversation_id = bootstrap["snapshot"]["conversation"]["id"]
    response = client.post(
        f"/api/workbench/conversations/{conversation_id}/runs",
        json={"message": "原始消息", "operation_id": operation_id("conflict")},
    )
    assert response.status_code == 202
    conflict = client.post(
        f"/api/workbench/conversations/{conversation_id}/runs",
        json={"message": "不同消息", "operation_id": operation_id("conflict")},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "operation_id_conflict"
