from __future__ import annotations

import asyncio
import json
import logging
import shutil
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import authorized_client, create_test_app
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from runtime_fake import FakeRuntime

CONTRACTS = Path(__file__).resolve().parents[3] / "packages" / "contracts"
IDS = json.loads((CONTRACTS / "correlation/id.schema.json").read_text(encoding="utf-8"))
LOG_SCHEMA = json.loads((CONTRACTS / "logging/log-event.schema.json").read_text(encoding="utf-8"))
VALIDATOR = Draft202012Validator(
    LOG_SCHEMA,
    registry=Registry().with_resource(IDS["$id"], Resource.from_contents(IDS)),
    format_checker=FormatChecker(),
)
OPERATION = "op_" + "a" * 32


def _logs(settings, *excluded):
    raw = (settings.data_dir / "logs/workbench.jsonl").read_text(encoding="utf-8")
    for value in excluded:
        assert value not in raw
    records = [json.loads(line) for line in raw.splitlines()]
    for record in records:
        VALIDATOR.validate(record)
    return records


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("bwrap"), reason="需要 Linux bwrap")
@pytest.mark.parametrize(
    ("action", "command", "terminal", "exit_code", "unknown"),
    [
        ("wait", "printf private-output", "completed", 0, False),
        ("wait", "printf private-output >&2; exit 7", "failed", 7, False),
        ("cancel", "printf private-output; exec sleep 5", "cancelled", None, False),
        ("timeout", "exec sleep 5", "timed_out", None, False),
        ("cancel", "trap '' TERM; printf private-output; exec sleep 5", "cancelled", None, True),
    ],
)
async def test_bwrap_jsonl_terminal_context(settings, tmp_path, action, command, terminal, exit_code, unknown):
    from test_h3_execution_bwrap import _request

    from execution.bwrap import BwrapExecutionBackend
    from logging_setup import configure_logging, shutdown_logging

    request = replace(_request(tmp_path, command=command), operation_id=OPERATION)
    if action == "timeout":
        policy = replace(request.policy, limits=replace(request.policy.limits, wall_seconds=0.2))
        request = replace(request, scope=replace(request.scope, policy=policy))
    backend = BwrapExecutionBackend()
    configure_logging(settings)
    try:
        handle = await backend.start(request)
        if action == "cancel":
            events = handle.events()
            assert (await anext(events)).type == "started"
            assert (await anext(events)).data == "private-output"
            await handle.cancel(grace_seconds=0.2)
        result = await handle.wait()
    finally:
        await backend.close()
        shutdown_logging()

    assert result.unknown_side_effects is unknown
    (record,) = _logs(settings, "private-output", "exec sleep", request.cwd)
    assert record["event"] == record["message"] == f"execution.bwrap.{terminal}"
    assert record["operation_id"] == OPERATION
    assert record["run_id"] == request.run_id and record["attempt_id"] == request.attempt_id
    assert record["context"] == {
        "execution_id": request.execution_id,
        "tool_call_id": request.tool_call_id,
        "policy_hash": request.policy_hash,
        "exit_code": exit_code,
        "unknown_side_effects": unknown,
    }


def test_http_correlation_rejects_invalid_ids_and_preserves_valid_headers(client, settings):
    request_id = "req_" + "b" * 32
    trace_id = "c" * 32
    headers = {"x-request-id": request_id, "x-trace-id": trace_id, "x-operation-id": OPERATION}
    valid = client.get("/api/health", headers=headers)
    invalid = client.get("/api/health", headers=dict.fromkeys(headers, "sensitive-invalid-id"))
    zero = client.get("/api/health", headers={"x-trace-id": "0" * 32})
    parent = client.get("/api/health", headers={"traceparent": f"00-{trace_id}-0123456789abcdef-01"})
    records = _logs(settings, "sensitive-invalid-id")
    requests = [r for r in records if r["event"] == "http.request_completed"]
    assert len(requests) == 5  # 包含首次获取本地 token 的请求。
    for response, record in zip((valid, invalid, zero, parent), requests[1:], strict=True):
        assert response.status_code == 200
        assert response.headers["x-request-id"] == record["request_id"]
        assert response.headers["x-trace-id"] == record["trace_id"]
    assert len({r["request_id"] for r in requests}) == len(requests)
    assert requests[1]["request_id"] == request_id
    assert requests[1]["operation_id"] == OPERATION
    assert requests[1]["trace_id"] == requests[-1]["trace_id"] == trace_id
    assert "operation_id" not in requests[2]


