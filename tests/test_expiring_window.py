"""AC1/AC2 - the 30-day expiry window and the renewal exemption (unit-level, pure core).

AC1: end_date == at_date + 30 keeps expiring_30d, +31 drops it.
AC2: a workstation with a signed renewal never carries expiring_30d.
"""
from __future__ import annotations

import uuid
from datetime import date, timedelta

import pytest

from app.services.status_core import LeaseRow, SpaceRow, UnitRow, compute, unit_rollup

AT = date(2026, 12, 10)
NOW = __import__("datetime").datetime(2026, 12, 10, 2, 0, tzinfo=__import__("datetime").timezone.utc)


def _site(leases: list[LeaseRow], unit_rentable: bool = True, kind: str = "floor", spaces: int = 1):
    unit = UnitRow(
        id=uuid.uuid4(), code="FS1", kind=kind, floor_no=3, product_type="hot_desk", rentable=unit_rentable
    )
    rows = [SpaceRow(id=uuid.uuid4(), unit_id=unit.id, code=f"S{i}", floor_no=3, product_type="hot_desk", rentable=True) for i in range(spaces)]
    by_code = {r.code: r for r in rows}
    mapped = [LeaseRow(space_id=by_code.get("S0", rows[0]).id, start_date=l.start_date, end_date=l.end_date, status=l.status) for l in leases]
    return [unit], rows, mapped


def _lease(start: date, end: date, status: str = "active") -> LeaseRow:
    return LeaseRow(space_id=uuid.UUID(int=0), start_date=start, end_date=end, status=status)


@pytest.mark.parametrize("offset,expect", [(29, True), (30, True), (31, False), (60, False)])
def test_ac1_boundary_30_days_inclusive(offset: int, expect: bool) -> None:
    units, spaces, leases = _site([_lease(AT - timedelta(days=90), AT + timedelta(days=offset))])
    result = compute("site", AT, NOW, units, spaces, leases, [])
    station = result.stations[0]
    assert station.status == "leased"
    assert station.expiring_30d is expect
    assert station.lease_end_date == AT + timedelta(days=offset)


def test_ac1_end_date_equal_at_date_is_not_expiring() -> None:
    # A lease whose end_date == at_date no longer covers at_date (half-open interval).
    units, spaces, leases = _site([_lease(AT - timedelta(days=30), AT)])
    result = compute("site", AT, NOW, units, spaces, leases, [])
    assert result.stations[0].status == "vacant"
    assert result.stations[0].expiring_30d is False


def test_covering_lease_with_distant_renewal() -> None:
    # Renewal starts 40 days out: far outside the 30-day window, so the current
    # lease is not expiring and the station is plainly leased (not upcoming).
    leases = [_lease(AT - timedelta(days=10), AT + timedelta(days=60)), _lease(AT + timedelta(days=60), AT + timedelta(days=400))]
    units, spaces, rows = _site(leases)
    station = compute("site", AT, NOW, units, spaces, rows, []).stations[0]
    assert (station.status, station.upcoming, station.expiring_30d) == ("leased", False, False)


def test_ac2_contiguous_renewal_suppresses_expiring() -> None:
    leases = [_lease(AT - timedelta(days=90), AT + timedelta(days=15)), _lease(AT + timedelta(days=15), AT + timedelta(days=400))]
    units, spaces, rows = _site(leases)
    station = compute("site", AT, NOW, units, spaces, rows, []).stations[0]
    assert station.status == "leased"
    assert station.expiring_30d is False


def test_ac2_gap_renewal_also_suppresses_expiring() -> None:
    leases = [_lease(AT - timedelta(days=90), AT + timedelta(days=20)), _lease(AT + timedelta(days=25), AT + timedelta(days=390))]
    units, spaces, rows = _site(leases)
    station = compute("site", AT, NOW, units, spaces, rows, []).stations[0]
    assert station.expiring_30d is False


def test_ac2_renewal_only_helps_its_own_workstation() -> None:
    # Both stations carry the same expiring lease; only S0 gets the renewal. S1 must
    # keep the flag: a renewal on another workstation does not help this one (AC2).
    units, spaces, _ = _site([], spaces=2)
    by_code = {s.code: s for s in spaces}
    leases = [
        LeaseRow(by_code["S0"].id, AT - timedelta(days=90), AT + timedelta(days=20)),
        LeaseRow(by_code["S0"].id, AT + timedelta(days=20), AT + timedelta(days=400)),
        LeaseRow(by_code["S1"].id, AT - timedelta(days=90), AT + timedelta(days=20)),
    ]
    result = compute("site", AT, NOW, units, spaces, leases, [])
    flags = {s.code: s.expiring_30d for s in result.stations}
    assert flags == {"S0": False, "S1": True}


def test_cancelled_and_ended_leases_are_ignored() -> None:
    leases = [_lease(AT - timedelta(days=10), AT + timedelta(days=10), status="cancelled")]
    units, spaces, rows = _site(leases)
    assert compute("site", AT, NOW, units, spaces, rows, []).stations[0].status == "vacant"


def test_unit_not_rentable_marks_every_station_unavailable() -> None:
    units, spaces, rows = _site([_lease(AT - timedelta(days=10), AT + timedelta(days=10))], unit_rentable=False, spaces=3)
    result = compute("site", AT, NOW, units, spaces, rows, [])
    assert {s.status for s in result.stations} == {"unavailable"}
    assert unit_rollup(result, units[0])["status"] == "unavailable"

