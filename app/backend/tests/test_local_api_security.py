from __future__ import annotations

import asyncio
import os
import re
import stat
import sys
import time
from pathlib import Path

import pytest
from conftest import LOCAL_BASE_URL, LOCAL_CLIENT, TOKEN_HEADER_NAME, authorized_client, create_test_app
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import ValidationError

from config import Settings
from local_security import TOKEN_FILENAME, LocalApiTokenError, load_or_create_local_token

TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43}$")


def make_settings(tmp_path: Path, **overrides) -> Settings:
    values = {
        "_env_file": None,
        "data_dir": tmp_path / "agent",
        "workspace_dir": tmp_path / "workspace",
        "runtime": "fake",
        "stream_delay": 0,
        "event_buffer_size": 64,
    }
    values.update(overrides)
    return Settings(**values)


def raw_client(settings: Settings, client: tuple[str, int] = LOCAL_CLIENT) -> TestClient:
    return TestClient(create_test_app(settings), base_url=LOCAL_BASE_URL, client=client)


def test_token_file_is_created_reused_and_private(tmp_path):
    data_dir = tmp_path / "agent"
    data_dir.mkdir()
    token = load_or_create_local_token(data_dir)
    assert TOKEN_PATTERN.fullmatch(token)
    assert load_or_create_local_token(data_dir) == token
    path = data_dir / TOKEN_FILENAME
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.parametrize("content", ["", "short-token\n", "x" * 43 + "-invalid\n"])
def test_token_file_rejects_corrupt_content(tmp_path, content):
    data_dir = tmp_path / "agent"
    data_dir.mkdir()
    (data_dir / TOKEN_FILENAME).write_text(content, encoding="ascii")
    with pytest.raises(LocalApiTokenError):
        load_or_create_local_token(data_dir)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 不支持 POSIX 权限位")
def test_token_file_rejects_insecure_posix_permissions(tmp_path):
    data_dir = tmp_path / "agent"
    data_dir.mkdir()
    token = load_or_create_local_token(data_dir)
    path = data_dir / TOKEN_FILENAME
    path.chmod(0o644)
    with pytest.raises(LocalApiTokenError, match="0600"):
        load_or_create_local_token(data_dir)
    assert token not in str(path)


def test_non_loopback_bind_configuration_fails(tmp_path):
    with pytest.raises(ValidationError, match="bind_host"):
        make_settings(tmp_path, bind_host="0.0.0.0")
    with pytest.raises(ValidationError, match="bind_host"):
        make_settings(tmp_path, bind_host="192.0.2.10")


def test_local_api_auth_origin_and_health_matrix(tmp_path):
    settings = make_settings(tmp_path)
    with raw_client(settings) as client:
        health = client.get("/api/health")
        assert health.status_code == 200

        token_response = client.get("/api/workbench/local-token")
        assert token_response.status_code == 200
        token = token_response.json()["token"]
        assert TOKEN_PATTERN.fullmatch(token)
        assert token_response.headers["cache-control"] == "no-store"

        missing = client.get("/api/workbench/bootstrap")
        assert missing.status_code == 401
        assert missing.json()["error"]["code"] == "local_token_invalid"

        wrong = client.get("/api/workbench/bootstrap", headers={TOKEN_HEADER_NAME: "x" * 43})
        assert wrong.status_code == 401

        valid = client.get("/api/workbench/bootstrap", headers={TOKEN_HEADER_NAME: token})
        assert valid.status_code == 200, valid.text

        malicious = client.get(
            "/api/workbench/local-token",
            headers={"Origin": "https://evil.example"},
        )
        assert malicious.status_code == 403
        assert malicious.json()["error"]["code"] == "origin_forbidden"

        allowed = client.get(
            "/api/workbench/local-token",
            headers={"Origin": settings.web_origin},
        )
        assert allowed.status_code == 200
        assert allowed.headers["access-control-allow-origin"] == settings.web_origin

        unauthenticated_cors = client.get(
            "/api/workbench/bootstrap",
            headers={"Origin": settings.web_origin},
        )
        assert unauthenticated_cors.status_code == 401
        assert unauthenticated_cors.headers["access-control-allow-origin"] == settings.web_origin


