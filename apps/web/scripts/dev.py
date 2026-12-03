from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path


BACKEND = Path(__file__).resolve().parents[1] / "backend"
ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    env = os.environ.copy()
    env.setdefault("UV_DEFAULT_INDEX", "https://pypi.org/simple")
    env.setdefault("UV_CACHE_DIR", str(ROOT / "apps" / "web" / "backend" / ".venv" / "uv-cache"))
    env.setdefault("PNPM_STORE_DIR", str(ROOT / ".tools" / "pnpm-store"))
    env.setdefault("PNPM_HOME", str(ROOT / ".tools" / "pnpm-home"))
    local_uv = ROOT / ".tools" / "uv" / "Scripts" / "uv.exe"
    uv = os.environ.get("UV_BIN", str(local_uv) if local_uv.exists() else "uv")
    local_pnpm = ROOT / ".tools" / "pnpm" / "node_modules" / "pnpm" / "bin" / "pnpm.mjs"
    backend_command = [
        uv,
        "run",
        "--no-sync",
        "uvicorn",
        "main:app",
        "--app-dir",
        "src",
        "--host",
        "127.0.0.1",
        "--port",
        "8000",
    ]
    if local_pnpm.exists():
        node24 = os.environ.get("NODE24_BIN")
        if node24:
            env["PATH"] = str(Path(node24).parent) + os.pathsep + env.get("PATH", "")
        frontend_command = [
            os.environ.get("NODE24_BIN", "node"),
            str(local_pnpm),
            "--filter",
            "@syncore-ylx/web",
            "dev",
        ]
    else:
        frontend_command = [os.environ.get("PNPM_BIN", "pnpm"), "--filter", "@syncore-ylx/web", "dev"]
    processes = []
    try:
        processes.append(subprocess.Popen(backend_command, cwd=BACKEND, env=env))
        processes.append(subprocess.Popen(frontend_command, cwd=ROOT, env=env))
        for process in processes:
            process.wait()
    except KeyboardInterrupt:
        pass
    finally:
        for process in processes:
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
        for process in processes:
            process.wait()


if __name__ == "__main__":
    main()
