from __future__ import annotations

import json
import time
from typing import Any

from approval_actions import (
    QUESTION_TOOL,
    public_tool_content_summary,
    public_tool_parameters,
    public_tool_paths,
    public_tool_result_summary,
)
from domain.policy import HITL_TOOL_NAMES

_USAGE_KEYS = (
    "input_tokens",
    "uncached_input_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "output_tokens",
    "reasoning_tokens",
    "total_tokens",
)


def project_attempt_id(event: dict[str, Any], attempt_id: str | None) -> dict[str, Any]:
    """只透传调用方显式提供的 Attempt 关联，不从 run/expert 推导。"""
    if not attempt_id:
        return event
    return {**event, "attempt_id": attempt_id}


def _message_value(message, key: str, default=None):
    if isinstance(message, dict):
        return message.get(key, default)
    return getattr(message, key, default)


class UsageEventProjector:
    """把真实 Octop usage chunk 归一为可持久化桶，并按 call_id 去重。"""

    def __init__(self) -> None:
        self._seen: set[str] = set()

    def add(self, event: dict[str, Any]) -> dict[str, Any] | None:
        raw = event.get("usage")
        if not isinstance(raw, dict):
            return None
        normalized: dict[str, int] = {}
        for key in _USAGE_KEYS:
            value = raw.get(key)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                continue
            normalized[key] = value
        if not normalized:
            return None
        call_id = event.get("call_id")
        if isinstance(call_id, str) and call_id:
            if call_id in self._seen:
                return None
            self._seen.add(call_id)
            normalized["call_id"] = call_id
        model = event.get("model")
        if isinstance(model, str) and model:
            normalized["model"] = model
        return normalized


def tool_started_payload(tool: str, call_id: str, args: dict, index: int = 0) -> dict:
    """普通工具投影与文件 handler 放行复用同一脱敏事件格式。"""
    return {
        "tool_call_id": call_id,
        "name": tool,
        "index": index,
        "status": "started",
        "arguments": public_tool_parameters(args),
        "paths": public_tool_paths(args),
        "content_summary": public_tool_content_summary(args),
        "duration_ms": 0,
    }


