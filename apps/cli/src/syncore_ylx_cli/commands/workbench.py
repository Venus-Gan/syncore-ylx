"""Agent 工作台开发命令编排，不承载业务逻辑。"""

from collections.abc import Iterable
from pathlib import Path
import os
import subprocess
import sys

import typer

from syncore_ylx_cli.commands.doctor import find_project_root


def project_root() -> Path:
    root = find_project_root(Path.cwd())
    if root is None:
        typer.echo("未定位到 syncore-ylx 仓库根目录。")
        raise typer.Exit(1)
    os.environ.setdefault("UV_CACHE_DIR", str(root / "apps" / "web" / "backend" / ".venv" / "uv-cache"))
    os.environ.setdefault("UV_DEFAULT_INDEX", "https://pypi.org/simple")
    os.environ.setdefault("PNPM_STORE_DIR", str(root / ".tools" / "pnpm-store"))
    os.environ.setdefault("PNPM_HOME", str(root / ".tools" / "pnpm-home"))
    return root


def run_steps(steps: Iterable[list[str]], cwd: Path) -> int:
    for step in steps:
        typer.echo("+ " + " ".join(step))
        env = os.environ.copy()
        env.pop("VIRTUAL_ENV", None)
        node24 = os.environ.get("NODE24_BIN")
        if node24:
            env["PATH"] = str(Path(node24).parent) + os.pathsep + env.get("PATH", "")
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
        [uv, "sync", "--frozen", "--directory", "apps/web/backend"],
        [pnpm, "install", "--frozen-lockfile"],
    ], root))


def dev() -> None:
    """联合启动本地 FastAPI 与 Vite 工作台。"""
    root = project_root()
    finish(run_steps([[sys.executable, "apps/web/scripts/dev.py"]], root))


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
    finish(run_steps([
        [uv, "run", "--directory", "apps/web/backend", "--no-sync", "--frozen", "pytest"],
        [uv, "run", "--directory", "packages/contracts", "--no-sync", "--frozen", "pytest"],
        [pnpm, "--filter", "@syncore-ylx/web", "typecheck"],
        [pnpm, "--filter", "@syncore-ylx/web", "test"],
        [sys.executable, "scripts/check_ui.py"],
        [sys.executable, "scripts/check_docs.py"],
    ], root))
