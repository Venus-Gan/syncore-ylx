#!/usr/bin/env python3
"""构建 Linux x86_64 可重定位 Python Host staging；不是发布安装包。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DESKTOP = ROOT / "apps" / "desktop"
LOCK_PATH = DESKTOP / "packaging" / "runtime-lock.json"


def run(command: list[str], *, env: dict[str, str] | None = None) -> None:
    print("+", " ".join(str(part) for part in command), flush=True)
    subprocess.run(command, cwd=ROOT, env=env, check=True)


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def ignore_python_cache(_directory: str, names: list[str]) -> set[str]:
    return {name for name in names if name == "__pycache__" or name.endswith((".pyc", ".pyo"))}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-frontend", action="store_true", help="仅在已有前端 dist 的脚本迭代中使用")
    args = parser.parse_args()
    if sys.platform != "linux" or platform.machine() != "x86_64":
        raise SystemExit("本 spike 只支持 Linux x86_64 原生构建")
    lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
    if lock["platform"] != "linux-x86_64":
        raise SystemExit("运行时锁不是 linux-x86_64")
    uv = os.environ.get("UV") or shutil.which("uv")
    pnpm = os.environ.get("PNPM") or shutil.which("pnpm")
    if not uv or not pnpm:
        raise SystemExit("需要项目锁定的 uv 与 pnpm；可用 UV/PNPM 环境变量指定命令")

    output = DESKTOP / "dist" / "staging" / "linux-x86_64"
    cache = DESKTOP / "dist" / "cache"
    archive = cache / lock["pbs"]["asset"]
    cache.mkdir(parents=True, exist_ok=True)
    if not archive.is_file():
        base_url = os.environ.get("PBS_BASE_URL", lock["pbs"]["upstream_url"].rsplit("/", 1)[0])
        url = f"{base_url}/{lock['pbs']['asset']}"
        partial = archive.with_suffix(archive.suffix + ".partial")
        run(["curl", "--fail", "--location", "--retry", "3", "--output", str(partial), url])
        partial.replace(archive)
    actual_digest = digest(archive)
    if actual_digest != lock["pbs"]["sha256"]:
        raise SystemExit(f"PBS SHA-256 不匹配：{actual_digest}")

    if not args.skip_frontend:
        run([pnpm, "--filter", "@syncore-ylx/web", "build"])
    frontend = ROOT / "app" / "frontend" / "dist" / "index.html"
    if not frontend.is_file():
        raise SystemExit("缺少 app/frontend/dist/index.html")

    staging_parent = output.parent
    staging_parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".assemble-", dir=staging_parent) as temporary:
        assembled = Path(temporary) / "staging"
        portable = assembled / "portable"
        packages = portable / "packages"
        host = assembled / "host"
        packages.mkdir(parents=True)
        host.mkdir(parents=True)

        with tarfile.open(archive, "r:gz") as bundle:
            bundle.extractall(portable, filter="data")
        extracted = portable / "python"
        if not extracted.is_dir():
            raise SystemExit("PBS 资产缺少预期 python/ 目录")
        extracted.rename(portable / "runtime")
        interpreter = portable / "runtime" / "bin" / "python3"
        version_output = subprocess.check_output(
            [str(interpreter), "-c", "import platform; print(platform.python_version())"],
            text=True,
            env={"PATH": "/usr/bin:/bin"},
        ).strip()
        if version_output != lock["python"]["version"]:
            raise SystemExit(f"PBS Python 版本不匹配：{version_output}")

        shutil.copytree(ROOT / "app" / "backend" / "src", host / "src", ignore=ignore_python_cache)
        shutil.copytree(ROOT / "app" / "backend" / "migrations", host / "migrations", ignore=ignore_python_cache)
        shutil.copy2(DESKTOP / "packaging" / "assets" / "staging_host.py", host / "run_desktop_host.py")
        shutil.copytree(ROOT / "app" / "frontend" / "dist", assembled / "web")
        for name in ("launch.sh", "launch.py"):
            shutil.copy2(DESKTOP / "packaging" / "assets" / name, portable / name)
        shutil.copy2(DESKTOP / "packaging" / "verify_imports.py", portable / "verify_imports.py")

        requirements = portable / "requirements.txt"
        run(
            [
                uv,
                "export",
                "--project",
                str(ROOT / "app" / "backend"),
                "--frozen",
                "--no-dev",
                "--no-emit-project",
                "--output-file",
                str(requirements),
            ]
        )
        run(
            [
                uv,
                "pip",
                "install",
                "--target",
                str(packages),
                "--python-platform",
                lock["uv"]["python_platform"],
                "--python-version",
                lock["uv"]["python_version"],
                "--python",
                str(interpreter),
                "--only-binary=:all:",
                "--requirement",
                str(requirements),
            ]
        )
        verification_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(cache),
            "PYTHONPATH": "",
            "PYTHONHOME": "",
            "PYTHONPYCACHEPREFIX": str(cache / "verification-pyc"),
        }
        for variable in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "UV_INDEX", "UV_DEFAULT_INDEX"):
            if variable in os.environ:
                verification_env[variable] = os.environ[variable]
        run(
            [
                uv,
                "run",
                "--directory",
                str(ROOT / "app" / "backend"),
                "--no-sync",
                "--frozen",
                "python",
                "-m",
                "pytest",
                "-c",
                str(ROOT / "app" / "backend" / "pyproject.toml"),
                "--rootdir",
                str(DESKTOP / "packaging"),
                str(DESKTOP / "packaging" / "test_verify_imports.py"),
                "-q",
            ],
            env=verification_env,
        )
        run(
            [
                str(interpreter),
                str(portable / "verify_imports.py"),
                "--requirements",
                str(requirements),
                "--host-source",
                str(host / "src"),
            ],
            env=verification_env,
        )
        backend_project = tomllib.loads((ROOT / "app" / "backend" / "pyproject.toml").read_text(encoding="utf-8"))
        root_project = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
        manifest = {
            "format": "syncore-desktop-staging-manifest",
            "version": 1,
            "generated_at": datetime.now(UTC).isoformat(),
            "delivery_status": "technical-spike-not-a-release",
            "platform": lock["platform"],
            "application_version": root_project["version"],
            "host_version": backend_project["project"]["version"],
            "python": lock["python"],
            "pbs": {key: lock["pbs"][key] for key in ("release", "asset", "sha256")},
            "uv_lock_sha256": digest(ROOT / "app" / "backend" / "uv.lock"),
            "pnpm_lock_sha256": digest(ROOT / "pnpm-lock.yaml"),
            "requirements_sha256": digest(requirements),
            "host_python_files": len(list((host / "src").rglob("*.py"))),
            "migration_python_files": len(list((host / "migrations").rglob("*.py"))),
            "web_files": len([path for path in (assembled / "web").rglob("*") if path.is_file()]),
        }
        (assembled / "release-manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        if output.exists():
            shutil.rmtree(output)
        assembled.rename(output)
    print(f"staging 构建完成：{output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
