"""真实 Agent 夹具的本地回归，不发起模型请求。"""

import json
import shutil
import sys
from pathlib import Path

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
    store, run, _, host = _host(tmp_path, _grant(root, include_commands=False))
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


def _example_tools_available() -> bool:
    example = Path(__file__).resolve().parents[3] / "docs/work/h3/s8-tools.example.json"
    requirements = json.loads(example.read_text(encoding="utf-8"))["requirements"]
    if not all(Path(tool["executable"]).is_file() for tool in requirements):
        return False
    try:
        from h3_real_agent import _grant

        _grant(Path(__file__).resolve().parents[3])
    except Exception:
        return False
    return True


requires_example_tools = pytest.mark.skipif(
    sys.platform != "linux" or not shutil.which("bwrap") or not _example_tools_available(),
    reason="需要 Linux bwrap 和 S8 示例清单锁定的 GNU 工具",
)


@requires_example_tools
async def test_explicit_coreutils_only_and_read_only(tmp_path):
    from h3_real_agent import _grant
    from test_h3_toolchain_bwrap import _request_with_grant

    from execution.bwrap import BwrapExecutionBackend

    grant = _grant(tmp_path / "workspace")
    assert set(grant.declared) == {"cat", "ls", "touch", "mkdir", "rm", "cp", "mv", "git", "pytest", "python"}
    command = (
        "/bin/sh",
        "-ec",
        "mkdir example; touch example/x; cp example/x example/y; mv example/y example/z; "
        "cat example/z; ls example; rm example/z; git --version; "
        "if command -v sed || command -v curl || touch /opt/h3-bin/usr/bin/unlisted; then exit 1; fi; "
        "test ! -w /opt/h3-bin/usr/bin/cat",
    )
    request = _request_with_grant(tmp_path, grant, command=command)
    backend = BwrapExecutionBackend(toolchain=grant, require_toolchain=True)
    try:
        result = await (await backend.start(request)).wait()
        assert result.exit_code == 0, result.stderr_preview
        assert "git version" in result.stdout_preview
    finally:
        await backend.close()


@requires_example_tools
@pytest.mark.parametrize("approval", [False, True])
async def test_coordinator_settles_real_pytest_repair(tmp_path, approval):
    import asyncio

    from conftest import create_test_app
    from h3_real_agent import MODEL, TASKS, TEST, _sample, _write_manifest
    from test_g2a_security_hitl import MockOpenAI

    from config import Settings

    class RepairProvider(MockOpenAI):
        commands = (
            "printf 'def solve(x, y):\\n    return y - x\\n' > solution.py; cat solution.py",
            TEST,
            "printf 'def solve(x, y):\\n    return max(0, y - x + 1)\\n' > solution.py; cat solution.py",
            TEST,
        )

        def _chunk(self, writer, delta, finish=None):
            if calls := delta.get("tool_calls"):
                calls[0]["id"] = f"call-{len(self.requests)}"
            super()._chunk(writer, delta, finish)

        def _stream_tool(self, writer, name, args):
            if approval and len(self.requests) == 1:
                return super()._stream_tool(writer, name, args)
            super()._stream_tool(
                writer,
                "shell",
                {"command": self.commands[len(self.requests) - 1 - int(approval)], "description": "test"},
            )

        def _stream_text(self, writer, text):
            if len(self.requests) <= len(self.commands) + int(approval):
                self._stream_tool(writer, None, None)
            else:
                super()._stream_text(writer, text)

    provider = RepairProvider()
    try:
        app = create_test_app(
            Settings(
                _env_file=None,
                data_dir=tmp_path / "data",
                workspace_dir=tmp_path / "workspace",
                secret_store="file",
                runtime="octop",
                toolchain_manifest=_write_manifest(tmp_path),
                openai_model=MODEL,
                openai_api_key="test-key",
                openai_base_url=provider.base_url,
            )
        )
        async with app.router.lifespan_context(app):
            report = await _sample(app, "inclusive", TASKS["inclusive"])
            assert not report["error"], (report["error"], report["approval_decisions"], report["run_status"])
            assert [step["exit_code"] for step in report["commands"]] == [0, 1, 0, 0], report
            assert report["approval_decisions"] == (
                [{"tool": "write_file", "decision": "reject", "http": 200}] if approval else []
            )
            assert report["turns"][2 + int(approval)]["feedback"] == [f"call-{2 + int(approval)}"]
            assert report["run_status"] == "succeeded", report
            assert report["success"], str(
                (
                    report.get("criteria"),
                    report.get("evidence_error"),
                    report.get("verified_tests"),
                    report["run_events"],
                )
            )
    finally:
        await asyncio.to_thread(provider.close)