class FailingRuntime(FakeRuntime):
    async def stream(self, expert, conversation_id, run_id, message, resume_decision):
        yield {"type": "text", "content": "partial"}
        raise RuntimeError(f"upstream body: {message}; password=private-value")


def _start(client, operation=OPERATION, *, message="private-input"):
    conversation = client.get("/api/workbench/bootstrap").json()["snapshot"]["conversation"]
    response = client.post(
        f"/api/workbench/conversations/{conversation['id']}/runs",
        json={"message": message, "operation_id": operation},
    )
    assert response.status_code == 202
    return response, response.json()["run"]


def _assert_correlation(record, response, run, operation=OPERATION, *, attempt_index=0):
    assert record["request_id"] == response.headers["x-request-id"]
    assert record["trace_id"] == response.headers["x-trace-id"]
    assert record["operation_id"] == operation
    assert record["run_id"] == run["id"]
    assert record["conversation_id"] == run["conversation_id"]
    assert record["attempt_id"] == run["attempts"][attempt_index]["id"]


@pytest.mark.parametrize(
    ("runtime", "terminal", "operation", "expected"),
    [
        (FakeRuntime, "run.completed", OPERATION, OPERATION),
        (FailingRuntime, "run.failed", "12345678-1234-4234-9234-123456789abc", "op_12345678123442349234123456789abc"),
    ],
)
def test_run_logs_are_correlated_and_exclude_request_and_error_bodies(settings, runtime, terminal, operation, expected):
    with authorized_client(create_test_app(settings, runtime(settings))) as client:
        response, run = _start(client, operation)
        events = client.get(f"/api/workbench/runs/{run['id']}/events")
        assert f"event: {terminal}" in events.text
    records = [r for r in _logs(settings, "private-input", "private-value") if r["event"].startswith("run.")]
    assert [r["event"] for r in records] == ["run.started", "run.first_delta", terminal]
    for record in records:
        _assert_correlation(record, response, run, expected)


class BlockingRuntime(FakeRuntime):
    def __init__(self, settings):
        super().__init__(settings)
        self.started = threading.Event()

    async def stream(self, expert, conversation_id, run_id, message, resume_decision):
        yield {"type": "text", "content": "partial"}
        self.started.set()
        await asyncio.Event().wait()

    def cancel(self, expert, conversation_id):
        raise RuntimeError("private-cancel-error")


def test_cancel_timeout_correlates_cancel_and_executor_requests(settings):
    runtime = BlockingRuntime(settings)
    with authorized_client(create_test_app(settings, runtime)) as client:
        response, run = _start(client)
        assert runtime.started.wait(timeout=3)
        cancelled = client.post(f"/api/workbench/runs/{run['id']}/cancel")
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "interrupted"
        assert cancelled.json()["attempts"][0]["unknown_side_effects"]
        operation = cancelled.json()["control_receipt"]["operation_id"]
        assert operation != OPERATION
    records = [r for r in _logs(settings, "private-input", "private-cancel-error") if r["event"].startswith("run.")]
    assert [r["event"] for r in records] == [
        "run.started",
        "run.first_delta",
        "run.cancel_requested",
        "run.cancel_runtime_failed",
        "run.cancel_timeout",
        "run.interrupted",
    ]
    for record in records:
        origin = cancelled if record["event"].startswith("run.cancel_") else response
        _assert_correlation(record, origin, run, operation if origin is cancelled else OPERATION)


