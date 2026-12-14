from __future__ import annotations

from alembic import context
from sqlalchemy import create_engine, pool

from db_models import Base
from sqlite_config import install_sqlite_pragmas, sqlite_connect_args

config = context.config
target_metadata = Base.metadata


def _guard_contract_revision(requested: object = None) -> None:
    """在运行任何 migration 步骤前拦截直接 alembic upgrade head/0018。"""
    target = str(requested or "")
    if target not in {"head", "0018_h2_contract_cleanup"} and not target.startswith("0018"):
        return
    if not config.attributes.get("contract_authorized"):
        raise RuntimeError(
            "h2_contract_not_authorized: 0018 只能通过 scripts/h2_contract_apply.py --apply "
            "在证据闸门通过后应用；直接 alembic upgrade head 被拒绝"
        )


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    _guard_contract_revision(context.get_revision_argument())
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    database_url = config.get_main_option("sqlalchemy.url")
    connectable = create_engine(
        database_url,
        poolclass=pool.NullPool,
        connect_args=sqlite_connect_args(database_url),
    )
    install_sqlite_pragmas(connectable)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        _guard_contract_revision(context.get_revision_argument())
        sqlite_rebuild = connection.dialect.name == "sqlite"
        # SQLite 的父表重建要求在建表事务之外临时关闭 FK 校验；迁移结束后立即恢复并校验。
        if sqlite_rebuild:
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        try:
            with context.begin_transaction():
                context.run_migrations()
        finally:
            if sqlite_rebuild:
                connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        if sqlite_rebuild:
            broken = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
            if broken:
                raise RuntimeError(f"迁移后存在外键违规: {broken}")


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
