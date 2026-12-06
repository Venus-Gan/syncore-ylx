from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config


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
