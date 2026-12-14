"""用 staging 的独立解释器检查全部锁定依赖和关键导入。"""

from __future__ import annotations

import argparse
import importlib
import os
import re
import shlex
import site
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^ ;]+)")
IMPORTS = (
    "main",
    "octop_harness",
    "a2ui",
    "fastapi",
    "sqlalchemy",
    "pydantic_core",
    "cryptography.fernet",
)


def applies_to_target(marker_text: str) -> bool:
    """解析 uv 当前导出使用的 PEP 508 原子、and/or、括号和成员比较。"""
    import platform

    values = {
        "python_version": ".".join(map(str, sys.version_info[:2])),
        "python_full_version": platform.python_version(),
        "os_name": os.name,
        "sys_platform": sys.platform,
        "platform_machine": platform.machine(),
        "platform_python_implementation": platform.python_implementation(),
        "platform_system": platform.system(),
        "implementation_name": platform.python_implementation().lower(),
    }
    parts = shlex.split(marker_text)
    index = 0

    def atom() -> bool:
        nonlocal index
        if index >= len(parts):
            raise ValueError("环境标记不完整")
        if parts[index] == "(":
            index += 1
            result = expression()
            if index >= len(parts) or parts[index] != ")":
                raise ValueError("环境标记缺少右括号")
            index += 1
            return result
        if index + 2 >= len(parts):
            raise ValueError(f"不支持的环境标记：{marker_text}")
        key, operator = parts[index], parts[index + 1]
        index += 2
        if operator == "not" and index < len(parts) and parts[index] == "in":
            operator = "not_in"
            index += 1
        if index >= len(parts):
            raise ValueError(f"不支持的环境标记：{marker_text}")
        expected = parts[index]
        index += 1
        actual = values.get(key)
        if actual is None or operator not in {"==", "!=", "in", "not_in"}:
            raise ValueError(f"不支持的环境标记：{marker_text}")
        if operator == "==":
            return actual == expected
        if operator == "!=":
            return actual != expected
        if operator == "in":
            return actual in expected
        return actual not in expected

    def expression() -> bool:
        nonlocal index
        result = atom()
        while index < len(parts) and parts[index] != ")":
            operator = parts[index]
            index += 1
            right = atom()
            if operator == "and":
                result = result and right
            elif operator == "or":
                result = result or right
            else:
                raise ValueError(f"不支持的环境标记操作：{operator}")
        return result

    result = expression()
    if index != len(parts):
        raise ValueError(f"环境标记尾部无法解析：{marker_text}")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requirements", required=True, type=Path)
    parser.add_argument("--host-source", required=True, type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    site.addsitedir(str(root / "packages"))
    sys.path.insert(0, str(args.host_source.resolve()))
    errors: list[str] = []
    checked = 0
    skipped = 0
    for raw in args.requirements.read_text(encoding="utf-8").splitlines():
        requirement, _, marker_text = raw.strip().removesuffix("\\").strip().partition(" ; ")
        match = PIN.match(requirement)
        if match is None:
            continue
        if marker_text:
            try:
                if not applies_to_target(marker_text):
                    skipped += 1
                    continue
            except ValueError as exc:
                errors.append(f"无效环境标记 {marker_text}: {exc}")
                continue
        name, expected = match.groups()
        checked += 1
        try:
            actual = version(name)
        except PackageNotFoundError:
            errors.append(f"{name}: 未安装，期望 {expected}")
            continue
        if actual != expected:
            errors.append(f"{name}: 实际 {actual}，期望 {expected}")
    for module in IMPORTS:
        try:
            importlib.import_module(module)
        except Exception as exc:  # noqa: BLE001 - 验收需汇总所有原生/import 错误
            errors.append(f"import {module}: {type(exc).__name__}: {exc}")
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"verify_imports OK: {checked} 个目标平台锁定分发版本；{skipped} 个其他平台分发；{len(IMPORTS)} 个关键导入")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
