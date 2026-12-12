"""Pure status computation for workstation-level space availability.

Design notes (why it is a pure function):
  * all rules are evaluated on plain value objects, so every rule is unit-testable
    without a database, and the API layer only loads the four rowsets;
  * "now" (reservation expiry) and "today" (default at_date) are injected, so tests
    freeze time instead of sleeping;
  * the whole pass is O(spaces + leases + reservations) with dict lookups and one
    group pass per attribute, which keeps a 3000-workstation site far under the
    300 ms budget even before the pure core is measured on its own.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

LEASED = "leased"
# ①: a signed lease covers at_date. Kept apart from LEASED because a ② station
# (signed, starts later) also reports status=leased; only ① enters occupancy.
LEASED_CURRENT = "leased_current"
VACANT = "vacant"
RESERVED = "reserved"
UNAVAILABLE = "unavailable"
STATUSES = (LEASED, VACANT, RESERVED, UNAVAILABLE)
# Column order of the tuples produced by stations_payload().
STATION_FIELDS = (
    "space_id", "code", "unit_id", "floor_no", "product_type",
    "status", "upcoming", "expiring_30d", "lease_end_date", "upcoming_start_date",
)
UPCOMING = "upcoming"
EXPIRING = "expiring_30d"


@dataclass(frozen=True, slots=True)
class SpaceRow:
    id: uuid.UUID
    unit_id: uuid.UUID | None
    code: str
    floor_no: int
    product_type: str
    rentable: bool


@dataclass(frozen=True, slots=True)
class UnitRow:
    id: uuid.UUID
    code: str
    kind: str  # office | suite | floor
    floor_no: int
    product_type: str
    rentable: bool


@dataclass(frozen=True, slots=True)
class LeaseRow:
    space_id: uuid.UUID
    start_date: date
    end_date: date | None  # None = evergreen (open-ended) lease
    status: str = "active"


@dataclass(frozen=True, slots=True)
class ReservationRow:
    space_id: uuid.UUID
    expires_at: datetime
    status: str = "active"


@dataclass(slots=True)
class RatePair:
    numerator: int
    denominator: int

    @property
    def percent(self) -> float:
        if self.denominator == 0:
            return 0.0
        return float(f"{self.numerator * 100.0 / self.denominator:.1f}")

    def as_dict(self) -> dict:
        return {
            "numerator": self.numerator,
            "denominator": self.denominator,
            "percent": f"{self.percent:.1f}",
        }


@dataclass(slots=True)
class StationStatus:
    space_id: uuid.UUID
    code: str
    unit_id: uuid.UUID | None
    floor_no: int
    product_type: str
    status: str
    upcoming: bool = False
    expiring_30d: bool = False
    lease_end_date: date | None = None
    upcoming_start_date: date | None = None

    def as_dict(self) -> dict:
        return {
            "space_id": str(self.space_id),
            "code": self.code,
            "unit_id": str(self.unit_id) if self.unit_id else None,
            "floor_no": self.floor_no,
            "product_type": self.product_type,
            "status": self.status,
            "upcoming": self.upcoming,
            "expiring_30d": self.expiring_30d,
            "lease_end_date": self.lease_end_date.isoformat() if self.lease_end_date else None,
            "upcoming_start_date": (
                self.upcoming_start_date.isoformat() if self.upcoming_start_date else None
            ),
        }


@dataclass(slots=True)
class StatusResult:
    site_id: str
    at_date: date
    now: datetime
    expiring_window_days: int
    stations: list[StationStatus] = field(default_factory=list)


def _counts() -> dict:
    return {
        LEASED: 0,
        LEASED_CURRENT: 0,
        VACANT: 0,
        RESERVED: 0,
        UNAVAILABLE: 0,
        UPCOMING: 0,
        EXPIRING: 0,
    }


def _accumulate(counts: dict, s: StationStatus) -> None:
    counts[s.status] += 1
    if s.status == LEASED and not s.upcoming:
        # ① only. A ② station (upcoming=true) is counted in LEASED for the status
        # totals, but never in the occupancy numerator.
        counts[LEASED_CURRENT] += 1
    if s.upcoming:
        counts[UPCOMING] += 1
    if s.expiring_30d:
        counts[EXPIRING] += 1


def rentable_total(counts: dict) -> int:
    """Denominator of both rates: every rentable workstation, whatever its status."""
    return counts[LEASED] + counts[VACANT] + counts[RESERVED]


def rates_from(counts: dict) -> dict:
    """occupancy = ① / denominator, contracted = (① + ②) / denominator.

    counts[LEASED] is ① + ② (a ② workstation reports status=leased as well), so it
    must not be used as a numerator: ① lives in counts[LEASED_CURRENT].
    """
    denominator = rentable_total(counts)
    current = counts[LEASED_CURRENT]
    return {
        "occupancy": RatePair(current, denominator).as_dict(),
        "contracted": RatePair(current + counts[UPCOMING], denominator).as_dict(),
    }


def evaluate_station(
    space: SpaceRow,
    unit: UnitRow | None,
    leases: list[LeaseRow],
    reservations: list[ReservationRow],
    at_date: date,
    now: datetime,
    window_days: int = 30,
) -> StationStatus:
    """Rule 1 (leased, maybe expiring_30d) -> 2 (upcoming) -> 3 (reserved) -> 4 (vacant).

    Evergreen leases (end_date is None) never expire and never carry the flag.
    """
    st = StationStatus(
        space_id=space.id,
        code=space.code,
        unit_id=space.unit_id,
        floor_no=unit.floor_no if unit else space.floor_no,
        product_type=unit.product_type if unit else space.product_type,
        status=VACANT,
    )
    if not space.rentable or not (unit.rentable if unit else True):
        st.status = UNAVAILABLE
        return st

    covering = [ls for ls in leases if ls.start_date <= at_date and (ls.end_date is None or at_date < ls.end_date)]
    if covering:
        # Overlapping covering leases are a data defect; the one starting last wins.
        current = max(covering, key=lambda ls: ls.start_date)
        st.status = LEASED
        st.lease_end_date = current.end_date
        st.expiring_30d = _is_expiring(current, leases, at_date, window_days)
        return st

    future = [ls for ls in leases if ls.start_date > at_date]
    if future:
        # Rule 2: nothing covers today, but a signed lease starts later.
        st.status = LEASED
        st.upcoming = True
        st.upcoming_start_date = min(ls.start_date for ls in future)
        return st

    if any(r.expires_at > now for r in reservations):
        st.status = RESERVED
    return st


def _is_expiring(current: LeaseRow, active: list[LeaseRow], at_date: date, window_days: int) -> bool:
    """True when the covering lease ends inside (at_date, at_date + window] and nothing renews it.

    The left edge is exclusive (a lease ending today already ended), the right edge
    is inclusive: day 30 after at_date still flags, day 31 does not. A renewal is
    another active lease on the same station that starts on or after the end date
    (contiguous), and the caller only hands over active leases.
    """
    edge = current.end_date
    if edge is None:
        return False
    if not (at_date < edge <= at_date + timedelta(days=window_days)):
        return False
    for other in active:
        if other is current or other.space_id != current.space_id:
            continue
        if other.start_date >= edge:
            return False
    return True


def compute(
    site_id: str,
    at_date: date,
    now: datetime,
    units: list[UnitRow],
    spaces: list[SpaceRow],
    leases: list[LeaseRow],
    reservations: list[ReservationRow],
    window_days: int = 30,
) -> StatusResult:
    """One pass over the workstations; every lookup is a dict/set hit.

    Rows arrive already filtered (active, not deleted) by app/services/loader.py;
    the status filters are re-applied so the core is safe to call with raw rows.
    """
    units_map = {u.id: u for u in units}
    leases_by_space: dict = {}
    for ls in leases:
        if ls.status != "active":
            continue
        bucket = leases_by_space.get(ls.space_id)
        if bucket is None:
            bucket = leases_by_space[ls.space_id] = []
        bucket.append(ls)
    reserved = set()
    for r in reservations:
        if r.expires_at > now:
            reserved.add(r.space_id)

    result = StatusResult(site_id=site_id, at_date=at_date, now=now, expiring_window_days=window_days)
    stations = result.stations
    append = stations.append
    empty: list = []
    expiring_until = at_date + timedelta(days=window_days)
    for space in spaces:
        unit = units_map.get(space.unit_id) if units_map else None
        st = StationStatus(
            space_id=space.id,
            code=space.code,
            unit_id=space.unit_id,
            floor_no=unit.floor_no if unit is not None else space.floor_no,
            product_type=unit.product_type if unit is not None else space.product_type,
            status=VACANT,
        )
        if not space.rentable or not (unit.rentable if unit is not None else True):
            st.status = UNAVAILABLE
            append(st)
            continue
        here = leases_by_space.get(space.id, empty)
        covering = None      # active lease with start_date <= at_date < end (last start wins)
        future_start = None  # earliest start_date strictly after at_date
        for ls in here:
            start = ls.start_date
            if at_date < start:
                if future_start is None or start < future_start:
                    future_start = start
            elif ls.end_date is None or at_date < ls.end_date:
                if covering is None or start > covering.start_date:
                    covering = ls
        if covering is not None:
            st.status = LEASED
            st.lease_end_date = covering.end_date
            edge = covering.end_date
            # Rule 1b: inside (at_date, at_date + window], unless a renewal starts on/after the edge.
            if edge is not None and at_date < edge <= expiring_until:
                renewed = False
                for ls in here:
                    if ls.start_date >= edge:
                        renewed = True
                        break
                st.expiring_30d = not renewed
            append(st)
            continue
        if future_start is not None:
            # Rule 2: nothing covers the date, but a signed lease starts later.
            st.status = LEASED
            st.upcoming = True
            st.upcoming_start_date = future_start
            append(st)
            continue
        if space.id in reserved:
            st.status = RESERVED
        append(st)
    return result


def totals(result: StatusResult) -> dict:
    counts = _counts()
    for s in result.stations:
        _accumulate(counts, s)
    return counts


def _aggregate_floor_status(counts: dict) -> str:
    if counts[VACANT]:
        return VACANT
    if counts[RESERVED]:
        return RESERVED
    if counts[LEASED]:
        return LEASED
    return UNAVAILABLE


def stations_by_unit(result: StatusResult) -> dict:
    grouped: dict = {}
    for s in result.stations:
        grouped.setdefault(s.unit_id, []).append(s)
    return grouped


def unit_rollup(result: StatusResult, unit: UnitRow, own: list[StationStatus] | None = None) -> dict:
    """A whole-room unit (office/suite) reports its single station; a floor area aggregates."""
    if own is None:
        own = stations_by_unit(result).get(unit.id, [])
    counts = _counts()
    for s in own:
        _accumulate(counts, s)
    if not unit.rentable:
        status = UNAVAILABLE
    elif unit.kind == "floor":
        status = _aggregate_floor_status(counts)
    else:
        status = own[0].status if own else VACANT
    return {
        "unit_id": str(unit.id),
        "code": unit.code,
        "kind": unit.kind,
        "floor_no": unit.floor_no,
        "product_type": unit.product_type,
        "rentable": unit.rentable,
        "status": status,
        "space_counts": dict(counts),
        "rates": rates_from(counts),
    }


def unit_rollups(result: StatusResult, units: list[UnitRow]) -> list[dict]:
    """One pass over the stations, then one row per unit (no nested scan per unit)."""
    grouped = stations_by_unit(result)
    empty: list = []
    return [unit_rollup(result, u, grouped.get(u.id, empty)) for u in units]


def stations_payload(result: StatusResult) -> list[tuple]:
    """Station rows as the API ships them, one tuple per row (order: STATION_FIELDS).

    Positional tuples with a shared column list are cheaper to build than a dict
    per row for 3000 workstations; the HTTP layer expands them into the documented
    JSON object shape (app/api/routes.py).
    """
    out: list[tuple] = []
    append = out.append
    for st in result.stations:
        append(
            (
                str(st.space_id),
                st.code,
                str(st.unit_id) if st.unit_id is not None else None,
                st.floor_no,
                st.product_type,
                st.status,
                st.upcoming,
                st.expiring_30d,
                st.lease_end_date.isoformat() if st.lease_end_date is not None else None,
                st.upcoming_start_date.isoformat() if st.upcoming_start_date is not None else None,
            )
        )
    return out


def group_counts(result: StatusResult, key: str) -> dict:
    """Group workstation totals by an attribute (floor_no or product_type)."""
    buckets: dict = {}
    for s in result.stations:
        value = getattr(s, key)
        bucket = buckets.get(value)
        if bucket is None:
            bucket = buckets[value] = _counts()
        _accumulate(bucket, s)
    return buckets


def group_summary(result: StatusResult, key: str) -> list[dict]:
    """Group workstation totals by an attribute (floor_no or product_type)."""
    buckets = group_counts(result, key)
    return [
        {"key": k, "space_counts": c, "rates": rates_from(c)}
        for k, c in sorted(buckets.items(), key=lambda kv: str(kv[0]))
    ]


__all__ = [
    "LEASED", "LEASED_CURRENT", "VACANT", "RESERVED", "UNAVAILABLE", "UPCOMING", "EXPIRING", "STATUSES",
    "STATION_FIELDS",
    "SpaceRow", "UnitRow", "LeaseRow", "ReservationRow", "RatePair", "StationStatus", "StatusResult",
    "rentable_total", "rates_from", "evaluate_station", "compute", "totals",
    "unit_rollup", "unit_rollups", "group_counts", "group_summary", "stations_by_unit",
    "stations_payload", "_is_expiring",
]
