from __future__ import annotations

from types import SimpleNamespace

from run_trace import _is_test_command, build_run_trace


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


def artifact(metadata, artifact_id="art-1", attempt_id="attempt-1"):
    return SimpleNamespace(
        id=artifact_id,
        attempt_id=attempt_id,
        execution_id="execution-1",
        tool_call_id="call-1",
        content_hash=metadata.get("patch_sha256", "0" * 64),
        size=metadata.get("patch_size", 0),
        change_set_metadata=metadata,
    )


def test_test_command_recognition_is_conservative():
    assert _is_test_command("pytest -q")
    assert _is_test_command("uv run --no-sync pytest tests")
    assert _is_test_command("mise exec -- uv run pytest -q")
    assert _is_test_command("python -m pytest")
    assert _is_test_command("pnpm test")
    assert _is_test_command("npm run test")
    assert _is_test_command("vitest run")
    assert _is_test_command("ruff check src")
    assert not _is_test_command("echo pytest passed")
    assert not _is_test_command("pytest && echo passed")
    assert not _is_test_command("bash -c pytest")


def test_trace_reports_verified_test_only_with_complete_change_set():
    run = SimpleNamespace(
        id="run-report",
        status="succeeded",
        usage=None,
        created_at="2026-12-15T00:00:00+00:00",
        updated_at="2026-12-15T00:00:05+00:00",
    )
    events = [
        event(
            1,
            "tool.started",
            {
                "tool_call_id": "call-1",
                "execution_id": "execution-1",
                "name": "shell",
                "command_display": "uv run pytest -q",
            },
        ),
        event(
            2,
            "tool.completed",
            {
                "tool_call_id": "call-1",
                "execution_id": "execution-1",
                "exit_code": 0,
                "artifact_ids": ["spool-1"],
                "duration_ms": 1200,
            },
        ),
    ]
    metadata = {
        "complete": True,
        "limitations": [],
        "history_limitations": [],
        "files": [{"path": "src/a.py", "status": "modified", "additions": 2, "deletions": 1}],
        "summary": {"files": 1, "modified": 1, "additions": 2, "deletions": 1},
        "patch_sha256": "a" * 64,
        "patch_size": 12,
        "outcome": "succeeded",
        "attempts": [],
        "baseline_digest": "b" * 64,
    }
    trace = build_run_trace(run, events, change_set_artifacts=[artifact(metadata)])
    assert trace["commands"][0]["command_display"] == "uv run pytest -q"
    assert trace["commands"][0]["exit_code"] == 0
    assert trace["commands"][0]["artifact_ids"] == ["spool-1"]
    assert trace["change_sets"][0]["artifact_id"] == "art-1"
    assert trace["change_sets"][0]["files"][0]["path"] == "src/a.py"
    assert trace["report"]["status"] == "verified"
    assert trace["report"]["verified_tests"][0]["command_display"] == "uv run pytest -q"
    assert trace["report"]["unverified"] == []
    assert "baseline_digest" not in str(trace)


def test_trace_marks_failed_non_test_and_incomplete_evidence_unverified():
    run = SimpleNamespace(
        id="run-unverified",
        status="failed",
        usage=None,
        created_at="2026-12-15T00:00:00+00:00",
        updated_at="2026-12-15T00:00:05+00:00",
    )
    events = [
        event(1, "tool.started", {"tool_call_id": "call-1", "command_display": "pytest -q"}),
        event(2, "tool.failed", {"tool_call_id": "call-1", "exit_code": 1}),
        event(3, "tool.started", {"tool_call_id": "call-2", "command_display": "echo tests passed"}),
        event(4, "tool.completed", {"tool_call_id": "call-2", "exit_code": 0}),
    ]
    metadata = {
        "complete": False,
        "limitations": ["non_git_workspace"],
        "history_limitations": ["baseline_lost"],
        "files": [],
        "summary": {},
        "patch_sha256": "a" * 64,
        "patch_size": 0,
        "outcome": "interrupted",
        "attempts": [],
    }
    trace = build_run_trace(run, events, change_set_artifacts=[artifact(metadata)])
    assert trace["report"]["status"] == "unverified"
    reasons = {item["reason"] for item in trace["report"]["unverified"]}
    assert {"test_failed", "non_test_command"} <= reasons
    assert {"change_set_incomplete", "non_git_workspace", "baseline_lost"} <= set(trace["report"]["limitations"])
    assert trace["report"]["verified_tests"] == []
