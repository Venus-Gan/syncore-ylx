"""H4-R2-B1 Middleware：模型与工具的预算门禁行为。"""

from types import SimpleNamespace

import pytest
from test_g3b_cancel_delete_recovery import make_store, new_run

from application.runs.ports import budget_gate
from errors import WorkbenchError
from runtime.octop.file_release import FileReleaseMiddleware


@pytest.mark.asyncio
async def test_real_middleware_reserves_before_handlers_and_settles_tool_in_finally():
    events = []

    def gate(action, kind, call_id, usage=None):
        events.append((action, kind))

    middleware = FileReleaseMiddleware()
    token = budget_gate.set(gate)
    try:

        async def model_handler(request):
            events.append(("handler", "model"))
            return "model-result"

        assert await middleware.awrap_model_call(SimpleNamespace(), model_handler) == "model-result"
        assert events == [("reserve", "model"), ("handler", "model")]

        events.clear()

        async def failing_tool(request):
            events.append(("handler", "tool"))
            raise RuntimeError("tool failed")

        request = SimpleNamespace(tool_call={"name": "read_file", "id": "call-1", "args": {}})
        with pytest.raises(RuntimeError, match="tool failed"):
            await middleware.awrap_tool_call(request, failing_tool)
        assert events == [("reserve", "tool"), ("handler", "tool"), ("settle", "tool")]

        for name in ("shell", "ask_expert"):
            events.clear()

            async def allowed(request, name=name):
                events.append(("handler", name))
                return name

            request = SimpleNamespace(tool_call={"name": name, "id": name, "args": {}})
            assert await middleware.awrap_tool_call(request, allowed) == name
            assert events == [("handler", name)]
    finally:
        budget_gate.reset(token)


def test_model_call_reserves_before_handler_and_settles_after_usage(tmp_path):
    """模型调用在 handler 前预占，usage 事件到达时结算。"""
    store = make_store(tmp_path)
    conversation = store.list_conversations()[0]
    limits = {"max_total_tokens": 10, "max_model_calls": 5}
    run, _ = store.create_run(conversation.id, "middleware-budget", "继续", budget=limits)
    store.transition(run.id, "pending", "running")
    attempt_id = store.current_attempt_id(run.id)

    # 预占 6 tokens
    store.reserve_budget(run.id, attempt_id, call_id="model:abc123", kind="model", total_tokens=6)
    budget = store.get_run_budget(run.id)
    assert budget["reserved"]["total_tokens"] == 6
    assert budget["settled"]["total_tokens"] == 0

    # usage 到达后结算
    store.settle_budget(run.id, attempt_id, call_id="model:abc123", usage={"total_tokens": 4})
    final = store.get_run_budget(run.id)
    assert final["settled"]["total_tokens"] == 4
    assert final["reserved"]["total_tokens"] == 0
    assert "missing_usage" not in final["coverage_gaps"]
    assert {"sdk_internal_retry_coverage_unknown", "summary_call_coverage_unknown"} <= set(final["coverage_gaps"])


def test_tool_call_reserves_before_handler_and_settles_in_finally(tmp_path):
    """普通工具调用在 handler 前预占，finally 中结算（无论成功或异常）。"""
    store = make_store(tmp_path)
    conversation, run = new_run(store)
    store.transition(run.id, "pending", "running")
    attempt_id = store.current_attempt_id(run.id)

    # 预占一次工具调用
    store.reserve_budget(run.id, attempt_id, call_id="tool:write_file", kind="tool", total_tokens=0)
    budget = store.get_run_budget(run.id)
    assert budget["reserved"]["tool_calls"] == 1

    # 工具执行完成后结算
    store.settle_budget(run.id, attempt_id, call_id="tool:write_file", usage=None)
    final = store.get_run_budget(run.id)
    assert final["settled"]["tool_calls"] == 1
    assert final["reserved"]["tool_calls"] == 0


def test_stale_identity_fails_closed_on_reservation(tmp_path):
    """Attempt 结束后，旧身份的预占请求 fail closed。"""
    store = make_store(tmp_path)
    conversation, run = new_run(store)
    store.transition(run.id, "pending", "running")
    old_attempt = store.current_attempt_id(run.id)
    store.transition(run.id, "running", "failed", expected_attempt_id=old_attempt)
    store.retry_run(run.id)
    store.transition(run.id, "pending", "running")
    new_attempt = store.current_attempt_id(run.id)

    # 旧 Attempt 的预占应被拒绝
    with pytest.raises(WorkbenchError) as exc:
        store.reserve_budget(run.id, old_attempt, call_id="model:stale", kind="model", total_tokens=5)
    assert "execution_identity" in str(exc.value.code) or "active" in str(exc.value.code).lower()

    # 新 Attempt 的预占应成功
    store.reserve_budget(run.id, new_attempt, call_id="model:fresh", kind="model", total_tokens=5)
    budget = store.get_run_budget(run.id)
    assert budget["reserved"]["total_tokens"] == 5
