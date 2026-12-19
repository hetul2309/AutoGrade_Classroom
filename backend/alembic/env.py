"""
Alembic environment configuration for async SQLAlchemy.

This file is called by Alembic when running migrations.
It imports our models so autogenerate can detect schema changes.
"""

import asyncio
from logging.config import fileConfig
import os
import sys
from pathlib import Path

from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context

# Make the app package importable
sys.path.insert(0, str(Path(__file__).parent.parent))

# Import all models so Alembic autogenerate can see them
from app.database import Base, get_async_db_url  # noqa: F401
import app.models  # noqa: F401 — registers all models on Base.metadata

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# A caller (the migration tests) may hand over an open connection.
external_connection = config.attributes.get("connection")

# Interpret the config file for Python logging.
if config.config_file_name is not None and external_connection is None:
    fileConfig(config.config_file_name)

# Deliberately separate from DATABASE_URL, so that .env alone never redirects a migration.
override_url = os.environ.get("ALEMBIC_DATABASE_URL")
if override_url:
    config.set_main_option(
        "sqlalchemy.url", get_async_db_url(override_url).replace("%", "%%")
    )

# The MetaData object containing all our table definitions
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode (generate SQL without DB connection)."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Run migrations using the async engine."""
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode (connect to DB and apply)."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
elif external_connection is not None:
    do_run_migrations(external_connection)
else:
    run_migrations_online()
