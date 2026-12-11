"""Agent 工作台开发命令编排，不承载业务逻辑。"""

from collections.abc import Iterable
from pathlib import Path
import os
import shutil
import subprocess
import sys

import typer

from syncore_ylx_cli.commands.doctor import find_project_root


def project_root() -> Path:
    root = find_project_root(Path.cwd())
    if root is None:
        typer.echo("未定位到 syncore-ylx 仓库根目录。")
        raise typer.Exit(1)
    # 下载镜像由使用者按网络环境自行选择，项目不固定镜像源。
    return root


PYTEST_TMP_PATHS = (
    "app/backend/.pytest_tmp",
    "packages/contracts/.pytest_tmp",
    "apps/cli/.pytest_tmp",
)


def clean_pytest_tmp(root: Path) -> None:
    """清理旧固定 basetemp，避免中断后的残留影响下一次测试。"""
    for relative in PYTEST_TMP_PATHS:
        shutil.rmtree(root / relative, ignore_errors=True)


def run_steps(steps: Iterable[list[str]], cwd: Path) -> int:
    for step in steps:
        typer.echo("+ " + " ".join(step))
        env = os.environ.copy()
        env.pop("VIRTUAL_ENV", None)
        result = subprocess.run(step, cwd=cwd, check=False, env=env)
        if result.returncode:
            return result.returncode
    return 0


def finish(exit_code: int) -> None:
    if exit_code:
        raise typer.Exit(exit_code)


def setup() -> None:
    """安装工作台前后端锁定依赖。"""
    root = project_root()
    uv = os.environ.get("UV_BIN", "uv")
    pnpm = os.environ.get("PNPM_BIN", "pnpm")
    finish(run_steps([
        [uv, "sync", "--frozen", "--directory", "app/backend"],
        [pnpm, "install", "--frozen-lockfile"],
    ], root))


def install_hooks() -> None:
    """启用仓库内 .githooks，让提交前就执行跨平台静态检查。"""
    root = project_root()
    hook = root / ".githooks" / "pre-commit"
    if not hook.is_file():
        typer.echo("缺少 .githooks/pre-commit，无法启用提交前检查。")
        raise typer.Exit(1)
    finish(run_steps([["git", "config", "core.hooksPath", ".githooks"]], root))
    typer.echo("已启用 .githooks；提交前会运行 scripts/check_cross_platform_paths.py")


def dev() -> None:
    """联合启动本地 FastAPI 与 Vite 工作台。"""
    root = project_root()
    finish(run_steps([[sys.executable, "app/scripts/dev.py"]], root))


def generate_contracts() -> None:
    """生成工作台 OpenAPI 与 TypeScript 契约产物。"""
    root = project_root()
    pnpm = os.environ.get("PNPM_BIN", "pnpm")
    finish(run_steps([[pnpm, "generate:contracts"]], root))


def test() -> None:
    """执行当前 P0 模块、直接调用方与契约检查。"""
    root = project_root()
    uv = os.environ.get("UV_BIN", "uv")
    pnpm = os.environ.get("PNPM_BIN", "pnpm")
    clean_pytest_tmp(root)
    finish(run_steps([
        [uv, "run", "--directory", "app/backend", "--no-sync", "--frozen", "pytest"],
        [uv, "run", "--directory", "packages/contracts", "--no-sync", "--frozen", "pytest"],
        [pnpm, "--filter", "@syncore-ylx/web", "typecheck"],
        [pnpm, "--filter", "@syncore-ylx/web", "test"],
        [sys.executable, "scripts/check_ui.py"],
        [sys.executable, "scripts/check_docs.py"],
        [sys.executable, "scripts/check_toolchain.py"],
        [sys.executable, "scripts/check_cross_platform_paths.py"],
        [sys.executable, "scripts/verify_cross_platform_registry.py"],
        [sys.executable, "scripts/check_boundaries.py"],
        [sys.executable, "scripts/check_internal_architecture.py"],
    ], root))
