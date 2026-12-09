"""Python import 的纯 AST 发现与模块解析。

本模块不读取策略、不判断分层，只把一条 import 归一化为仓库内部模块；
交付根检查与后端内部检查共用这一份解析能力，避免两套相对导入算法漂移。
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path


class ImportResolutionError(ValueError):
    """相对导入超出顶层包，无法归一化为绝对模块。"""


@dataclass(frozen=True)
class ImportRef:
    """一条可定位的 import 语句；from import 的 names 保留原始符号列表。"""

    path: Path
    line: int
    source_module: str
    is_from: bool
    module: str | None
    level: int
    names: tuple[str, ...]


def module_for_file(source_root: Path, path: Path) -> str | None:
    """把文件映射为 dotted module；支持普通包、命名空间包与 __init__.py。"""
    try:
        relative = path.resolve().relative_to(source_root.resolve())
    except ValueError:
        return None
    if relative.suffix != ".py":
        return None
    parts = list(relative.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    if not parts:
        return None
    return ".".join(parts)


def iter_imports(source_root: Path, path: Path) -> Iterator[ImportRef]:
    """解析文件中的全部静态 import；语法错误向调用方抛出。"""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    yield from imports_from_tree(source_root, path, tree)


def imports_from_tree(source_root: Path, path: Path, tree: ast.AST) -> Iterator[ImportRef]:
    """从已解析的 AST 生成 import 引用，供已负责 SyntaxError 的扫描器复用。"""
    source_module = module_for_file(source_root, path) or ""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield ImportRef(path, node.lineno, source_module, False, alias.name, 0, ())
        elif isinstance(node, ast.ImportFrom):
            yield ImportRef(
                path,
                node.lineno,
                source_module,
                True,
                node.module,
                node.level,
                tuple(alias.name for alias in node.names),
            )


def absolute_base(ref: ImportRef) -> str | None:
    """把绝对/相对 import 归一化为不包含 from 别名的基础模块。"""
    if ref.level == 0:
        return ref.module or ""
    if not ref.source_module:
        return None
    parts = ref.source_module.split(".")
    package = parts if ref.path.name == "__init__.py" else parts[:-1]
    trim = ref.level - 1
    if trim >= len(package):
        return None
    package = package[: len(package) - trim]
    if ref.module:
        package.extend(ref.module.split("."))
    return ".".join(package)


def candidate_modules(ref: ImportRef) -> tuple[str, ...]:
    """返回语句候选模块（含符号别名）；仅供需要保持诊断范围的调用方使用。"""
    base = absolute_base(ref)
    if base is None:
        return ()
    candidates = [base] if base else []
    for name in ref.names:
        if name == "*":
            continue
        candidates.append(f"{base}.{name}" if base else name)
    return tuple(dict.fromkeys(candidates))


def _module_exists(source_root: Path, module: str) -> bool:
    candidate = source_root.joinpath(*module.split("."))
    return candidate.with_suffix(".py").is_file() or (candidate / "__init__.py").is_file()


def internal_targets(source_root: Path, ref: ImportRef) -> tuple[str, ...]:
    """返回语句实际触达且存在于 source_root 的内部模块，按模块去重排序。

    from package import name 同时触达 package 与 name 子模块（当后者存在）；
    name 是普通符号时只保留 package，不把符号名误当成模块。
    """
    base = absolute_base(ref)
    if base is None:
        raise ImportResolutionError(
            f"{ref.path}:{ref.line}: 相对导入超出来源包（source={ref.source_module or '<unknown>'}）"
        )
    targets: set[str] = set()
    if base and _module_exists(source_root, base):
        targets.add(base)
    for name in ref.names:
        if name == "*":
            continue
        candidate = f"{base}.{name}" if base else name
        if _module_exists(source_root, candidate):
            targets.add(candidate)
    return tuple(sorted(targets))


def matches_prefix(module: str, prefix: str) -> bool:
    """按完整 dotted segment 匹配前缀，runtime 不匹配 runtime_adapter。"""
    return module == prefix or module.startswith(f"{prefix}.")
