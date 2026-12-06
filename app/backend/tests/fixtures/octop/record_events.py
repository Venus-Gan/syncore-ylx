#!/usr/bin/env python
"""Record Octop 1.0.14 LangGraph protocol events with a local synthetic graph.

This script does not use the network or credentials. It drives the installed
octop-harness protocol implementation and a local LangGraph graph, then stores
the projected events verbatim. The graph is intentionally synthetic; it exists
only to make every event surface deterministic and reproducible.
"""

from __future__ import annotations

import asyncio
import json
import platform
import re
from pathlib import Path
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage, message_to_dict
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import RunnableConfig
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.types import interrupt
from octop_harness import __version__
from octop_harness.protocols.langgraph import LangGraphProtocol

OUT = Path(__file__).with_name("events.jsonl")
GENERATED_ID = re.compile(r"^(?:lc_run--)?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def jsonable(value: Any) -> Any:
    """Normalize LangChain objects so the recorded fixture stays plain JSON."""
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        result = {str(key): jsonable(item) for key, item in value.items()}
        if isinstance(result.get("id"), str) and GENERATED_ID.match(result["id"]):
            result["id"] = "fixture-message-id"
        if isinstance(result.get("call_id"), str) and GENERATED_ID.match(result["call_id"]):
            result["call_id"] = "fixture-call"
        return result
    if isinstance(value, (list, tuple)):
        return [jsonable(item) for item in value]
    if isinstance(value, (AIMessage, AIMessageChunk, ToolMessage, HumanMessage)):
        return jsonable(message_to_dict(value))
    return repr(value)


class FixtureModel(BaseChatModel):
    """Small streaming model that emits the protocol's chunk shapes."""

    @property
    def _llm_type(self) -> str:
        return "octop-fixture-model"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(
                        content="fixture response",
                        usage_metadata={"input_tokens": 7, "output_tokens": 4, "total_tokens": 11},
                        response_metadata={"model_name": "fixture-model"},
                    )
                )
            ]
        )

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        chunks = [
            AIMessageChunk(content="", additional_kwargs={"reasoning_content": "fixture reasoning"}),
            AIMessageChunk(content="fixture "),
            AIMessageChunk(
                content="",
                tool_call_chunks=[
                    {
                        "name": "write_file",
                        "args": '{"path":"fixture.txt"}',
                        "id": "call-fixture",
                        "index": 0,
                    }
                ],
            ),
            AIMessageChunk(content="response"),
            AIMessageChunk(
                content="",
                usage_metadata={"input_tokens": 7, "output_tokens": 4, "total_tokens": 11},
                response_metadata={"model_name": "fixture-model"},
            ),
        ]
        for chunk in chunks:
            generation = ChatGenerationChunk(message=chunk)
            if run_manager is not None:
                run_manager.on_llm_new_token(chunk.content or "", chunk=generation)
            yield generation


def model_node(state: MessagesState, config: RunnableConfig) -> dict[str, Any]:
    response = FixtureModel().invoke(state["messages"], config=config)
    return {"messages": [response]}


def tool_node(state: MessagesState) -> dict[str, Any]:
    return {
        "messages": [
            ToolMessage(
                content='{"ok":true}',
                tool_call_id="call-fixture",
                name="write_file",
            )
        ]
    }


def custom_node(state: MessagesState) -> dict[str, Any]:
    writer = get_stream_writer()
    writer({"phase": "fixture-custom", "safe": True})
    return {}


def interrupt_node(state: MessagesState) -> dict[str, Any]:
    interrupt(
        {
            "id": "fixture-hitl",
            "action": "write_file",
            "args": {"path": "fixture.txt"},
            "reason": "fixture approval",
        }
    )
    return {}


def error_node(state: MessagesState) -> dict[str, Any]:
    raise ValueError("fixture exception")


def graph_for(scenario: str):
    graph = StateGraph(MessagesState)
    graph.add_node("model", model_node)
    graph.add_edge(START, "model")
    if scenario == "model_tool_custom_usage":
        graph.add_node("tool", tool_node)
        graph.add_node("custom", custom_node)
        graph.add_edge("model", "tool")
        graph.add_edge("tool", "custom")
        graph.add_edge("custom", END)
    elif scenario == "hitl":
        graph.add_node("interrupt", interrupt_node)
        graph.add_edge("model", "interrupt")
        graph.add_edge("interrupt", END)
    elif scenario == "exception":
        graph.add_node("error", error_node)
        graph.add_edge("model", "error")
        graph.add_edge("error", END)
    else:
        raise ValueError(scenario)
    return graph.compile()


async def record(scenario: str) -> list[dict[str, Any]]:
    protocol = LangGraphProtocol(graph=graph_for(scenario))
    records: list[dict[str, Any]] = []
    try:
        async for event in protocol.stream(
            [HumanMessage(content="fixture input")],
            {"configurable": {"thread_id": f"fixture-{scenario}"}},
        ):
            records.append({"kind": "event", "scenario": scenario, "event": jsonable(event)})
    except Exception as exc:  # noqa: BLE001 - the exception is the recorded evidence
        records.append(
            {
                "kind": "exception",
                "scenario": scenario,
                "exception_type": type(exc).__name__,
                "message": str(exc),
            }
        )
    return records


async def main() -> None:
    records: list[dict[str, Any]] = []
    for scenario in ("model_tool_custom_usage", "hitl", "exception"):
        records.extend(await record(scenario))

    OUT.write_text(
        "".join(
            json.dumps(
                {
                    "octop_version": __version__,
                    "python": platform.python_version(),
                    **record,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
            + "\n"
            for record in records
        ),
        encoding="utf-8",
    )
    print(f"wrote {len(records)} records to {OUT.name}")


if __name__ == "__main__":
    asyncio.run(main())
