from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from config import Settings
from main import create_app


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        data_dir=tmp_path / "agent",
        workspace_dir=tmp_path / "workspace",
        runtime="fake",
        stream_delay=0.001,
        event_buffer_size=256,
    )


@pytest.fixture
def client(settings):
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client


def operation_id(name: str = "operation") -> str:
    return f"{name}-12345678"
