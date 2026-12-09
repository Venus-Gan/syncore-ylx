#!/usr/bin/env python3
"""检查 app/backend 内部依赖方向、重复 port 与可收缩 legacy 基线。"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from boundary_ast import (  # noqa: E402
    ImportResolutionError,
    imports_from_tree,
    internal_targets,
    matches_prefix,
    module_for_file,
)

ROOT = Path(__file__).resolve().parents[1]
POLICY_REL = Path("app/backend/architecture-policy.yaml")
DEFAULT_EXCLUDED_DIRS = frozenset({".git", ".venv", ".pytest_cache", ".pytest_tmp", "__pycache__", "node_modules"})
MODULE_RE = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*$")
BASELINE_FIELDS = frozenset({"id", "source", "target", "count", "reason", "owner", "remove_by"})


class PolicyError(ValueError):
    """内部策略文件格式不合法。"""


class BaselineError(ValueError):
    """legacy 基线文件格式不合法。"""


@dataclass(frozen=True)
class Layer:
    """一个内部分层及其允许依赖。"""

    name: str
    sources: tuple[str, ...]
    may_import: tuple[str, ...]


@dataclass(frozen=True)
class Policy:
    """内部边界检查所需的只读策略。"""

    repo_root: Path
    backend_root: Path
    policy_path: Path
    baseline_path: Path
    source_roots: tuple[Path, ...]
    layers: dict[str, Layer]
    hard_deny: tuple[tuple[str, tuple[str, ...]], ...]
    excluded_dirs: frozenset[str]

    @property
    def source_prefixes(self) -> tuple[str, ...]:
        return tuple(
            sorted(
                (root.relative_to(self.repo_root).as_posix() for root in self.source_roots),
                key=len,
                reverse=True,
            )
        )


@dataclass(frozen=True)
class Violation:
    """一条内部架构违规或 baseline 漂移。"""

    kind: str
    path: Path
    line: int
    source: str
    target: str
    message: str
    expected: int | None = None
    actual: int | None = None

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: [{self.kind}] {self.message}"


@dataclass(frozen=True)
class GrowthFailure:
    """基线相对 base ref 的净增长。"""

    code: str
    message: str


def _string_list(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or not all(isinstance(item, str) and item for item in value):
        raise PolicyError(f"{field} 必须是非空字符串列表")
    return tuple(value)


def _require_keys(raw: dict[str, Any], allowed: frozenset[str], field: str, *, required: frozenset[str]) -> None:
    unknown = set(raw) - allowed
    if unknown:
        raise PolicyError(f"{field} 含未知字段: {', '.join(sorted(unknown))}")
    missing = required - set(raw)
    if missing:
        raise PolicyError(f"{field} 缺少字段: {', '.join(sorted(missing))}")


def _validate_source_root(value: str, field: str) -> Path:
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise PolicyError(f"{field} 必须是仓库内相对路径: {value}")
    return path


def load_policy(root: Path, policy_path: Path | None = None) -> Policy:
    """读取并校验内部策略，不扫描源码。"""
    repo_root = root.resolve()
    path = (policy_path or repo_root / POLICY_REL).resolve()
    backend_root = repo_root / "app/backend"
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise PolicyError(f"无法读取内部策略 {path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise PolicyError(f"内部策略不是合法 YAML {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise PolicyError("内部策略根节点必须是映射")
    _require_keys(
        raw,
        frozenset({"version", "source_roots", "unclassified", "baseline", "layers", "hard_deny", "exclude_dirs"}),
        "内部策略",
        required=frozenset({"version", "source_roots", "unclassified", "baseline", "layers", "hard_deny"}),
    )
    if raw.get("version") != 1:
        raise PolicyError("内部策略 version 必须为 1")
    if raw.get("unclassified") != "error":
        raise PolicyError("unclassified 必须为 error；不允许全局放行")

    source_roots = tuple(
        backend_root / _validate_source_root(item, "source_roots")
        for item in _string_list(raw.get("source_roots"), "source_roots")
    )
    baseline_value = raw.get("baseline")
    if not isinstance(baseline_value, str) or not baseline_value:
        raise PolicyError("baseline 必须是非空相对路径")
    baseline_path = backend_root / _validate_source_root(baseline_value, "baseline")

    raw_layers = raw.get("layers")
    if not isinstance(raw_layers, dict) or not raw_layers:
        raise PolicyError("layers 必须是非空映射")
    layers: dict[str, Layer] = {}
    for name, value in raw_layers.items():
        if not isinstance(name, str) or not name:
            raise PolicyError("layers 的键必须是非空字符串")
        if not isinstance(value, dict):
            raise PolicyError(f"layers.{name} 必须是映射")
        _require_keys(
            value,
            frozenset({"sources", "may_import"}),
            f"layers.{name}",
            required=frozenset({"sources", "may_import"}),
        )
        sources = _string_list(value.get("sources"), f"layers.{name}.sources")
        may_import = _string_list(value.get("may_import"), f"layers.{name}.may_import")
        layers[name] = Layer(name, sources, may_import)

    all_sources: list[tuple[str, str]] = [(layer.name, source) for layer in layers.values() for source in layer.sources]
    seen_sources: dict[str, str] = {}
    for layer_name, source in all_sources:
        if source in seen_sources:
            raise PolicyError(f"source {source} 同时声明在 {seen_sources[source]} 与 {layer_name}")
        seen_sources[source] = layer_name
    for index, (layer_a, source_a) in enumerate(all_sources):
        for layer_b, source_b in all_sources[index + 1 :]:
            if layer_a == layer_b:
                continue
            if matches_prefix(source_a, source_b) or matches_prefix(source_b, source_a):
                raise PolicyError(f"source 前缀冲突: {layer_a}.{source_a} 与 {layer_b}.{source_b}")

    for layer in layers.values():
        for target in layer.may_import:
            if target == "*":
                continue
            if target in layers:
                continue
            if not any(matches_prefix(target, source) or matches_prefix(source, target) for _, source in all_sources):
                raise PolicyError(f"layers.{layer.name}.may_import 引用了未声明的层或模块前缀: {target}")

    raw_hard = raw.get("hard_deny")
    if not isinstance(raw_hard, list) or not raw_hard:
        raise PolicyError("hard_deny 必须是非空列表")
    hard_deny: list[tuple[str, tuple[str, ...]]] = []
    for index, rule in enumerate(raw_hard):
        field = f"hard_deny[{index}]"
        if not isinstance(rule, dict):
            raise PolicyError(f"{field} 必须是映射")
        _require_keys(rule, frozenset({"source", "targets"}), field, required=frozenset({"source", "targets"}))
        source = rule.get("source")
        if not isinstance(source, str) or source not in layers:
            raise PolicyError(f"{field}.source 必须是已声明层: {source}")
        targets = _string_list(rule.get("targets"), f"{field}.targets")
        for target in targets:
            if target not in layers and not any(
                matches_prefix(target, item) or matches_prefix(item, target) for _, item in all_sources
            ):
                raise PolicyError(f"{field}.targets 引用了未声明的层或模块前缀: {target}")
        hard_deny.append((source, targets))

    excluded_raw = raw.get("exclude_dirs", [])
    excluded = _string_list(excluded_raw, "exclude_dirs") if excluded_raw else ()
    return Policy(
        repo_root=repo_root,
        backend_root=backend_root,
        policy_path=path,
        baseline_path=baseline_path,
        source_roots=source_roots,
        layers=layers,
        hard_deny=tuple(hard_deny),
        excluded_dirs=DEFAULT_EXCLUDED_DIRS | frozenset(excluded),
    )


def _layer_for_module(policy: Policy, module: str) -> Layer | None:
    matches = [layer for layer in policy.layers.values() for source in layer.sources if matches_prefix(module, source)]
    if not matches:
        return None
    if len(matches) > 1:
        raise PolicyError(f"模块 {module} 命中多个层: {', '.join(layer.name for layer in matches)}")
    return matches[0]


def _is_hard(policy: Policy, source: Layer, target: Layer, target_module: str) -> bool:
    for rule_source, targets in policy.hard_deny:
        if rule_source != source.name:
            continue
        for target_entry in targets:
            if target_entry == target.name or matches_prefix(target_module, target_entry):
                return True
    return False


def _is_allowed(source: Layer, target: Layer, target_module: str) -> bool:
    for entry in source.may_import:
        if entry == "*" or entry == target.name:
            return True
        if "." in entry and matches_prefix(target_module, entry):
            return True
    return False


def _source_root_for(policy: Policy, path: Path) -> Path | None:
    for source_root in policy.source_roots:
        if module_for_file(source_root, path) is not None:
            return source_root
    return None


def _source_module(policy: Policy, path: Path) -> str | None:
    source_root = _source_root_for(policy, path)
    return module_for_file(source_root, path) if source_root else None


def _source_rel(policy: Policy, path: Path) -> str:
    return path.resolve().relative_to(policy.repo_root).as_posix()


def _source_module_from_rel(policy: Policy, source_rel: str) -> str:
    source = policy.repo_root / source_rel
    module = _source_module(policy, source)
    if module is None:
        raise BaselineError(f"基线 source 不在已声明源码根内: {source_rel}")
    return module


def _python_files(policy: Policy) -> list[Path]:
    files: list[Path] = []
    for root in policy.source_roots:
        for path in sorted(root.rglob("*.py")):
            relative_dirs = set(path.relative_to(root).parts[:-1])
            if not relative_dirs & policy.excluded_dirs:
                files.append(path)
    return files


def _parse_baseline_payload(policy: Policy, raw: object, source_name: str) -> dict[tuple[str, str], int]:
    if not isinstance(raw, dict):
        raise BaselineError(f"{source_name} 根节点必须是映射")
    allowed = frozenset({"version", "policy", "entries"})
    unknown = set(raw) - allowed
    if unknown:
        raise BaselineError(f"{source_name} 含未知字段: {', '.join(sorted(unknown))}")
    if raw.get("version") != 1:
        raise BaselineError(f"{source_name} version 必须为 1")
    if raw.get("policy") != policy.policy_path.name:
        raise BaselineError(f"{source_name} policy 必须为 {policy.policy_path.name}")
    entries = raw.get("entries")
    if not isinstance(entries, list):
        raise BaselineError(f"{source_name} entries 必须是列表")
    expected: dict[tuple[str, str], int] = {}
    for index, item in enumerate(entries):
        field = f"{source_name} entries[{index}]"
        if not isinstance(item, dict):
            raise BaselineError(f"{field} 必须是映射")
        unknown = set(item) - BASELINE_FIELDS
        if unknown:
            raise BaselineError(f"{field} 含未知字段: {', '.join(sorted(unknown))}")
        missing = {"source", "target", "count", "reason", "owner", "remove_by"} - set(item)
        if missing:
            raise BaselineError(f"{field} 缺少字段: {', '.join(sorted(missing))}")
        if "id" in item and (not isinstance(item["id"], str) or not item["id"]):
            raise BaselineError(f"{field}.id 必须是非空字符串")
        source = item["source"]
        target = item["target"]
        count = item["count"]
        if not isinstance(source, str) or not source:
            raise BaselineError(f"{field}.source 必须是非空字符串")
        if "\\" in source or Path(source).is_absolute() or ".." in Path(source).parts:
            raise BaselineError(f"{field}.source 必须是仓库内 POSIX 路径: {source}")
        if not source.endswith(".py"):
            raise BaselineError(f"{field}.source 必须指向 .py 文件: {source}")
        if not any(source == prefix or source.startswith(f"{prefix}/") for prefix in policy.source_prefixes):
            raise BaselineError(f"{field}.source 不在源码根内: {source}")
        if not isinstance(target, str) or not MODULE_RE.fullmatch(target):
            raise BaselineError(f"{field}.target 必须是归一化 dotted module: {target}")
        if target == "*" or target.endswith(".*"):
            raise BaselineError(f"{field}.target 不允许通配: {target}")
        if type(count) is not int or count < 1:
            raise BaselineError(f"{field}.count 必须是正整数")
        for required_text in ("reason", "owner", "remove_by"):
            if not isinstance(item[required_text], str) or not item[required_text].strip():
                raise BaselineError(f"{field}.{required_text} 必须是非空字符串")
        source_module = _source_module_from_rel(policy, source)
        source_layer = _layer_for_module(policy, source_module)
        target_layer = _layer_for_module(policy, target)
        if source_layer is None:
            raise BaselineError(f"{field}.source 未分类: {source_module}")
        if target_layer is None:
            raise BaselineError(f"{field}.target 未分类: {target}")
        if _is_hard(policy, source_layer, target_layer, target):
            raise BaselineError(f"{field} 登记了 hard deny，不允许进入基线: {source} -> {target}")
        key = (source, target)
        if key in expected:
            raise BaselineError(f"{field} 重复 source/target: {source} -> {target}")
        expected[key] = count
    return expected


def load_baseline(policy: Policy, baseline_path: Path | None = None) -> dict[tuple[str, str], int]:
    """读取并校验 legacy 基线。"""
    path = (baseline_path or policy.baseline_path).resolve()
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise BaselineError(f"无法读取基线 {path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise BaselineError(f"基线不是合法 YAML {path}: {exc}") from exc
    return _parse_baseline_payload(policy, raw, "architecture-baseline.yaml")


def baseline_count(root: Path, policy_path: Path | None = None) -> int:
    policy = load_policy(root, policy_path)
    return sum(load_baseline(policy).values())


def _protocol_classes(tree: ast.AST) -> list[tuple[str, int]]:
    classes: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        for base in node.bases:
            if isinstance(base, ast.Name) and base.id == "Protocol":
                classes.append((node.name, node.lineno))
                break
            if isinstance(base, ast.Attribute) and base.attr == "Protocol":
                classes.append((node.name, node.lineno))
                break
    return classes


def _check_policy(policy: Policy, expected: dict[tuple[str, str], int]) -> list[Violation]:
    violations: list[Violation] = []
    actual: Counter[tuple[str, str]] = Counter()
    examples: dict[tuple[str, str], list[tuple[Path, int]]] = defaultdict(list)
    ports: dict[str, list[tuple[Path, int]]] = defaultdict(list)

    for path in _python_files(policy):
        source_module = _source_module(policy, path)
        source_rel = _source_rel(policy, path)
        source_layer = _layer_for_module(policy, source_module) if source_module else None
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, SyntaxError) as exc:
            violations.append(
                Violation("PARSE", path, getattr(exc, "lineno", 0) or 0, source_rel, "", f"无法解析 Python: {exc}")
            )
            continue
        if source_module is None or source_layer is None:
            violations.append(
                Violation(
                    "UNCLASSIFIED",
                    path,
                    0,
                    source_rel,
                    "",
                    f"未分类模块 {source_module or '<unknown>'}；请在 layers 中声明",
                )
            )
            continue
        for name, line in _protocol_classes(tree):
            ports[name].append((path, line))
        source_root = _source_root_for(policy, path)
        assert source_root is not None
        for ref in imports_from_tree(source_root, path, tree):
            try:
                targets = internal_targets(source_root, ref)
            except ImportResolutionError as exc:
                violations.append(Violation("UNRESOLVED", path, ref.line, source_rel, "", str(exc)))
                continue
            for target in targets:
                if target == source_module:
                    continue
                target_layer = _layer_for_module(policy, target)
                if target_layer is None:
                    violations.append(
                        Violation(
                            "UNCLASSIFIED",
                            path,
                            ref.line,
                            source_rel,
                            target,
                            f"依赖目标未分类模块 {target}；请在 layers 中声明",
                        )
                    )
                    continue
                if _is_hard(policy, source_layer, target_layer, target):
                    violations.append(
                        Violation(
                            "HARD",
                            path,
                            ref.line,
                            source_rel,
                            target,
                            f"{source_layer.name} 硬拒绝具体依赖 {target}（{target_layer.name}）",
                        )
                    )
                    continue
                if _is_allowed(source_layer, target_layer, target):
                    continue
                key = (source_rel, target)
                actual[key] += 1
                examples[key].append((path, ref.line))

    for name, locations in sorted(ports.items()):
        if len(locations) > 1:
            path, line = locations[0]
            rendered = ", ".join(f"{p.relative_to(policy.repo_root).as_posix()}:{ln}" for p, ln in locations)
            violations.append(
                Violation(
                    "DUPLICATE_PORT",
                    path,
                    line,
                    _source_rel(policy, path),
                    name,
                    f"重复 port {name} 定义于 {rendered}；port 只能有一个所有者",
                )
            )

    for key, count in sorted(actual.items()):
        source, target = key
        allowed_count = expected.get(key, 0)
        if count > allowed_count:
            path, line = examples[key][allowed_count]
            violations.append(
                Violation(
                    "NEW",
                    path,
                    line,
                    source,
                    target,
                    f"新增跨层依赖 {source} -> {target}：实际 {count} 处，基线 {allowed_count} 处",
                    expected=allowed_count,
                    actual=count,
                )
            )
    for key, allowed_count in sorted(expected.items()):
        source, target = key
        count = actual.get(key, 0)
        if count < allowed_count:
            violations.append(
                Violation(
                    "STALE",
                    policy.repo_root / source,
                    0,
                    source,
                    target,
                    f"legacy 基线过期 {source} -> {target}：实际 {count} 处，基线 {allowed_count} 处；请删除或下调条目",
                    expected=allowed_count,
                    actual=count,
                )
            )
    return violations


def check_repository(root: Path, policy_path: Path | None = None) -> list[Violation]:
    """扫描后端源码并返回 hard deny、未分类与 baseline 漂移。"""
    policy = load_policy(root, policy_path)
    expected = load_baseline(policy)
    return _check_policy(policy, expected)


def compare_baseline_growth(
    base: dict[tuple[str, str], int],
    current: dict[tuple[str, str], int],
) -> list[GrowthFailure]:
    """拒绝基线总量或任一 target 的净增长；允许同 target 的文件 rekey 与收缩。"""
    failures: list[GrowthFailure] = []
    base_total = sum(base.values())
    current_total = sum(current.values())
    if current_total > base_total:
        failures.append(GrowthFailure("total", f"基线总量从 {base_total} 增至 {current_total}"))
    base_by_target: Counter[str] = Counter()
    current_by_target: Counter[str] = Counter()
    for (_, target), count in base.items():
        base_by_target[target] += count
    for (_, target), count in current.items():
        current_by_target[target] += count
    for target in sorted(current_by_target):
        if target not in base_by_target:
            failures.append(GrowthFailure("new-target", f"基线新增 target {target}（{current_by_target[target]} 处）"))
            continue
        if current_by_target[target] > base_by_target[target]:
            failures.append(
                GrowthFailure(
                    "target",
                    f"target {target} 的基线计数从 {base_by_target[target]} 增至 {current_by_target[target]}",
                )
            )
    return failures


def _git(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        check=False,
        capture_output=True,
        text=True,
    )


def _load_baseline_at_ref(
    policy: Policy,
    ref: str,
    baseline_path: Path | None = None,
) -> dict[tuple[str, str], int] | None:
    exists = _git(policy.repo_root, "rev-parse", "--verify", f"{ref}^{{commit}}")
    if exists.returncode:
        raise BaselineError(f"基线比较 base ref 不可读: {ref}")
    path = (baseline_path or policy.baseline_path).resolve()
    try:
        relative = path.relative_to(policy.repo_root).as_posix()
    except ValueError as exc:
        raise BaselineError(f"基线文件不在仓库内: {path}") from exc
    shown = _git(policy.repo_root, "show", f"{ref}:{relative}")
    if shown.returncode:
        return None
    try:
        raw = yaml.safe_load(shown.stdout)
    except yaml.YAMLError as exc:
        raise BaselineError(f"base ref {ref} 的基线不是合法 YAML: {exc}") from exc
    return _parse_baseline_payload(policy, raw, f"{ref}:{relative}")


def check_baseline_against_ref(
    root: Path,
    ref: str,
    policy_path: Path | None = None,
    baseline_path: Path | None = None,
) -> list[GrowthFailure]:
    """比较当前基线相对 base ref 的净增长；base 中首次无基线时返回 bootstrap。"""
    policy = load_policy(root, policy_path)
    current = load_baseline(policy, baseline_path)
    base = _load_baseline_at_ref(policy, ref, baseline_path)
    if base is None:
        return [GrowthFailure("bootstrap", f"base ref {ref} 尚无基线，首次引入跳过净增长比较")]
    return compare_baseline_growth(base, current)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根目录")
    parser.add_argument("--policy", type=Path, help="内部策略文件")
    parser.add_argument("--baseline", type=Path, help="legacy 基线文件")
    parser.add_argument("--baseline-base-ref", help="CI base ref，用于拒绝基线净增长")
    args = parser.parse_args(argv)
    try:
        policy = load_policy(args.root, args.policy)
        expected = load_baseline(policy, args.baseline)
        violations = _check_policy(policy, expected)
        growth: list[GrowthFailure] = []
        bootstrap = False
        if args.baseline_base_ref:
            comparison = check_baseline_against_ref(
                args.root,
                args.baseline_base_ref,
                args.policy,
                args.baseline,
            )
            bootstrap = any(failure.code == "bootstrap" for failure in comparison)
            growth = [failure for failure in comparison if failure.code != "bootstrap"]
    except (PolicyError, BaselineError) as exc:
        print(f"内部架构检查配置错误：{exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"内部架构检查读取失败：{exc}", file=sys.stderr)
        return 2

    if violations:
        print("内部架构边界检查失败：", file=sys.stderr)
        for violation in violations:
            print(f"- {violation}", file=sys.stderr)
    if growth:
        print("legacy 基线净增长检查失败：", file=sys.stderr)
        for failure in growth:
            print(f"- {failure.code}: {failure.message}", file=sys.stderr)
    if violations or growth:
        return 1
    if bootstrap:
        print("legacy 基线首次引入：base ref 尚无基线，跳过净增长比较。", file=sys.stderr)
    print(f"后端内部依赖方向检查通过：{sum(expected.values())} 条 legacy 基线，0 新增，0 过期。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
