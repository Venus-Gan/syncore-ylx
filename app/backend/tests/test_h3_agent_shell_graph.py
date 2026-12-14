from __future__ import annotations

import json
import platform
import shutil

import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import Command
from test_h3_host_shell import _grant, _host

from runtime.octop.shell import build_shell_tool

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="需要 git")
needs_bwrap = pytest.mark.skipif(
    platform.system() != "Linux" or shutil.which("bwrap") is None,
    reason="需要 Linux bwrap",
)


def _graph(host, *, handle_errors=False):
    builder = StateGraph(MessagesState)
    node = ToolNode([build_shell_tool(host)], handle_tool_errors=lambda exc: str(exc) if handle_errors else None)
    builder.add_node("tools", node)
    builder.add_edge(START, "tools")
    builder.add_edge("tools", END)
    return builder.compile(checkpointer=InMemorySaver())


def _config(run, attempt_id: str, tool_call_id: str) -> dict:
    return {
        "configurable": {
            "thread_id": f"h3-graph-{run.id}",
            "host_shell": {
                "run_id": run.id,
                "attempt_id": attempt_id,
                "conversation_id": run.conversation_id,
                "workspace_id": run.workspace_id,
            },
        }
    }


def _tool_message(tool_call_id: str, arguments: dict) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": "shell", "args": arguments, "id": tool_call_id, "type": "tool_call"}],
    )


@needs_git
@needs_bwrap
@pytest.mark.asyncio
async def test_real_graph_pauses_then_human_claim_resumes_and_executes(tmp_path):
    grant = _grant(tmp_path)
    store, run, _journal, host = _host(tmp_path, grant)
    context = store.execution_context_for_run(run.id)
    config = _config(run, context["attempt"].id, "graph-human-approve")
    graph = _graph(host)
    try:
        paused = await graph.ainvoke(
            {
                "messages": [
                    _tool_message(
                        "graph-human-approve",
                        {
                            "command": (
                                "printf graph-approved-output; "
                                "printf graph-approved-error >&2; touch graph-approved-marker"
                            ),
                            "description": "真实图人类批准",
                            "timeout_ms": 5000,
                            "sandbox_permissions": "git_write",
                            "justification": "验证真实恢复",
                        },
                    )
                ]
            },
            config=config,
        )
        assert paused["__interrupt__"]
        pending = store.pending_shell_approval(run.id)
        assert pending is not None
        store.decide_shell_approval_human(run.id, pending["tool_call_id"], "approve", pending["action_hash"])
        result = await graph.ainvoke(Command(resume={"decisions": [{"type": "approve"}]}), config=config)
        assert result["messages"][-1].status != "error"
        approved = json.loads(str(result["messages"][-1].content))
        assert "graph-approved-output" in approved["stdout_preview"]
        assert "graph-approved-error" in approved["stderr_preview"]
        assert approved["sandbox"] == "workspace_write"
        marker = tmp_path / "workspace" / "graph-approved-marker"
        assert marker.exists()
        events = [event.type for event in store.durable_events(run.id, 0)]
        assert "tool.completed" in events
        assert events.count("tool.failed") == 0
    finally:
        store.engine.dispose()


@needs_git
@needs_bwrap
@pytest.mark.asyncio
async def test_real_toolnode_failure_does_not_add_completed(tmp_path):
    grant = _grant(tmp_path)
    store, run, _journal, host = _host(tmp_path, grant)
    context = store.execution_context_for_run(run.id)
    config = _config(run, context["attempt"].id, "graph-failure")
    graph = _graph(host, handle_errors=True)
    try:
        result = await graph.ainvoke(
            {
                "messages": [
                    _tool_message(
                        "graph-failure",
                        {
                            "command": "printf failed-output; exit 7",
                            "description": "真实 ToolNode 失败",
                            "timeout_ms": 5000,
                        },
                    )
                ]
            },
            config=config,
        )
        message = result["messages"][-1]
        assert message.status == "error"
        payload = json.loads(str(message.content))
        assert payload["exit_code"] == 7
        assert payload["sandbox"] == "workspace_write"
        assert "failed-output" in payload["stdout_preview"]
        events = [event.type for event in store.durable_events(run.id, 0)]
        assert "tool.failed" in events
        assert "tool.completed" not in events
    finally:
        store.engine.dispose()


@needs_git
@needs_bwrap
@pytest.mark.asyncio
async def test_real_graph_human_reject_does_not_execute(tmp_path):
    grant = _grant(tmp_path)
    store, run, _journal, host = _host(tmp_path, grant)
    context = store.execution_context_for_run(run.id)
    config = _config(run, context["attempt"].id, "graph-human-reject")
    graph = _graph(host, handle_errors=True)
    try:
        paused = await graph.ainvoke(
            {
                "messages": [
                    _tool_message(
                        "graph-human-reject",
                        {
                            "command": "touch graph-rejected-marker",
                            "description": "真实图人类拒绝",
                            "timeout_ms": 5000,
                            "sandbox_permissions": "git_write",
                            "justification": "验证拒绝",
                        },
                    )
                ]
            },
            config=config,
        )
        assert paused["__interrupt__"]
        pending = store.pending_shell_approval(run.id)
        store.decide_shell_approval_human(run.id, pending["tool_call_id"], "reject", pending["action_hash"])
        result = await graph.ainvoke(Command(resume={"decisions": [{"type": "reject"}]}), config=config)
        assert result["messages"][-1].status == "error"
        assert "shell_approval_unavailable" in str(result["messages"][-1].content)
        assert not (tmp_path / "workspace" / "graph-rejected-marker").exists()
        status = store.shell_approval(run.id, "graph-human-reject")["status"]
        assert status == "cancelled"
        events = [event.type for event in store.durable_events(run.id, 0)]
        assert "tool.completed" not in events
    finally:
        store.engine.dispose()


@needs_git
@needs_bwrap
@pytest.mark.asyncio
async def test_real_toolnode_spool_storage_failure_is_error_without_completed(tmp_path, monkeypatch):
    grant = _grant(tmp_path)
    store, run, _journal, host = _host(tmp_path, grant)
    context = store.execution_context_for_run(run.id)
    config = _config(run, context["attempt"].id, "graph-spool-failure")
    graph = _graph(host, handle_errors=True)

    def fail_spool(*_args, **_kwargs):
        raise RuntimeError("simulated spool failure")

    monkeypatch.setattr(store, "save_execution_spools", fail_spool)
    try:
        result = await graph.ainvoke(
            {
                "messages": [
                    _tool_message(
                        "graph-spool-failure",
                        {
                            "command": "printf storage-failure-output",
                            "description": "输出存储失败",
                            "timeout_ms": 5000,
                        },
                    )
                ]
            },
            config=config,
        )
        message = result["messages"][-1]
        assert message.status == "error"
        payload = json.loads(str(message.content))
        assert payload["exit_code"] == 0
        assert payload["error"] == "execution_artifact_failed"
        events = [event.type for event in store.durable_events(run.id, 0)]
        assert "tool.failed" in events
        assert "tool.completed" not in events
    finally:
        store.engine.dispose()
