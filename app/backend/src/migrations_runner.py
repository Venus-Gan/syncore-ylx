from __future__ import annotations

import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config

from legacy_contract import cleanup_pending_legacy_agent_homes, collect_legacy_agent_homes
from migration_revisions import (
    CONTRACT_REVISION,
    PRECONTRACT_REVISION,
    is_at_or_after,
)


class ContractMigrationNotAuthorized(RuntimeError):
    """0018 只能由 contract 命令显式授权后应用。"""

    def __init__(self) -> None:
        super().__init__(
            "h2_contract_not_authorized: 0018 删除旧结构，只能通过 "
            "scripts/h2_contract_apply.py --apply 在证据闸门通过后应用"
        )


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


def _migration_config(database_url: str, *, contract_authorized: bool) -> Config:
    root = Path(__file__).resolve().parents[1]
    config = Config()
    config.set_main_option("script_location", str(root / "migrations"))
    config.set_main_option("sqlalchemy.url", database_url)
    # 0018 在自己的 upgrade() 入口检查该属性；直接执行 alembic CLI 时不存在，
    # 因此任何未经本受控入口的 0018 都会在 DDL 前失败。
    config.attributes["contract_authorized"] = contract_authorized
    return config


def run_migrations(
    database_url: str,
    revision: str = PRECONTRACT_REVISION,
    *,
    contract_authorized: bool = False,
) -> None:
    """升级到指定 revision；默认只到 0017，不应用不可逆 0018。

    已经处于 0018 或更新的数据库可以普通升级到后续功能迁移（0019+）；从
    0017 及更早版本跨过 0018 仍必须走显式 contract 授权。
    """
    current = current_migration_revision(database_url)
    targets_contract = revision == "head" or (
        revision in {CONTRACT_REVISION} or is_at_or_after(revision, CONTRACT_REVISION)
    )
    applies_contract = not is_at_or_after(current, CONTRACT_REVISION)
    if targets_contract and applies_contract and not contract_authorized:
        raise ContractMigrationNotAuthorized()
    command.upgrade(_migration_config(database_url, contract_authorized=contract_authorized), revision)


def _database_path(database_url: str) -> Path:
    if not database_url.startswith("sqlite:///"):
        raise RuntimeError("H2 contract migration 只支持 SQLite")
    return Path(database_url.removeprefix("sqlite:///")).expanduser().resolve()


def run_contract_migrations(database_url: str, *, data_dir: Path | None = None) -> list[str]:
    """受控应用 0018，并保证同一入口执行旧 Home 清理 manifest。

    先读取 0017 的旧 Home 登记并校验、写入 manifest，再执行 DDL；DDL 成功后立即
    清理。清理失败会保留 manifest 并向调用方报错，便于同一 contract 命令重试，
    不会重新执行 DDL。
    """
    from sqlalchemy import create_engine

    from sqlite_config import install_sqlite_pragmas, sqlite_connect_args

    database = _database_path(database_url)
    data_root = Path(data_dir).expanduser().resolve() if data_dir is not None else database.parent
    revision = current_migration_revision(database_url)
    engine = create_engine(database_url, connect_args=sqlite_connect_args(database_url))
    install_sqlite_pragmas(engine)
    try:
        if not is_at_or_after(revision, CONTRACT_REVISION):
            collect_legacy_agent_homes(engine, data_root)
    finally:
        engine.dispose()
    run_migrations(database_url, CONTRACT_REVISION, contract_authorized=True)
    return cleanup_pending_legacy_agent_homes(data_root)


def downgrade_migrations(database_url: str, revision: str) -> None:
    command.downgrade(_migration_config(database_url, contract_authorized=False), revision)
