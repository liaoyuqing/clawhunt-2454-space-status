"""Runnable walkthrough: seed a small site, ask for the status, print the answer.

    python -m docs.demo

The site is fictional and rebuilt on every run (deterministic seed), so the
printed numbers can be compared against docs/口径说明.md line by line.
"""
from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.db import get_engine, session_scope
from app.models import Base
from app.models.space import Lease, Reservation, Space, SpaceUnit
from app.services.status_service import compute_space_status, render_stations

ORG = uuid.UUID("11111111-1111-4111-8111-111111111111")
ACTOR = uuid.UUID("22222222-2222-4222-8222-222222222222")
SITE = uuid.UUID("33333333-3333-4333-8333-333333333333")
TODAY = date(2026, 12, 10)
NOW = datetime(2026, 12, 10, 2, 0, tzinfo=timezone.utc)


def _unit(session: Session, code: str, kind: str, floor_no: int, product: str, rentable: bool = True) -> SpaceUnit:
    unit = SpaceUnit(
        id=uuid.uuid4(), org_id=ORG, site_id=SITE, created_by=ACTOR, code=code, name=code,
        kind=kind, floor_no=floor_no, product_type=product, rentable=rentable,
        total_price_cents=3600000 if kind == "floor" else 4000000,
    )
    session.add(unit)
    session.flush()
    return unit


def _space(session: Session, unit: SpaceUnit, code: str, rentable: bool = True) -> Space:
    space = Space(
        id=uuid.uuid4(), org_id=ORG, site_id=SITE, created_by=ACTOR, unit_id=unit.id, code=code,
        floor_no=unit.floor_no, product_type=unit.product_type, rentable=rentable, list_price_cents=120000,
    )
    session.add(space)
    session.flush()
    return space


def _lease(session: Session, space: Space, start: date, end: date, status: str = "active") -> None:
    session.add(
        Lease(
            id=uuid.uuid4(), org_id=ORG, site_id=SITE, created_by=ACTOR, space_id=space.id,
            unit_id=space.unit_id, status=status, start_date=start, end_date=end, monthly_rent_cents=90000,
        )
    )


def _reservation(session: Session, space: Space, expires_at: datetime) -> None:
    session.add(
        Reservation(
            id=uuid.uuid4(), org_id=ORG, site_id=SITE, created_by=ACTOR, space_id=space.id,
            status="active", expires_at=expires_at,
        )
    )


def build(session: Session) -> None:
    """6 workstations: every rule and every boundary once."""
    area = _unit(session, "FS1", "floor", 3, "hot_desk")
    a1, a2, a3 = (_space(session, area, f"FS1-{i}") for i in (1, 2, 3))
    _lease(session, a1, TODAY - timedelta(days=90), TODAY + timedelta(days=30))          # expires exactly on day 30
    _lease(session, a2, TODAY - timedelta(days=60), TODAY + timedelta(days=31))          # day 31: no flag
    _lease(session, a3, TODAY - timedelta(days=200), TODAY + timedelta(days=10))         # renews in time
    _lease(session, a3, TODAY + timedelta(days=10), TODAY + timedelta(days=375))         # contiguous renewal

    room = _unit(session, "RM1", "suite", 2, "suite")
    r1 = _space(session, room, "RM1-1")
    _lease(session, r1, TODAY + timedelta(days=20), TODAY + timedelta(days=385))          # only a future lease

    office = _unit(session, "RM2", "office", 2, "private_office")
    r2 = _space(session, office, "RM2-1")
    _reservation(session, r2, NOW + timedelta(hours=2))                                   # live reservation

    closed = _unit(session, "RM3", "office", 1, "private_office", rentable=False)
    _space(session, closed, "RM3-1", rentable=False)
    session.commit()


def main() -> None:
    settings = Settings.from_env()
    engine = get_engine(settings.database_url, settings.db_schema)
    with engine.begin() as conn:
        conn.execute(text(f'DROP SCHEMA IF EXISTS "{settings.db_schema}" CASCADE'))
        conn.execute(text(f'CREATE SCHEMA "{settings.db_schema}"'))
    Base.metadata.create_all(engine)
    with session_scope(engine) as session:
        build(session)
        payload = render_stations(compute_space_status(session, SITE, at_date=TODAY, now=NOW))
    summary = {
        "totals": payload["totals"],
        "rates": payload["rates"],
        "stations": [
            {"code": s["code"], "status": s["status"], "upcoming": s["upcoming"], "expiring_30d": s["expiring_30d"]}
            for s in payload["stations"]
        ],
        "units": [{"code": u["code"], "kind": u["kind"], "status": u["status"]} for u in payload["units"]],
        "meta": payload["meta"],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
