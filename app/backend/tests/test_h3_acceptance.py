import json
import shutil
import sys

import pytest
from h3_provider import MODEL, preflight

requires_jail = pytest.mark.skipif(
    sys.platform != "linux" or not shutil.which("bwrap") or not shutil.which("git"),
    reason="需要 Linux、bwrap 和 Git",
)


def tool_response(arguments):
    call = {
        "id": "call1",
        "type": "function",
        "function": {"name": "edit_and_test", "arguments": json.dumps(arguments)},
    }
    return 200, {"choices": [{"message": {"tool_calls": [call], "content": "untrusted response"}}]}


def test_preflight_requires_one_validated_tool_call_and_omits_response_body():
    def request(endpoint, body):
        if endpoint == "models":
            return 200, {"data": [{"id": MODEL}]}
        return 200, {"choices": [{"message": {"content": "/private/location secret", "tool_calls": []}}]}

    report = preflight(request)
    assert report["http"] == {"models": 200, "chat/completions": 200}
    assert report["error"] == "invalid_tool_call"
    assert "secret" not in json.dumps(report)


@requires_jail
async def test_git_samples_capture_actual_fail_repair_diff_and_keep_trace_limitations():
    from h3_acceptance import TASKS, sample

    from domain.policy import allowed_tools_for_run

    assert "shell" not in allowed_tools_for_run(allow_shell=False)
    assert "shell" in allowed_tools_for_run(allow_shell=True)
    assert not {"bash", "execute"}.intersection(allowed_tools_for_run(allow_shell=True))
    runs = []
    for task in TASKS:
        report = await sample(task)
        assert report["success"], report
        assert [step["exit_code"] for step in report["commands"]] == [0, 1, 0, 0]
        assert report["commands"][1]["preview"].startswith("FAIL ")
        assert report["commands"][3]["preview"] == "PASS"
        assert report["modified_files"] == ["solution.py"]
        assert "+    return" in report["patch"]
        assert report["trace_status"] == "unverified"
        assert "ignored_shell_writes" in report["unverified"]
        assert report["mode"] == "fixture"
        runs.append(report["run_id"])
    assert len(set(runs)) == len(TASKS) >= 2


@requires_jail
async def test_provider_feedback_and_failures_are_counted_without_executing_returned_text():
    from h3_acceptance import batch

    prompts = []

    def request(endpoint, body):
        prompts.append(body["messages"][0]["content"])
        arguments = {"operator": "subtract", "offset": len(prompts) - 1}
        if len(prompts) == 3:
            arguments["command"] = "untrusted response"
        return tool_response(arguments)

    results = [row async for row in batch(["inclusive"], 2, request)]
    first, second, summary = results
    assert first["success"] and first["commands"][1]["preview"] in prompts[1]
    assert second["error"] == "invalid_arguments" and second["commands"] == []
    assert first["run_id"] != second["run_id"]
    assert summary["tasks"]["inclusive"] == {"successes": 1, "failures": 1, "success_rate": 0.5}
    assert "untrusted response" not in json.dumps([results, prompts])
    assert "h3-s8-" not in json.dumps(results)


@requires_jail
async def test_http_failure_during_repair_preserves_partial_evidence():
    from h3_acceptance import sample

    def request(endpoint, body):
        if "Previous expression" in body["messages"][0]["content"]:
            return 429, {"error": "omitted response"}
        return tool_response({"operator": "floor_divide", "offset": 0})

    result = await sample("pages", request)
    assert not result["success"] and result["error"] == "http_error"
    assert result["http"] == [{"chat/completions": 200}, {"chat/completions": 429}]
    assert [step["exit_code"] for step in result["commands"]] == [0, 1]
    assert "solution.py" in result["patch"] and "omitted response" not in json.dumps(result)
    assert "second_test_passed" in result["unverified"]
