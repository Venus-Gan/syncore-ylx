from __future__ import annotations

import contextlib
import logging
import sqlite3
from importlib.metadata import version
from pathlib import Path

from domain.run_attempts import Checkpoint
from errors import WorkbenchError
from runtime_request import config_hash

logger = logging.getLogger("syncore.workbench.runtime")


class CheckpointStore:
    """核验或删除 Octop/LangGraph checkpoint；不读取 Host records。"""

    @staticmethod
    async def paused(
        agent,
        thread_id: str,
        event: dict | None = None,
        *,
        run_id: str | None = None,
        attempt_id: str | None = None,
    ) -> Checkpoint | None:
        """只认最新根图唯一 HITL，拒绝并行任务、未提交结果和缺少调用身份的断点。"""
        config = {"configurable": {"thread_id": thread_id}}
        try:
            async with agent.checkpoint_activity(thread_id):
                state = await agent.graph.aget_state(config)
                row = await agent.checkpointer.aget_tuple(config)
            if not row or len(state.tasks) != 1 or len(state.interrupts) != 1:
                return None
            location = row.config["configurable"]
            task, interrupt = state.tasks[0], state.interrupts[0]
            if (
                state.config["configurable"] != location
                or location["thread_id"] != thread_id
                or location["checkpoint_id"] != row.checkpoint["id"]
                or task.error
                or state.next != ("HumanInTheLoopMiddleware.after_model",)
                or len(row.pending_writes) != 1
                or row.pending_writes[0][:2] != (task.id, "__interrupt__")
            ):
                return None
            calls = state.values["messages"][-1].tool_calls
            actions = interrupt.value["action_requests"]
            if (
                not calls
                or len(calls) != len(actions)
                or any(
                    not call.get("id") or call["name"] != action["name"] or call["args"] != action["args"]
                    for call, action in zip(calls, actions, strict=True)
                )
            ):
                return None
            if event is not None and (
                event["internal"]["request"] != interrupt.value
                or event["tool_call_ids"] != [call["id"] for call in calls]
            ):
                return None
            return Checkpoint(
                thread_id=location["thread_id"],
                checkpoint_ns=location["checkpoint_ns"],
                checkpoint_id=location["checkpoint_id"],
                graph_version=config_hash(
                    {
                        "langgraph": version("langgraph"),
                        "deepagents": version("deepagents"),
                        "langchain": version("langchain"),
                        "format": row.checkpoint["v"],
                        "nodes": sorted(agent.graph.nodes),
                    }
                ),
                runtime_version=version("octop-harness"),
                interrupt_hash=config_hash(
                    {"task": task.id, "interrupt": interrupt.id, "request": interrupt.value, "calls": calls}
                ),
            )
        except Exception as exc:
            # 读证据失败不能妨碍普通 HITL，也不能把原始图内容带到日志。
            logger.warning(
                "checkpoint unavailable",
                extra={
                    "event": "runtime.checkpoint_unavailable",
                    "context": {
                        "conversation_id": thread_id,
                        "run_id": run_id,
                        "attempt_id": attempt_id,
                        "error_type": type(exc).__name__,
                    },
                },
            )
            return None

    @staticmethod
    def delete_persisted_thread(agent_home: str | Path, conversation_id: str) -> None:
        """Runtime 未加载时直接按 LangGraph 公共 Saver 契约清理 checkpoint。

        真实 Provider 凭据只影响模型调用，不应成为删除历史的前提。工作台仍先检查
        数据库是否存在 checkpoint 表，避免把 memory-only SQLite 误当成 checkpoint。
        """
        system_dir = Path(agent_home).resolve() / ".octop"
        try:
            for filename in ("checkpoints.sqlite", "memory.sqlite"):
                database = system_dir / filename
                if not database.is_file():
                    continue
                with contextlib.closing(sqlite3.connect(database)) as connection:
                    tables = {
                        str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
                    }
                    if "checkpoints" not in tables:
                        continue
                    from langgraph.checkpoint.sqlite import SqliteSaver

                    with connection:
                        SqliteSaver(connection).delete_thread(conversation_id)
        except (OSError, sqlite3.Error) as exc:
            raise WorkbenchError(
                "runtime_checkpoint_delete_failed",
                "删除 Runtime checkpoint 失败，Host 记录保留以便重试",
                409,
            ) from exc

    @staticmethod
    async def delete_loaded_thread(manager, entry, conversation_id: str) -> None:
        """调用 Octop 公共 checkpoint 删除契约，并把不支持/失败归一为 Host 错误。"""
        agent_entry = manager.get_agent(entry.agent_id)
        agent = agent_entry.agent
        delete = getattr(agent, "adelete_thread", None)
        try:
            if callable(delete):
                # 1.0.14 的公共入口负责 checkpoint_activity、文件快照清理和支持性判定。
                await delete(conversation_id)
                return
            checkpointer = getattr(agent, "checkpointer", None)
            fallback = getattr(checkpointer, "adelete_thread", None)
            if not callable(fallback):
                raise NotImplementedError("runtime agent/checkpointer 不支持 adelete_thread")
            async with agent.checkpoint_activity(conversation_id):
                await fallback(conversation_id)
        except NotImplementedError as exc:
            logger.warning(
                "runtime cannot delete checkpoint thread; host row kept",
                extra={
                    "event": "runtime.checkpoint_delete_unsupported",
                    "context": {"run_id": None, "conversation_id": conversation_id, "agent_id": entry.agent_id},
                },
            )
            raise WorkbenchError(
                "runtime_checkpoint_delete_unsupported",
                "Runtime 不支持删除该 Conversation 的 checkpoint，Host 记录未删除",
                409,
            ) from exc
        except WorkbenchError:
            raise
        except Exception as exc:
            logger.warning(
                "runtime checkpoint delete failed; host row kept",
                extra={
                    "event": "runtime.checkpoint_delete_failed",
                    "context": {
                        "conversation_id": conversation_id,
                        "agent_id": entry.agent_id,
                        "error_type": type(exc).__name__,
                    },
                },
            )
            raise WorkbenchError(
                "runtime_checkpoint_delete_failed",
                "删除 Runtime checkpoint 失败，Host 记录保留以便重试",
                409,
            ) from exc
