"""用真实 Coordinator、事务 Store 和 ExecutionLoop 验证当前 Attempt 的终态。"""

import asyncio

import pytest
from conftest import create_test_app

from runtime_adapter import FakeRuntime


@pytest.mark.parametrize(
    "first,extra,outcome",
    [
        ({"name": "read_file"}, "read_success", "succeeded"),
        ({"name": "read_file"}, "read_failure", "failed"),
        ({"name": "read_file"}, "read_unknown", "failed"),
        ({"name": "read_file"}, None, "failed"),
        ({"name": "read_file", "unknown_side_effects": True}, "read_success", "failed"),
        ({"exit_code": 1}, "completed", "succeeded"),
        ({"exit_code": 1}, "failed", "failed"),
        ({"exit_code": 1}, "expert", "failed"),
        ({"exit_code": 1}, "placeholder", "failed"),
        ({"name": "ask_expert"}, None, "succeeded"),
        ({"unknown_side_effects": True}, "completed", "failed"),
        ({"tool_call_id": None}, "completed", "failed"),
        ({"error_code": "execution_artifact_failed"}, "completed", "failed"),
        ({"error": "execution_artifact_failed"}, "completed", "failed"),
        ({"spool_errors": ["spool_io_error:stdout"]}, "completed", "failed"),
        ({"error_code": "tool_incomplete"}, "completed", "failed"),
        ({"exit_code": 1}, "unsettled", "interrupted"),
        ({"exit_code": 1}, "unattributed", "interrupted"),
    ],
)
async def test_durable_tool_outcome(settings, first, extra, outcome):
    class SequenceRuntime(FakeRuntime):
        async def stream(self, expert, conversation_id, run_id, message, resume_decision):
            # Host 直接记入 journal，不能只看 Runtime 流中的最后一次投影。
            run = app.state.store.get_run(run_id)
            await app.state.coordinator.journal.emit(
                run, "tool.failed", {"name": "shell", "tool_call_id": "first", **first}
            )
            if extra in {"unsettled", "unattributed"}:
                await app.state.coordinator.journal.emit(
                    run, "tool.started", {"name": "shell", "tool_call_id": "missing" if extra == "unsettled" else None}
                )
            if extra:
                tool = "ask_expert" if extra == "expert" else first.get("name", "shell")
                yield {
                    "type": "tool.failed" if extra in {"failed", "read_failure"} else "tool.completed",
                    "payload": {
                        "name": tool,
                        "unknown_side_effects": extra == "read_unknown",
                        "tool_call_id": "index:0" if extra == "placeholder" else "second",
                    },
                }
            yield {"type": "text", "content": "done"}

    app = create_test_app(settings, runtime=SequenceRuntime(settings))
    async with app.router.lifespan_context(app):
        store = app.state.store
        coordinator = app.state.coordinator
        run, _ = await coordinator.admit_run(store.list_conversations()[0].id, "tool-outcome-123456", "test")
        coordinator.start_run(run.id, "test")
        await asyncio.wait_for(coordinator.tasks[run.id], 10)
        assert store.get_run(run.id).status == outcome
        events = list(store.durable_events(run.id, 0))
        assert [e.type for e in events if e.type in ("run.failed", "run.completed", "run.interrupted")] == [
            "run.completed" if outcome == "succeeded" else "run." + outcome
        ]
        if first.get("unknown_side_effects") or extra == "read_unknown":
            assert events[-1].payload["unknown_side_effects"] is True
