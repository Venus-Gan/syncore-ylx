from __future__ import annotations

import json

import pytest
from a2ui.core import A2uiValidationError

from a2ui_projector import A2UIStreamProjector, table_message


def test_direct_json_table_is_parsed_by_official_agent_sdk():
    projector = A2UIStreamProjector()
    wire = "<a2ui-json>" + json.dumps([table_message("parser-metrics")]) + "</a2ui-json>"
    messages, text = projector.parse_response("先看数据\n" + wire)
    assert text == "先看数据"
    assert len(messages) == 1
    surface = messages[0]["createSurface"]
    assert surface["surfaceId"] == "parser-metrics"
    assert surface["components"][-1]["component"] == "WorkbenchTable"


def test_unknown_component_is_rejected_by_official_agent_sdk():
    projector = A2UIStreamProjector()
    invalid = table_message("invalid-metrics")
    invalid["createSurface"]["components"][-1]["component"] = "Script"
    wire = "<a2ui-json>" + json.dumps([invalid]) + "</a2ui-json>"
    with pytest.raises(A2uiValidationError):
        projector.parse_response(wire)


def test_prompt_contains_only_pruned_and_custom_catalogs():
    prompt = A2UIStreamProjector().prompt_snippet
    assert "WorkbenchTable" in prompt
    assert "Image(" not in prompt
