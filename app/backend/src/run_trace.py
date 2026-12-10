from __future__ import annotations

from typing import Any

from domain.execution import TERMINAL_STATUSES as TERMINAL_RUN_STATUSES


def build_run_trace(run, events: list[Any], invocations: list[Any] | None = None) -> dict[str, Any]:
    """把持久化 RunEvent 归一为稳定的步骤列表；不包含 delta/reasoning。

    Invocation 单独投影为调用事实列表，保留 parent 关系，避免把子调用伪装成
    父 Run 的普通工具步骤。
    """
    steps: list[dict[str, Any]] = []
    tools: dict[str, dict[str, Any]] = {}
    active = run.status not in TERMINAL_RUN_STATUSES

    for event in events:
        payload = event.payload if isinstance(event.payload, dict) else {}
        event_type = str(event.type)
        if event_type in {"tool.started", "tool.completed", "tool.failed"}:
            call_id = str(payload.get("tool_call_id") or f"seq:{event.seq}")
            step = tools.get(call_id)
            if step is None:
                step = {
                    "id": call_id,
                    "seq": int(event.seq),
                    "kind": "tool",
                    "title": str(payload.get("name") or "工具调用"),
                    "status": "running",
                    "started_at": str(event.created_at),
                    "duration_ms": 0,
                }
                tools[call_id] = step
                steps.append(step)
            if event_type == "tool.completed":
                step["status"] = "done"
                step["duration_ms"] = max(0, int(payload.get("duration_ms") or 0))
            elif event_type == "tool.failed":
                step["status"] = "failed"
                step["duration_ms"] = max(0, int(payload.get("duration_ms") or 0))
                error_code = str(payload.get("error_code") or "")
                if error_code:
                    step["detail"] = error_code
        elif event_type == "approval.required":
            steps.append(
                {
                    "id": f"approval:{event.seq}",
                    "seq": int(event.seq),
                    "kind": "approval",
                    "title": str(payload.get("title") or "等待确认"),
                    "status": "waiting" if run.status == "waiting_for_approval" else "done",
                    "started_at": str(event.created_at),
                    "detail": str(payload.get("kind") or "") or None,
                }
            )
        elif event_type == "artifact.available":
            steps.append(
                {
                    "id": f"artifact:{event.seq}",
                    "seq": int(event.seq),
                    "kind": "artifact",
                    "title": str(payload.get("name") or "产物已生成"),
                    "status": "done",
                    "started_at": str(event.created_at),
                    "detail": str(payload.get("relative_path") or "") or None,
                }
            )

    # 终态 Run 中没有 completed 的工具不能继续显示为运行中。
    for step in steps:
        if step["kind"] == "tool" and step["status"] == "running" and not active:
            step["status"] = "failed"
            step["detail"] = step.get("detail") or "tool_incomplete"

    return {
        "run_id": run.id,
        "status": run.status,
        "usage": run.usage,
        "started_at": run.created_at,
        "ended_at": run.updated_at if run.status in TERMINAL_RUN_STATUSES else None,
        "steps": steps,
        "invocations": [
            {
                "id": invocation.id,
                "run_id": invocation.run_id,
                "attempt_id": invocation.attempt_id,
                "parent_invocation_id": invocation.parent_invocation_id,
                "workspace_expert_id": invocation.workspace_expert_id,
                "invocation_thread_id": invocation.invocation_thread_id,
                "status": invocation.status,
                "usage": invocation.usage,
                "error": invocation.error,
                "created_at": invocation.created_at,
                "started_at": invocation.started_at,
                "ended_at": invocation.ended_at,
            }
            for invocation in (invocations or [])
        ],
    }
