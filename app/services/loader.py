"""Database adapter: read the four rowsets the pure core needs.

Each loader issues exactly one statement scoped by site_id, filters soft-deleted
rows and selects only the columns the rules use, so one workstation site costs
four index scans and no ORM object graph.

The statements are sent as plain SQL through the session's connection: the
projections are read-only, positional and typed by the query, and Session.execute
adds autoflush/expire bookkeeping that measured ~30-40 ms per request at 3000
workstations on a remote instance. Nothing is interpolated into the SQL text -
every value goes as a bound parameter.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.status_core import LeaseRow, ReservationRow, SpaceRow, UnitRow

# Row construction without the dataclass __init__: a site holds a few thousand
# leases, and filling the (slotted) attributes directly keeps the load step at
# a couple of milliseconds.
# Statement timeouts: a shared instance can stall a scan for seconds, and a status
# board must fail fast instead of hanging the request. The timeout is per statement
# and applied on the session's connection before the four reads.
STATEMENT_TIMEOUT_MS = 5000


def _connection(session: Session):
    connection = session.connection()
    if not session.info.get("space_status_timeout"):
        connection.exec_driver_sql(f"SET LOCAL statement_timeout = {int(STATEMENT_TIMEOUT_MS)}")
        session.info["space_status_timeout"] = True
    return connection


_SQL_UNITS = text(
    "SELECT id, code, kind, floor_no, product_type, rentable FROM space_unit"
    " WHERE site_id = :site_id AND deleted_at IS NULL"
)
_SQL_SPACES = text(
    "SELECT id, unit_id, code, floor_no, product_type, rentable FROM space"
    " WHERE site_id = :site_id AND deleted_at IS NULL"
)
_SQL_LEASES = text(
    "SELECT space_id, start_date, end_date FROM lease"
    " WHERE site_id = :site_id AND deleted_at IS NULL AND status = 'active'"
)
_SQL_RESERVATIONS = text(
    "SELECT space_id, expires_at FROM reservation"
    " WHERE site_id = :site_id AND deleted_at IS NULL AND status = 'active'"
    " AND expires_at > :now"
)


def load_unit_rows(session: Session, site_id: uuid.UUID) -> list[UnitRow]:
    rows = _connection(session).execute(_SQL_UNITS, {"site_id": site_id}).all()
    make = UnitRow.__new__
    put = object.__setattr__
    out = []
    append = out.append
    for rid, code, kind, floor_no, product_type, rentable in rows:
        row = make(UnitRow)
        put(row, "id", rid)
        put(row, "code", code)
        put(row, "kind", kind)
        put(row, "floor_no", floor_no)
        put(row, "product_type", product_type)
        put(row, "rentable", rentable)
        append(row)
    return out


def load_space_rows(session: Session, site_id: uuid.UUID) -> list[SpaceRow]:
    rows = _connection(session).execute(_SQL_SPACES, {"site_id": site_id}).all()
    make = SpaceRow.__new__
    put = object.__setattr__
    out = []
    append = out.append
    for rid, unit_id, code, floor_no, product_type, rentable in rows:
        row = make(SpaceRow)
        put(row, "id", rid)
        put(row, "unit_id", unit_id)
        put(row, "code", code)
        put(row, "floor_no", floor_no)
        put(row, "product_type", product_type)
        put(row, "rentable", rentable)
        append(row)
    return out


def load_lease_rows(session: Session, site_id: uuid.UUID) -> list[LeaseRow]:
    # Only active leases can influence a status; the core re-checks the dates.
    rows = _connection(session).execute(_SQL_LEASES, {"site_id": site_id}).all()
    make = LeaseRow.__new__
    put = object.__setattr__
    out = []
    append = out.append
    for space_id, start_date, end_date in rows:
        row = make(LeaseRow)
        put(row, "space_id", space_id)
        put(row, "start_date", start_date)
        put(row, "end_date", end_date)
        put(row, "status", "active")
        append(row)
    return out


def load_reservation_rows(session: Session, site_id: uuid.UUID, now: datetime) -> list[ReservationRow]:
    # Expiry is filtered by the injected clock, never by the database clock.
    rows = _connection(session).execute(_SQL_RESERVATIONS, {"site_id": site_id, "now": now}).all()
    make = ReservationRow.__new__
    put = object.__setattr__
    out = []
    append = out.append
    for space_id, expires_at in rows:
        row = make(ReservationRow)
        put(row, "space_id", space_id)
        put(row, "expires_at", expires_at)
        put(row, "status", "active")
        append(row)
    return out