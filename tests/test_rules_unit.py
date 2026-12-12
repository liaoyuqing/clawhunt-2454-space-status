"""Unit tests for rule priority, reserved/vacant, unavailability and rate arithmetic."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

from app.services.status_core import (
    LeaseRow,
    ReservationRow,
    SpaceRow,
    UnitRow,
    compute,
    evaluate_station,
    group_summary,
    rates_from,
    totals,
    unit_rollup,
)

AT = date(2026, 12, 10)
NOW = datetime(2026, 12, 10, 2, 0, tzinfo=timezone.utc)


def _rows(n: int = 1, rentable: bool = True, kind: str = "floor", product_type: str = "hot_desk"):
    unit = UnitRow(id=uuid.uuid4(), code="U", kind=kind, floor_no=2, product_type=product_type, rentable=True)
    spaces = [
        SpaceRow(id=uuid.uuid4(), unit_id=unit.id, code=f"S{i}", floor_no=2, product_type=product_type, rentable=rentable)
        for i in range(n)
    ]
    return unit, spaces


def test_priority_leased_before_reserved() -> None:
    unit, spaces = _rows()
    leases = [LeaseRow(spaces[0].id, AT - timedelta(days=5), AT + timedelta(days=200))]
    reservations = [ReservationRow(spaces[0].id, NOW + timedelta(hours=5))]
    st = evaluate_station(spaces[0], unit, leases, reservations, AT, NOW)
    assert (st.status, st.upcoming) == ("leased", False)


def test_upcoming_when_only_future_lease() -> None:
    unit, spaces = _rows()
    leases = [LeaseRow(spaces[0].id, AT + timedelta(days=3), AT + timedelta(days=368))]
    st = evaluate_station(spaces[0], unit, leases, [], AT, NOW)
    assert (st.status, st.upcoming, st.expiring_30d) == ("leased", True, False)
    assert st.upcoming_start_date == AT + timedelta(days=3)
    assert st.lease_end_date is None


def test_reserved_only_while_reservation_unexpired() -> None:
    unit, spaces = _rows()
    live = evaluate_station(spaces[0], unit, [], [ReservationRow(spaces[0].id, NOW + timedelta(seconds=1))], AT, NOW)
    dead = evaluate_station(spaces[0], unit, [], [ReservationRow(spaces[0].id, NOW - timedelta(seconds=1))], AT, NOW)
    same = evaluate_station(spaces[0], unit, [], [ReservationRow(spaces[0].id, NOW)], AT, NOW)
    assert (live.status, dead.status, same.status) == ("reserved", "vacant", "vacant")


def test_non_rentable_space_is_unavailable_even_if_leased() -> None:
    unit, spaces = _rows(rentable=False)
    leases = [LeaseRow(spaces[0].id, AT - timedelta(days=5), AT + timedelta(days=100))]
    assert evaluate_station(spaces[0], unit, leases, [], AT, NOW).status == "unavailable"


def test_rates_exclude_unavailable_and_reserved_from_numerator() -> None:
    unit, spaces = _rows(10)
    leases, reservations = [], []
    for i, sp in enumerate(spaces):
        if i < 4:
            leases.append(LeaseRow(sp.id, AT - timedelta(days=30), AT + timedelta(days=300)))
        elif i < 5:
            leases.append(LeaseRow(sp.id, AT + timedelta(days=10), AT + timedelta(days=400)))
        elif i < 7:
            reservations.append(ReservationRow(sp.id, NOW + timedelta(hours=3)))
    result = compute("site", AT, NOW, [unit], spaces, leases, reservations)
    counts = totals(result)
    assert counts == {
        "leased": 5,
        "leased_current": 4,
        "vacant": 3,
        "reserved": 2,
        "unavailable": 0,
        "upcoming": 1,
        "expiring_30d": 0,
    }
    rates = rates_from(counts)
    # ① 4 of 10 rentable: occupancy 40.0%. The fifth leased station is ② (upcoming):
    # it enters contracted once, (4 + 1) / 10 = 50.0%, and never enters occupancy.
    # The 2 reserved stations sit in the denominator but in neither numerator.
    assert rates["occupancy"] == {"numerator": 4, "denominator": 10, "percent": "40.0"}
    assert rates["contracted"] == {"numerator": 5, "denominator": 10, "percent": "50.0"}


def test_upcoming_counts_once_and_only_in_contracted() -> None:
    """② must not leak into occupancy and must not be counted twice in contracted."""
    unit, spaces = _rows(5)
    leases: list[LeaseRow] = []
    for i in (0, 1):
        leases.append(LeaseRow(spaces[i].id, AT - timedelta(days=30), AT + timedelta(days=300)))
    leases.append(LeaseRow(spaces[2].id, AT + timedelta(days=7), AT + timedelta(days=372)))
    reservations = [ReservationRow(spaces[3].id, NOW + timedelta(hours=3))]
    result = compute("site", AT, NOW, [unit], spaces, leases, reservations)
    counts = totals(result)
    # 2 covered + 1 upcoming + 1 reserved + 1 vacant = 5 rentable stations.
    assert (counts["leased"], counts["leased_current"], counts["upcoming"]) == (3, 2, 1)
    rates = rates_from(counts)
    # occupancy ignores ② completely: 2 / 5 = 40.0%.
    assert rates["occupancy"] == {"numerator": 2, "denominator": 5, "percent": "40.0"}
    # contracted adds ② exactly once (3, never 4): 3 / 5 = 60.0%.
    assert rates["contracted"] == {"numerator": 3, "denominator": 5, "percent": "60.0"}
    assert rates["contracted"]["numerator"] == counts["leased_current"] + counts["upcoming"]


def test_rate_one_decimal_and_empty_denominator() -> None:
    assert rates_from({"leased": 1, "leased_current": 1, "vacant": 0, "reserved": 0, "unavailable": 9, "upcoming": 0, "expiring_30d": 0})["occupancy"]["percent"] == "100.0"
    assert rates_from({"leased": 2, "leased_current": 2, "vacant": 1, "reserved": 0, "unavailable": 0, "upcoming": 0, "expiring_30d": 0})["occupancy"]["percent"] == "66.7"
    zero = rates_from({"leased": 0, "leased_current": 0, "vacant": 0, "reserved": 0, "unavailable": 4, "upcoming": 0, "expiring_30d": 0})
    assert zero["occupancy"] == {"numerator": 0, "denominator": 0, "percent": "0.0"}
    assert zero["contracted"] == {"numerator": 0, "denominator": 0, "percent": "0.0"}


def test_unit_rollup_whole_room_vs_floor_area() -> None:
    room = UnitRow(id=uuid.uuid4(), code="RM1", kind="office", floor_no=1, product_type="private_office", rentable=True)
    room_space = SpaceRow(id=uuid.uuid4(), unit_id=room.id, code="RM1-1", floor_no=1, product_type="private_office", rentable=True)
    floor = UnitRow(id=uuid.uuid4(), code="FS1", kind="floor", floor_no=1, product_type="hot_desk", rentable=True)
    floor_spaces = [
        SpaceRow(id=uuid.uuid4(), unit_id=floor.id, code=f"FS1-{i}", floor_no=1, product_type="hot_desk", rentable=True)
        for i in range(4)
    ]
    leases = [
        LeaseRow(room_space.id, AT - timedelta(days=10), AT + timedelta(days=100)),
        LeaseRow(floor_spaces[0].id, AT - timedelta(days=10), AT + timedelta(days=100)),
        LeaseRow(floor_spaces[1].id, AT - timedelta(days=10), AT + timedelta(days=100)),
    ]
    result = compute("site", AT, NOW, [room, floor], [room_space, *floor_spaces], leases, [])
    assert unit_rollup(result, room)["status"] == "leased"
    assert unit_rollup(result, floor)["status"] == "vacant"
    assert unit_rollup(result, floor)["space_counts"]["leased"] == 2


def test_group_by_floor_and_product_type() -> None:
    units, spaces = [], []
    for floor in (1, 2):
        u = UnitRow(id=uuid.uuid4(), code=f"FS{floor}", kind="floor", floor_no=floor, product_type="hot_desk", rentable=True)
        units.append(u)
        for i in range(3):
            spaces.append(SpaceRow(id=uuid.uuid4(), unit_id=u.id, code=f"S{floor}{i}", floor_no=floor, product_type="hot_desk", rentable=True))
    leases = [LeaseRow(spaces[0].id, AT - timedelta(days=5), AT + timedelta(days=90))]
    result = compute("site", AT, NOW, units, spaces, leases, [])
    by_floor = group_summary(result, "floor_no")
    assert [g["key"] for g in by_floor] == [1, 2]
    assert by_floor[0]["space_counts"]["leased"] == 1
    assert by_floor[0]["rates"]["occupancy"]["percent"] == "33.3"
    assert by_floor[1]["rates"]["occupancy"] == {"numerator": 0, "denominator": 3, "percent": "0.0"}
    assert group_summary(result, "product_type")[0]["key"] == "hot_desk"


def test_custom_window_days_is_honoured() -> None:
    unit, spaces = _rows()
    leases = [LeaseRow(spaces[0].id, AT - timedelta(days=5), AT + timedelta(days=45))]
    assert evaluate_station(spaces[0], unit, leases, [], AT, NOW, 30).expiring_30d is False
    assert evaluate_station(spaces[0], unit, leases, [], AT, NOW, 45).expiring_30d is True

