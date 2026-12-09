from __future__ import annotations

import ast
from pathlib import Path

import pytest

from config import Settings
from observability import DisabledObservability
from runtime_adapter import OctopRuntime, create_runtime


def test_octop_runtime_requires_explicit_provider_and_observability(tmp_path):
    settings = Settings(_env_file=None, data_dir=tmp_path / "data", runtime="octop")

    with pytest.raises(TypeError):
        OctopRuntime(settings)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        OctopRuntime(settings, providers=object())  # type: ignore[call-arg]


def test_create_runtime_requires_explicit_collaborators(tmp_path):
    settings = Settings(_env_file=None, data_dir=tmp_path / "data", runtime="octop")

    with pytest.raises(TypeError):
        create_runtime(settings)  # type: ignore[call-arg]


def test_octop_runtime_constructor_does_not_bootstrap_database(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    settings = Settings(_env_file=None, data_dir=data_dir, runtime="octop")
    side_effects: list[str] = []

    monkeypatch.setattr(
        "migrations_runner.run_migrations",
        lambda *_args, **_kwargs: side_effects.append("migrations"),
    )
    monkeypatch.setattr(
        "secret_store.SecretStore",
        lambda *_args, **_kwargs: side_effects.append("secret_store"),
    )
    monkeypatch.setattr(
        "store.WorkbenchStore",
        lambda *_args, **_kwargs: side_effects.append("store"),
    )

    runtime = OctopRuntime(
        settings,
        providers=object(),
        observability=DisabledObservability(),
    )

    assert runtime.providers is not None
    assert side_effects == []
    assert not data_dir.exists()


def test_coordinator_imports_application_runtime_port_not_concrete_adapter():
    coordinator = Path(__file__).resolve().parents[1] / "src" / "coordinator.py"
    tree = ast.parse(coordinator.read_text(encoding="utf-8"))
    imported_modules = {
        node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module is not None
    }

    assert "application.runs.ports" in imported_modules
    assert "runtime_adapter" not in imported_modules
