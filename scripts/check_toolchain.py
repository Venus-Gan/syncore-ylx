from __future__ import annotations

import json
import subprocess
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    with (ROOT / "mise.toml").open("rb") as file:
        tools = tomllib.load(file)["tools"]
    package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    expected = {"python": "3.13.16", "node": "24.9.0", "uv": "0.13.9", "pnpm": "12.21.0"}
    for name, version in expected.items():
        if tools.get(name) != version:
            raise SystemExit(f"mise.toml 的 {name} 应为 {version}，实际为 {tools.get(name)}")
    if package["packageManager"] != f"pnpm@{expected['pnpm']}":
        raise SystemExit("packageManager 与 mise.toml 的 pnpm 版本不一致")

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
