from __future__ import annotations

import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND / "src"))

import uvicorn  # noqa: E402

from main import app  # noqa: E402


def main() -> None:
    # Rust Desktop Shell 负责选择回环端口、隔离数据根与子进程回收。
    # 本入口不创建业务数据，不绕过 Host 的 contract gate 或 token 中间件。
    port = int(os.environ["SYNCore_DESKTOP_PORT"])
    if os.environ.get("SYNCore_DESKTOP") != "1":
        raise SystemExit("仅允许由 Desktop Shell 启动")
    if Path.cwd() != Path(__file__).resolve().parents[2]:
        raise SystemExit("必须从仓库根启动 Desktop Host")
    if not os.environ.get("SYNCore_DATA_DIR"):
        raise SystemExit("Desktop Host 必须显式指定隔离数据根")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")


if __name__ == "__main__":
    main()
