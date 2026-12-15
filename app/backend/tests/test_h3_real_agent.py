"""真实 Agent 夹具的本地回归，不发起模型请求。"""

import shutil
import sys

import pytest
from test_h3_host_shell import _host

from domain.shell import ShellToolRequest


@pytest.mark.skipif(
    sys.platform != "linux" or not shutil.which("bwrap") or not shutil.which("git"),
    reason="需要 Linux、bwrap 和 Git",
)
async def test_pytest_in_frozen_grant_collects_unchanged_stub(tmp_path):
    from h3_real_agent import TASKS, TEST, _grant, _init_repo

    root = tmp_path / "workspace"
    _init_repo(root, TASKS["inclusive"])
    store, run, _, host = _host(tmp_path, _grant(root))
    try:
        context = host.context_for_run(run.id, "pytest-preflight")
        request = ShellToolRequest.from_model_arguments({"command": TEST, "description": "离线检查测试收集"}, context)
        result = await host.execute_for_agent(request, context)
        assert result["exit_code"] == 1, result["stderr_preview"]
        assert "4 failed" in result["stdout_preview"]
        assert "NotImplementedError" in result["stdout_preview"]
        assert not (root / "__pycache__").exists()
    finally:
        store.engine.dispose()


def test_cycle_requires_feedback_before_edit_and_verified_retest():
    from h3_real_agent import TEST, _check_cycle

    edit = {"command": "edit", "edited": True, "solution": "draft", "exit_code": 0}
    failure = {
        "command": TEST,
        "tool_call_id": "first",
        "edited": False,
        "solution": "draft",
        "exit_code": 1,
        "failure_summary": "3 failed",
    }
    repair = {**edit, "solution": "fixed", "turn": 3}
    success = {
        "command": TEST,
        "tool_call_id": "last",
        "edited": False,
        "solution": "fixed",
        "exit_code": 0,
        "passed": 5,
    }
    steps = [edit, failure, repair, success]
    turns = [{"http": 200, "feedback": []}, {"http": 200, "feedback": []}, {"http": 200, "feedback": ["first"]}]
    assert _check_cycle(steps, turns, 5, {"last"})
    assert not _check_cycle(steps[1:], turns, 5, {"last"})
    assert not _check_cycle(steps, turns[:2], 5, {"last"})
    assert not _check_cycle(steps, turns, 5, set())
    assert not _check_cycle(steps, turns, 6, {"last"})
    assert not _check_cycle([edit, failure, {**repair, "turn": 2}, success], turns, 5, {"last"})
