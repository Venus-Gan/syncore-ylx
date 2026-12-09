from __future__ import annotations

import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config


def current_migration_revision(database_url: str) -> str | None:
    """读取 SQLite 当前 Alembic 版本；空库或非 SQLite 返回 None。"""
    if not database_url.startswith("sqlite:///"):
        return None
    path = Path(database_url.removeprefix("sqlite:///"))
    if not path.is_file():
        return None
    try:
        with sqlite3.connect(path) as connection:
            row = connection.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
    except sqlite3.DatabaseError:
        return None
    return str(row[0]) if row and row[0] is not None else None


def _migration_config(database_url: str) -> Config:
    root = Path(__file__).resolve().parents[1]
    config = Config()
    config.set_main_option("script_location", str(root / "migrations"))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


def run_migrations(database_url: str, revision: str = "head") -> None:
    command.upgrade(_migration_config(database_url), revision)


def downgrade_migrations(database_url: str, revision: str) -> None:
    command.downgrade(_migration_config(database_url), revision)
