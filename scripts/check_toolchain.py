from __future__ import annotations

import json
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    """只校验版本事实源之间的一致性，不在此硬编码具体版本。"""
    with (ROOT / "mise.toml").open("rb") as file:
        tools = tomllib.load(file)["tools"]
    package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    required = ("python", "node", "uv", "pnpm")
    for name in required:
        version = tools.get(name)
        if not version or not isinstance(version, str):
            raise SystemExit(f"mise.toml 缺少工具版本: {name}")
    if package["packageManager"] != f"pnpm@{tools['pnpm']}":
        raise SystemExit("packageManager 与 mise.toml 的 pnpm 版本不一致")

    runtime_lock = json.loads((ROOT / "apps/desktop/packaging/runtime-lock.json").read_text(encoding="utf-8"))
    python = runtime_lock.get("python", {})
    if python.get("implementation") != "cpython":
        raise SystemExit("Desktop 便携运行时必须使用 CPython")
    if python.get("version", "").split(".")[:2] != tools["python"].split(".")[:2]:
        raise SystemExit("Desktop 便携 CPython 与 mise.toml 的 Python minor 不一致")
    pbs = runtime_lock.get("pbs", {})
    if not pbs.get("release") or not pbs.get("asset") or len(pbs.get("sha256", "")) != 64:
        raise SystemExit("Desktop 便携运行时缺少 PBS release、资产或 SHA-256")

    tracked = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    for path in tracked:
        normalized = path.replace("\\", "/")
        if any(part in normalized for part in (".venv/", "node_modules/")):
            raise SystemExit(f"环境产物进入 Git: {normalized}")
        if normalized.endswith("/.env") or normalized == ".env":
            raise SystemExit(f"真实环境密钥文件进入 Git: {normalized}")
    print("工具链版本与环境产物检查通过")


if __name__ == "__main__":
    main()
