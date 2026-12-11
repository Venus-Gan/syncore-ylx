from __future__ import annotations

from conftest import operation_id
from sqlalchemy import event, func, select

from db_models import RunRecord


def create_conversation(client, title: str, workspace_id: str | None = None) -> dict:
    payload = {"title": title}
    if workspace_id is not None:
        payload["workspace_id"] = workspace_id
    response = client.post("/api/workbench/conversations", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def create_run(store, conversation_id: str, name: str, transitions: tuple[str, ...] = ()):
    run, replay = store.create_run(conversation_id, operation_id(name), name)
    assert replay is False
    current = run.status
    for target in transitions:
        run = store.transition(run.id, current, target)
        current = target
    return store.get_run(run.id)


def statuses(item: dict) -> tuple[str | None, str | None]:
    return item["active_run_status"], item["latest_run_status"]


def test_conversation_projection_batches_real_run_states_and_cleans_up(client, settings):
    store = client.app.state.store
    bootstrap = client.get("/api/workbench/bootstrap").json()
    current_workspace = bootstrap["current_workspace_id"]
    initial = bootstrap["snapshot"]["conversation"]
    other_workspace = client.post(
        "/api/workbench/workspaces",
        json={"name": "投影工作区", "root_path": str(settings.workspace_dir / "projection-workspace")},
    ).json()

    waiting = create_conversation(client, "等待审批", current_workspace)
    create_run(store, waiting["id"], "waiting-failed", ("running", "failed"))
    active_run = create_run(store, waiting["id"], "waiting-active", ("waiting_for_approval",))

    failed = create_conversation(client, "最近失败", current_workspace)
    create_run(store, failed["id"], "failed-run", ("running", "failed"))

    succeeded = create_conversation(client, "最近完成", other_workspace["id"])
    create_run(store, succeeded["id"], "succeeded-run", ("running", "succeeded"))

    pending = create_conversation(client, "刚创建运行", current_workspace)
    create_run(store, pending["id"], "pending-run")

    statements: list[str] = []

    def record_select(_conn, _cursor, statement, _parameters, _context, _executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(store.engine, "before_cursor_execute", record_select)
    try:
        response = client.get("/api/workbench/conversations")
    finally:
        event.remove(store.engine, "before_cursor_execute", record_select)

    assert response.status_code == 200, response.text
    # Conversation 列表、Run 状态批投影、待处理审批、参与者与 next_composition 都是批量读取。
    assert len(statements) <= 5, statements
    items = {item["id"]: item for item in response.json()}
    assert statuses(items[initial["id"]]) == (None, None)
    assert statuses(items[waiting["id"]]) == ("waiting_for_approval", "failed")
    assert statuses(items[failed["id"]]) == (None, "failed")
    assert statuses(items[succeeded["id"]]) == (None, "succeeded")
    assert statuses(items[pending["id"]]) == ("pending", None)
    assert items[waiting["id"]]["workspace_id"] == current_workspace
    assert items[succeeded["id"]]["workspace_id"] == other_workspace["id"]

    assert client.post(f"/api/workbench/conversations/{succeeded['id']}/archive").status_code == 200
    deleted = client.delete(f"/api/workbench/conversations/{succeeded['id']}")
    assert deleted.status_code == 204, deleted.text
    remaining = client.get("/api/workbench/conversations").json()
    assert succeeded["id"] not in {item["id"] for item in remaining}
    with store.sessions() as session:
        assert (
            session.scalar(
                select(func.count()).select_from(RunRecord).where(RunRecord.conversation_id == succeeded["id"])
            )
            == 0
        )
        assert store.get_run(active_run.id).status == "waiting_for_approval"


def test_bootstrap_list_and_snapshot_share_the_same_projection(client):
    store = client.app.state.store
    bootstrap = client.get("/api/workbench/bootstrap").json()
    conversation_id = bootstrap["snapshot"]["conversation"]["id"]
    create_run(store, conversation_id, "shared-failed", ("running", "failed"))
    active = create_run(store, conversation_id, "shared-active", ("waiting_for_approval",))

    refreshed = client.get("/api/workbench/bootstrap").json()
    listed = next(item for item in refreshed["conversations"] if item["id"] == conversation_id)
    bootstrap_snapshot = refreshed["snapshot"]["conversation"]

    listed_response = client.get("/api/workbench/conversations").json()
    listed_again = next(item for item in listed_response if item["id"] == conversation_id)
    snapshot = client.get(f"/api/workbench/conversations/{conversation_id}/snapshot").json()

    expected = ("waiting_for_approval", "failed")
    assert statuses(listed) == expected
    assert statuses(bootstrap_snapshot) == expected
    assert statuses(listed_again) == expected
    assert statuses(snapshot["conversation"]) == expected
    assert snapshot["active_run_id"] == active.id
    assert next(run for run in snapshot["runs"] if run["id"] == active.id)["status"] == "waiting_for_approval"


def hitl_event(tool: str, action_id: str) -> dict:
    return {
        "type": "hitl_required",
        "approval_id": action_id,
        "action": tool,
        "internal": {
            "type": "hitl_required",
            "request": {
                "id": action_id,
                "action_requests": [{"name": tool, "args": {"file_path": "/notes.txt", "content": "body"}}],
            },
        },
    }


def test_pending_approval_kind_separates_confirmations_from_questions(client):
    """待确认与待回答都停在 waiting_for_approval，只有 pending_approval_kind 能区分。"""
    store = client.app.state.store
    current_workspace = client.get("/api/workbench/bootstrap").json()["current_workspace_id"]

    confirmation = create_conversation(client, "待确认", current_workspace)
    confirmation_run = create_run(store, confirmation["id"], "confirm-run", ("running",))
    store.create_pending_approval(confirmation_run, hitl_event("write_file", "hitl-confirm"))

    question = create_conversation(client, "待回答", current_workspace)
    question_run = create_run(store, question["id"], "question-run", ("running",))
    store.create_pending_approval(question_run, hitl_event("ask_user_question", "hitl-question"))

    idle = create_conversation(client, "无审批", current_workspace)
    create_run(store, idle["id"], "idle-run", ("running", "succeeded"))

    statements: list[str] = []

    def record_select(_conn, _cursor, statement, _parameters, _context, _executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(store.engine, "before_cursor_execute", record_select)
    try:
        response = client.get("/api/workbench/conversations")
    finally:
        event.remove(store.engine, "before_cursor_execute", record_select)

    assert response.status_code == 200, response.text
    assert len(statements) <= 5, statements
    items = {item["id"]: item for item in response.json()}
    assert items[confirmation["id"]]["pending_approval_kind"] == "approval"
    assert items[question["id"]]["pending_approval_kind"] == "question"
    assert items[idle["id"]]["pending_approval_kind"] is None

    snapshot = client.get(f"/api/workbench/conversations/{question['id']}/snapshot").json()
    assert snapshot["conversation"]["pending_approval_kind"] == "question"
    assert snapshot["approval"]["kind"] == "question"
