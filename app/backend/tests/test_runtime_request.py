from __future__ import annotations

import re

from runtime_request import runtime_memory_namespace


def test_runtime_memory_namespace_is_stable_safe_and_isolated():
    first = runtime_memory_namespace("8f48cdd8-8b3a-4c8f-8e1f-123456789abc")
    assert re.fullmatch(r"syncore_[0-9a-f]{24}", first)
    assert first == runtime_memory_namespace("8f48cdd8-8b3a-4c8f-8e1f-123456789abc")
    assert first != runtime_memory_namespace("another-runtime")
