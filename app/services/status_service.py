"""compute_space_status(site_id, at_date): the one entrypoint the API and boards reuse."""
from __future__ import annotations

import time
import uuid
from datetime import date, datetime, timezone

from sqlalchemy.orm import Session

from app.services import loader
from app.services import status_core as core


def compute_space_status(
    session: Session,
    site_id: uuid.UUID,
    at_date: date | None = None,
    *,
    now: datetime | None = None,
    window_days: int = 30,
) -> dict:
    """Full payload: stations, unit rollup, rates and floor/product-type groups.

    at_date defaults to the caller's today; now is the reservation clock and is
    injectable so the HTTP layer can be frozen in tests.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    at_date = at_date or now.date()
    started = time.perf_counter()

    # Four one-statement index scans, then one in-memory pass: no lazy loads and
    # no per-row queries, so the SQL cost is four round trips, not 3000.
    unit_rows = loader.load_unit_rows(session, site_id)
    space_rows = loader.load_space_rows(session, site_id)
    leases = loader.load_lease_rows(session, site_id)
    reservations = loader.load_reservation_rows(session, site_id, now)
    loaded = time.perf_counter()

    result = core.compute(str(site_id), at_date, now, unit_rows, space_rows, leases, reservations, window_days)
    totals = core.totals(result)
    rates = core.rates_from(totals)
    units = core.unit_rollups(result, unit_rows)
    by_floor = core.group_summary(result, "floor_no")
    by_product_type = core.group_summary(result, "product_type")
    finished = time.perf_counter()

    return {
        "site_id": str(site_id),
        "at_date": at_date.isoformat(),
        "now": now.astimezone(timezone.utc).isoformat(),
        "expiring_window_days": window_days,
        "totals": totals,
        "rates": rates,
        "units": units,
        "by_floor": by_floor,
        "by_product_type": by_product_type,
        # rendered lazily: see render_stations()
        "stations": _StationRows(result),
        "meta": {
            "compute_ms": round((finished - started) * 1000.0, 3),
            "core_ms": round((finished - loaded) * 1000.0, 3),
            "station_count": len(result.stations),
            "unit_count": len(unit_rows),
        },
    }


def render_stations(payload: dict) -> dict:
    """Materialise payload["stations"] into the documented JSON objects.

    The rows are kept as tuples until somebody actually asks for the list (HTTP
    layer, test, cache warm-up): building 3080 dicts costs more than the whole
    rule pass, and most internal callers only read the totals.
    """
    rows = payload["stations"]
    if isinstance(rows, _StationRows):
        payload["stations"] = [dict(zip(core.STATION_FIELDS, row)) for row in rows.rows()]
    return payload


class _StationRows:
    """Deferred station list: keeps the result, expands to JSON objects on demand."""

    __slots__ = ("result",)

    def __init__(self, result: core.StatusResult) -> None:
        self.result = result

    def __len__(self) -> int:
        return len(self.result.stations)

    def __iter__(self):
        return iter(core.stations_payload(self.result))

    def rows(self) -> list[tuple]:
        return core.stations_payload(self.result)


def station_objects(payload: dict) -> list[dict]:
    """The documented JSON objects for every workstation (after render_stations)."""
    return payload["stations"]