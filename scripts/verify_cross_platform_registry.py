#!/usr/bin/env python3
"""校验跨平台兼容风险登记表：manifest 与规格文件必须一致、完整。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "docs" / "testing" / "cross-platform-risk-registry"
MANIFEST = REGISTRY / "manifest.json"
REQUIRED = {"id", "status", "spec", "check", "scope"}
VALID_STATUS = {"implemented", "planned", "manual"}


def load_manifest() -> dict:
    try:
        return json.loads(MANIFEST.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"无法读取 {MANIFEST}: {exc}")


def validate(manifest: dict) -> list[str]:
    errors: list[str] = []
    if manifest.get("version") != 1:
        errors.append("manifest.version 必须为 1")
    risks = manifest.get("risks")
    if not isinstance(risks, list) or not risks:
        errors.append("manifest.risks 必须是非空数组")
        return errors
    seen: set[str] = set()
    for index, risk in enumerate(risks):
        if not isinstance(risk, dict):
            errors.append(f"risks[{index}] 必须是对象")
            continue
        missing = REQUIRED - set(risk)
        if missing:
            errors.append(f"risks[{index}] 缺少字段: {', '.join(sorted(missing))}")
            continue
        risk_id = risk["id"]
        if not isinstance(risk_id, str) or not risk_id.strip():
            errors.append(f"risks[{index}].id 必须是非空字符串")
            continue
        if risk_id in seen:
            errors.append(f"重复的风险 id: {risk_id}")
        seen.add(risk_id)
        if risk["status"] not in VALID_STATUS:
            errors.append(f"{risk_id}.status 必须是 {sorted(VALID_STATUS)} 之一")
        spec = REGISTRY / str(risk["spec"])
        if not spec.is_file():
            errors.append(f"{risk_id}.spec 指向不存在的文件: {risk['spec']}")
    on_disk = {path.name for path in REGISTRY.glob("*.md") if path.name != "README.md"}
    listed = {str(risk.get("spec")) for risk in risks if isinstance(risk, dict)}
    for orphan in sorted(on_disk - listed):
        errors.append(f"规格文件未在 manifest 登记: {orphan}")
    return errors


def main() -> int:
    errors = validate(load_manifest())
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"跨平台风险登记表校验通过（{len(load_manifest()['risks'])} 条）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
