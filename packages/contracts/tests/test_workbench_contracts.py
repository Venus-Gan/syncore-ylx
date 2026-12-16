from __future__ import annotations

import json
from pathlib import Path

import jsonschema

ROOT = Path(__file__).resolve().parents[1]


def load(relative: str):
    return json.loads((ROOT / relative).read_text(encoding="utf-8"))


def test_artifact_download_preserves_optional_query_and_binary_page_bounds():
    operation = load("openapi/workbench-openapi.json")["paths"]["/api/workbench/artifacts/{artifact_id}"]["get"]
    query = {p["name"]: p for p in operation["parameters"] if p["in"] == "query"}
    assert set(query) == {"conversation_id", "offset", "limit"}
    assert all(not param["required"] for param in query.values())
    for name, minimum, maximum in (("offset", 0, 2**63 - 1), ("limit", 1, 65536)):
        schema = query[name]["schema"]
        for value in (minimum, maximum):
            jsonschema.validate(value, schema)
        for value in (minimum - 1, maximum + 1):
            assert not jsonschema.Draft202012Validator(schema).is_valid(value)
    responses = operation["responses"]
    assert {"200", "403", "404", "416", "422"} <= set(responses)
    assert responses["200"]["content"]["application/octet-stream"]["schema"]["format"] == "binary"
    assert responses["200"]["content"]["text/x-diff"]["schema"]["format"] == "binary"
    assert responses["200"]["content"]["*/*"]["schema"] == {"type": "string", "format": "binary"}
    assert responses["200"]["headers"]["X-Artifact-Size"]["schema"]["type"] == "integer"


def event(event_type="run.started", payload=None):
    return {
        "version": "1",
        "run_id": "run-1",
        "conversation_id": "conversation-1",
        "operation_id": "operation-12345678",
        "seq": 1,
        "type": event_type,
        "payload": payload or {},
    }


def reset_payload():
    return {
        "reason": "delta_gap",
        "latest_seq": 3,
        "snapshot": {
            "conversation": {"id": "conversation-1"},
            "runs": [{"id": "run-1", "status": "running"}],
            "last_seq": 3,
            "draft": "partial",
            "approval": None,
        },
    }


def execution_event(kind):
    payload = {"execution_id": "exec-1", "tool_call_id": "tool-1", "attempt_id": "attempt-1"}
    if kind == "execution.started":
        payload.update(identity={"pid": 41, "pgid": 41, "start_ticks": 12, "boot_id": "boot", "pidfd_available": True})
    elif kind == "execution.exited":
        payload.update(
            exit_code=0,
            duration_ms=17,
            timed_out=False,
            cancelled=False,
            unknown_side_effects=False,
            output_limit_reached=False,
            output_truncated=False,
            artifact_ids=[],
        )
    else:
        payload.update(sequence=2, data="日志")
    return {**event(kind, payload), "attempt_id": "attempt-1"}


def test_execution_events_require_scoped_ids_and_closed_payloads():
    validator = jsonschema.Draft202012Validator(load("workbench/run-event.schema.json"))
    for kind in ("execution.started", "execution.exited", "execution.stdout", "execution.stderr"):
        valid = execution_event(kind)
        validator.validate(valid)
        assert not validator.is_valid({**valid, "attempt_id": None})
        for key in ("execution_id", "attempt_id", "tool_call_id"):
            assert not validator.is_valid({**valid, "payload": {**valid["payload"], key: " "}})
        assert not validator.is_valid({**valid, "payload": {**valid["payload"], "spool_path": "private"}})
    for kind, invalid in (
        ("execution.started", {"identity": {"pid": -1}}),
        ("execution.exited", {"cancelled": True, "timed_out": True}),
        ("execution.exited", {"output_limit_reached": True}),
        ("execution.stdout", {"sequence": 0}),
        ("execution.stderr", {"data": "a" * 65537}),
    ):
        valid = execution_event(kind)
        assert not validator.is_valid({**valid, "payload": {**valid["payload"], **invalid}})


