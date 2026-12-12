"""Test fixtures. Every test runs against a real PostgreSQL 16 database.

Set TEST_DATABASE_URL (and TEST_DB_SCHEMA, default s2454b) to point at an empty,
disposable schema on the PostgreSQL 16 instance; nothing is mocked: the rules are
exercised through SQLAlchemy rows written by the fixtures below.
"""
from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.db import get_engine, session_scope
from app.models import Base as _Base
from app.models import Lease, Reservation, Space, SpaceUnit

DEFAULT_URL = "postgresql+psycopg://postgres:postgres@127.0.0.1:5432/space_status"
TEST_URL = os.environ.get("TEST_DATABASE_URL", DEFAULT_URL)
TEST_SCHEMA = os.environ.get("TEST_DB_SCHEMA", "s2454b")

# One fixed evaluation instant keeps every test deterministic:
#   business day    2026-12-10
#   reservation cutoff 2026-12-10T02:00:00Z
TODAY = date(2026, 12, 10)
NOW = datetime(2026, 12, 10, 2, 0, tzinfo=timezone.utc)
ORG_ID = uuid.UUID("11111111-1111-4111-8111-111111111111")
ACTOR_ID = uuid.UUID("22222222-2222-4222-8222-222222222222")


def pytest_configure(config):
    config.addinivalue_line("markers", "integration: needs a live PostgreSQL 16")


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings(database_url=TEST_URL, db_schema=TEST_SCHEMA)


@pytest.fixture(scope="session")
def engine(settings: Settings):
    eng = get_engine(settings.database_url, settings.db_schema)
    with eng.begin() as conn:
        conn.execute(text(f'DROP SCHEMA IF EXISTS "{settings.db_schema}" CASCADE'))
        conn.execute(text(f'CREATE SCHEMA "{settings.db_schema}"'))
    _Base.metadata.create_all(bind=eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def db(engine, settings: Settings) -> Iterator[Session]:
    """An empty business schema for every test (soft-truncate, keep DDL)."""
    with session_scope(engine) as s:
        # TRUNCATE, not DELETE: big seeded sites reuse uuids across runs otherwise
        s.execute(
            text(
                'TRUNCATE TABLE reservation, "lease", space, space_unit RESTART IDENTITY CASCADE'
            )
        )
        yield s


@pytest.fixture()
def site_id() -> uuid.UUID:
    return uuid.uuid4()


class Builder:
    """Tiny DSL so each test states the scenario in one or two lines."""

    def __init__(self, session: Session, site: uuid.UUID):
        self.s = session
        self.site = site

    def unit(self, kind: str = "floor", code: str = "FS1", floor_no: int = 1, product_type: str = "hot_desk", rentable: bool = True) -> SpaceUnit:
        u = SpaceUnit(
            org_id=ORG_ID, site_id=self.site, created_by=ACTOR_ID, code=code, name=code,
            kind=kind, floor_no=floor_no, product_type=product_type, rentable=rentable,
        )
        self.s.add(u)
        self.s.flush()
        return u

    def space(self, unit: SpaceUnit, code: str = "S1", rentable: bool = True) -> Space:
        sp = Space(
            org_id=ORG_ID, site_id=self.site, created_by=ACTOR_ID, unit_id=unit.id, code=code,
            floor_no=unit.floor_no, product_type=unit.product_type, rentable=rentable, list_price_cents=100000,
        )
        self.s.add(sp)
        self.s.flush()
        return sp

    def lease(self, space: Space, start: date, end: date, status: str = "active", deleted: bool = False) -> Lease:
        ls = Lease(
            org_id=ORG_ID, site_id=self.site, created_by=ACTOR_ID, space_id=space.id, unit_id=space.unit_id,
            status=status, start_date=start, end_date=end, monthly_rent_cents=80000,
            deleted_at=datetime.now(timezone.utc) if deleted else None,
        )
        self.s.add(ls)
        self.s.flush()
        return ls

    def reservation(self, space: Space, expires_at: datetime, status: str = "active") -> Reservation:
        r = Reservation(
            org_id=ORG_ID, site_id=self.site, created_by=ACTOR_ID, space_id=space.id,
            status=status, expires_at=expires_at,
        )
        self.s.add(r)
        self.s.flush()
        return r


@pytest.fixture()
def build(db: Session, site_id: uuid.UUID) -> Builder:
    return Builder(db, site_id)


@pytest.fixture()
def days():
    """Helper: TODAY + n days."""
    return lambda n: TODAY + timedelta(days=n)

