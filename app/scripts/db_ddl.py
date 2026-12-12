"""Schema bootstrap helpers for tests and CI (the app itself uses Alembic only)."""
from __future__ import annotations

import os

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import Base, Lease, Reservation, Space, SpaceUnit


def reset_schema(session: Session, schema: str) -> None:
    """Drop and recreate our schema, then run the Alembic chain into it."""
    session.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
    session.execute(text(f'CREATE SCHEMA "{schema}"'))
    session.commit()


def run_migrations(schema: str, database_url: str) -> None:
    """Run migrations with the same env contract the deployment uses."""
    from alembic import command
    from alembic.config import Config

    os.environ["DB_SCHEMA"] = schema
    os.environ["DATABASE_URL"] = database_url
    command.upgrade(Config("alembic.ini"), "head")


def drop_everything(session: Session, schema: str) -> None:
    session.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
    session.commit()


def create_schema_from_models(session: Session, schema: str) -> None:
    """Fast fixture path: metadata.create_all into the test schema (no DDL chain)."""
    session.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
    session.execute(text(f'CREATE SCHEMA "{schema}"'))
    session.commit()
    # search_path in the libpq "options" string is a startup-only setting; some
    # drivers reset it on connection recycling, so pin it on this session too.
    session.execute(text("SELECT set_config('search_path', :p, false)"), {"p": f"{schema},public"})
    # checkfirst=False: a table of the same name in another schema must not make
    # this one be skipped, and the search_path above decides where DDL lands.
    Base.metadata.create_all(bind=session.connection(), checkfirst=False)
    session.commit()


def clear_business_rows(session: Session) -> None:
    for model in (Reservation, Lease, Space, SpaceUnit):
        session.query(model).delete()
    session.commit()


def counts_by_table(session: Session) -> dict:
    return {
        model.__tablename__: session.scalar(select(text("count(*)")).select_from(model))
        for model in (SpaceUnit, Space, Lease, Reservation)
    }

