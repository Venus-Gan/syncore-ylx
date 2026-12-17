from __future__ import annotations

import os
import sqlite3
import stat
import sys
from contextlib import closing, contextmanager

import pytest
from fastapi.testclient import TestClient

from config import Settings
from contract_gate import apply_contract_upgrade, initialize_empty_contract
from local_security import TOKEN_HEADER
from main import create_app as raw_create_app
from migration_revisions import CONTRACT_REVISION, is_at_or_after

LOCAL_BASE_URL = "http://127.0.0.1:8000"
LOCAL_CLIENT = ("127.0.0.1", 50000)
TOKEN_HEADER_NAME = TOKEN_HEADER.decode("ascii")

POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="POSIX 权限位在 Windows 无对应语义")


@contextmanager
def runtime_sqlite(path):
    """写入 runtime Home 的 SQLite 必须显式关闭，否则 Windows 删除目录会 WinError 32。

    用法：with runtime_sqlite(db) as connection: ...
    """
    with closing(sqlite3.connect(path)) as connection:
        yield connection


def assert_private_mode(path) -> None:
    """在 POSIX 上断言 0700；Windows 没有 POSIX mode 位，跳过该断言。"""
    if sys.platform == "win32":
        return
    mode = stat.S_IMODE(os.stat(path).st_mode)
    assert mode == 0o700, f"{path} 权限为 {oct(mode)}，期望 0o700"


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
        secret_store="file",
    )


def apply_contract_upgrade_for_test(database_url: str, data_dir) -> None:
    """测试专用捷径：跳过 E0/E4 证据，把测试自建 schema 直接推进到 0018。

    生产启动、CLI 和普通空库初始化都不得调用；空库走 initialize_empty_contract，
    有数据迁移必须走真实 contract 证据闸门。
    """
    apply_contract_upgrade(database_url, data_dir, require_evidence=False)


def prepare_contract_database(settings: Settings) -> None:
    """测试夹具显式准备 0018 schema；不是生产启动路径，也不伪造 E4 证据。"""
    settings.ensure_data_dir()
    from migrations_runner import current_migration_revision

    if is_at_or_after(current_migration_revision(settings.resolved_database_url), CONTRACT_REVISION):
        # 测试可通过 apply_contract_upgrade_for_test 先构造带数据的 0018；不重复初始化。
        # 普通启动已把 0018 升到 0019 时同样视为已准备，避免测试重复初始化。
        return
    initialize_empty_contract(settings.resolved_database_url, settings.data_dir)


def create_test_app(settings: Settings, runtime=None):
    """测试应用入口：先显式准备 0018 schema，再走真实 create_app 启动逻辑。"""
    prepare_contract_database(settings)
    return raw_create_app(settings, runtime=runtime)


@pytest.fixture
def client(settings):
    app = create_test_app(settings)
    with authorized_client(app) as test_client:
        yield test_client


def make_provider_service(tmp_path, name: str | None = None):
    """为隔离测试创建已迁移的 SQLite Provider 服务；每个调用使用独立数据目录。"""
    import uuid

    from migrations_runner import run_contract_migrations
    from providers import ProviderService
    from secret_store import SecretStore
    from store import WorkbenchStore

    data_dir = tmp_path / (name or f"providers-{uuid.uuid4().hex}")
    data_dir.mkdir(parents=True, exist_ok=True)
    url = f"sqlite:///{(data_dir / 'workbench.db').as_posix()}"
    run_contract_migrations(url)
    store = WorkbenchStore(url, data_dir)
    return ProviderService(store, SecretStore(data_dir, mode="file"))


def operation_id(name: str = "operation") -> str:
    return f"{name}-12345678"


@pytest.fixture
def block_terminal(monkeypatch):
    """在状态提交与 run.completed 发布之间暂停写 worker。"""
    import threading

    def install(store):
        transition = store.transition
        entered = threading.Event()
        release = threading.Event()

        def blocked_terminal(*args, **kwargs):
            result = transition(*args, **kwargs)
            if kwargs.get("terminal_payload") is not None and result.status == "succeeded":
                entered.set()
                assert release.wait(5)
            return result

        monkeypatch.setattr(store, "transition", blocked_terminal)
        return entered, release

    return install
