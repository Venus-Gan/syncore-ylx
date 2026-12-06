from __future__ import annotations

import json
from pathlib import Path

import jsonschema


ROOT = Path(__file__).resolve().parents[1]


def load(relative: str):
    return json.loads((ROOT / relative).read_text(encoding="utf-8"))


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


def test_run_event_schema_accepts_first_slice_events():
    schema = load("workbench/run-event.schema.json")
    jsonschema.Draft202012Validator.check_schema(schema)
    validator = jsonschema.Draft202012Validator(schema)
    for event_type in schema["properties"]["type"]["enum"]:
        validator.validate(event(event_type))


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
