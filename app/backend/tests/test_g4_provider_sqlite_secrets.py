from __future__ import annotations

import json
import sqlite3
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from conftest import authorized_client

from config import Settings
from db_models import ExpertRecord, new_id
from errors import ValidationError, WorkbenchError
from migrations_runner import downgrade_migrations, run_migrations
from observability import DisabledObservability
from providers import ProviderModel, ProviderRecord, ProviderService
from secret_store import (
    SecretStore,
    SecretStoreCorruptError,
    SecretStorePermissionError,
    SecretStoreUnavailableError,
    probe_keychain,
)
from store import WorkbenchStore


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "agent",
        workspace_dir=tmp_path / "workspace",
        runtime="fake",
        stream_delay=0,
        secret_store="file",
    )


def _legacy_provider() -> dict:
    return {
        "providers": [
            {
                "id": "legacy",
                "name": "Legacy",
                "protocol": "openai-chat",
                "base_url": "https://legacy.example/v1",
                "models_path": "/models",
                "default_headers": {"X-Trace": "visible", "X-Api-Key": "header-secret"},
                "enabled": True,
                "models": [{"id": "legacy-model", "display_name": "Legacy Model"}],
                "created_at": "2026-01-01T00:00:00+00:00",
                "updated_at": "2026-01-01T00:00:00+00:00",
            }
        ]
    }


def _write_legacy(data_dir: Path, payload: dict, credentials: dict | None = None) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "providers.yaml").write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    if credentials is not None:
        (data_dir / "credentials.json").write_text(json.dumps(credentials), encoding="utf-8")


def _direct_service(tmp_path: Path) -> tuple[WorkbenchStore, ProviderService, SecretStore]:
    data_dir = tmp_path / "direct"
    data_dir.mkdir(parents=True)
    url = f"sqlite:///{(data_dir / 'workbench.db').as_posix()}"
    run_migrations(url)
    store = WorkbenchStore(url, data_dir)
    secrets = SecretStore(data_dir, mode="file")
    return store, ProviderService(store, secrets), secrets


def test_startup_import_failure_aborts_without_destroying_legacy_files(tmp_path):
    settings = _settings(tmp_path)
    invalid = _legacy_provider()
    invalid["providers"][0]["protocol"] = "unknown-protocol"
    _write_legacy(settings.data_dir, invalid, {"legacy": "legacy-secret"})
    original_yaml = (settings.data_dir / "providers.yaml").read_text(encoding="utf-8")
    app = __import__("main").create_app(settings)
    with pytest.raises(ValidationError), authorized_client(app):
        pass
    assert (settings.data_dir / "providers.yaml").read_text(encoding="utf-8") == original_yaml
    assert (settings.data_dir / "credentials.json").exists()
    with sqlite3.connect(settings.data_dir / "workbench.db") as connection:
        assert connection.execute("SELECT count(*) FROM provider_accounts").fetchone()[0] == 0


def test_provider_migration_creates_authoritative_tables_and_references(tmp_path):
    database = tmp_path / "provider-migration.db"
    url = f"sqlite:///{database.as_posix()}"
    run_migrations(url, "0011_g3b_deletion_retention")
    run_migrations(url, "0017_h2_rewrite_history_ownership")
    run_migrations(url, "0017_h2_rewrite_history_ownership")
    with sqlite3.connect(database) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        version = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        foreign_keys = connection.execute("PRAGMA foreign_key_list('provider_models')").fetchall()
        model_indexes = {row[1] for row in connection.execute("PRAGMA index_list('provider_models')")}
        reference_indexes = {
            table: {row[1] for row in connection.execute(f"PRAGMA index_list('{table}')")}
            for table in ("agent_profiles", "conversations", "runs")
        }
        account_columns = {row[1] for row in connection.execute("PRAGMA table_info('provider_accounts')")}
    assert version == "0017_h2_rewrite_history_ownership"
    assert {"provider_accounts", "provider_models", "provider_config_imports"} <= tables
    assert any(row[2] == "provider_accounts" for row in foreign_keys)
    assert "ix_provider_models_provider_id" in model_indexes
    assert "secret_ref" in account_columns
    assert not {"api_key", "credential", "secret", "password"} & account_columns
    assert all(
        any(name.startswith("ix_") and "provider_id" in name for name in indexes)
        for indexes in reference_indexes.values()
    )

    downgrade_migrations(url, "0011_g3b_deletion_retention")
    with sqlite3.connect(database) as connection:
        remaining = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "provider_accounts" not in remaining


