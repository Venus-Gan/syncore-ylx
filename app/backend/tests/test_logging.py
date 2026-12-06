from __future__ import annotations

import json
import logging
import stat
import sys

import pytest

from config import Settings
from coordinator import safe_error
from logging_setup import JsonFormatter, configure_logging, log_context, shutdown_logging


def test_json_formatter_emits_repository_envelope_and_correlation():
    record = logging.LogRecord(
        "syncore.workbench.test",
        logging.INFO,
        __file__,
        1,
        "run completed",
        (),
        None,
    )
    record.event = "run.completed"
    record.run_id = "run-1"
    record.context = {"provider": "local", "api_key": "must-not-appear", "nested": {"token": "hidden"}}
    with log_context(
        request_id="request-1",
        operation_id="operation-1",
        trace_id="trace-1",
        conversation_id="conversation-1",
    ):
        payload = json.loads(JsonFormatter().format(record))
    assert payload["schema_version"] == 1
    assert payload["timestamp"].endswith("Z")
    assert payload["level"] == "INFO"
    assert payload["event"] == "run.completed"
    assert payload["request_id"] == "request-1"
    assert payload["operation_id"] == "operation-1"
    assert payload["trace_id"] == "trace-1"
    assert payload["run_id"] == "run-1"
    assert payload["conversation_id"] == "conversation-1"
    assert payload["context"] == {"provider": "local", "nested": {}}


def test_configure_logging_writes_jsonl_to_the_data_root(tmp_path):
    settings = Settings(data_dir=tmp_path, log_level="INFO")
    log_file = configure_logging(settings)
    try:
        logger = logging.getLogger("syncore.workbench.test")
        with log_context(request_id="request-2", operation_id="operation-2"):
            logger.info("request completed", extra={"event": "http.request_completed", "duration_ms": 3.5})
    finally:
        shutdown_logging()
    payload = json.loads(log_file.read_text(encoding="utf-8").strip())
    assert payload["event"] == "http.request_completed"
    assert payload["request_id"] == "request-2"
    assert payload["operation_id"] == "operation-2"
    assert payload["duration_ms"] == 3.5
    assert log_file.parent.name == "logs"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 不支持 POSIX 权限位，文件权限由 NTFS ACL 决定")
def test_configure_logging_restricts_permissions_on_posix(tmp_path):
    settings = Settings(data_dir=tmp_path, log_level="INFO")
    log_file = configure_logging(settings)
    try:
        logging.getLogger("syncore.workbench.test").info("permission probe")
    finally:
        shutdown_logging()
    assert stat.S_IMODE(log_file.stat().st_mode) == 0o600
    assert stat.S_IMODE(log_file.parent.stat().st_mode) == 0o700


def test_octop_harness_propagates_to_host_json_handler(tmp_path):
    settings = Settings(data_dir=tmp_path, log_level="INFO")
    log_file = configure_logging(settings)
    from octop_harness import HarnessAgentManager
    from octop_harness.observability.logging import teardown_logging

    HarnessAgentManager(file_logging=False)
    try:
        logging.getLogger("octop_harness.test").info(
            "harness diagnostic",
            extra={"event": "runtime.diagnostic", "context": {"api_key": "hidden"}},
        )
    finally:
        teardown_logging()
        shutdown_logging()
    payload = json.loads(log_file.read_text(encoding="utf-8").strip().splitlines()[-1])
    assert payload["event"] == "runtime.diagnostic"
    assert "api_key" not in payload["context"]


def test_safe_error_redacts_credentials():
    message = safe_error(RuntimeError("Authorization: Bearer abc.def api_key=plain sk-live-123"))
    assert "abc.def" not in message
    assert "plain" not in message
    assert "sk-live-123" not in message
    assert message.count("[redacted]") >= 3