def test_cancel_waiting_for_approval_retains_original_execution_request(client, settings):
    response, run = _start(client, message="private-input 请求审批")
    path = f"/api/workbench/runs/{run['id']}"
    deadline = time.monotonic() + 3
    status = client.get(path).json()["status"]
    while status in {"pending", "running"} and time.monotonic() < deadline:
        time.sleep(0.01)
        status = client.get(path).json()["status"]
    assert status == "waiting_for_approval"
    cancelled = client.post(f"{path}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    records = [r for r in _logs(settings, "private-input") if r["event"].startswith("run.cancel")]
    assert [r["event"] for r in records] == ["run.cancel_requested", "run.cancelled"]
    _assert_correlation(records[0], cancelled, run, cancelled.json()["control_receipt"]["operation_id"])
    _assert_correlation(records[1], response, run)


def test_cancel_without_executor_does_not_invent_original_request_ids(client, settings):
    conversation = client.get("/api/workbench/bootstrap").json()["snapshot"]["conversation"]
    coordinator = client.app.state.coordinator
    run, _ = client.portal.call(coordinator.admit_run, conversation["id"], OPERATION, "private-input")
    path = f"/api/workbench/runs/{run.id}"
    pending = client.get(path).json()
    assert pending["status"] == "pending"
    cancelled = client.post(f"{path}/cancel")
    assert cancelled.json()["status"] == "cancelled"
    requested, terminal = [r for r in _logs(settings, "private-input") if r["event"].startswith("run.cancel")]
    _assert_correlation(requested, cancelled, pending, cancelled.json()["control_receipt"]["operation_id"])
    assert terminal["event"] == "run.cancelled"
    assert terminal["operation_id"] == OPERATION != requested["operation_id"]
    for key in ("run_id", "attempt_id", "conversation_id"):
        assert terminal[key] == requested[key]
    assert "request_id" not in terminal and "trace_id" not in terminal


def test_legacy_operation_key_remains_usable_without_entering_logs(client, settings):
    key = "private-legacy-operation"
    _, run = _start(client, key)
    assert run["operation_id"] == key
    assert "event: run.completed" in client.get(f"/api/workbench/runs/{run['id']}/events").text
    _, replay = _start(client, key)
    assert replay["id"] == run["id"]
    records = [r for r in _logs(settings, key) if r.get("run_id") == run["id"]]
    assert records and all("operation_id" not in r for r in records)


def test_malformed_runtime_fields_cannot_break_the_log_envelope(client, settings):
    logging.getLogger("octop_harness.test").warning(
        "diagnostic",
        extra={
            "event": "x" * 129,
            "request_id": "private-invalid",
            "trace_id": "0" * 32,
            "operation_id": 42,
            "run_id": "x" * 129,
            "attempt_id": ["private-invalid"],
            "error_code": "invalid-code",
            "duration_ms": float("inf"),
            "context": ["private-invalid"],
        },
    )
    record = _logs(settings, "private-invalid", "Infinity")[-1]
    assert record["event"] == "workbench.log" and record["level"] == "WARN"
    assert set(record) == set(LOG_SCHEMA["required"])


def test_host_retains_structured_diagnostics_in_jsonl(client, settings):
    diagnostics = {"decision": "approve", "config_hash": "a12bcde34567", "error_type": "RuntimeError"}
    logging.getLogger("syncore.workbench.test").info(
        "diagnostic", extra={"context": {**diagnostics, "error": "unexpected reply private-body"}}
    )
    assert _logs(settings, "private-body")[-1]["context"] == diagnostics


def test_workspace_picker_only_logs_error_type(client, settings, monkeypatch):
    def fail():
        raise OSError("private-picker-error")

    monkeypatch.setattr("composition.adapters.choose_directory", fail)
    assert client.post("/api/workbench/workspaces/pick").status_code == 409
    records = _logs(settings, "private-picker-error")
    event = next(record for record in records if record["event"] == "workspace.directory_picker_failed")
    assert event["context"] == {"error_type": "OSError"}


def test_host_and_runtime_omit_sensitive_values_and_private_paths(client, settings):
    logging.getLogger("syncore.workbench.test").error(
        "Authorization: Bearer %s",
        "private-credential",
        extra={
            "context": {
                "request_body": {"text": "private-input"},
                "nested": [{"note": "api_key=private-key", "reason": "Bearer private-value"}],
                "error": "unexpected reply private-body",
                "tokens": "private-token",
                "metric": float("nan"),
                "data_dir": str(settings.data_dir),
                "home": "private-home",
                "path": "private-path",
                "fields": {"decision": "private-value"},
                "message": "private-message",
                "decision": "private-answer body",
                "config_hash": "sk-private-key",
                "error_type": "private-" + "x" * 129,
            }
        },
    )
    logging.getLogger("octop_harness.test").info(
        "model replied %s",
        "private-reply",
        extra={"event": "runtime.diagnostic", "context": {"detail": "private-data"}},
    )
    records = _logs(settings, "private-", str(settings.data_dir), "NaN")
    assert records[-2]["level"] == "ERROR"
    assert records[-1]["event"] == "runtime.diagnostic"
    assert all("context" not in record for record in records[-2:])


def test_request_logs_keep_host_routes_without_arbitrary_path_values(client, settings):
    assert client.get("/api/private-missing").status_code == 404
    assert client.get("/api/workbench/runs/private-value").status_code == 404
    assert client.get("/api/health?token=private-query").status_code == 200
    _, run = _start(client)
    path = f"/api/workbench/runs/{run['id']}/events"
    client.get(path)
    paths = [r["context"]["path"] for r in _logs(settings, "private-") if r["event"] == "http.request_completed"]
    assert "/api/health" in paths and path in paths


def test_approval_decision_logs_the_claimed_attempt_across_retry(settings):
    from test_g2a_security_hitl import approval_event

    class ApprovalRuntime(FakeRuntime):
        async def stream(self, expert, conversation_id, run_id, message, resume_decision):
            if not resume_decision:
                yield approval_event(action_id=f"ask-{expert.event_attempt_id}")

    with authorized_client(create_test_app(settings, runtime=ApprovalRuntime(settings))) as client:
        _, run = _start(client, message="private-input 请求审批")
        path = f"/api/workbench/runs/{run['id']}"

        def wait_status(target):
            deadline = time.monotonic() + 5
            while (current := client.get(path).json())["status"] != target:
                assert time.monotonic() < deadline, current["status"]
                time.sleep(0.01)
            return current

        wait_status("waiting_for_approval")
        first = client.post(f"{path}/approval", json={"decision": "reject"})
        assert first.status_code == 200
        wait_status("succeeded")
        assert client.post(f"{path}/retry").status_code == 202
        retried = wait_status("waiting_for_approval")
        for body in ({}, {"interrupt_id": "ask-" + run["attempts"][0]["id"]}):
            stale = client.post(f"{path}/approval", json={"decision": "approve", **body})
            assert stale.status_code == 409 and stale.json()["error"]["code"] == "approval_target_mismatch"
            assert client.get(path).json() == retried
        second = client.post(
            f"{path}/approval", json={"decision": "reject", "interrupt_id": "ask-" + retried["attempts"][1]["id"]}
        )
        assert second.status_code == 200
        wait_status("succeeded")
        records = [r for r in _logs(settings, "private-input", "approved body") if r["event"] == "run.approval_decided"]
        assert len(records) == 2
        _assert_correlation(records[0], first, run)
        _assert_correlation(records[1], second, retried, attempt_index=1)
