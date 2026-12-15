from __future__ import annotations

import shlex
from typing import Any

from domain.execution import TERMINAL_STATUSES as TERMINAL_RUN_STATUSES

_TEST_FAILURE_REASONS = {
    "failed": "test_failed",
    "unknown": "test_unknown",
    "timed_out": "test_timed_out",
    "cancelled": "test_cancelled",
    "output_limit": "test_output_limit",
}


def _as_int(value: Any, default: int = 0) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def _as_bool(value: Any) -> bool:
    return bool(value)


def _as_strings(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _file_entry(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict) or not isinstance(item.get("path"), str):
        return None
    return {
        "path": item["path"],
        "status": str(item.get("status") or "modified"),
        "old_path": item.get("old_path") if isinstance(item.get("old_path"), str) else None,
        "binary": _as_bool(item.get("binary")),
        "oversized": _as_bool(item.get("oversized")),
        "additions": _as_int(item.get("additions")),
        "deletions": _as_int(item.get("deletions")),
    }


def _summary_entry(item: Any) -> dict[str, int]:
    source = item if isinstance(item, dict) else {}
    keys = (
        "files",
        "added",
        "modified",
        "deleted",
        "renamed",
        "type_changed",
        "binary",
        "oversized",
        "additions",
        "deletions",
    )
    return {key: _as_int(source.get(key)) for key in keys}


def _attempts_entry(
    value: Any, artifact_id: str, attempt_id: str, complete: bool, files: list[dict]
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if isinstance(value, list):
        for item in value:
            if not isinstance(item, dict) or not isinstance(item.get("attempt_id"), str):
                continue
            entries.append(
                {
                    "attempt_id": item["attempt_id"],
                    "change_set_id": str(item.get("change_set_id") or ""),
                    "complete": _as_bool(item.get("complete")),
                    "files": [entry for entry in (_file_entry(file) for file in item.get("files") or []) if entry],
                }
            )
    if not entries:
        entries.append({"attempt_id": attempt_id, "change_set_id": artifact_id, "complete": complete, "files": files})
    return entries


def _change_sets(artifacts: list[Any], run: Any) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for artifact in artifacts:
        metadata = getattr(artifact, "change_set_metadata", None)
        if not isinstance(metadata, dict):
            continue
        files = [entry for entry in (_file_entry(item) for item in metadata.get("files") or []) if entry]
        complete = _as_bool(metadata.get("complete"))
        attempt_id = str(getattr(artifact, "attempt_id", None) or metadata.get("attempt_id") or "")
        result.append(
            {
                "artifact_id": str(artifact.id),
                "attempt_id": attempt_id,
                "execution_id": str(getattr(artifact, "execution_id", None) or metadata.get("execution_id") or ""),
                "tool_call_id": str(getattr(artifact, "tool_call_id", None) or metadata.get("tool_call_id") or ""),
                "complete": complete,
                "limitations": _as_strings(metadata.get("limitations")),
                "history_limitations": _as_strings(metadata.get("history_limitations")),
                "files": files,
                "summary": _summary_entry(metadata.get("summary")),
                "patch_sha256": str(metadata.get("patch_sha256") or getattr(artifact, "content_hash", "") or ""),
                "patch_size": _as_int(metadata.get("patch_size"), _as_int(getattr(artifact, "size", 0))),
                "outcome": str(metadata.get("outcome") or run.status),
                "attempts": _attempts_entry(metadata.get("attempts"), str(artifact.id), attempt_id, complete, files),
            }
        )
    return result


def _commands(run: Any, events: list[Any]) -> list[dict[str, Any]]:
    commands: dict[tuple[str, str], dict[str, Any]] = {}
    order: list[tuple[str, str]] = []
    active = run.status not in TERMINAL_RUN_STATUSES
    for event in events:
        event_type = str(event.type)
        if event_type not in {"tool.started", "tool.completed", "tool.failed"}:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        call_id = str(payload.get("tool_call_id") or f"seq:{event.seq}")
        attempt_id = str(getattr(event, "attempt_id", None) or payload.get("attempt_id") or "")
        key = (attempt_id, call_id)
        command = commands.get(key)
        if command is None:
            command = {
                "run_id": run.id,
                "attempt_id": attempt_id,
                "execution_id": str(payload.get("execution_id") or ""),
                "tool_call_id": call_id,
                "command_display": str(payload.get("command_display") or ""),
                "status": "running",
                "exit_code": None,
                "timed_out": False,
                "cancelled": False,
                "unknown_side_effects": False,
                "output_limit_reached": False,
                "duration_ms": None,
                "artifact_ids": [],
                "error_code": None,
            }
            commands[key] = command
            order.append(key)
        if payload.get("command_display"):
            command["command_display"] = str(payload["command_display"])
        command["execution_id"] = str(payload.get("execution_id") or command["execution_id"])
        if event_type in {"tool.completed", "tool.failed"}:
            exit_code = payload.get("exit_code")
            command["exit_code"] = exit_code if isinstance(exit_code, int) and not isinstance(exit_code, bool) else None
            command["timed_out"] = _as_bool(payload.get("timed_out"))
            command["cancelled"] = _as_bool(payload.get("cancelled"))
            command["unknown_side_effects"] = _as_bool(payload.get("unknown_side_effects"))
            command["output_limit_reached"] = _as_bool(payload.get("output_limit_reached"))
            command["duration_ms"] = _as_int(payload.get("duration_ms")) or None
            command["artifact_ids"] = _as_strings(payload.get("artifact_ids"))
            command["error_code"] = str(payload.get("error") or payload.get("error_code") or "") or None
            command["status"] = "completed" if event_type == "tool.completed" and exit_code == 0 else "failed"
    if not active:
        for command in commands.values():
            if command["status"] == "running":
                command["status"] = "unknown"
                command["error_code"] = command["error_code"] or "tool_incomplete"
    return [commands[key] for key in order]


def _strip_wrappers(tokens: list[str]) -> list[str]:
    while tokens and tokens[0] == "mise" and len(tokens) > 1 and tokens[1] == "exec":
        tokens = tokens[2:]
        if tokens and tokens[0] == "--":
            tokens = tokens[1:]
    if len(tokens) > 1 and tokens[0].rsplit("/", 1)[-1] == "uv" and tokens[1] == "run":
        tokens = tokens[2:]
        while tokens and (tokens[0].startswith("-") or tokens[0] == "--"):
            tokens = tokens[1:]
    return tokens


def _is_test_command(command: str) -> bool:
    try:
        tokens = shlex.split(command)
    except ValueError:
        return False
    if any(token in {"&&", "||", ";", "|"} for token in tokens):
        return False
    tokens = _strip_wrappers(tokens)
    if not tokens:
        return False
    name = tokens[0].rsplit("/", 1)[-1]
    if name in {"pytest", "py.test", "vitest"}:
        return True
    if name in {"python", "python3"} and len(tokens) >= 3 and tokens[1] == "-m" and tokens[2] == "pytest":
        return True
    if name in {"pnpm", "npm"}:
        return "test" in tokens[1:3]
    if name == "ruff":
        return len(tokens) > 1 and tokens[1] in {"check", "format"}
    return False


def _command_failure_reason(command: dict[str, Any]) -> str | None:
    if command["status"] == "unknown":
        return "test_unknown"
    if command["timed_out"]:
        return "test_timed_out"
    if command["cancelled"]:
        return "test_cancelled"
    if command["unknown_side_effects"]:
        return "test_unknown"
    if command["output_limit_reached"]:
        return "test_output_limit"
    if command["status"] != "completed" or command["exit_code"] != 0:
        return "test_failed"
    return None


def _report(commands: list[dict[str, Any]], change_sets: list[dict[str, Any]]) -> dict[str, Any]:
    changed_files: list[dict[str, Any]] = []
    by_path: dict[str, int] = {}
    for change_set in change_sets:
        for file in change_set["files"]:
            index = by_path.get(file["path"])
            if index is None:
                by_path[file["path"]] = len(changed_files)
                changed_files.append(file)
            else:
                changed_files[index] = file
    if not change_sets:
        blocking = "change_set_missing"
    elif any(not item["complete"] for item in change_sets):
        blocking = "change_set_incomplete"
    elif any(item["history_limitations"] for item in change_sets):
        blocking = "history_incomplete"
    else:
        blocking = None

    limitations: list[str] = []
    for change_set in change_sets:
        limitations.extend(change_set["limitations"])
        limitations.extend(change_set["history_limitations"])
    if blocking:
        limitations.append(blocking)

    verified: list[dict[str, Any]] = []
    unverified: list[dict[str, Any]] = []
    recognized = 0
    for command in commands:
        if not command["command_display"]:
            continue
        if not _is_test_command(command["command_display"]):
            unverified.append({"reason": "non_test_command", "command": command})
            continue
        recognized += 1
        reason = _command_failure_reason(command)
        if reason is None and blocking:
            reason = blocking
        if reason is None:
            verified.append(
                {
                    "tool_call_id": command["tool_call_id"],
                    "command_display": command["command_display"],
                    "exit_code": command["exit_code"],
                }
            )
        else:
            unverified.append({"reason": reason, "command": command})
    if recognized == 0:
        limitations.append("no_test_evidence")
        unverified.append({"reason": "no_test_evidence", "command": None})
    limitations = list(dict.fromkeys(limitations))
    status = "verified" if verified and blocking is None else "unverified"
    return {
        "status": status,
        "changed_files": changed_files,
        "verified_tests": verified,
        "unverified": unverified,
        "limitations": limitations,
    }


def build_run_trace(
    run,
    events: list[Any],
    invocations: list[Any] | None = None,
    change_set_artifacts: list[Any] | None = None,
) -> dict[str, Any]:
    """把持久化 RunEvent 与 ChangeSet Artifact 归一为稳定运行轨迹与编码报告。

    命令只使用持久化中的 command_display 与退出事实；不重新执行、不猜测退出码，
    也不暴露原始输出、临时 tree OID 或 patch 正文。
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

    for step in steps:
        if step["kind"] == "tool" and step["status"] == "running" and not active:
            step["status"] = "failed"
            step["detail"] = step.get("detail") or "tool_incomplete"

    commands = _commands(run, events)
    change_sets = _change_sets(change_set_artifacts or [], run)
    return {
        "run_id": run.id,
        "status": run.status,
        "usage": run.usage,
        "started_at": run.created_at,
        "ended_at": run.updated_at if run.status in TERMINAL_RUN_STATUSES else None,
        "steps": steps,
        "commands": commands,
        "change_sets": change_sets,
        "report": _report(commands, change_sets),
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
