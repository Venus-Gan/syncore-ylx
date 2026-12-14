from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes.artifacts import _ArtifactFileResponse
from application.artifacts.ports import ArtifactFile


def _response_app(path, opened):
    app = FastAPI()

    @app.api_route("/artifact", methods=["GET", "HEAD"])
    def artifact():
        file = path.open("rb")
        opened.append(file)
        return _ArtifactFileResponse(
            ArtifactFile(file=file, info=path.stat(), content_type="text/plain", filename="report.txt")
        )

    return app


def test_artifact_file_response_closes_on_invalid_range(tmp_path):
    path = tmp_path / "report.txt"
    path.write_bytes(b"0123456789")
    opened = []
    with TestClient(_response_app(path, opened)) as client:
        response = client.get("/artifact", headers={"Range": "bytes=invalid"})
    assert response.status_code == 400
    assert opened[-1].closed


def test_artifact_file_response_closes_on_head(tmp_path):
    path = tmp_path / "report.txt"
    path.write_bytes(b"0123456789")
    opened = []
    with TestClient(_response_app(path, opened)) as client:
        response = client.head("/artifact")
    assert response.status_code == 200
    assert response.content == b""
    assert response.headers["content-length"] == "10"
    assert opened[-1].closed


def test_artifact_file_response_closes_on_multiple_ranges(tmp_path):
    path = tmp_path / "report.txt"
    path.write_bytes(b"0123456789")
    opened = []
    with TestClient(_response_app(path, opened)) as client:
        response = client.get("/artifact", headers={"Range": "bytes=0-0,3-5"})
    assert response.status_code == 206
    assert response.headers["content-type"].startswith("multipart/byteranges")
    assert b"Content-Range: bytes 0-0/10" in response.content
    assert b"Content-Range: bytes 3-5/10" in response.content
    assert opened[-1].closed


def test_artifact_file_response_closes_when_send_is_interrupted(tmp_path):
    path = tmp_path / "report.txt"
    path.write_bytes(b"0123456789")
    file = path.open("rb")
    response = _ArtifactFileResponse(
        ArtifactFile(file=file, info=path.stat(), content_type="text/plain", filename="report.txt")
    )
    scope = {
        "type": "http",
        "method": "GET",
        "headers": [],
        "extensions": {},
        "asgi": {"spec_version": "2.4"},
    }

    async def send(message):
        if message["type"] == "http.response.body":
            raise RuntimeError("send interrupted")

    async def receive():
        return {"type": "http.disconnect"}

    with pytest.raises(RuntimeError, match="send interrupted"):
        asyncio.run(response(scope, receive, send))
    assert file.closed
