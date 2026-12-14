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
        request_id="req_" + "1" * 32,
        operation_id="op_" + "1" * 32,
        trace_id="a" * 32,
        conversation_id="conversation-1",
    ):
        payload = json.loads(JsonFormatter().format(record))
    assert payload["schema_version"] == 1
    assert payload["timestamp"].endswith("Z")
    assert payload["level"] == "INFO"
    assert payload["event"] == "run.completed"
    assert payload["request_id"] == "req_" + "1" * 32
    assert payload["operation_id"] == "op_" + "1" * 32
    assert payload["trace_id"] == "a" * 32
    assert payload["run_id"] == "run-1"
    assert payload["conversation_id"] == "conversation-1"
    assert payload["context"] == {"provider": "local"}


@pytest.mark.parametrize("logger", ["syncore.workbench.test", "octop_harness.test"])
def test_log_context_drops_body_containers_even_with_allowed_field_names(logger):
    record = logging.LogRecord(logger, logging.INFO, __file__, 1, "diagnostic", (), None)
    body = {"model": "private-model", "thinking": True, "status": 98765}
    record.context = {
        "provider": "local",
        "status": 200,
        "request_body": body,
        "unknown": [body],
        "model": (body,),
        "thinking": True,
        "untrusted_number": 12345,
    }
    payload = json.loads(JsonFormatter().format(record))
    assert payload["context"] == {"provider": "local", "status": 200}


def test_configure_logging_writes_jsonl_to_the_data_root(tmp_path):
    settings = Settings(data_dir=tmp_path, log_level="INFO")
    log_file = configure_logging(settings)
    try:
        logger = logging.getLogger("syncore.workbench.test")
        with log_context(request_id="req_" + "2" * 32, operation_id="op_" + "2" * 32):
            logger.info("request completed", extra={"event": "http.request_completed", "duration_ms": 3.5})
    finally:
        shutdown_logging()
    payload = json.loads(log_file.read_text(encoding="utf-8").strip())
    assert payload["event"] == "http.request_completed"
    assert payload["request_id"] == "req_" + "2" * 32
    assert payload["operation_id"] == "op_" + "2" * 32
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
    assert "context" not in payload
    assert "hidden" not in log_file.read_text(encoding="utf-8")


def test_host_and_octop_rotate_together_with_private_retained_files(tmp_path, monkeypatch):
    monkeypatch.setattr("logging_setup.MAX_BYTES", 1024)
    settings = Settings(data_dir=tmp_path, log_level="INFO")
    log_file = configure_logging(settings)
    host = logging.getLogger("syncore.workbench.test")
    runtime = logging.getLogger("octop_harness.test")
    try:
        for index in range(8):
            host.info("%s", "x" * 400, extra={"context": {"index": index}})
            runtime.info("runtime %d", index, extra={"event": "runtime.diagnostic", "context": {"index": index}})
    finally:
        shutdown_logging()
    files = [log_file, *(log_file.with_name(f"workbench.jsonl.{i}") for i in range(1, 6))]
    assert set(log_file.parent.iterdir()) == set(files)
    for index, path in enumerate(files):
        records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        assert len(records) == 2
        assert records[0]["context"]["index"] == 7 - index
        assert records[1]["event"] == "runtime.diagnostic"
        assert records[1]["context"]["index"] == 7 - index
        if sys.platform != "win32":
            assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_safe_error_redacts_credentials():
    message = safe_error(RuntimeError("Authorization: Bearer abc.def api_key=plain sk-live-123"))
    assert "abc.def" not in message
    assert "plain" not in message
    assert "sk-live-123" not in message
    assert message.count("[redacted]") >= 3


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 使用 NTFS ACL")
def test_logging_restricts_retained_files_from_older_versions(tmp_path):
    directory = tmp_path / "logs"
    directory.mkdir()
    retained = directory / "workbench.jsonl.5"
    retained.write_text("existing\n", encoding="utf-8")
    retained.chmod(0o644)
    try:
        configure_logging(Settings(data_dir=tmp_path))
    finally:
        shutdown_logging()
    assert retained.read_text(encoding="utf-8") == "existing\n"
    assert stat.S_IMODE(retained.stat().st_mode) == 0o600
