from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from app.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _schema() -> str:
    return os.environ.get("DB_SCHEMA", "public")


def _url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return url


def _include_object(obj, name, type_, reflected, compare_to):
    # The shared server hosts several isolated order schemas. Reflect only our
    # own schema (and the unqualified public tables) so autogenerate never sees
    # other orders' tables, including the ones already broken/renamed upstream.
    if type_ == "table":
        return obj.schema in (None, _schema())
    return True


def _include_schemas() -> bool:
    return False


def run_migrations_offline() -> None:
    context.configure(
        url=_url(),
        version_table_schema=_schema(),
        target_metadata=target_metadata,
        literal_binds=True,
        include_schemas=_include_schemas(),
        include_object=_include_object,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def _configured_connection():
    """Use the caller's connection when one was handed in, else our own engine."""
    cfg = context.config.attributes.get("connection")
    if cfg is not None:
        return cfg, None
    engine = create_engine(_url(), poolclass=pool.NullPool)
    return engine.connect(), engine


def run_migrations_online() -> None:
    connection, engine = _configured_connection()
    with connection:
        # Unqualified DDL (op.create_table('lease', ...)) lands in the first
        # schema of search_path, so pin it to this order's schema.
        connection.exec_driver_sql(f'CREATE SCHEMA IF NOT EXISTS "{_schema()}"')
        connection.exec_driver_sql(f'SET search_path TO "{_schema()}", public')
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            version_table_schema=_schema(),
            include_schemas=_include_schemas(),
            include_object=_include_object,
        )
        with context.begin_transaction():
            context.run_migrations()
    if engine is not None:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