class ToolEventProjector:
    """按 call id/index 聚合分片参数，并在真实 tool_result 后结算。"""

    def __init__(self) -> None:
        self._pending: list[dict[str, Any]] = []
        self._settled: set[str] = set()

    @staticmethod
    def _parse_arguments(raw: str) -> tuple[dict[str, Any] | None, bool]:
        text = raw.strip()
        if not text:
            return {}, True
        try:
            value = json.loads(text)
        except json.JSONDecodeError:
            return None, False
        return (value, True) if isinstance(value, dict) else (None, False)

    def _find(self, call_id: str, index: int | None, name: str, *, fallback: bool = False) -> dict[str, Any] | None:
        if call_id:
            for item in self._pending:
                if item["id"] == call_id:
                    return item
        if index is not None:
            for item in self._pending:
                if item["index"] == index and (not call_id or not item["id"]):
                    return item
        if name:
            for item in self._pending:
                if item["name"] == name:
                    return item
        return self._pending[0] if fallback and self._pending else None

    def _started_event(self, item: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
        call_id = item["id"] or f"index:{item['index']}"
        payload = tool_started_payload(item["name"] or "tool", call_id, args, item["index"])
        return {"type": "tool.started", "payload": payload}

    def _failed_event(
        self,
        item: dict[str, Any],
        error_code: str,
        *,
        result: Any = None,
        args: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload = {
            "tool_call_id": item["id"] or f"index:{item['index']}",
            "name": item["name"] or "tool",
            "index": item["index"],
            "status": "failed",
            "arguments": public_tool_parameters(args or {}),
            "paths": public_tool_paths(args or {}),
            "content_summary": public_tool_content_summary(args or {}),
            "result_summary": public_tool_result_summary(result),
            "duration_ms": max(0, int((time.monotonic() - item["started_at"]) * 1000)),
            "error_code": error_code,
        }
        return {"type": "tool.failed", "payload": payload}

    def feed_chunk(self, chunk: dict[str, Any]) -> list[dict[str, Any]]:
        call_id = str(chunk.get("id") or "")
        index_raw = chunk.get("index", 0)
        index = index_raw if isinstance(index_raw, int) else 0
        name = str(chunk.get("name") or "")
        item = self._find(call_id, index, "")
        created = item is None
        if created:
            item = {
                "id": call_id,
                "index": index,
                "name": name,
                "args": "",
                "started_at": time.monotonic(),
                "started": False,
            }
            self._pending.append(item)
        if call_id and not item["id"]:
            item["id"] = call_id
        if name and not item["name"]:
            item["name"] = name
        item["args"] += str(chunk.get("args") or "")
        events: list[dict[str, Any]] = []
        # Shell 和文件写只由 Host 在提交放行记录时发布启动事件。
        # 问题的参数到齐时仍在等待回答。提前发布会让重启误判为未结算调用。
        if (
            not item["started"]
            and item["name"]
            and item["name"] not in ("shell", QUESTION_TOOL)
            and item["name"] not in HITL_TOOL_NAMES
        ):
            args, valid = self._parse_arguments(item["args"])
            if valid:
                item["started"] = True
                events.append(self._started_event(item, args or {}))
        return events

    def approval_call_id(self, request: dict) -> str | None:
        """Octop 中断可能省略调用 ID。只关联参数完全一致的唯一待执行调用。"""
        matches = [
            item["id"]
            for item in self._pending
            if item["id"]
            and item["name"] == request.get("name")
            and self._parse_arguments(item["args"]) == (request.get("args"), True)
        ]
        return matches[0] if len(matches) == 1 else None

    def finish_result(self, messages: list[Any]) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for message in messages:
            call_id = str(_message_value(message, "tool_call_id", "") or "")
            name = str(_message_value(message, "name", "") or "")
            if call_id and call_id in self._settled:
                continue
            item = self._find(call_id, None, name, fallback=True)
            if item is None:
                item = {
                    "id": call_id,
                    "index": 0,
                    "name": name,
                    "args": "",
                    "started_at": time.monotonic(),
                    "started": False,
                }
                self._pending.append(item)
            status = str(_message_value(message, "status", "success") or "success")
            shell = (item["name"] or name) == "shell"
            # 审批拒绝或参数失败仍须交给 RunLoop 结算，但不能补造放行事件。
            if shell and status not in {"error", "failed"}:
                self._pending.remove(item)
                if call_id:
                    self._settled.add(call_id)
                continue
            args, valid = self._parse_arguments(item["args"])
            if not valid:
                events.append(self._failed_event(item, "tool_arguments_invalid"))
                if item["id"]:
                    self._settled.add(item["id"])
                self._pending.remove(item)
                continue
            if not item["started"] and not shell and item["name"] not in HITL_TOOL_NAMES:
                item["started"] = True
                events.append(self._started_event(item, args or {}))
            content = _message_value(message, "content", "")
            if status in {"error", "failed"}:
                events.append(self._failed_event(item, "tool_error", result=content, args=args))
            else:
                payload = {
                    "tool_call_id": item["id"] or f"index:{item['index']}",
                    "name": item["name"] or "tool",
                    "index": item["index"],
                    "status": "completed",
                    "arguments": public_tool_parameters(args or {}),
                    "paths": public_tool_paths(args or {}),
                    "content_summary": public_tool_content_summary(args or {}),
                    "result_summary": public_tool_result_summary(content),
                    "duration_ms": max(0, int((time.monotonic() - item["started_at"]) * 1000)),
                }
                events.append({"type": "tool.completed", "payload": payload})
            if item["id"]:
                self._settled.add(item["id"])
            self._pending.remove(item)
        return events

    def close(self) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for item in list(self._pending):
            if item["name"] != "shell":
                events.append(self._failed_event(item, "tool_incomplete"))
        self._pending.clear()
        return events
