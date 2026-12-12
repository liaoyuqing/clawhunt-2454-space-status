"""Engine + session factory with a configurable search_path so every order can own a schema."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

_engines: dict[tuple[str, str], Engine] = {}


def get_engine(database_url: str, schema: str, **pool: object) -> Engine:
    """Cached per (url, schema); keyword arguments configure the connection pool only."""
    key = (database_url, schema)
    if key not in _engines:
        _engines[key] = create_engine(
            database_url,
            pool_pre_ping=True,
            connect_args={"options": f"-csearch_path={schema},public"},
            **pool,
        )
    return _engines[key]


@contextmanager
def session_scope(engine: Engine) -> Iterator[Session]:
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()


def apply_search_path(session: Session, schema: str) -> None:
    session.execute(text("SELECT set_config('search_path', :p, false)"), {"p": f"{schema},public"})