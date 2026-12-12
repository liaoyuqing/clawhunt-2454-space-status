from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timezone

from fastapi import Request
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.db import get_engine, session_scope


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_clock(request: Request):
    return request.app.state.clock


def get_db(request: Request) -> Iterator[Session]:
    settings: Settings = request.app.state.settings
    with session_scope(get_engine(settings.database_url, settings.db_schema)) as session:
        yield session


def system_clock() -> datetime:
    return datetime.now(timezone.utc)