def test_unknown_model_metadata_is_not_replaced_with_fake_defaults(client):
    created = client.post(
        "/api/workbench/providers",
        json={
            "id": "unknown-metadata",
            "name": "Unknown Metadata",
            "protocol": "openai-responses",
            "base_url": "https://metadata.example/v1",
            "models": [{"id": "mystery-model", "display_name": "Mystery"}],
        },
    )
    assert created.status_code == 201, created.text
    model = created.json()["models"][0]
    assert model["context_window"] == 0
    assert model["max_output_tokens"] == 0
    assert model["thinking"] is None
    assert model["input_modalities"] == []
    assert model["application_context_window"] == 0
    assert model["application_max_output_tokens"] == 0

    database = Path(client.app.state.settings.data_dir) / "workbench.db"
    with sqlite3.connect(database) as connection:
        row = connection.execute(
            "SELECT context_window, max_output_tokens, thinking, input_modalities "
            "FROM provider_models WHERE provider_id = 'unknown-metadata'"
        ).fetchone()
    assert row == (0, 0, None, "[]")


def test_secret_values_stay_out_of_sqlite_dto_export_and_events(client, tmp_path):
    secret = "sk-sqlite-leak-canary"
    header_secret = "header-leak-canary"
    created = client.post(
        "/api/workbench/providers",
        json={
            "id": "secret-scan",
            "name": "Secret Scan",
            "protocol": "anthropic-messages",
            "base_url": "https://secret.example",
            "credential": secret,
            "default_headers": {"X-Api-Key": header_secret, "X-Trace": "safe-value"},
            "models": [{"id": "secret-model"}],
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["secret_configured"] is True
    assert body["secret_ref"] == "provider/secret-scan/api_key"
    assert "credential_preview" not in body
    assert body["default_headers"].get("X-Api-Key") in (None, "***")
    assert secret not in json.dumps(body)
    assert header_secret not in json.dumps(body)

    database = Path(client.app.state.settings.data_dir) / "workbench.db"
    raw = database.read_bytes()
    assert secret.encode() not in raw
    assert header_secret.encode() not in raw
    exported = client.get("/api/workbench/providers/export")
    assert exported.status_code == 200, exported.text
    assert secret not in exported.text
    assert header_secret not in exported.text
    yaml_export = client.get("/api/workbench/providers/export", params={"format": "yaml"})
    assert yaml_export.status_code == 200
    assert yaml_export.headers["content-type"].startswith("application/yaml")
    assert "providers:" in yaml_export.text
    assert secret not in yaml_export.text
    assert header_secret not in yaml_export.text

    bundle = client.app.state.providers.secret_bundle("secret-scan")
    assert bundle["api_key"] == secret
    assert bundle["headers"]["X-Api-Key"] == header_secret
    resolved = client.app.state.providers.resolved_headers("secret-scan")
    assert resolved == {"X-Trace": "safe-value", "X-Api-Key": header_secret}


def test_runtime_fingerprint_does_not_serialize_provider_secret(tmp_path):
    from config import Settings
    from runtime_adapter import OctopRuntime

    _, service, _ = _direct_service(tmp_path)
    service.create(
        ProviderRecord(
            id="fingerprint",
            name="Fingerprint",
            protocol="openai-chat",
            base_url="https://fingerprint.example/v1",
            default_headers={"X-Api-Key": "header-secret"},
            models=[ProviderModel(id="model-a")],
        ),
        "api-key-secret",
    )
    runtime = OctopRuntime(
        Settings(_env_file=None, data_dir=tmp_path / "runtime", runtime="octop"),
        service,
        DisabledObservability(),
    )
    expert = SimpleNamespace(provider_id="fingerprint", model="model-a", thinking=None)
    configs, fingerprints, provider_id, model = runtime._provider_configs(expert)
    assert provider_id == "fingerprint"
    assert model == "model-a"
    assert configs[0].api_key == "api-key-secret"
    assert configs[0].headers["X-Api-Key"] == "header-secret"
    serialized = json.dumps(fingerprints)
    assert "api-key-secret" not in serialized
    assert "header-secret" not in serialized


def test_legacy_yaml_and_credentials_import_once_with_backup_and_reference_validation(tmp_path):
    settings = _settings(tmp_path)
    _write_legacy(settings.data_dir, _legacy_provider(), {"legacy": "legacy-secret"})
    app = __import__("main").create_app(settings)
    with authorized_client(app) as client:
        providers = client.get("/api/workbench/providers").json()
        assert [item["id"] for item in providers] == ["legacy"]
        assert providers[0]["secret_configured"] is True
        assert client.get("/api/workbench/providers/export").text.find("legacy-secret") == -1
        marker = client.app.state.store.sessions()
        with marker as session:
            assert (
                session.execute(
                    __import__("sqlalchemy").text("SELECT count(*) FROM provider_config_imports")
                ).scalar_one()
                == 1
            )
        assert list(settings.data_dir.glob("providers.yaml.import-*.bak"))
        assert not (settings.data_dir / "credentials.json").exists()

    # 导入成功后即使旧 YAML 被篡改，普通启动也只读 SQLite；再次导入必须显式调用。
    (settings.data_dir / "providers.yaml").write_text("providers: [broken", encoding="utf-8")
    second = __import__("main").create_app(settings)
    with authorized_client(second) as client:
        assert [item["id"] for item in client.get("/api/workbench/providers").json()] == ["legacy"]


def test_legacy_import_conflict_and_invalid_config_keep_old_configuration(tmp_path):
    store, service, _ = _direct_service(tmp_path)
    legacy_path = store.data_dir / "providers.yaml"
    conflicting = _legacy_provider()
    conflicting["providers"].append({**conflicting["providers"][0], "name": "Other"})
    legacy_path.write_text(yaml.safe_dump(conflicting, sort_keys=False), encoding="utf-8")
    original = legacy_path.read_text(encoding="utf-8")
    with pytest.raises(WorkbenchError):
        service.import_legacy_config()
    assert legacy_path.read_text(encoding="utf-8") == original
    assert service.list() == []

    invalid = _legacy_provider()
    invalid["providers"][0]["protocol"] = "not-a-protocol"
    legacy_path.write_text(yaml.safe_dump(invalid, sort_keys=False), encoding="utf-8")
    with pytest.raises(WorkbenchError):
        service.import_legacy_config()
    assert service.list() == []


def test_legacy_import_rejects_missing_provider_references_and_rolls_back(tmp_path):
    settings = _settings(tmp_path)
    app = __import__("main").create_app(settings)
    with authorized_client(app) as client:
        with client.app.state.store.sessions.begin() as session:
            session.add(
                ExpertRecord(
                    id=new_id(),
                    name="引用缺失 Provider 的 Expert",
                    prompt="prompt",
                    model="missing-model",
                    provider_id="missing-provider",
                    agent_home=str(tmp_path / "experts" / "missing-provider"),
                )
            )
        _write_legacy(settings.data_dir, _legacy_provider(), {"legacy": "legacy-secret"})
        with pytest.raises(WorkbenchError):
            client.app.state.providers.import_legacy_config()
        assert client.app.state.providers.list() == []
        assert (settings.data_dir / "providers.yaml").exists()
        assert list(settings.data_dir.glob("providers.yaml.import-*.bak"))


def test_legacy_import_deduplicates_identical_entries(tmp_path):
    store, service, _ = _direct_service(tmp_path)
    payload = _legacy_provider()
    payload["providers"].append(dict(payload["providers"][0]))
    (store.data_dir / "providers.yaml").write_text(
        yaml.safe_dump(payload, sort_keys=False),
        encoding="utf-8",
    )
    result = service.import_legacy_config()
    assert result is not None and result["provider_count"] == 1
    assert [record.id for record in service.list()] == ["legacy"]


def test_secret_file_store_detects_corruption_permissions_and_serializes_concurrent_writes(tmp_path):
    store = SecretStore(tmp_path / "secrets", mode="file")
    store.set("provider/a/api_key", "a-value")
    store.path.write_text("{broken", encoding="utf-8")
    with pytest.raises(SecretStoreCorruptError):
        store.get("provider/a/api_key")

    if sys.platform != "win32":
        store.path.write_text("{}", encoding="utf-8")
        store.path.chmod(0o644)
        with pytest.raises(SecretStorePermissionError):
            store.get("provider/a/api_key")

    concurrent = SecretStore(tmp_path / "concurrent", mode="file")
    errors: list[BaseException] = []

    def writer(index: int) -> None:
        try:
            for round_number in range(15):
                concurrent.set(f"provider/{index}/api_key", f"value-{index}-{round_number}")
        except BaseException as exc:  # noqa: BLE001 - 测试线程需把异常带回主线程
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    for index in range(8):
        assert concurrent.get(f"provider/{index}/api_key") == f"value-{index}-14"
    assert (tmp_path / "concurrent" / "secrets.json.bak").exists()
    payload = json.loads((tmp_path / "concurrent" / "secrets.json").read_text(encoding="utf-8"))
    assert len(payload) == 8


def test_keychain_backend_roundtrip_never_falls_back_to_file(tmp_path):
    class Vault:
        data: dict[tuple[str, str], str] = {}

        @classmethod
        def get_password(cls, service, ref):
            return cls.data.get((service, ref))

        @classmethod
        def set_password(cls, service, ref, value):
            cls.data[(service, ref)] = value

        @classmethod
        def delete_password(cls, service, ref):
            cls.data.pop((service, ref), None)

    class Backend:
        name = "Fake Keychain"
        priority = 5

    class FakeKeyring(Vault):
        class errors:  # noqa: N801 - 模拟第三方模块命名
            class KeyringError(Exception):
                pass

        @staticmethod
        def get_keyring():
            return Backend()

    store = SecretStore(tmp_path / "keychain", mode="keychain", module=FakeKeyring)
    assert store.status.backend == "keychain"
    assert store.status.fallback is False
    store.set("provider/a/api_key", "keychain-value")
    assert store.get("provider/a/api_key") == "keychain-value"
    store.delete("provider/a/api_key")
    assert store.get("provider/a/api_key") is None
    assert not (tmp_path / "keychain" / "secrets.json").exists()


def test_keychain_probe_covers_three_platforms_and_visible_file_fallback(tmp_path):
    class Backend:
        name = "Fake OS Vault"
        priority = 5

    class FakeKeyring:
        class errors:  # noqa: N801 - 模拟第三方模块命名
            class KeyringError(Exception):
                pass

        @staticmethod
        def get_keyring():
            return Backend()

    for platform in ("win32", "darwin", "linux"):
        probe = probe_keychain(platform_name=platform, module=FakeKeyring)
        assert probe.available is True
        assert probe.backend == "Fake OS Vault"
        assert probe.platform == platform

    class UnavailableKeyring(FakeKeyring):
        @staticmethod
        def get_keyring():
            raise FakeKeyring.errors.KeyringError("locked")

    fallback = SecretStore(tmp_path / "fallback", module=UnavailableKeyring)
    assert fallback.status.backend == "file"
    assert fallback.status.fallback is True
    assert "钥匙串" in (fallback.status.warning or "")

    env_only = SecretStore(tmp_path / "env", mode="env", environment="production")
    with pytest.raises(SecretStoreUnavailableError):
        env_only.set("provider/x/api_key", "secret")


@pytest.mark.parametrize(
    ("protocol", "expected_path", "auth_header"),
    [
        ("openai-chat", "https://metadata.example/v1/models", "Authorization"),
        ("openai-responses", "https://metadata.example/v1/models", "Authorization"),
        ("anthropic-messages", "https://metadata.example/v1/models", "x-api-key"),
    ],
)
def test_discovery_metadata_and_secret_headers_across_protocols(
    client,
    monkeypatch,
    protocol,
    expected_path,
    auth_header,
):
    import providers as provider_module

    created = client.post(
        "/api/workbench/providers",
        json={
            "id": f"discover-{protocol}",
            "name": "Discover",
            "protocol": protocol,
            "base_url": "https://metadata.example",
            "credential": "discover-secret",
            "default_headers": {"X-Api-Key": "header-secret"},
        },
    )
    assert created.status_code == 201, created.text
    captured: list[dict] = []
    responses = [
        {
            "data": [
                {
                    "id": "model-a",
                    "name": "Model A",
                    "context_window": 64000,
                    "max_tokens": 4096,
                    "capabilities": {"input_modalities": ["text", "image"], "thinking": True},
                }
            ]
        },
        {"data": [{"id": "model-a"}]},
    ]

    class FakeResponse:
        status_code = 200

        def __init__(self, payload):
            self.content = json.dumps(payload).encode("utf-8")

        def json(self):
            return json.loads(self.content)

    class FakeClient:
        def __init__(self, **kwargs):
            captured.append({"kwargs": kwargs})

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, headers):
            captured[-1].update({"url": url, "headers": headers})
            return FakeResponse(responses[len(captured) - 1])

    monkeypatch.setattr(provider_module.httpx, "AsyncClient", FakeClient)
    discovered = client.post(
        "/api/workbench/providers/discover-models",
        json={
            "provider_id": f"discover-{protocol}",
            "protocol": protocol,
            "base_url": "https://metadata.example",
        },
    )
    assert discovered.status_code == 200, discovered.text
    model = discovered.json()["models"][0]
    assert model["context_window"] == 64000
    assert model["max_output_tokens"] == 4096
    assert model["input_modalities"] == ["text", "image"]
    assert model["thinking"] is True
    assert model["metadata_source"] == "discovered"
    assert captured[0]["url"] == expected_path
    assert captured[0]["headers"][auth_header] in {"discover-secret", "Bearer discover-secret"}
    assert captured[0]["headers"]["X-Api-Key"] == "header-secret"
    assert "header-secret" not in discovered.text

    manual = client.patch(
        f"/api/workbench/providers/discover-{protocol}",
        json={
            "models": [
                {
                    **model,
                    "context_window": 12345,
                    "max_output_tokens": 777,
                    "input_modalities": ["text"],
                    "metadata_source": "manual",
                }
            ]
        },
    )
    assert manual.status_code == 200, manual.text
    rediscovered = client.post(
        "/api/workbench/providers/discover-models",
        json={
            "provider_id": f"discover-{protocol}",
            "protocol": protocol,
            "base_url": "https://metadata.example",
        },
    )
    assert rediscovered.status_code == 200, rediscovered.text
    kept = rediscovered.json()["models"][0]
    assert kept["context_window"] == 12345
    assert kept["max_output_tokens"] == 777
    assert kept["input_modalities"] == ["text"]
    assert kept["metadata_source"] == "manual"


@pytest.mark.parametrize("form", ["keychain", "file", "env", "unavailable"])
def test_secret_store_status_http_serializes_every_backend_without_secret(
    client,
    tmp_path,
    monkeypatch,
    form,
):
    canary = "status-canary-secret"
    if form == "keychain":

        class Vault:
            data: dict[tuple[str, str], str] = {}

            @classmethod
            def get_password(cls, service, ref):
                return cls.data.get((service, ref))

            @classmethod
            def set_password(cls, service, ref, value):
                cls.data[(service, ref)] = value

            @classmethod
            def delete_password(cls, service, ref):
                cls.data.pop((service, ref), None)

        class Backend:
            name = "Fake Keychain"
            priority = 5

        class FakeKeyring(Vault):
            class errors:  # noqa: N801 - 模拟第三方模块命名
                class KeyringError(Exception):
                    pass

            @staticmethod
            def get_keyring():
                return Backend()

        store = SecretStore(tmp_path / form, mode="keychain", module=FakeKeyring)
        store.set("provider/test/api_key", canary)
    elif form == "file":
        store = SecretStore(tmp_path / form, mode="file")
        store.set("provider/test/api_key", canary)
    elif form == "env":
        monkeypatch.setenv("SYNCORE_SECRET_PROVIDER_TEST_API_KEY", canary)
        store = SecretStore(tmp_path / form, mode="env", environment="development")
    else:

        class UnavailableKeyring:
            class errors:  # noqa: N801 - 模拟第三方模块命名
                class KeyringError(Exception):
                    pass

            @staticmethod
            def get_keyring():
                raise UnavailableKeyring.errors.KeyringError("locked")

        store = SecretStore(tmp_path / form, mode="keychain", module=UnavailableKeyring)

    client.app.state.secret_store = store
    for path in (
        "/api/workbench/secret-store/status",
        "/api/workbench/providers/secret-store",
    ):
        response = client.get(path)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["backend"] == form
        assert set(body) == {"backend", "secure", "platform", "fallback", "warning"}
        assert canary not in response.text


def test_provider_delete_rejects_conversation_and_run_references(client):
    created = client.post(
        "/api/workbench/providers",
        json={
            "id": "referenced",
            "name": "Referenced",
            "protocol": "openai-chat",
            "base_url": "https://referenced.example/v1",
            "models": [{"id": "m1"}],
        },
    )
    assert created.status_code == 201
    conversation = client.get("/api/workbench/bootstrap").json()["snapshot"]["conversation"]
    selected = client.patch(
        f"/api/workbench/conversations/{conversation['id']}/model",
        json={"provider_id": "referenced", "model": "m1", "thinking": None},
    )
    assert selected.status_code == 200, selected.text
    client.app.state.store.create_run(conversation["id"], "referenced-active-0001", "hello")
    denied = client.delete("/api/workbench/providers/referenced")
    assert denied.status_code == 409
    assert denied.json()["error"]["code"] == "provider_in_use"
