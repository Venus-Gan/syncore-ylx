from __future__ import annotations

import json
import logging
import math
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from config import Settings

SERVICE = "workbench"
SERVICE_VERSION = "0.1.0"
ENVIRONMENT = "local"
LOG_FILE_NAME = "workbench.jsonl"
MAX_BYTES = 10 * 1024 * 1024
BACKUP_COUNT = 5
_HANDLER_NAME = "syncore_json_file"

_request_id: ContextVar[str | None] = ContextVar("syncore_request_id", default=None)
_operation_id: ContextVar[str | None] = ContextVar("syncore_operation_id", default=None)
_trace_id: ContextVar[str | None] = ContextVar("syncore_trace_id", default=None)
_run_id: ContextVar[str | None] = ContextVar("syncore_run_id", default=None)
_attempt_id: ContextVar[str | None] = ContextVar("syncore_attempt_id", default=None)
_invocation_id: ContextVar[str | None] = ContextVar("syncore_invocation_id", default=None)
_conversation_id: ContextVar[str | None] = ContextVar("syncore_conversation_id", default=None)
_SENSITIVE = re.compile(r"(?i)(password|token|secret|credential|api[_-]?key|authorization|cookie)")

_PRIVATE_VALUE = re.compile(
    r"(?i)\b(?:bearer\s+|basic\s+|sk-)|(?:password|token|secret|credential|api[_-]?key|authorization|cookie)[\s\"']*[:=]"
)
_CONTEXT_COUNTS = {
    "copied_count",
    "exit_code",
    "index",
    "result_chars",
    "runtime_revision",
    "status",
    "target_count",
    "task_chars",
}
_CONTEXT_FLAGS = {"resume", "unknown_side_effects"}
_CONTEXT_LABELS = {
    "agent_id",
    "approval_id",
    "attempt_id",
    "bind_host",
    "code",
    "config_hash",
    "conversation_id",
    "decision",
    "error_code",
    "error_type",
    "execution_id",
    "invocation_id",
    "kind",
    "method",
    "model",
    "parent_invocation_id",
    "policy_hash",
    "provider",
    "provider_id",
    "reason",
    "revision",
    "run_id",
    "runtime_id",
    "status",
    "target",
    "tool_call_id",
    "workspace_expert_id",
    "workspace_id",
}

_LEVELS = {
    logging.DEBUG: "DEBUG",
    logging.INFO: "INFO",
    logging.WARNING: "WARN",
    logging.ERROR: "ERROR",
    logging.CRITICAL: "FATAL",
}


def _correlation_id(field: str, value: object) -> str | None:
    if not isinstance(value, str):
        return None
    if field == "request_id":
        return value if re.fullmatch(r"req_[0-9a-f]{32}", value) else None
    if field == "trace_id":
        return value if re.fullmatch(r"[0-9a-f]{32}", value) and int(value, 16) else None
    if field != "operation_id":
        return value if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}", value) else None
    if re.fullmatch(r"op_[0-9a-f]{32}", value):
        return value
    # Web 使用 UUID 作为幂等键。仅转换日志表示，其他旧业务键不写入日志。
    if re.fullmatch(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}", value):
        return "op_" + value.replace("-", "").lower()
    return None


def http_correlation_ids(headers) -> tuple[str | None, str | None, str | None]:
    request_id = headers.get("x-request-id", "")
    operation_id = headers.get("x-operation-id", "")
    trace_id = headers.get("x-trace-id", "")
    parent = re.fullmatch(r"00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}", headers.get("traceparent", ""))
    if parent and int(parent[1], 16) and int(parent[2], 16):
        trace_id = parent[1]
    return (
        _correlation_id("request_id", request_id),
        operation_id if re.fullmatch(r"op_[0-9a-f]{32}", operation_id) else None,
        _correlation_id("trace_id", trace_id),
    )


def http_log_path(scope: dict) -> str:
    # Desktop 验收关联具体 Run 路径。其他动态输入只记录路由模板，静态资源省略文件名。
    path = scope["path"]
    route = getattr(scope.get("route"), "path", None)
    if not route:
        return "/" if path == "/" else "<unmatched>"
    if any(not re.fullmatch(r"[0-9a-f]{32}", str(value)) for value in scope.get("path_params", {}).values()):
        return route
    return path


