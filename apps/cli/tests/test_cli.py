from pathlib import Path
import subprocess
from unittest.mock import patch

from typer.testing import CliRunner

from syncore_ylx_cli.commands.doctor import (
    TOOL_REQUIREMENTS,
    find_project_root,
    read_tool_version,
    run_doctor,
)
from syncore_ylx_cli.main import app


runner = CliRunner()


def test_version_reports_installed_package() -> None:
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert result.stdout.strip() == "ylx 0.1.0"


def test_help_lists_doctor() -> None:
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    assert "doctor" in result.stdout


def test_find_project_root_from_nested_directory(tmp_path: Path) -> None:
    nested = tmp_path / "apps/cli"
    nested.mkdir(parents=True)
    (tmp_path / "README.md").write_text("# syncore-ylx\n", encoding="utf-8")
    (nested / "pyproject.toml").touch()

    assert find_project_root(nested) == tmp_path


def test_doctor_succeeds_when_all_tools_exist(tmp_path: Path) -> None:
    with (
        patch("syncore_ylx_cli.commands.doctor.shutil.which", return_value="/usr/bin/tool"),
        patch("syncore_ylx_cli.commands.doctor.read_tool_version", return_value="tool 1.0.0"),
    ):
        assert run_doctor(tmp_path) == 0


def test_doctor_reports_each_missing_tool(tmp_path: Path) -> None:
    def missing_uv(executable: str) -> str | None:
        return None if executable == "uv" else "/usr/bin/tool"

    with (
        patch("syncore_ylx_cli.commands.doctor.shutil.which", side_effect=missing_uv),
        patch("syncore_ylx_cli.commands.doctor.read_tool_version", return_value="tool 1.0.0"),
    ):
        assert run_doctor(tmp_path) == 1


def test_tool_requirements_have_unique_executables() -> None:
    executables = [requirement.executable for requirement in TOOL_REQUIREMENTS]

    assert len(executables) == len(set(executables))


def registered_command_names() -> set[str]:
    return {
        command.name or command.callback.__name__
        for command in app.registered_commands
        if command.callback is not None
    }


def test_registered_commands_are_documented() -> None:
    project_root = Path(__file__).resolve().parents[3]
    overview = (project_root / "docs/modules/cli/overview.md").read_text(encoding="utf-8")

    for command_name in registered_command_names():
        assert f"`ylx {command_name}`" in overview
    assert "`ylx --version`" in overview
    assert "`ylx --help`" in overview


def test_planned_commands_are_not_registered_early() -> None:
    planned = {"setup", "dev", "generate", "test", "logs", "db"}

    assert planned.isdisjoint(registered_command_names())


def test_runbook_lists_currently_available_commands() -> None:
    project_root = Path(__file__).resolve().parents[3]
    runbook = (project_root / "docs/runbooks/cli.md").read_text(encoding="utf-8")

    for command in ("ylx --help", "ylx --version", "ylx doctor"):
        assert command in runbook


@patch("syncore_ylx_cli.commands.doctor.subprocess.run")
def test_read_tool_version_returns_first_output_line(mock_run) -> None:
    mock_run.return_value = subprocess.CompletedProcess(
        args=["tool", "--version"],
        returncode=0,
        stdout="tool 1.2.3\nadditional details\n",
        stderr="",
    )

    assert read_tool_version("/usr/bin/tool") == "tool 1.2.3"
    mock_run.assert_called_once_with(
        ["/usr/bin/tool", "--version"],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