def test_dns_rebinding_host_and_non_loopback_peer_are_rejected(tmp_path):
    settings = make_settings(tmp_path)
    with raw_client(settings) as client:
        rebinding = client.get("/api/health", headers={"Host": "evil.example:8000"})
        assert rebinding.status_code == 403
        assert rebinding.json()["error"]["code"] == "host_forbidden"

    with raw_client(settings, client=("203.0.113.10", 50000)) as remote:
        denied = remote.get("/api/health")
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "loopback_required"


def test_preflight_allows_token_header_only_for_allowed_origin(tmp_path):
    settings = make_settings(tmp_path)
    with raw_client(settings) as client:
        preflight = client.options(
            "/api/workbench/bootstrap",
            headers={
                "Origin": settings.web_origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type,x-syncore-token",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == settings.web_origin
        assert "x-syncore-token" in preflight.headers["access-control-allow-headers"].lower()

        malicious = client.options(
            "/api/workbench/bootstrap",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert malicious.status_code == 403


def test_request_body_limit_rejects_declared_and_streamed_bodies(tmp_path):
    settings = make_settings(tmp_path, max_request_body_bytes=64)
    with authorized_client(create_test_app(settings)) as client:
        oversized = client.post("/api/workbench/conversations", json={"title": "x" * 200})
        assert oversized.status_code == 413
        assert oversized.json()["error"]["code"] == "request_too_large"

        def chunks():
            yield b"x" * 40
            yield b"y" * 40

        streamed = client.post("/api/workbench/conversations", content=chunks())
        assert streamed.status_code == 413


def test_rate_limit_is_per_loopback_peer_and_health_is_exempt(tmp_path):
    settings = make_settings(tmp_path, rate_limit_requests=3)
    with authorized_client(create_test_app(settings)) as client:
        assert client.get("/api/workbench/bootstrap").status_code == 200
        assert client.get("/api/workbench/bootstrap").status_code == 200
        limited = client.get("/api/workbench/bootstrap")
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limited"
        assert int(limited.headers["retry-after"]) >= 1
        assert client.get("/api/health").status_code == 200


def test_token_response_is_not_written_to_logs(tmp_path):
    settings = make_settings(tmp_path)
    with raw_client(settings) as client:
        token = client.get("/api/workbench/local-token").json()["token"]
    logs = "\n".join(path.read_text(encoding="utf-8") for path in (settings.data_dir / "logs").glob("*.jsonl"))
    assert token not in logs


def test_request_timeout_returns_504(tmp_path):
    settings = make_settings(tmp_path, request_timeout_seconds=0.2)
    app = create_test_app(settings)

    async def slow_test():
        await asyncio.sleep(1.0)
        return {"status": "late"}

    # create_app 末尾的静态站点挂载在 "/"，测试路由需插到它之前。
    app.router.routes.insert(len(app.router.routes) - 1, APIRoute("/api/slow-test", slow_test, methods=["GET"]))

    with authorized_client(app) as client:
        response = client.get("/api/slow-test")
        assert response.status_code == 504
        assert response.json()["error"]["code"] == "request_timeout"


def test_directory_picker_is_not_cut_by_general_request_timeout(tmp_path, monkeypatch):
    import composition.adapters as adapter_module

    picked = tmp_path / "picked"
    picked.mkdir()
    settings = make_settings(tmp_path, request_timeout_seconds=0.2)
    monkeypatch.setattr(adapter_module, "choose_directory", lambda: (time.sleep(0.5), picked)[1])

    # 先落盘令牌再直接带头发请求：authorized_client 取 token 也走 0.2s 超时中间件，
    # 在慢 runner 上会让"取 token"本身 504，从而误报。被测的 pick 请求仍只发一次，
    # 0.2s 阈值不变，只是不再依赖一次与主题无关的 HTTP 往返。
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    token = load_or_create_local_token(settings.data_dir)
    with TestClient(create_test_app(settings), base_url=LOCAL_BASE_URL, client=LOCAL_CLIENT) as client:
        client.headers[TOKEN_HEADER_NAME] = token
        response = client.post("/api/workbench/workspaces/pick")
    assert response.status_code == 201, response.text
    assert response.json()["root_path"] == str(picked.resolve())


def test_restart_reuses_token_file(tmp_path):
    settings = make_settings(tmp_path)
    with raw_client(settings) as first:
        first_token = first.get("/api/workbench/local-token").json()["token"]
    with raw_client(settings) as second:
        second_token = second.get("/api/workbench/local-token").json()["token"]
    assert first_token == second_token
