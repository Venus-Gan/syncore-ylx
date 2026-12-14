"""staging 专用 Host 入口；资源位置由 launch.py 显式注入。"""

from __future__ import annotations

import os
from pathlib import Path

import uvicorn

from main import app


def main() -> None:
    data_dir = os.environ.get("SYNCore_DATA_DIR")  # noqa: SIM112 - 与 Settings.env_prefix 的既有 SYNCore_ 契约一致
    if not data_dir or not Path(data_dir).is_absolute():
        raise SystemExit("staging Host 必须显式指定绝对隔离数据根")
    if not os.environ.get("SYNCore_WEB_DIST"):  # noqa: SIM112 - 既有 SYNCore_ 环境契约
        raise SystemExit("staging Host 必须显式指定 Web 构建产物")
    if os.environ.get("SYNCore_DESKTOP") != "1":  # noqa: SIM112 - 既有 SYNCore_ 环境契约
        raise SystemExit("staging Host 只允许由 launch.py 启动")
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=int(os.environ["SYNCore_DESKTOP_PORT"]),  # noqa: SIM112 - 既有 SYNCore_ 环境契约
        log_level="info",
    )


if __name__ == "__main__":
    main()
