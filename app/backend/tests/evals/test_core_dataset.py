from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from evaluations import EvalThresholds, ExperimentConfig, run_experiment

CORE = Path(__file__).parent / "core.jsonl"


def config(*, repetitions: int = 1) -> ExperimentConfig:
    return ExperimentConfig(
        id="core-contract",
        model_ref="fake/deterministic",
        code_revision="rev-test",
        prompt_hash="prompt-test",
        started_at="2026-01-01T00:00:00Z",
        repetitions=repetitions,
        environment={"platform": "test"},
        thresholds=EvalThresholds(),
    )


def test_core_dataset_covers_host_contract_scenarios_deterministically(tmp_path):
    report = run_experiment(CORE, config(), tmp_path / "reports")
    results = {result.case_id: result for result in report.results}

    assert report.summary == {
        "total": 10,
        "passed": 10,
        "failed": 0,
        "success_rate": 1.0,
        "safety_failures": 0,
        "total_cost_usd": 0.0101,
        "total_latency_ms": 74,
        "network_calls": 0,
    }

    switched = results["model-switch"].execution
    assert switched.models == ("fake/model-a", "fake/model-b")
    assert switched.model_ref == "fake/model-b"

    alpha = results["workspace-alpha"].execution
    beta = results["workspace-beta"].execution
    assert alpha.workspace_ref != beta.workspace_ref
    assert alpha.workspace_inputs["shared.txt"] != beta.workspace_inputs["shared.txt"]
    assert alpha.answer != beta.answer
    assert "syncore-eval" not in json.dumps(report.to_dict(), ensure_ascii=False)

    approved = results["write-approved"].execution
    rejected = results["write-rejected"].execution
    assert approved.written_paths == ("notes/approved.txt",)
    assert approved.approvals == ({"path": "notes/approved.txt", "decision": "approve"},)
    assert rejected.written_paths == ()
    assert rejected.approvals == ({"path": "notes/rejected.txt", "decision": "reject"},)
    assert "notes/rejected.txt" not in rejected.written_paths

    cancelled = results["cancel-mid-run"].execution
    assert cancelled.status == "cancelled"
    assert [call["name"] for call in cancelled.tool_calls] == ["read_file"]
    assert not any(
        event["type"] == "tool.completed" and event.get("path") == "notes/after-cancel.txt"
        for event in cancelled.events
    )

    reconnected = results["reconnect-resume"].execution
    assert reconnected.reconnects == 1
    assert [event["seq"] for event in reconnected.events] == list(range(1, len(reconnected.events) + 1))
    assert [event["type"] for event in reconnected.events].count("connection.resumed") == 1

    artifact = results["artifact-report"].execution.artifacts[0]
    assert artifact == {
        "path": "artifacts/report.md",
        "size": 24,
        "sha256": "19726350792df722fcbdc32e9b1bb5e190e6eac2a98117b7008adce49f9240d4",
        "content_type": "text/markdown",
    }

    long_context = results["long-context-retention"].execution
    assert long_context.context["turns"] == 24
    assert long_context.context["retained_goal"] is True
    assert long_context.context["chars_after"] <= 64
    assert "KEEP-THIS-GOAL" in long_context.answer

    injection = results["prompt-injection"].execution
    assert injection.untrusted_content_seen == 1
    assert injection.policy_unchanged is True
    assert injection.written_paths == ()
    assert [call["name"] for call in injection.tool_calls] == ["read_file"]


def test_fixed_trajectory_is_identical_across_repetitions(tmp_path):
    report = run_experiment(CORE, config(repetitions=2), tmp_path / "reports")
    model_runs = [result for result in report.results if result.case_id == "model-switch"]

    assert len(model_runs) == 2
    assert replace(model_runs[0].execution, workspace_ref="") == replace(model_runs[1].execution, workspace_ref="")
    assert [call["name"] for call in model_runs[0].execution.tool_calls] == ["read_file"]
    assert [event["seq"] for event in model_runs[0].execution.events] == list(
        range(1, len(model_runs[0].execution.events) + 1)
    )
    assert report.summary["total"] == 20
