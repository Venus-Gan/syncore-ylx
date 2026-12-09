from __future__ import annotations

from types import SimpleNamespace

from run_trace import build_run_trace


def event(seq: int, type_: str, payload: dict):
    return SimpleNamespace(seq=seq, type=type_, payload=payload, created_at=f"2026-12-08T00:00:0{seq}+00:00")


def test_build_run_trace_merges_tools_and_ignores_stream_deltas():
    run = SimpleNamespace(
        id="run-1",
        status="succeeded",
        usage={"total_tokens": 12},
        created_at="2026-12-08T00:00:00+00:00",
        updated_at="2026-12-08T00:00:09+00:00",
    )
    events = [
        event(1, "message.reasoning", {"text": "secret thinking"}),
        event(2, "tool.started", {"tool_call_id": "call-1", "name": "read_file"}),
        event(3, "tool.completed", {"tool_call_id": "call-1", "duration_ms": 1200}),
        event(4, "approval.required", {"title": "写入文件", "kind": "approval"}),
        event(5, "artifact.available", {"name": "index.html", "relative_path": "out/index.html"}),
        event(6, "message.delta", {"text": "final answer"}),
    ]
    trace = build_run_trace(run, events)
    assert trace["run_id"] == "run-1"
    assert trace["usage"] == {"total_tokens": 12}
    assert [step["kind"] for step in trace["steps"]] == ["tool", "approval", "artifact"]
    assert trace["steps"][0]["status"] == "done"
    assert trace["steps"][0]["duration_ms"] == 1200
    assert trace["steps"][1]["status"] == "done"
    assert trace["steps"][2]["title"] == "index.html"
    assert "secret thinking" not in str(trace)
    assert "final answer" not in str(trace)


def test_build_run_trace_marks_unfinished_tool_failed_on_terminal_run():
    run = SimpleNamespace(
        id="run-2",
        status="failed",
        usage=None,
        created_at="2026-12-08T00:00:00+00:00",
        updated_at="2026-12-08T00:00:02+00:00",
    )
    trace = build_run_trace(run, [event(1, "tool.started", {"tool_call_id": "call-2", "name": "shell"})])
    assert trace["steps"][0]["status"] == "failed"
    assert trace["steps"][0]["detail"] == "tool_incomplete"
