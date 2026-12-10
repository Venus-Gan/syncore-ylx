from __future__ import annotations

import json
import logging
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

_LEVELS = {
    logging.DEBUG: "DEBUG",
    logging.INFO: "INFO",
    logging.WARNING: "WARN",
    logging.ERROR: "ERROR",
    logging.CRITICAL: "FATAL",
}


def _utc_timestamp(created: float) -> str:
    return datetime.fromtimestamp(created, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _safe_context(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _safe_context(item) for key, item in value.items() if not _SENSITIVE.search(str(key))}
    if isinstance(value, (list, tuple)):
        return [_safe_context(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _clean_event(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_.]", "_", value.lower())
    return cleaned if re.fullmatch(r"[a-z][a-z0-9_]*(\.[a-z0-9_]+)*", cleaned) else "workbench.log"


class JsonFormatter(logging.Formatter):
    """Serialize application logs to the repository log envelope."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "schema_version": 1,
            "timestamp": _utc_timestamp(record.created),
            "level": _LEVELS.get(record.levelno, "INFO"),
            "environment": ENVIRONMENT,
            "service": SERVICE,
            "service_version": SERVICE_VERSION,
            "event": _clean_event(str(getattr(record, "event", "workbench.log"))),
            "message": (record.getMessage() or "-")[:2000],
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
            if value:
                payload[field] = str(value)
        error_code = getattr(record, "error_code", None)
        if error_code:
            payload["error_code"] = str(error_code)
        duration = getattr(record, "duration_ms", None)
        if isinstance(duration, (int, float)) and duration >= 0:
            payload["duration_ms"] = round(float(duration), 3)
        context = getattr(record, "context", None)
        if context:
            payload["context"] = _safe_context(context)
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _level(value: str) -> int:
    return getattr(logging, value.upper(), logging.INFO)


def configure_logging(settings: Settings) -> Path:
    """Route backend and octop-harness logs into one rotating JSONL file."""
    log_dir = settings.data_dir / "logs"
    log_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(log_dir, 0o700)
    log_file = log_dir / LOG_FILE_NAME
    log_file.touch(mode=0o600, exist_ok=True)
    os.chmod(log_file, 0o600)
    logging.getLogger().setLevel(_level(settings.log_level))
    for logger_name in ("syncore", "octop_harness"):
        logger = logging.getLogger(logger_name)
        for handler in list(logger.handlers):
            if getattr(handler, "name", None) == _HANDLER_NAME:
                handler.close()
                logger.removeHandler(handler)
        handler = RotatingFileHandler(
            log_file,
            maxBytes=MAX_BYTES,
            backupCount=BACKUP_COUNT,
            encoding="utf-8",
        )
        handler.name = _HANDLER_NAME
        handler.setLevel(_level(settings.log_level))
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.setLevel(_level(settings.log_level))
        logger.propagate = False
    return log_file


def shutdown_logging() -> None:
    for logger_name in ("syncore", "octop_harness"):
        logger = logging.getLogger(logger_name)
        for handler in list(logger.handlers):
            if getattr(handler, "name", None) == _HANDLER_NAME:
                handler.close()
                logger.removeHandler(handler)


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
