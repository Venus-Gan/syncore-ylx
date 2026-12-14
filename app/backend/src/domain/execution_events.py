"""Host 执行事件的写入约束；与 workbench/run-event.schema.json 同步。"""

from __future__ import annotations

import re

from domain.execution import ProcessIdentity

OUTPUT_EVENTS = frozenset({"execution.stdout", "execution.stderr"})
_EXIT_FLAGS = {"timed_out", "cancelled", "unknown_side_effects", "output_truncated", "output_limit_reached"}


def check_execution_ids(*ids: str) -> None:
    if not all(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", value) for value in ids):
        raise ValueError("无效的执行关联 ID")


def check_execution_event(kind: str, payload: dict, attempt_id: str, *, durable: bool) -> None:
    """在序号事务内检查封闭载荷；禁止直接 append 绕过 live-only 约束。"""
    check_execution_ids(attempt_id, payload.get("execution_id"), payload.get("tool_call_id"))
    if payload.get("attempt_id", attempt_id) != attempt_id or durable == (kind in OUTPUT_EVENTS):
        raise ValueError("执行事件 Attempt 或持久化类别不匹配")
    keys = payload.keys() - {"attempt_id", "execution_id", "tool_call_id"}
    if kind in OUTPUT_EVENTS and keys == {"sequence", "data"}:
        seq, data = payload["sequence"], payload["data"]
        if type(seq) is int and seq > 0 and isinstance(data, str) and 0 < len(data) <= 65536:
            return
    elif kind == "execution.started" and keys == {"identity"}:
        identity = payload["identity"]
        if identity is None:
            return
        if isinstance(identity, dict) and identity.keys() == {
            "pid",
            "pgid",
            "start_ticks",
            "boot_id",
            "pidfd_available",
        }:
            if identity["boot_id"] is not None:
                check_execution_ids(identity["boot_id"])
            ProcessIdentity(execution_id=payload["execution_id"], **identity)
            return
    elif kind == "execution.exited" and keys == _EXIT_FLAGS | {"exit_code", "duration_ms", "artifact_ids"}:
        code, duration, ids = payload["exit_code"], payload["duration_ms"], payload["artifact_ids"]
        if (
            all(type(payload[key]) is bool for key in _EXIT_FLAGS)
            and (code is None or type(code) is int)
            and type(duration) is int
            and duration >= 0
            and not (payload["timed_out"] and payload["cancelled"])
            and not ((payload["timed_out"] or payload["cancelled"]) and code is not None)
            and (not payload["output_limit_reached"] or payload["cancelled"])
            and isinstance(ids, list)
            and len(ids) <= 2
            and all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) for value in ids)
            and len(set(ids)) == len(ids)
        ):
            return
    raise ValueError("无效的执行事件")