def test_run_event_schema_accepts_first_slice_events():
    schema = load("workbench/run-event.schema.json")
    jsonschema.Draft202012Validator.check_schema(schema)
    validator = jsonschema.Draft202012Validator(schema)
    for event_type in schema["properties"]["type"]["enum"]:
        payload = reset_payload() if event_type == "run.reset" else {}
        validator.validate(
            execution_event(event_type) if event_type.startswith("execution.") else event(event_type, payload)
        )


def test_run_reset_requires_reason_latest_seq_and_snapshot():
    schema = load("workbench/run-event.schema.json")
    validator = jsonschema.Draft202012Validator(schema)
    assert validator.is_valid(event("run.reset", reset_payload())) is True
    assert validator.is_valid(event("run.reset", {"reason": "delta_gap"})) is False
    assert validator.is_valid(event("run.reset", {**reset_payload(), "latest_seq": -1})) is False


def test_run_event_schema_rejects_unknown_type_and_additional_fields():
    schema = load("workbench/run-event.schema.json")
    validator = jsonschema.Draft202012Validator(schema)
    assert validator.is_valid(event()) is True
    assert validator.is_valid(event("runtime.raw")) is False
    assert validator.is_valid({**event(), "graph_state": {}}) is False


def test_workbench_catalog_is_closed_to_one_custom_component():
    catalog = load("a2ui/workbench-catalog.json")
    assert catalog["protocolVersion"] == "1.0"
    assert list(catalog["components"]) == ["WorkbenchTable"]
    assert catalog["$defs"]["anyFunction"] == {"not": {}}
    assert set(catalog["components"]).isdisjoint({"Script", "Html", "Iframe", "WebView"})


def test_openapi_exposes_g2b_usage_a2ui_and_artifact_ownership():
    schemas = load("openapi/workbench-openapi.json")["components"]["schemas"]
    assert "a2ui_enabled" in schemas["WorkspaceDTO"]["properties"]
    assert "a2ui_enabled" in schemas["RunDTO"]["properties"]
    assert schemas["RunDTO"]["properties"]["usage"]["anyOf"][0]["$ref"].endswith("/UsageDTO")
    assert {"root_kind", "content_hash"} <= set(schemas["ArtifactDTO"]["properties"])


def test_openapi_exposes_conversation_run_projection():
    spec = load("openapi/workbench-openapi.json")
    schemas = spec["components"]["schemas"]
    resume = spec["paths"]["/api/workbench/runs/{run_id}/resume"]["post"]
    assert schemas["ResumeRequest"]["additionalProperties"] is False
    assert schemas["ResumeRequest"]["properties"].keys() == {"attempt_id"}
    for status, dto in (
        ("202", "RunDTO"),
        ("404", "WorkbenchErrorResponse"),
        ("409", "WorkbenchErrorResponse"),
        ("422", "HTTPValidationError"),
    ):
        response = resume["responses"][status]["content"]["application/json"]
        assert response["schema"]["$ref"] == f"#/components/schemas/{dto}"
    conversation = schemas["ConversationDTO"]["properties"]
    for field in ("active_run_status", "latest_run_status"):
        variants = conversation[field]["anyOf"]
        status_schema = next(item for item in variants if item.get("type") == "string")
        assert {"pending", "running", "waiting_for_approval", "cancelling"} <= set(status_schema["enum"])
        assert {"succeeded", "failed", "cancelled", "interrupted"} <= set(status_schema["enum"])
        assert any(item.get("type") == "null" for item in variants)


def test_openapi_exposes_local_token_contract():
    schema = load("openapi/workbench-openapi.json")
    operation = schema["paths"]["/api/workbench/local-token"]["get"]
    assert operation["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/LocalTokenResponse"
    )
    token_schema = schema["components"]["schemas"]["LocalTokenResponse"]
    assert token_schema["required"] == ["token"]
    assert token_schema["properties"]["token"]["type"] == "string"


