import os
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from syncore_ylx_cli.main import app


runner = CliRunner()
ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def default_tool_environment():
    with patch.dict(os.environ, {"UV_BIN": "uv", "PNPM_BIN": "pnpm"}, clear=False):
        yield


def test_setup_runs_frozen_backend_and_frontend_installs(tmp_path: Path):
    with (
        patch("syncore_ylx_cli.commands.workbench.project_root", return_value=tmp_path),
        patch("syncore_ylx_cli.commands.workbench.run_steps", return_value=0) as run,
    ):
        result = runner.invoke(app, ["setup"])

    assert result.exit_code == 0
    steps = run.call_args.args[0]
    assert "uv sync --frozen --directory app/backend" in " ".join(steps[0])
    assert steps[1] == ["pnpm", "install", "--frozen-lockfile"]


def test_dev_delegates_to_joint_script(tmp_path: Path):
    with (
        patch("syncore_ylx_cli.commands.workbench.project_root", return_value=tmp_path),
        patch("syncore_ylx_cli.commands.workbench.run_steps", return_value=0) as run,
    ):
        result = runner.invoke(app, ["dev"])

    assert result.exit_code == 0
    assert run.call_args.args[0][0][1:] == ["app/scripts/dev.py"]


def test_generate_contracts_uses_real_generator(tmp_path: Path):
    with (
        patch("syncore_ylx_cli.commands.workbench.project_root", return_value=tmp_path),
        patch("syncore_ylx_cli.commands.workbench.run_steps", return_value=0) as run,
    ):
        result = runner.invoke(app, ["generate", "contracts"])

    assert result.exit_code == 0
    assert run.call_args.args[0] == [["pnpm", "generate:contracts"]]


def test_test_covers_changed_module_consumers_and_contracts(tmp_path: Path):
    with (
        patch("syncore_ylx_cli.commands.workbench.project_root", return_value=tmp_path),
        patch("syncore_ylx_cli.commands.workbench.run_steps", return_value=0) as run,
    ):
        result = runner.invoke(app, ["test"])

    assert result.exit_code == 0
    steps = run.call_args.args[0]
    assert "app/backend" in steps[0]
    assert "packages/contracts" in steps[1]
    assert steps[2][-1] == "typecheck"
    assert steps[3][-1] == "test"
    assert steps[-4][1:] == ["scripts/check_cross_platform_paths.py"]
    assert steps[-3][1:] == ["scripts/verify_cross_platform_registry.py"]
    assert steps[-2][1:] == ["scripts/check_boundaries.py"]
    assert steps[-1][1:] == ["scripts/check_internal_architecture.py"]


def test_test_cleans_legacy_pytest_tmp_before_running(tmp_path: Path):
    stale = tmp_path / "app/backend/.pytest_tmp"
    stale.mkdir(parents=True)
    (stale / "stale.txt").write_text("stale", encoding="utf-8")

    def assert_cleaned(steps, cwd):
        assert not stale.exists()
        return 0

    with (
        patch("syncore_ylx_cli.commands.workbench.project_root", return_value=tmp_path),
        patch("syncore_ylx_cli.commands.workbench.run_steps", side_effect=assert_cleaned),
    ):
        result = runner.invoke(app, ["test"])

    assert result.exit_code == 0
    assert not stale.exists()


def test_nonzero_step_is_propagated(tmp_path: Path):
    with patch("syncore_ylx_cli.commands.workbench.project_root", return_value=tmp_path):
        with patch("syncore_ylx_cli.commands.workbench.run_steps", return_value=7):
            result = runner.invoke(app, ["test"])

    assert result.exit_code == 7
def test_install_hooks_sets_repo_hooks_path(tmp_path: Path):
    hooks = tmp_path / ".githooks"
    hooks.mkdir()
    (hooks / "pre-commit").write_text("#!/bin/sh\n", encoding="utf-8")
    with (
        patch("syncore_ylx_cli.commands.workbench.project_root", return_value=tmp_path),
        patch("syncore_ylx_cli.commands.workbench.run_steps", return_value=0) as run,
    ):
        result = runner.invoke(app, ["install-hooks"])

    assert result.exit_code == 0
    assert run.call_args.args[0] == [["git", "config", "core.hooksPath", ".githooks"]]


def test_install_hooks_fails_without_hook_file(tmp_path: Path):
    with patch("syncore_ylx_cli.commands.workbench.project_root", return_value=tmp_path):
        result = runner.invoke(app, ["install-hooks"])

    assert result.exit_code == 1