from __future__ import annotations

from alembic import context
from sqlalchemy import create_engine, pool

from db_models import Base
from sqlite_config import install_sqlite_pragmas, sqlite_connect_args

config = context.config
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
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
        legacy_rebuild = (
            connection.dialect.name == "sqlite"
            and context.get_context().get_current_revision() == "0001_initial"
        )
        # SQLite 的重建表迁移要求在建表事务之外临时关闭 FK 校验；迁移结束后立即恢复并校验。
        if legacy_rebuild:
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        try:
            with context.begin_transaction():
                context.run_migrations()
        finally:
            if connection.dialect.name == "sqlite":
                connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        if legacy_rebuild:
            broken = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
            if broken:
                raise RuntimeError(f"迁移后存在外键违规: {broken}")


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
