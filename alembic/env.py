"""Alembic environment — СИНХРОННЫЙ (psycopg), строка соединения из DATABASE_URI (.env).

Отличие от AI_Assistant: там движок async (asyncpg) и env.py крутит asyncio.
Тут краулер синхронный (psycopg), поэтому online-миграции идут обычным
engine_from_config без event loop — проще и без лишнего слоя.

target_metadata = Base.metadata: импортируем модели (Topic, Post), чтобы их
таблицы попали в метаданные для autogenerate.
"""
from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context

from database.factory import Base, DATABASE_URI
import database.models   # noqa: F401 — регистрирует Topic и Post на Base

config = context.config
config.set_main_option("sqlalchemy.url", DATABASE_URI)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
