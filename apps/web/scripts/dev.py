from __future__ import annotations

import os
import signal
import subprocess
from pathlib import Path


BACKEND = Path(__file__).resolve().parents[1] / "backend"
ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    env = os.environ.copy()
    env.setdefault("UV_DEFAULT_INDEX", "https://pypi.org/simple")
    uv = os.environ.get("UV_BIN", "uv")
    pnpm = os.environ.get("PNPM_BIN", "pnpm")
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
    frontend_command = [pnpm, "--filter", "@syncore-ylx/web", "dev"]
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
