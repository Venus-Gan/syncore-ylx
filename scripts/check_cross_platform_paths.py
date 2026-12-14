"""检查测试代码是否硬编码 POSIX 绝对路径，避免只在 Windows CI 暴露。"""

from __future__ import annotations

import argparse
import ast
import os
import re
import sys
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED_DIRS = frozenset(
    {
        ".git",
        ".local",
        ".pnpm-store",
        ".pytest_cache",
        ".pytest_tmp",
        ".scratch",
        ".var",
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
    return (
        path.name.startswith("test_")
        or path.name == "conftest.py"
        or "tests" in path.parts
    )


def _iter_sources(root: Path, suffix: str) -> Iterator[Path]:
    # 在进入子目录前剪枝，避免遍历本地缓存和隔离包中的第三方文件。
    if any(part in EXCLUDED_DIRS for part in root.parts):
        return
    for directory, subdirs, files in os.walk(root):
        subdirs[:] = [name for name in subdirs if name not in EXCLUDED_DIRS]
        for name in files:
            if name.endswith(suffix):
                yield Path(directory) / name


def _iter_test_files(root: Path) -> Iterator[Path]:
    if root.is_file():
        if root.suffix == ".py":
            yield root
        return
    for path in _iter_sources(root, ".py"):
        if _is_test_file(path):
            yield path


def _enclosing_functions(
    tree: ast.AST,
) -> list[tuple[ast.AST, ast.FunctionDef | ast.AsyncFunctionDef]]:
    pairs: list[tuple[ast.AST, ast.FunctionDef | ast.AsyncFunctionDef]] = []
    for func in ast.walk(tree):
        if isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for child in ast.walk(func):
                if child is not func:
                    pairs.append((child, func))
    return pairs


def _function_is_posix_guarded(
    func: ast.FunctionDef | ast.AsyncFunctionDef, source: str
) -> bool:
    decorators = "".join(
        ast.get_source_segment(source, d) or "" for d in func.decorator_list
    )
    body = ast.get_source_segment(source, func) or ""
    markers = (
        "sys.platform",
        "platform.system",
        "os.name",
        "POSIX_ONLY",
        "assert_private_mode",
        "assert_mode",
    )
    blob = decorators + "\n" + body
    return any(marker in blob for marker in markers)


def _find_python_mode_violations(tree: ast.AST, path: Path, source: str) -> list[str]:
    enclosing = _enclosing_functions(tree)
    violations: list[str] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Attribute) and node.attr == "st_mode"):
            continue
        func = next((fn for child, fn in enclosing if child is node), None)
        if func is not None and _function_is_posix_guarded(func, source):
            continue
        violations.append(
            f"{_display(path)}:{node.lineno}: 测试中直接断言 st_mode/权限位；"
            "Windows 没有 POSIX mode 位，请用 POSIX_ONLY 跳过或 assert_private_mode/assert_mode"
        )
    return violations


def _iter_typescript_tests(root: Path) -> Iterator[Path]:
    if root.is_file():
        if root.suffix == ".ts" and (
            "tests" in root.parts or root.name.endswith((".spec.ts", ".test.ts"))
        ):
            yield root
        return
    for path in _iter_sources(root, ".ts"):
        if "tests" in path.parts or path.name.endswith((".spec.ts", ".test.ts")):
            yield path


# Windows 的 venv 解释器位于 Scripts/，硬编码 POSIX bin/ 会在 Windows 上 ENOENT。
_TS_VENV_BIN_PATTERNS = (
    re.compile(r"\.venv[/\\]bin\b"),
    re.compile(r"['\"]\.venv['\"]\s*,\s*['\"]bin['\"]"),
)


def _find_typescript_violations(path: Path) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return [f"{_display(path)}: 无法读取：{exc}"]
    for pattern in _TS_VENV_BIN_PATTERNS:
        match = pattern.search(text)
        if match:
            line = text.count("\n", 0, match.start()) + 1
            return [
                (
                    f"{_display(path)}:{line}: 测试中硬编码 POSIX venv 路径 .venv/bin；"
                    "Windows 上应为 Scripts/python.exe，请按 process.platform 分支"
                )
            ]
    return []


def _handle_closed_in_finally(tree: ast.AST, name: str) -> bool:
    """只接受 AST 中 finally 块的真实 close 调用，注释不算。"""

    for candidate in ast.walk(tree):
        if not isinstance(candidate, ast.Try):
            continue
        for statement in candidate.finalbody:
            for node in ast.walk(statement):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "close"
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == name
                ):
                    return True
    return False


def _is_closing_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    if isinstance(node.func, ast.Name):
        return node.func.id == "closing"
    return (
        isinstance(node.func, ast.Attribute)
        and node.func.attr == "closing"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "contextlib"
    )


def _sqlite_connect_violation(node: ast.Call) -> bool:
    return (
        isinstance(node.func, ast.Attribute)
        and node.func.attr == "connect"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "sqlite3"
    )


