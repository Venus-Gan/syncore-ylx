from __future__ import annotations

import contextlib
import logging
import sqlite3
from pathlib import Path

from errors import WorkbenchError

logger = logging.getLogger("syncore.workbench.runtime")


class CheckpointStore:
    """删除 Octop/LangGraph checkpoint；不读取 Host records。"""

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
