"""ylx 命令行入口。"""

from importlib.metadata import PackageNotFoundError, version
from typing import Annotated

import typer

from syncore_ylx_cli.commands.doctor import doctor
from syncore_ylx_cli.commands.workbench import dev, generate_contracts, install_hooks, setup, test

app = typer.Typer(
    help="syncore-ylx 项目开发、调试和运维命令。",
    no_args_is_help=True,
)
app.command()(doctor)
app.command()(setup)
app.command()(dev)
app.command()(test)
app.command("install-hooks")(install_hooks)
generate_app = typer.Typer(help="从事实源生成项目产物。")
app.add_typer(generate_app, name="generate")
generate_app.command("contracts")(generate_contracts)


def _version_callback(show_version: bool) -> None:
    if not show_version:
        return
    try:
        cli_version = version("syncore-ylx-cli")
    except PackageNotFoundError:
        cli_version = "未安装"
    typer.echo(f"ylx {cli_version}")
    raise typer.Exit()


@app.callback()
def root(
    show_version: Annotated[
        bool,
        typer.Option("--version", help="显示 CLI 版本。", callback=_version_callback, is_eager=True),
    ] = False,
) -> None:
    """ylx 全局选项。"""