_RUNTIME_HOME_MARKERS = (
    ".octop",
    "memory.sqlite",
    "checkpoints.sqlite",
    "runtime_home",
    "runtime/",
)


def _assignment_sources(tree: ast.AST, source: str) -> dict[str, str]:
    assignments: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            value = ast.get_source_segment(source, node.value) or ""
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assignments[target.id] = value
        elif (
            isinstance(node, ast.AnnAssign)
            and node.value is not None
            and isinstance(node.target, ast.Name)
        ):
            assignments[node.target.id] = (
                ast.get_source_segment(source, node.value) or ""
            )
    return assignments


def _touches_runtime_home(
    node: ast.Call, source: str, assignments: dict[str, str]
) -> bool:
    """识别直接路径和简单变量赋值推导出的 runtime Home SQLite。"""

    def matches(segment: str, seen: set[str]) -> bool:
        if any(marker in segment for marker in _RUNTIME_HOME_MARKERS):
            return True
        try:
            expression = ast.parse(segment, mode="eval")
        except SyntaxError:
            return False
        for item in ast.walk(expression):
            if (
                not isinstance(item, ast.Name)
                or item.id in seen
                or item.id not in assignments
            ):
                continue
            assigned = assignments[item.id]
            if matches(assigned, seen | {item.id}):
                return True
        return False

    return matches(ast.get_source_segment(source, node) or "", set())


def _find_violations(path: Path) -> list[str]:
    """只做两件事：拒绝硬编码 POSIX 绝对路径、拒绝 with sqlite3.connect(...) 不关闭连接。"""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError) as exc:
        return [f"{_display(path)}: 无法解析：{exc}"]

    source = path.read_text(encoding="utf-8")
    violations: list[str] = []
    assignments = _assignment_sources(tree, source)
    with_handles: set[str] = set()
    with_context_calls: set[int] = set()
    closing_calls: set[int] = set()
    assign_closed: set[int] = set()
    assign_handles: dict[int, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.With):
            for item in node.items:
                if _is_closing_call(item.context_expr):
                    for argument in item.context_expr.args:
                        for nested in ast.walk(argument):
                            if isinstance(nested, ast.Call):
                                closing_calls.add(id(nested))
                if (
                    isinstance(item.context_expr, ast.Call)
                    and _sqlite_connect_violation(item.context_expr)
                    and _touches_runtime_home(item.context_expr, source, assignments)
                ):
                    with_context_calls.add(id(item.context_expr))
                    if isinstance(item.optional_vars, ast.Name):
                        with_handles.add(item.optional_vars.id)
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call)
            and len(node.targets) == 1
        ):
            target = node.targets[0]
            if (
                isinstance(target, ast.Name)
                and _sqlite_connect_violation(node.value)
                and _touches_runtime_home(node.value, source, assignments)
            ):
                assign_handles[id(node.value)] = target.id
        if not isinstance(node, ast.Call):
            continue
        if node.args:
            first = node.args[0]
            if (
                isinstance(node.func, ast.Name)
                and node.func.id == "Path"
                and isinstance(first, ast.Constant)
                and isinstance(first.value, str)
                and first.value.startswith("/")
            ):
                violations.append(
                    f"{_display(path)}:{node.lineno}: 测试中硬编码 POSIX 绝对路径 "
                    f"{first.value!r}；请改用 tmp_path 或 Path.cwd().anchor"
                )
    for call_id, name in assign_handles.items():
        if _handle_closed_in_finally(tree, name):
            assign_closed.add(call_id)
    for node in ast.walk(tree):
        if (
            not isinstance(node, ast.Call)
            or not _sqlite_connect_violation(node)
            or not _touches_runtime_home(node, source, assignments)
        ):
            continue
        if (
            id(node) in with_context_calls
            or id(node) in closing_calls
            or id(node) in assign_closed
        ):
            continue
        violations.append(
            f"{_display(path)}:{node.lineno}: 测试中 sqlite3.connect 未显式 close；"
            "Windows 上 with 只提交事务不关闭连接，会触发 WinError 32。"
            "请改为 connection = sqlite3.connect(...) 并在 finally: connection.close()"
        )
    for name in sorted(with_handles):
        if not _handle_closed_in_finally(tree, name):
            violations.append(
                f"{_display(path)}: 测试中 with sqlite3.connect(...) as {name} 不会关闭连接，"
                "Windows 上会触发 WinError 32；请改为显式 close。"
            )
    violations.extend(_find_python_mode_violations(tree, path, source))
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
    roots = [path.resolve() for path in args.roots] or [
        ROOT,
        ROOT / "app" / "backend" / "src" / "runtime_fake.py",
    ]

    violations: list[str] = []
    scanned = 0
    for root in roots:
        for path in _iter_test_files(root):
            scanned += 1
            violations.extend(_find_violations(path))
        for ts_path in _iter_typescript_tests(root):
            scanned += 1
            violations.extend(_find_typescript_violations(ts_path))

    if violations:
        print("\n".join(violations), file=sys.stderr)
        return 1
    print(f"跨平台路径检查通过（{scanned} 个测试文件）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