def _utc_timestamp(created: float) -> str:
    return datetime.fromtimestamp(created, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _safe_context(context: dict, *, http: bool = False) -> dict:
    result = {}
    for key, value in context.items():
        if not isinstance(key, str) or _SENSITIVE.search(key):
            continue
        # 只接收顶层元数据。正文容器内即使有同名标签，也不能作为日志字段提取。
        if (key in _CONTEXT_COUNTS and type(value) is int) or (key in _CONTEXT_FLAGS and isinstance(value, bool)):
            result[key] = value
        elif value is None and (key in _CONTEXT_LABELS or key == "exit_code"):
            result[key] = None
        elif isinstance(value, str) and not _PRIVATE_VALUE.search(value):
            label = key in _CONTEXT_LABELS and re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", value)
            if label or (http and key == "path"):
                result[key] = value
    return result


def _clean_event(value: str) -> str:
    if len(value) > 128:
        return "workbench.log"
    cleaned = re.sub(r"[^a-z0-9_.]", "_", value.lower())
    return cleaned if re.fullmatch(r"[a-z][a-z0-9_]*(\.[a-z0-9_]+)*", cleaned) else "workbench.log"


class JsonFormatter(logging.Formatter):
    """Serialize application logs to the repository log envelope."""

    def format(self, record: logging.LogRecord) -> str:
        event = _clean_event(str(getattr(record, "event", "workbench.log")))
        # 第三方自由文本可能包含完整的请求和回复，保留结构化事件及关联信息。
        runtime = record.name == "octop_harness" or record.name.startswith("octop_harness.")
        message = event if runtime else record.getMessage()
        payload: dict[str, Any] = {
            "schema_version": 1,
            "timestamp": _utc_timestamp(record.created),
            "level": _LEVELS.get(record.levelno, "INFO"),
            "environment": ENVIRONMENT,
            "service": SERVICE,
            "service_version": SERVICE_VERSION,
            "event": event,
            "message": event if _PRIVATE_VALUE.search(message) else (message or "-")[:2000],
        }
        for field, variable in (
            ("request_id", _request_id),
            ("operation_id", _operation_id),
            ("trace_id", _trace_id),
            ("run_id", _run_id),
            ("attempt_id", _attempt_id),
            ("invocation_id", _invocation_id),
            ("conversation_id", _conversation_id),
        ):
            value = getattr(record, field, None) or variable.get()
            if valid := _correlation_id(field, value):
                payload[field] = valid
        error_code = getattr(record, "error_code", None)
        if (
            isinstance(error_code, str)
            and len(error_code) <= 128
            and re.fullmatch(r"[A-Z][A-Z0-9]*(_[A-Z0-9]+)*", error_code)
        ):
            payload["error_code"] = error_code
        duration = getattr(record, "duration_ms", None)
        if type(duration) in (int, float) and 0 <= duration < math.inf:
            payload["duration_ms"] = round(float(duration), 3)
        context = getattr(record, "context", None)
        if isinstance(context, dict) and context:
            safe_context = _safe_context(context, http=not runtime and event.startswith("http."))
            if safe_context:
                payload["context"] = safe_context
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _level(value: str) -> int:
    return getattr(logging, value.upper(), logging.INFO)


class _PrivateRotatingFileHandler(RotatingFileHandler):
    def _open(self):
        # 每次轮转都会重新创建活动文件，首次打开时就限制权限。
        return open(
            self.baseFilename,
            self.mode,
            encoding=self.encoding,
            errors=self.errors,
            opener=lambda path, flags: os.open(path, flags, 0o600),
        )


_LOGGERS = ("syncore", "octop_harness")


def configure_logging(settings: Settings) -> Path:
    """Route backend and octop-harness logs into one rotating JSONL file."""
    log_dir = settings.data_dir / "logs"
    log_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(log_dir, 0o700)
    log_file = log_dir / LOG_FILE_NAME
    shutdown_logging()
    # 旧版本轮转后可能沿用了进程的默认权限，启动时一并收紧已有备份。
    for index in range(1, BACKUP_COUNT + 1):
        backup = log_dir / f"{LOG_FILE_NAME}.{index}"
        if not backup.is_symlink() and backup.is_file():
            backup.chmod(0o600)
    handler = _PrivateRotatingFileHandler(log_file, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8")
    os.chmod(log_file, 0o600)
    handler.name = _HANDLER_NAME
    level = _level(settings.log_level)
    handler.setLevel(level)
    handler.setFormatter(JsonFormatter())
    logging.getLogger().setLevel(level)
    for logger_name in _LOGGERS:
        logger = logging.getLogger(logger_name)
        logger.addHandler(handler)
        logger.setLevel(level)
        logger.propagate = False
    return log_file


def shutdown_logging() -> None:
    handlers = set()
    for logger_name in _LOGGERS:
        logger = logging.getLogger(logger_name)
        for handler in list(logger.handlers):
            if handler.name == _HANDLER_NAME:
                logger.removeHandler(handler)
                handlers.add(handler)
    for handler in handlers:
        handler.close()


def current_request_ids() -> tuple[str | None, str | None]:
    return _request_id.get(), _trace_id.get()


@contextmanager
def request_log_context(request_id: str | None, trace_id: str | None) -> Iterator[None]:
    """切换到另一请求，缺失的 ID 必须清空，避免继承调用方的关联。"""
    request_token = _request_id.set(request_id)
    trace_token = _trace_id.set(trace_id)
    try:
        yield
    finally:
        _trace_id.reset(trace_token)
        _request_id.reset(request_token)


@contextmanager
def log_context(
    *,
    request_id: str | None = None,
    operation_id: str | None = None,
    trace_id: str | None = None,
    run_id: str | None = None,
    attempt_id: str | None = None,
    invocation_id: str | None = None,
    conversation_id: str | None = None,
) -> Iterator[None]:
    tokens = [
        (_request_id, request_id),
        (_operation_id, operation_id),
        (_trace_id, trace_id),
        (_run_id, run_id),
        (_attempt_id, attempt_id),
        (_invocation_id, invocation_id),
        (_conversation_id, conversation_id),
    ]
    installed = [(variable, variable.set(value)) for variable, value in tokens if value is not None]
    try:
        yield
    finally:
        for variable, token in reversed(installed):
            variable.reset(token)
