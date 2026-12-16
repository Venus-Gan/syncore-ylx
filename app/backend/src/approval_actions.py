"""G2a 审批动作规范化、脱敏与 HITL resume 适配。

安全策略与快照事实源已移到 domain.policy；本模块只保留审批 DTO 适配，并
为旧调用方 re-export 策略常量与 adapter。
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from domain.policy import (  # noqa: F401 - 兼容旧调用方 re-export
    ALLOWED_TOOL_NAMES,
    DISABLED_TOOL_NAMES,
    HITL_TOOL_NAMES,
    SENSITIVE_PATH_PATTERNS,
    security_snapshot,
)
from domain.side_effect import file_arguments_hash
from security_policy import security_policy  # noqa: F401 - 兼容旧调用方 re-export

QUESTION_TOOL = "ask_user_question"
APPROVAL_TTL = timedelta(minutes=15)
MAX_PUBLIC_VALUE_CHARS = 500
MAX_CONTENT_SUMMARY_CHARS = 4000

_SECRET_KEY = re.compile(
    r"(?i)(?:^|[_-])(api[_-]?key|authorization|auth|token|secret|password|passwd|credential|cookie|session)(?:$|[_-])"
)
_SECRET_TEXT = (
    (re.compile(r"sk-[A-Za-z0-9_-]{4,}"), "[redacted]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+"), r"\1[redacted]"),
    (
        re.compile(r"(?i)((?:api[_-]?key|authorization|token|secret|password)\s*[:=]\s*)[^\s,;]+"),
        r"\1[redacted]",
    ),
)
_RISK_TOOLS = {
    "write_file": ("high", ["workspace_write"]),
    "edit_file": ("high", ["workspace_write"]),
    "delete": ("high", ["destructive_write"]),
    "ask_user_question": ("low", ["human_decision"]),
}


def _scrub_text(value: str) -> str:
    result = value
    for pattern, replacement in _SECRET_TEXT:
        result = pattern.sub(replacement, result)
    return result


def _scrub_value(value: Any, key: str | None = None) -> Any:
    if key is not None and _SECRET_KEY.search(key):
        return "[redacted]"
    if isinstance(value, dict):
        return {str(k): _scrub_value(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub_value(item) for item in value[:32]]
    if isinstance(value, str):
        text = _scrub_text(value)
        return text if len(text) <= MAX_PUBLIC_VALUE_CHARS else text[:MAX_PUBLIC_VALUE_CHARS] + "…"
    return value


def _content_summary(args: dict[str, Any]) -> dict[str, int] | None:
    total = 0
    for key in ("content", "new_string"):
        value = args.get(key)
        if isinstance(value, str):
            total += len(value)
    return {"chars": min(total, MAX_CONTENT_SUMMARY_CHARS)} if total else None


def _redacted_parameters(args: dict[str, Any]) -> dict[str, Any]:
    value = _scrub_value(args)
    if isinstance(value, dict):
        value.pop("content", None)
        value.pop("new_string", None)
        return value
    return {}


def _paths(args: dict[str, Any]) -> list[str]:
    found: list[str] = []
    for key in ("file_path", "path", "directory", "cwd"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            found.append(_scrub_text(value.strip())[:MAX_PUBLIC_VALUE_CHARS])
    return found[:8]


def _risk(tool_name: str) -> dict[str, Any]:
    level, reasons = _RISK_TOOLS.get(tool_name, ("medium", ["tool_execution"]))
    return {"level": level, "reasons": reasons}


def public_tool_parameters(args: dict[str, Any]) -> dict[str, Any]:
    """工具事件的参数摘要：保留安全结构，移除正文类字段。"""
    value = _redacted_parameters(args)
    for key in ("content", "new_string", "old_string", "new_text"):
        value.pop(key, None)
    return value


def public_tool_paths(args: dict[str, Any]) -> list[str]:
    return _paths(args)


def public_tool_content_summary(args: dict[str, Any]) -> dict[str, int] | None:
    return _content_summary(args)


def public_tool_result_summary(value: Any) -> dict[str, Any]:
    """结果只保留长度与脱敏预览，禁止原始内容进入 SSE/DB。"""
    if value is None:
        text = ""
    elif isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError):
            text = str(value)
    text = _scrub_text(text)
    return {
        "chars": len(text),
        "preview": text[:MAX_PUBLIC_VALUE_CHARS],
        "truncated": len(text) > MAX_PUBLIC_VALUE_CHARS,
    }


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _stable_id(payload: dict[str, Any]) -> str:
    return "hitl-" + hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()[:24]


def normalize_hitl_event(event: dict[str, Any], fallback_id: str = "") -> dict[str, Any]:
    """解析 Octop hitl_required 的 request/action_requests 结构。

    内部保留完整动作供恢复与哈希；公共字段只返回脱敏工具名、参数、路径、
    内容摘要和风险。调用方不得把 internal 写入 DTO、SSE 或日志。
    """
    source = event.get("internal") if isinstance(event.get("internal"), dict) else event
    request = source.get("request") if isinstance(source.get("request"), dict) else source
    action_requests = request.get("action_requests")
    if not isinstance(action_requests, list) or not action_requests:
        action_requests = [request]
    primary = action_requests[0] if isinstance(action_requests[0], dict) else {}
    args_raw = primary.get("args") or primary.get("arguments") or request.get("args") or {}
    args = args_raw if isinstance(args_raw, dict) else {"value": _scrub_value(args_raw)}
    tool_name = str(primary.get("name") or primary.get("action") or request.get("action") or "tool_call")
    review_configs = request.get("review_configs")
    allowed: list[str] = []
    if isinstance(review_configs, list):
        for config in review_configs:
            if not isinstance(config, dict):
                continue
            name = config.get("action_name") or config.get("name")
            if name and str(name) != tool_name:
                continue
            values = config.get("allowed_decisions")
            if isinstance(values, list):
                allowed = [str(item) for item in values if str(item) in {"approve", "edit", "reject", "respond"}]
                break
    if not allowed:
        allowed = ["respond"] if tool_name == QUESTION_TOOL else ["approve", "reject"]

    identity_payload = {
        "tool_name": tool_name,
        "parameters": args,
        "action_requests": action_requests,
        "request_id": request.get("id") or primary.get("id") or primary.get("tool_call_id"),
    }
    approval_id = str(
        request.get("id")
        or primary.get("id")
        or primary.get("tool_call_id")
        or event.get("approval_id")
        or _stable_id(identity_payload)
        or fallback_id
    )
    kind = "question" if tool_name == QUESTION_TOOL or allowed == ["respond"] else "approval"
    title = _scrub_text(
        str(event.get("title") or ("Agent 需要你的回答" if kind == "question" else f"允许执行 {tool_name}？"))
    )[:MAX_PUBLIC_VALUE_CHARS]
    # Octop 的 action description 可能内嵌完整 Args；公共文案不能信任该字段。
    description = "请回答问题后继续。" if kind == "question" else "请审查脱敏参数、路径和风险后决定是否继续。"
    risk = _risk(tool_name)
    public_parameters = _redacted_parameters(args)
    paths = _paths(args)
    content_summary = _content_summary(args)
    public = {
        "approval_id": approval_id,
        "kind": kind,
        "tool_name": tool_name,
        "action": tool_name,
        "title": title,
        "description": description,
        "parameters": public_parameters,
        "paths": paths,
        "content_summary": content_summary,
        "risk": risk,
        "allowed_decisions": allowed,
    }
    # Host DB 只保留可审计、可重算的脱敏快照。原始 request 与正文由 Octop
    # checkpoint 持有，不能复制到 Approval 表。
    action_payload = {
        "tool_name": tool_name,
        "parameters": public_parameters,
        "paths": paths,
        "content_summary": content_summary,
        "risk": risk,
        "action_request_count": len(action_requests),
    }
    # 一次 HITL 可以放行多个动作，哈希绑定每个文件工具及其原调用身份。
    projected = event.get("tool_call_ids") or []
    file_calls = []
    for index, action in enumerate(action_requests):
        if not isinstance(action, dict):
            continue
        name = action.get("name") or action.get("action") or (tool_name if index == 0 else None)
        if name not in HITL_TOOL_NAMES:
            continue
        call_id = action.get("tool_call_id") or action.get("id")
        if not call_id and index < len(projected):
            call_id = projected[index]
        if not call_id and len(action_requests) == 1:
            call_id = event.get("tool_call_id") or approval_id
        call_args = action.get("args") or action.get("arguments") or {}
        file_calls.append(
            {"tool": name, "tool_call_id": str(call_id or ""), "arguments_hash": file_arguments_hash(call_args)}
        )
    if file_calls:
        action_payload["file_calls"] = file_calls
    return {
        **public,
        "public": public,
        "internal": {
            "interrupt_id": approval_id,
            "request": request,
            "event_type": "hitl_required",
        },
        "action_payload": action_payload,
    }


def hash_action(
    run_id: str,
    interrupt_id: str,
    action_payload: dict[str, Any],
    config_hash: str,
    runtime_revision: int,
) -> str:
    payload = {
        "run_id": run_id,
        "interrupt_id": interrupt_id,
        "action": action_payload,
        "config_hash": config_hash,
        "runtime_revision": int(runtime_revision),
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def public_approval(record) -> dict[str, Any]:
    """从持久脱敏快照生成公共 DTO；旧记录没有快照时退化为动作名。"""
    stored = record.action_payload if isinstance(record.action_payload, dict) else {}
    parameters = stored.get("parameters") if isinstance(stored.get("parameters"), dict) else {}
    tool_name = str(stored.get("tool_name") or record.action or "tool_call")
    paths = stored.get("paths") if isinstance(stored.get("paths"), list) else []
    content_summary = stored.get("content_summary") if isinstance(stored.get("content_summary"), dict) else None
    risk = stored.get("risk") if isinstance(stored.get("risk"), dict) else record.risk
    public = {
        "approval_id": record.interrupt_id,
        "attempt_id": getattr(record, "__dict__", {}).get("attempt_id"),
        "kind": record.kind,
        "tool_name": tool_name,
        "action": record.action,
        "title": record.title,
        "description": record.description,
        "parameters": _redacted_parameters(parameters),
        "paths": [str(item) for item in paths][:8],
        "content_summary": content_summary,
        "risk": risk,
        "allowed_decisions": list(record.allowed_decisions or []),
        "action_hash": record.action_hash,
        "expires_at": record.expires_at,
    }
    if isinstance(record.response, dict) and record.response.get("answer_chars") is not None:
        public["answer_chars"] = record.response["answer_chars"]
    return public


def resume_decision_value(value: Any) -> dict[str, Any]:
    """兼容旧字符串 resume_decision 与新的结构化恢复载荷。"""
    if isinstance(value, str):
        return {"decision": value, "answer": None, "action_requests": 1}
    if isinstance(value, dict):
        return {
            "decision": str(value.get("decision") or "reject"),
            "answer": value.get("answer"),
            "action_requests": max(1, int(value.get("action_requests") or 1)),
        }
    return {
        "decision": str(getattr(value, "decision", "reject")),
        "answer": getattr(value, "answer", None),
        "action_requests": max(1, int(getattr(value, "action_requests", 1) or 1)),
    }


def build_resume_decisions(value: Any) -> list[dict[str, Any]]:
    resume = resume_decision_value(value)
    decision = resume["decision"]
    if decision == "respond":
        answer = resume["answer"]
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError("respond 决策必须包含非空 answer")
        return [{"type": "respond", "message": answer}]
    if decision not in {"approve", "reject"}:
        raise ValueError(f"不支持的恢复决策: {decision}")
    return [{"type": decision} for _ in range(resume["action_requests"])]


def approval_expiry(now: datetime | None = None) -> str:
    return ((now or datetime.now(UTC)) + APPROVAL_TTL).isoformat()
