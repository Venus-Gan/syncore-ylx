"""H4-R2-B1：同一 Run 的重试与并行调用共用预算。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from test_g3b_cancel_delete_recovery import make_store, new_run

from errors import WorkbenchError


def test_run_budget_counts_attempt_deltas_once_and_serializes_last_reservation(tmp_path):
    store = make_store(tmp_path)
    conversation, run = new_run(store)

    # 旧的 usage 事件也必须按调用去重，重试后只把本次增量计入 Attempt。
    for call_id, tokens in (("first", 4), ("retry", 1)):
        if call_id == "retry":
            store.retry_run(run.id)
        store.transition(run.id, "pending", "running")
        attempt_id = store.current_attempt_id(run.id)
        for _ in range(2):
            store.record_usage(run.id, {"total_tokens": tokens}, call_id=call_id, attempt_id=attempt_id)
        store.transition(run.id, "running", "failed", expected_attempt_id=attempt_id)

    usage = store.get_run(run.id).usage
    assert (usage["calls"], usage["total_tokens"]) == (2, 5)
    first, retry = store.attempts_for_run(run.id)
    assert [first.usage["total_tokens"], retry.usage["total_tokens"]] == [4, 1]
    assert [first.usage["calls"], retry.usage["calls"]] == [1, 1]

    # 显式限制三次请求。首次执行结算一次，重试后缺失 usage 的请求仍占一次。
    limits = {"max_model_calls": 3, "max_total_tokens": 10}
    limited, _ = store.create_run(conversation.id, "budget-limited", "继续", budget=limits)
    store.transition(limited.id, "pending", "running")
    initial = store.current_attempt_id(limited.id)
    store.reserve_budget(limited.id, initial, call_id="known", kind="model", total_tokens=6)
    for _ in range(2):
        store.settle_budget(limited.id, initial, call_id="known", usage={"total_tokens": 4})
    store.transition(limited.id, "running", "failed", expected_attempt_id=initial)
    store.retry_run(limited.id)
    store.transition(limited.id, "pending", "running")
    active = store.current_attempt_id(limited.id)
    assert active != initial
    store.reserve_budget(limited.id, active, call_id="missing", kind="model", total_tokens=1)
    store.settle_budget(limited.id, active, call_id="missing", usage=None)

    # 两个独立事务同时争用最后一次模型请求。锁异常或无关错误不能算预算拒绝。
    barrier = Barrier(2, timeout=5)

    def compete(call_id):
        barrier.wait()
        try:
            store.reserve_budget(limited.id, active, call_id=call_id, kind="model", total_tokens=2)
        except WorkbenchError as exc:
            assert exc.code == "budget_exceeded"
            return None
        return call_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(compete, ("main-call", "child-call")))
    assert results.count(None) == 1
    [winner] = [call_id for call_id in results if call_id is not None]
    budget = store.get_run_budget(limited.id)
    assert budget["limits"]["max_model_calls"] == 3
    assert budget["limits"]["max_total_tokens"] == 10
    assert budget["settled"]["model_calls"] == 2
    assert budget["settled"]["total_tokens"] == 4
    assert budget["reserved"]["model_calls"] == 1
    assert budget["reserved"]["total_tokens"] == 2
    assert "missing_usage" in budget["coverage_gaps"]

    for _ in range(2):
        store.settle_budget(limited.id, active, call_id=winner, usage={"total_tokens": 1})
    final = store.get_run_budget(limited.id)
    assert final["settled"]["model_calls"] == 3
    assert final["settled"]["total_tokens"] == 5
    assert final["reserved"]["model_calls"] == 0
    assert final["reserved"]["total_tokens"] == 0
    assert "missing_usage" in final["coverage_gaps"]


def test_retry_replayed_usage_and_explicit_settlement_share_one_budget(tmp_path):
    store = make_store(tmp_path)
    conversation = store.list_conversations()[0]
    limits = {"max_total_tokens": 5, "pricing_version": "price-1", "repetition_version": "rule-1"}
    run, _ = store.create_run(conversation.id, "replay-budget", "继续", budget=limits)
    assert run.usage is None
    store.transition(run.id, "pending", "running")
    initial = store.current_attempt_id(run.id)
    store.reserve_budget(run.id, initial, call_id="one", kind="model", total_tokens=5)
    store.record_usage(run.id, {"total_tokens": 4}, call_id="one", attempt_id=initial)
    store.settle_budget(run.id, initial, call_id="one", usage={"total_tokens": 4})
    store.transition(run.id, "running", "failed", expected_attempt_id=initial)
    store.retry_run(run.id)
    store.transition(run.id, "pending", "running")
    retry = store.current_attempt_id(run.id)
    snapshot = store.execution_context_for_run(run.id)["snapshot"]
    assert snapshot.resolved_capabilities["run_budget"] == {
        "limits": {"max_total_tokens": 5},
        "pricing_version": "price-1",
        "repetition_version": "rule-1",
    }
    store.record_usage(run.id, {"total_tokens": 4}, call_id="one", attempt_id=retry)
    assert store.attempts_for_run(run.id)[-1].usage is None
    assert store.get_run(run.id).usage["total_tokens"] == 4
    with pytest.raises(WorkbenchError) as refused:
        store.reserve_budget(run.id, retry, call_id="two", kind="model", total_tokens=2)
    assert refused.value.code == "budget_exceeded"
    store.reserve_budget(run.id, retry, call_id="two", kind="model", total_tokens=1)
    assert store.get_run_budget(run.id)["reserved"]["total_tokens"] == 1


def test_unknown_model_usage_conservatively_reserves_remaining_token_capacity(tmp_path):
    store = make_store(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "token-race", "继续", budget={"max_total_tokens": 5})
    store.transition(run.id, "pending", "running")
    attempt = store.current_attempt_id(run.id)

    store.reserve_budget(run.id, attempt, call_id="first", kind="model")
    store.reserve_budget(run.id, attempt, call_id="first", kind="model")
    assert store.get_run_budget(run.id)["reserved"]["total_tokens"] == 5
    with pytest.raises(WorkbenchError) as refused:
        store.reserve_budget(run.id, attempt, call_id="parallel", kind="model")
    assert refused.value.code == "budget_exceeded"

    store.settle_budget(run.id, attempt, call_id="first", usage={"total_tokens": 2})
    store.reserve_budget(run.id, attempt, call_id="parallel", kind="model")
    budget = store.get_run_budget(run.id)
    assert budget["settled"]["total_tokens"] == 2
    assert budget["reserved"]["total_tokens"] == 3
    assert "sdk_internal_retry_coverage_unknown" in budget["coverage_gaps"]
    assert "summary_call_coverage_unknown" in budget["coverage_gaps"]


def test_terminal_attempt_settles_unreported_model_usage(tmp_path):
    store = make_store(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "missing-usage", "继续", budget={"max_model_calls": 1})
    store.transition(run.id, "pending", "running")
    attempt = store.current_attempt_id(run.id)
    store.reserve_budget(run.id, attempt, call_id="silent-model", kind="model")
    store.transition(run.id, "running", "succeeded", expected_attempt_id=attempt)

    budget = store.get_run_budget(run.id)
    assert budget["settled"]["model_calls"] == 1
    assert budget["reserved"]["model_calls"] == 0
    assert "missing_usage" in budget["coverage_gaps"]


def test_invocation_results_release_reservations_and_terminal_releases_main(tmp_path):
    store = make_store(tmp_path)
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(conversation.id, "invocations", "继续", budget={"max_invocations": 2})
    store.transition(run.id, "pending", "running")
    attempt = store.current_attempt_id(run.id)
    child = store.create_invocation(
        run_id=run.id,
        attempt_id=attempt,
        invocation_thread_id="child",
        main_thread_id=conversation.id,
        status="running",
    )
    assert store.get_run_budget(run.id)["reserved"]["invocations"] == 2

    store.update_invocation(child.id, expected_attempt_id=attempt, status="succeeded", ended=True)
    budget = store.get_run_budget(run.id)
    assert budget["settled"]["invocations"] == 1
    assert budget["reserved"]["invocations"] == 1

    store.transition(run.id, "running", "succeeded", expected_attempt_id=attempt)
    final = store.get_run_budget(run.id)
    assert final["settled"]["invocations"] == 2
    assert final["reserved"]["invocations"] == 0


def test_run_and_trace_read_models_expose_budget(client):
    store = client.app.state.store
    conversation = store.list_conversations()[0]
    run, _ = store.create_run(
        conversation.id,
        "budget-read-models",
        "继续",
        budget={"max_total_tokens": 5, "pricing_version": "price-1"},
    )
    store.transition(run.id, "pending", "running")
    attempt = store.current_attempt_id(run.id)
    store.reserve_budget(run.id, attempt, call_id="known", kind="model", total_tokens=2)
    store.settle_budget(run.id, attempt, call_id="known", usage=None)

    for path in (f"/api/workbench/runs/{run.id}", f"/api/workbench/runs/{run.id}/trace"):
        response = client.get(path)
        assert response.status_code == 200, response.text
        budget = response.json()["budget"]
        assert budget["limits"] == {"max_total_tokens": 5}
        assert budget["settled"]["model_calls"] == 1
        assert budget["reserved"]["total_tokens"] == 0
        assert "missing_usage" in budget["coverage_gaps"]
