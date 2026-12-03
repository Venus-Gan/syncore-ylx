import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012


CONTRACT_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATHS = tuple(CONTRACT_ROOT.rglob("*.schema.json"))


def read_schema(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def build_registry() -> Registry:
    return Registry().with_resources(
        (
            schema["$id"],
            Resource.from_contents(schema, default_specification=DRAFT202012),
        )
        for path in SCHEMA_PATHS
        for schema in (read_schema(path),)
    )


def validator_for(relative_path: str) -> Draft202012Validator:
    schema = read_schema(CONTRACT_ROOT / relative_path)
    return Draft202012Validator(
        schema,
        registry=build_registry(),
        format_checker=FormatChecker(),
    )


OPERATION_ID = "op_0123456789abcdef0123456789abcdef"
REQUEST_ID = "req_fedcba0987654321fedcba0987654321"
TRACE_ID = "0123456789abcdef0123456789abcdef"
SPAN_ID = "0123456789abcdef"


def valid_log() -> dict:
    return {
        "schema_version": 1,
        "timestamp": "2026-12-03T12:00:00.123Z",
        "level": "INFO",
        "environment": "test",
        "service": "contracts",
        "service_version": "0.1.0",
        "event": "system.health.checked",
        "message": "健康检查完成",
        "operation_id": OPERATION_ID,
        "request_id": REQUEST_ID,
        "trace_id": TRACE_ID,
        "span_id": SPAN_ID,
        "context": {"result": "healthy"},
    }


def valid_error() -> dict:
    return {
        "schema_version": 1,
        "error": {
            "code": "UPSTREAM_UNAVAILABLE",
            "message": "上游服务暂不可用",
            "request_id": REQUEST_ID,
            "trace_id": TRACE_ID,
            "operation_id": OPERATION_ID,
            "retryable": True,
            "retry_after_ms": 100,
            "details": {"field": "input"},
        },
    }


def valid_context() -> dict:
    return {
        "operation_id": OPERATION_ID,
        "request_id": REQUEST_ID,
        "trace_id": TRACE_ID,
        "span_id": SPAN_ID,
        "parent_span_id": SPAN_ID,
        "client_id": "desktop:test-01",
        "user_id": "user:test",
        "tenant_id": "tenant:test",
    }


@pytest.mark.parametrize("path", SCHEMA_PATHS, ids=lambda path: path.name)
def test_schemas_are_valid_draft_2020_12(path: Path) -> None:
    Draft202012Validator.check_schema(read_schema(path))


@pytest.mark.parametrize(
    ("schema_path", "instance"),
    [
        ("logging/log-event.schema.json", valid_log()),
        ("errors/error-response.schema.json", valid_error()),
        ("correlation/context.schema.json", valid_context()),
    ],
)
def test_valid_instances(schema_path: str, instance: dict) -> None:
    validator_for(schema_path).validate(instance)


@pytest.mark.parametrize(
    ("schema_path", "instance"),
    [
        ("logging/log-event.schema.json", {**valid_log(), "timestamp": "2026-12-03T20:00:00+08:00"}),
        ("logging/log-event.schema.json", {**valid_log(), "event": "System.Health"}),
        ("logging/log-event.schema.json", {**valid_log(), "context": {"api_token": "hidden"}}),
        ("logging/log-event.schema.json", {**valid_log(), "unexpected": True}),
        ("logging/log-event.schema.json", {**valid_log(), "trace_id": "0" * 32}),
        ("errors/error-response.schema.json", {"schema_version": 1, "error": {"code": "INTERNAL_ERROR", "message": "失败", "trace_id": TRACE_ID}}),
        ("errors/error-response.schema.json", {**valid_error(), "error": {**valid_error()["error"], "details": {"stack": "hidden"}}}),
        ("correlation/context.schema.json", {"trace_id": TRACE_ID}),
        ("correlation/context.schema.json", {**valid_context(), "span_id": "123"}),
    ],
    ids=[
        "timestamp-must-be-utc",
        "event-must-be-stable-lowercase",
        "log-context-sensitive-key",
        "unknown-log-field",
        "all-zero-trace-id",
        "error-missing-request-id",
        "error-details-stack-key",
        "context-missing-operation-id",
        "invalid-span-id",
    ],
)
def test_invalid_instances(schema_path: str, instance: dict) -> None:
    assert list(validator_for(schema_path).iter_errors(instance))


def test_log_and_error_use_shared_id_definitions() -> None:
    log_schema = read_schema(CONTRACT_ROOT / "logging/log-event.schema.json")
    error_schema = read_schema(CONTRACT_ROOT / "errors/error-response.schema.json")

    shared_id = "urn:syncore-ylx:contracts:correlation:ids:v1#/$defs/operation_id"
    assert log_schema["properties"]["operation_id"]["$ref"] == shared_id
    assert error_schema["properties"]["error"]["properties"]["operation_id"]["$ref"] == shared_id


def test_technical_envelopes_do_not_define_domain_models() -> None:
    for relative in (
        "logging/log-event.schema.json",
        "errors/error-response.schema.json",
        "correlation/context.schema.json",
        "correlation/id.schema.json",
    ):
        text = (CONTRACT_ROOT / relative).read_text(encoding="utf-8").lower()
        for domain_term in ("expert", "skill", "connector", "order"):
            assert f'"{domain_term}' not in text
