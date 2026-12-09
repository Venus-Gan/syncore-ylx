#!/usr/bin/env python3
"""按 architecture-policy.yaml 检查 Python 交付边界与公开入口。"""

from __future__ import annotations

import argparse
import ast
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
POLICY_NAME = "architecture-policy.yaml"
UNIT_ROOTS = {"apps", "services"}
DEFAULT_EXCLUDED_DIRS = frozenset({".git", ".venv", "node_modules", "__pycache__"})


@dataclass(frozen=True)
class RootRule:
    """一个交付根允许依赖的顶层目录。"""

    path: Path
    may_import: frozenset[str]


@dataclass(frozen=True)
class Policy:
    """边界检查所需的只读策略。"""

    root: Path
    roots: dict[str, RootRule]
    source_roots: tuple[Path, ...]
    public_entries: dict[str, tuple[str, ...]]
    excluded_dirs: frozenset[str]


@dataclass(frozen=True)
class Violation:
    """一条可定位的边界违规。"""

    path: Path
    line: int
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.message}"


@dataclass(frozen=True)
class ImportTarget:
    """一个 import 语句可能指向的模块及其文件归属。"""

    module: str
    unit: str


class PolicyError(ValueError):
    """策略文件格式不合法。"""


def _string_list(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise PolicyError(f"{field} 必须是非空字符串列表")
    return tuple(value)


def load_policy(root: Path, policy_path: Path | None = None) -> Policy:
    """读取并校验 YAML 策略，不扫描源码。"""
    root = root.resolve()
    path = (policy_path or root / POLICY_NAME).resolve()
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise PolicyError(f"无法读取策略文件 {path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise PolicyError(f"策略文件不是合法 YAML {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise PolicyError("策略根节点必须是映射")
    if raw.get("version") != 1:
        raise PolicyError("策略 version 必须为 1")
    if raw.get("cross_unit_imports") != "public_only":
        raise PolicyError("cross_unit_imports 必须为 public_only")

    raw_roots = raw.get("roots")
    if not isinstance(raw_roots, dict) or not raw_roots:
        raise PolicyError("roots 必须是非空映射")
    roots: dict[str, RootRule] = {}
    for name, value in raw_roots.items():
        if not isinstance(name, str) or not name or "/" in name:
            raise PolicyError("roots 的键必须是单段目录名")
        if not isinstance(value, dict):
            raise PolicyError(f"roots.{name} 必须是映射")
        relative_path = value.get("path")
        if not isinstance(relative_path, str) or not relative_path:
            raise PolicyError(f"roots.{name}.path 必须是非空字符串")
        may_import = _string_list(value.get("may_import"), f"roots.{name}.may_import")
        roots[name] = RootRule(path=root / relative_path, may_import=frozenset(may_import))
    unknown = {dependency for rule in roots.values() for dependency in rule.may_import if dependency not in roots}
    if unknown:
        raise PolicyError(f"may_import 引用了未知根: {', '.join(sorted(unknown))}")

    source_roots = tuple(root / item for item in _string_list(raw.get("source_roots"), "source_roots"))
    raw_public = raw.get("public_entries")
    if not isinstance(raw_public, dict):
        raise PolicyError("public_entries 必须是映射")
    public_entries: dict[str, tuple[str, ...]] = {}
    for name, value in raw_public.items():
        if not isinstance(name, str):
            raise PolicyError("public_entries 的键必须是字符串")
        public_entries[name] = _string_list(value, f"public_entries.{name}")
    excluded = raw.get("exclude_dirs", [])
    excluded_dirs = DEFAULT_EXCLUDED_DIRS | frozenset(_string_list(excluded, "exclude_dirs"))
    return Policy(root, roots, source_roots, public_entries, excluded_dirs)


def _relative_parts(path: Path, root: Path) -> tuple[str, ...]:
    return path.resolve().relative_to(root).parts


def unit_for_path(policy: Policy, path: Path) -> str | None:
    """文件所属的最小交付单元：apps/cli、services/api 或顶层根。"""
    try:
        parts = _relative_parts(path, policy.root)
    except ValueError:
        return None
    if not parts or parts[0] not in policy.roots:
        return None
    if parts[0] in UNIT_ROOTS and len(parts) > 1:
        return f"{parts[0]}/{parts[1]}"
    return parts[0]


def root_for_unit(unit: str) -> str:
    return unit.split("/", 1)[0]


def _module_for_file(policy: Policy, path: Path) -> str | None:
    for source_root in sorted(policy.source_roots, key=lambda item: len(item.parts), reverse=True):
        try:
            relative = path.resolve().relative_to(source_root.resolve())
        except ValueError:
            continue
        parts = list(relative.with_suffix("").parts)
        if parts and parts[-1] == "__init__":
            parts.pop()
        if parts:
            return ".".join(parts)
    return None


def _resolve_absolute(policy: Policy, module: str) -> str | None:
    """把绝对模块名映射到交付单元；无法定位时返回 None。"""
    parts = module.split(".")
    if not parts or not parts[0]:
        return None
    if parts[0] in policy.roots:
        if parts[0] in UNIT_ROOTS and len(parts) > 1:
            return f"{parts[0]}/{parts[1]}"
        return parts[0]
    for source_root in policy.source_roots:
        candidate = source_root / Path(*parts)
        if candidate.with_suffix(".py").is_file() or (candidate / "__init__.py").is_file():
            return unit_for_path(policy, candidate)
    return None


def _resolved_module_units(policy: Policy, module: str) -> set[str]:
    unit = _resolve_absolute(policy, module)
    return {unit} if unit else set()


def _from_import_candidates(policy: Policy, path: Path, node: ast.ImportFrom) -> list[str]:
    if node.level == 0:
        base = node.module or ""
    else:
        current_module = _module_for_file(policy, path)
        if current_module is None:
            return []
        parts = current_module.split(".")
        package_parts = parts if path.name == "__init__.py" else parts[:-1]
        trim = node.level - 1
        if trim >= len(package_parts):
            return []
        package = package_parts[: len(package_parts) - trim]
        base_parts = [*package, *(node.module.split(".") if node.module else [])]
        base = ".".join(base_parts)
    candidates = [base] if base else []
    for alias in node.names:
        if alias.name == "*":
            continue
        candidates.append(f"{base}.{alias.name}" if base else alias.name)
    return candidates


def _targets_for_import(policy: Policy, path: Path, node: ast.Import | ast.ImportFrom) -> list[ImportTarget]:
    modules = (
        [alias.name for alias in node.names]
        if isinstance(node, ast.Import)
        else _from_import_candidates(policy, path, node)
    )
    targets: list[ImportTarget] = []
    seen: set[tuple[str, str]] = set()
    for module in modules:
        for unit in _resolved_module_units(policy, module):
            key = (module, unit)
            if key not in seen:
                seen.add(key)
                targets.append(ImportTarget(module, unit))
    return targets


def _public_prefixes(policy: Policy, unit: str) -> tuple[str, ...]:
    return policy.public_entries.get(unit, policy.public_entries.get(root_for_unit(unit), ()))


def _is_public(policy: Policy, unit: str, module: str) -> bool:
    return any(module == prefix or module.startswith(f"{prefix}.") for prefix in _public_prefixes(policy, unit))


def _check_import(policy: Policy, path: Path, node: ast.Import | ast.ImportFrom) -> list[Violation]:
    source_unit = unit_for_path(policy, path)
    if source_unit is None:
        return []
    targets = _targets_for_import(policy, path, node)
    if not targets:
        return []
    violations: list[Violation] = []
    by_target: dict[str, list[ImportTarget]] = {}
    for target in targets:
        by_target.setdefault(target.unit, []).append(target)
    for target_unit, group in by_target.items():
        if target_unit == source_unit:
            continue
        target_root = root_for_unit(target_unit)
        allowed_roots = policy.roots[root_for_unit(source_unit)].may_import
        if target_root not in allowed_roots:
            modules = ", ".join(sorted({item.module for item in group}))
            violations.append(
                Violation(
                    path,
                    node.lineno,
                    f"{source_unit} 不得依赖 {target_unit}（import {modules}；允许 {sorted(allowed_roots)}）",
                )
            )
            continue
        if not any(_is_public(policy, target_unit, item.module) for item in group):
            modules = ", ".join(sorted({item.module for item in group}))
            public = _public_prefixes(policy, target_unit)
            violations.append(
                Violation(
                    path,
                    node.lineno,
                    f"禁止深层导入 {target_unit}：{modules}；公开入口为 {list(public) or '未声明'}",
                )
            )
    return violations


def _python_files(policy: Policy) -> Iterable[Path]:
    for root_rule in policy.roots.values():
        for path in sorted(root_rule.path.rglob("*.py")):
            if not set(path.relative_to(root_rule.path).parts[:-1]) & policy.excluded_dirs:
                yield path


def check_repository(root: Path, policy_path: Path | None = None) -> list[Violation]:
    """扫描仓库 Python 文件并返回全部边界违规。"""
    policy = load_policy(root, policy_path)
    violations: list[Violation] = []
    for path in _python_files(policy):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, SyntaxError) as exc:
            violations.append(Violation(path, getattr(exc, "lineno", 0) or 0, f"无法解析 Python: {exc}"))
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                violations.extend(_check_import(policy, path, node))
    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根目录")
    parser.add_argument("--policy", type=Path, help="策略文件，默认使用仓库根目录下的 architecture-policy.yaml")
    args = parser.parse_args(argv)
    try:
        violations = check_repository(args.root, args.policy)
    except PolicyError as exc:
        print(f"边界检查配置错误：{exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"边界检查读取失败：{exc}", file=sys.stderr)
        return 2
    if violations:
        print("架构边界检查失败：", file=sys.stderr)
        for violation in violations:
            print(f"- {violation}", file=sys.stderr)
        return 1
    print("app/apps/services/packages 依赖方向和公开入口检查通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