def test_openapi_exposes_memory_commit_lifecycle():
    schema = load("openapi/workbench-openapi.json")
    paths = schema["paths"]
    assert "/api/workbench/memory-commits" in paths
    assert "/api/workbench/memory-commits/{commit_id}" in paths
    for suffix in ("review", "revoke", "copy"):
        assert "/api/workbench/memory-commits/{commit_id}/" + suffix in paths
    commit = schema["components"]["schemas"]["MemoryCommitDTO"]["properties"]
    assert {
        "owner_kind",
        "owner_id",
        "source_conversation_id",
        "source_run_id",
        "source_attempt_id",
        "actor_kind",
        "actor_id",
        "content_hash",
        "revision",
        "review_status",
        "supersedes_id",
        "revoked",
        "deleted",
    } <= set(commit)
    create = schema["components"]["schemas"]["MemoryCommitCreate"]
    assert {"owner_kind", "owner_id", "content"} <= set(create["required"])
    assert set(create["properties"]["owner_kind"]["enum"]) == {"expert", "workspace"}
    review = schema["components"]["schemas"]["MemoryCommitReview"]
    assert set(review["properties"]["decision"]["enum"]) == {"approved", "rejected"}


def test_openapi_exposes_workspace_expert_lifecycle():
    schema = load("openapi/workbench-openapi.json")
    paths = schema["paths"]
    assert "/api/workbench/workspace-experts" in paths
    assert "/api/workbench/workspace-experts/{workspace_expert_id}" in paths
    assert "/api/workbench/workspace-experts/{workspace_expert_id}/sync" in paths
    assert "/api/workbench/workspace-experts/{workspace_expert_id}/archive" in paths
    instance = schema["components"]["schemas"]["WorkspaceExpertDTO"]["properties"]
    assert {
        "workspace_id",
        "expert_id",
        "expert_revision",
        "config_overrides",
        "runtime_home",
        "archived_at",
    } <= set(instance)
    create = schema["components"]["schemas"]["WorkspaceExpertCreate"]
    assert {"workspace_id", "expert_id"} <= set(create["required"])
    overrides = schema["components"]["schemas"]["WorkspaceExpertConfigOverrides"]
    assert set(overrides["properties"]) == {
        "prompt",
        "model",
        "provider_id",
        "thinking",
        "reasoning_level",
    }
    assert overrides["additionalProperties"] is False
    assert overrides.get("required", []) == []
    assert instance["config_overrides"]["$ref"].endswith("/WorkspaceExpertConfigOverrides")
    assert create["properties"]["config_overrides"]["$ref"].endswith("/WorkspaceExpertConfigOverrides")
    update = schema["components"]["schemas"]["WorkspaceExpertUpdate"]
    assert update["required"] == ["config_overrides"]
    assert update["properties"]["config_overrides"]["$ref"].endswith("/WorkspaceExpertConfigOverrides")

def test_openapi_run_trace_report_and_legacy_compatibility():
    schemas = load("openapi/workbench-openapi.json")["components"]["schemas"]
    trace = schemas["RunTraceDTO"]
    properties = trace["properties"]
    assert {"commands", "change_sets", "report"} <= set(properties)
    assert "report" not in set(trace.get("required") or [])
    assert properties["commands"]["items"]["$ref"].endswith("/RunTraceCommandDTO")
    assert properties["change_sets"]["items"]["$ref"].endswith("/RunTraceChangeSetDTO")
    command = schemas["RunTraceCommandDTO"]["properties"]
    assert {"execution_id", "tool_call_id", "command_display", "exit_code", "artifact_ids"} <= set(command)
    change_set = schemas["RunTraceChangeSetDTO"]["properties"]
    assert {"artifact_id", "complete", "limitations", "files", "patch_sha256", "outcome", "attempts"} <= set(change_set)
    report = schemas["RunTraceReportDTO"]["properties"]
    assert {"status", "changed_files", "verified_tests", "unverified", "limitations"} <= set(report)


def test_host_shell_preview_is_optional_bounded_and_closed():
    validator = jsonschema.Draft202012Validator(load("workbench/run-event.schema.json"))
    preview = {"stdout": "x" * 512, "stderr": "", "truncated": True}
    for kind in ("tool.started", "tool.completed", "tool.failed"):
        payload = {"name": "shell", "execution_id": "exec-1"}
        validator.validate(event(kind, payload))
        validator.validate(event(kind, {**payload, "preview": preview}))
        for invalid in ({"path": "x"}, {"stdout": "x" * 513}, {"stderr": "x" * 513}, {"truncated": 1}):
            assert not validator.is_valid(event(kind, {**payload, "preview": {**preview, **invalid}}))
    validator.validate(event("tool.completed", {"name": "read_file", "preview": "legacy"}))
