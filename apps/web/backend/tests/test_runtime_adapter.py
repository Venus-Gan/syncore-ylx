from __future__ import annotations

import pytest

from config import Settings
from runtime_adapter import FakeRuntime


@pytest.mark.asyncio
async def test_fake_runtime_never_writes_before_approval(tmp_path):
    runtime = FakeRuntime(Settings(data_dir=tmp_path, runtime="fake", stream_delay=0))

    class Profile:
        workspace = str(tmp_path)

    events = []
    async for event in runtime.stream(Profile(), "conversation-1", "run-1", "写入报告", None):
        events.append(event)
    assert events[-1]["type"] == "hitl_required"
    assert not list(tmp_path.rglob("*.md"))

    resumed = []
    async for event in runtime.stream(Profile(), "conversation-1", "run-1", None, "reject"):
        resumed.append(event)
    assert "拒绝" in resumed[-1]["content"]
    assert not list(tmp_path.rglob("*.md"))
