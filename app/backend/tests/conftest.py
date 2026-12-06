from __future__ import annotations

from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from config import Settings
from local_security import TOKEN_HEADER
from main import create_app

LOCAL_BASE_URL = "http://127.0.0.1:8000"
LOCAL_CLIENT = ("127.0.0.1", 50000)
TOKEN_HEADER_NAME = TOKEN_HEADER.decode("ascii")


def _fetch_token(client) -> str:
    response = client.get("/api/workbench/local-token")
    assert response.status_code == 200, response.text
    return response.json()["token"]


@contextmanager
def authorized_client(app):
    with TestClient(app, base_url=LOCAL_BASE_URL, client=LOCAL_CLIENT) as test_client:
        test_client.headers[TOKEN_HEADER_NAME] = _fetch_token(test_client)
        yield test_client


async def authorize_async_client(client):
    response = await client.get("/api/workbench/local-token")
    assert response.status_code == 200, response.text
    client.headers[TOKEN_HEADER_NAME] = response.json()["token"]
    return client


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
    with authorized_client(app) as test_client:
        yield test_client


def operation_id(name: str = "operation") -> str:
    return f"{name}-12345678"
