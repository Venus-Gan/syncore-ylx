from __future__ import annotations

from sqlalchemy import event
from sqlalchemy.engine import Engine

BUSY_TIMEOUT_MS = 15_000
# SQLite 文件头的应用标识随主文件重定位；不依赖调用方提供的 data_dir 或易丢失的旁路标记。
OWNER_RESTORE_APPLICATION_ID = 0x594C5852  # YLXR


def sqlite_connect_args(database_url: str) -> dict:
    """SQLite 连接参数必须显式设置等待时间，避免并发写直接失败。"""
    if database_url.startswith("sqlite"):
        return {"check_same_thread": False, "timeout": BUSY_TIMEOUT_MS / 1000}
    return {}


def install_sqlite_pragmas(engine: Engine) -> None:
    """为每个真实连接安装 FK、WAL 与 busy_timeout，而不是只配置连接池类。"""
    if engine.dialect.name != "sqlite":
        return

    @event.listens_for(engine, "connect")
    def _apply_pragmas(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        try:
            if cursor.execute("PRAGMA application_id").fetchone()[0] == OWNER_RESTORE_APPLICATION_ID:
                raise PermissionError("owner_restore_read_only: 隔离副本尚未重新绑定 Workspace、策略与工具链")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()
