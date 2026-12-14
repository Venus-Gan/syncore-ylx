"""在启动便携解释器之前核对重定位副本与构建输入。"""

import hashlib
import json
import sys
from pathlib import Path


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_manifest(staging: Path) -> None:
    packaging = Path(__file__).resolve().parent
    root = packaging.parents[2]
    lock = json.loads((packaging / "runtime-lock.json").read_text(encoding="utf-8"))
    manifest = json.loads((staging / "release-manifest.json").read_text(encoding="utf-8"))
    expected = {
        "format": "syncore-desktop-staging-manifest",
        "version": 1,
        "platform": lock["platform"],
        "python": lock["python"],
        "pbs": {key: lock["pbs"][key] for key in ("release", "asset", "sha256")},
        "uv_lock_sha256": sha256(root / "app/backend/uv.lock"),
        "pnpm_lock_sha256": sha256(root / "pnpm-lock.yaml"),
        "requirements_sha256": sha256(staging / "portable/requirements.txt"),
    }
    for key, value in expected.items():
        if manifest[key] != value:
            raise SystemExit(f"staging 清单字段不匹配：{key}")


if __name__ == "__main__":
    try:
        verify_manifest(Path(sys.argv[1]))
    except (OSError, ValueError, LookupError, TypeError, RecursionError):
        sys.exit("staging 清单或构建输入缺失、不可读或格式错误")
