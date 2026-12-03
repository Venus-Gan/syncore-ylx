"""本地开发环境诊断命令。"""

from dataclasses import dataclass
from pathlib import Path
import shutil
import subprocess
import sys

import typer


@dataclass(frozen=True)
class ToolRequirement:
    """一个需要进入 PATH 的开发工具。"""

    name: str
    executable: str


TOOL_REQUIREMENTS = (
    ToolRequirement("uv", "uv"),
    ToolRequirement("Node.js", "node"),
    ToolRequirement("pnpm", "pnpm"),
    ToolRequirement("Rust", "rustc"),
    ToolRequirement("Cargo", "cargo"),
    ToolRequirement("Docker", "docker"),
    ToolRequirement("Git", "git"),
)


def find_project_root(start: Path) -> Path | None:
    """从当前目录向上查找仓库，避免依赖固定的安装路径。"""
    current = start.resolve()
    for candidate in (current, *current.parents):
        if (candidate / "README.md").is_file() and (candidate / "apps/cli/pyproject.toml").is_file():
            return candidate
    return None


def read_tool_version(executable: str) -> str:
    """读取工具实际版本，不根据尚未确定的最低版本作判断。"""
    try:
        result = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "版本读取失败"
    output = result.stdout.strip() or result.stderr.strip()
    if result.returncode != 0 or not output:
        return "版本读取失败"
    return output.splitlines()[0][:200]


def run_doctor(start: Path | None = None) -> int:
    """输出环境检查结果；缺少必要工具时返回非零退出码。"""
    project_root = find_project_root(start or Path.cwd())
    typer.echo(f"Python: {sys.executable} ({sys.version.split()[0]})")
    typer.echo(f"项目目录: {project_root or '未定位，仅检查 PATH 工具'}")

    missing: list[str] = []
    for requirement in TOOL_REQUIREMENTS:
        executable = shutil.which(requirement.executable)
        if executable:
            tool_version = read_tool_version(executable)
            typer.echo(f"通过  {requirement.name}: {executable} | {tool_version}")
        else:
            typer.echo(f"缺失  {requirement.name}: 未找到 {requirement.executable}")
            missing.append(requirement.name)

    if missing:
        typer.echo(f"环境不完整，缺少：{', '.join(missing)}")
        return 1
    typer.echo("环境检查通过。")
    return 0


def doctor() -> None:
    """检查 Python、项目位置及必要的本地开发工具。"""
    exit_code = run_doctor()
    if exit_code:
        raise typer.Exit(exit_code)
