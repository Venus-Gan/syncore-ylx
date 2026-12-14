"""通过 Linux staging 验收入口复现安装树写入与诊断边界。"""

from __future__ import annotations

import hashlib
import json
import platform
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    (platform.system(), platform.machine()) != ("Linux", "x86_64"), reason="仅 Linux x86_64 staging"
)


@pytest.fixture
def staging(tmp_path: Path) -> Path:
    desktop = tmp_path / "apps/desktop"
    scripts = desktop / "scripts"
    scripts.mkdir(parents=True)
    packaging = Path(__file__).resolve().parent
    shutil.copy2(packaging.parent / "scripts/verify_linux_staging.sh", scripts)
    (desktop / "packaging").mkdir()
    shutil.copy2(packaging / "verify_manifest.py", desktop / "packaging")
    shutil.copy2(packaging / "runtime-lock.json", desktop / "packaging")
    lock = json.loads((packaging / "runtime-lock.json").read_text())
    source = desktop / "dist/staging/linux-x86_64"
    portable = source / "portable"
    binary = portable / "runtime/bin"
    binary.mkdir(parents=True)
    (binary / "python3").symlink_to(shutil.which("python3"))
    (tmp_path / "app/backend").mkdir(parents=True)
    (tmp_path / "app/backend/uv.lock").write_bytes(b"uv")
    (tmp_path / "pnpm-lock.yaml").write_bytes(b"pnpm")
    (portable / "requirements.txt").write_bytes(b"requirements")
    manifest = {
        "format": "syncore-desktop-staging-manifest",
        "version": 1,
        "platform": lock["platform"],
        "python": lock["python"],
        "pbs": {key: lock["pbs"][key] for key in ("release", "asset", "sha256")},
        "uv_lock_sha256": hashlib.sha256(b"uv").hexdigest(),
        "pnpm_lock_sha256": hashlib.sha256(b"pnpm").hexdigest(),
        "requirements_sha256": hashlib.sha256(b"requirements").hexdigest(),
    }
    (source / "release-manifest.json").write_text(json.dumps(manifest))
    # 最小反例只写一个字节码文件，模拟初始化期间污染安装树。
    launch = portable / "launch.sh"
    launch.write_text('#!/bin/sh\necho private-diagnostic >&2\ntouch "$(dirname "$0")/leaked.pyc"\n')
    launch.chmod(0o700)
    return source


def assert_failure(staging: Path, phase: str) -> None:
    desktop = staging.parents[2]
    summary = staging.with_name("linux-x86_64-verification.json")
    summary.write_text('{"status":"passed"}')
    result = subprocess.run([desktop / "scripts/verify_linux_staging.sh"], capture_output=True, text=True, check=False)

    assert result.returncode == 1
    assert "private-diagnostic" not in result.stdout + result.stderr
    assert "Traceback" not in result.stderr
    (diagnostic,) = (desktop / "dist/verification").iterdir()
    expected = {"status": "failed", "phase": phase, "exit_code": 1}
    assert json.loads(diagnostic.read_text()) == expected
    assert json.loads(summary.read_text()) == expected


def test_bytecode_write_replaces_stale_success_with_redacted_failure(staging: Path) -> None:
    assert_failure(staging, "initialized-tree")


def test_missing_manifest_fails_before_initialization(staging: Path) -> None:
    (staging / "release-manifest.json").unlink()
    assert_failure(staging, "manifest")


def test_invalid_manifest_fails_without_disclosing_content(staging: Path) -> None:
    (staging / "release-manifest.json").write_text("private-diagnostic")
    assert_failure(staging, "manifest")


@pytest.mark.parametrize(
    "field",
    [
        "platform",
        "python.version",
        "python.implementation",
        "pbs.release",
        "pbs.asset",
        "pbs.sha256",
        "uv_lock_sha256",
        "pnpm_lock_sha256",
        "requirements_sha256",
    ],
)
def test_manifest_mismatch_fails_before_initialization(staging: Path, field: str) -> None:
    path = staging / "release-manifest.json"
    manifest = json.loads(path.read_text())
    group, _, name = field.rpartition(".")
    target = manifest[group] if group else manifest
    target[name] = "0" * 64 if name.endswith("sha256") else "private-diagnostic"
    path.write_text(json.dumps(manifest))
    assert_failure(staging, "manifest")
