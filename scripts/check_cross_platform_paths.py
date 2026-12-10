#!/usr/bin/env python3
"""检查测试代码是否硬编码 POSIX 绝对路径，避免只在 Windows CI 暴露。"""

from __future__ import annotations

import argparse
import ast
import sys
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED_DIRS = frozenset(
    {
        ".git",
        ".local",
        ".pytest_cache",
        ".pytest_tmp",
        ".scratch",
        ".venv",
        "__pycache__",
        "build",
        "dist",
        "node_modules",
        "venv",
    }
)


def _display(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _is_test_file(path: Path) -> bool:
    return path.name.startswith("test_") or path.name == "conftest.py" or "tests" in path.parts


def _iter_test_files(root: Path) -> Iterator[Path]:
    if root.is_file():
        if root.suffix == ".py":
            yield root
        return
    for path in root.rglob("*.py"):
        if any(part in EXCLUDED_DIRS for part in path.parts):
            continue
        if _is_test_file(path):
            yield path


def _call_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _find_hardcoded_paths(path: Path) -> list[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError) as exc:
        return [f"{_display(path)}: 无法解析：{exc}"]

    violations = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or _call_name(node.func) != "Path" or not node.args:
            continue
        first = node.args[0]
        if not isinstance(first, ast.Constant) or not isinstance(first.value, str):
            continue
        if first.value.startswith("/"):
            violations.append(
                f"{_display(path)}:{node.lineno}: 测试中硬编码 POSIX 绝对路径 "
                f"{first.value!r}；请改用 tmp_path 或 Path.cwd().anchor"
            )
    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="检查测试代码中的 POSIX 绝对路径，防止 Windows CI 路径语义漂移。"
    )
    parser.add_argument(
        "roots",
        nargs="*",
        type=Path,
        help="要扫描的目录或文件；缺省扫描仓库根目录下的测试文件。",
    )
    args = parser.parse_args(argv)
    roots = [path.resolve() for path in args.roots] or [ROOT]

    violations: list[str] = []
    scanned = 0
    for root in roots:
        for path in _iter_test_files(root):
            scanned += 1
            violations.extend(_find_hardcoded_paths(path))

    if violations:
        print("\n".join(violations), file=sys.stderr)
        return 1
    print(f"跨平台路径检查通过（{scanned} 个测试文件）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
