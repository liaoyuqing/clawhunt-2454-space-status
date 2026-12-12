"""Deterministic fictional dataset: 500 units / 3080 workstations. No real data."""
from __future__ import annotations

import random
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import insert
from sqlalchemy.orm import Session

from app.models.space import Lease, Reservation, Space, SpaceUnit

FIXED_SEED = 20261107


@dataclass(frozen=True)
class DatasetShape:
    # Reference shape: 100 floor areas of 21 workstations + 20 open co-working
    # areas of 30 workstations + 380 single-station rooms
    # = 500 units and 3080 workstations (order asks for at least 3000).
    units: int = 500
    stations: int = 3080
    floors: int = 5
    floor_units: int = 100
    open_area_units: int = 20
    stations_per_floor_unit: int = 21
    open_area_units_per_floor: int = 30

    @property
    def scoped_units(self) -> int:
        """Units that hold stations (floor areas + open areas); the rest are rooms."""
        return self.floor_units + self.open_area_units

    @property
    def room_units(self) -> int:
        return self.units - self.scoped_units

    def check(self) -> None:
        # Reference mix: 100*21 + 20*30 + 380*1 = 2100 + 600 + 380 = 3080
        total_stations = (
            self.floor_units * self.stations_per_floor_unit
            + self.open_area_units * self.open_area_units_per_floor
            + 1 * self.room_units
        )
        if total_stations != self.stations:
            raise ValueError(f'shape does not add up: {total_stations} != {self.stations}')
        if self.scoped_units > self.units:
            raise ValueError('more station-holding units than units')

FLOOR_PRODUCTS = ("hot_desk", "dedicated_desk")
OPEN_AREA_PRODUCTS = ("hot_desk", "event_space")
ROOM_PRODUCTS = ("private_office", "suite")


def build_dataset(
    session: Session,
    org_id: uuid.UUID,
    site_id: uuid.UUID,
    at_date: date,
    now: datetime,
    shape: DatasetShape = DatasetShape(),
    seed: int = FIXED_SEED,
) -> dict:
    """Insert a reproducible fictional site; return the tallies implied by the plan."""
    shape.check()
    rng = random.Random(seed)
    creator = uuid.uuid4()
    expected = {
        "leased": 0,
        "leased_current": 0,
        "vacant": 0,
        "reserved": 0,
        "unavailable": 0,
        "upcoming": 0,
        "expiring_30d": 0,
    }
    unit_values: list[dict] = []
    space_values: list[dict] = []
    lease_values: list[dict] = []
    reservation_values: list[dict] = []

    per_unit_plan = (
        [shape.stations_per_floor_unit] * shape.floor_units
        + [shape.open_area_units_per_floor] * shape.open_area_units
        + [1] * shape.room_units
    )
    total_stations = 0
    for i, per_unit in enumerate(per_unit_plan):
        total_stations += per_unit
        if i < shape.floor_units:
            # Owned floor area: every workstation is its own rentable position.
            kind, ptype, prefix = "floor", FLOOR_PRODUCTS[i % 2], "FS"
        elif i < shape.scoped_units:
            # Open co-working area: several stations that share one small unit price.
            kind, ptype, prefix = "floor", OPEN_AREA_PRODUCTS[i % 2], "OA"
        else:
            kind = "office" if i % 2 else "suite"
            ptype = ROOM_PRODUCTS[0] if kind == "office" else ROOM_PRODUCTS[1]
            prefix = "RM"
        unit_id = uuid.uuid4()
        unit_values.append(
            {
                "id": unit_id,
                "org_id": org_id,
                "site_id": site_id,
                "created_by": creator,
                "code": f"{prefix}{i + 1:03d}",
                "name": f"Unit {i + 1:03d}",
                "kind": kind,
                "floor_no": 1 + (i % shape.floors),
                "product_type": ptype,
                "rentable": not (i % 97 == 96),  # ~1% of units are closed
                "total_price_cents": 4000000 if prefix == "RM" else 3_600_000,
            }
        )
        for j in range(per_unit):
            space_values.append(
                {
                    "id": uuid.uuid4(),
                    "org_id": org_id,
                    "site_id": site_id,
                    "created_by": creator,
                    "unit_id": unit_id,
                    "code": f"{prefix}{i + 1:03d}-{j + 1:02d}",
                    "floor_no": 1 + (i % shape.floors),
                    "product_type": ptype,
                    "rentable": unit_values[-1]["rentable"],
                    "list_price_cents": 120000,
                }
            )

    assert total_stations == shape.stations, (total_stations, shape)

    def lease(space_id: uuid.UUID, unit_id: uuid.UUID, start: date, end: date, rent: int) -> dict:
        return {
            "id": uuid.uuid4(),
            "org_id": org_id,
            "site_id": site_id,
            "created_by": creator,
            "space_id": space_id,
            "unit_id": unit_id,
            "status": "active",
            "start_date": start,
            "end_date": end,
            "monthly_rent_cents": rent,
        }

    for sp in space_values:
        if not sp["rentable"]:
            expected["unavailable"] += 1
            continue
        roll = rng.random()
        if roll < 0.62:
            start = at_date - timedelta(days=rng.randint(30, 400))
            end = at_date + timedelta(days=rng.choice([5, 15, 30, 31, 60, 120, 300]))
            lease_values.append(lease(sp["id"], sp["unit_id"], start, end, 90000))
            expected["leased"] += 1
            expected["leased_current"] += 1  # ①: covers at_date
            # End dates of 5/15/30 land inside the 30-day window, so the flag is implied.
            if at_date < end <= at_date + timedelta(days=30):
                expected["expiring_30d"] += 1
        elif roll < 0.72:
            start = at_date + timedelta(days=rng.randint(5, 90))
            lease_values.append(lease(sp["id"], sp["unit_id"], start, start + timedelta(days=365), 110000))
            expected["leased"] += 1
            expected["upcoming"] += 1
        elif roll < 0.82:
            reservation_values.append(
                {
                    "id": uuid.uuid4(),
                    "org_id": org_id,
                    "site_id": site_id,
                    "created_by": creator,
                    "space_id": sp["id"],
                    "status": "active",
                    "expires_at": now + timedelta(hours=rng.randint(1, 72)),
                }
            )
            expected["reserved"] += 1
        else:
            expected["vacant"] += 1

    # Bulk INSERT through Core: units and workstations share one flush-free path,
    # ids are pre-assigned and spaces reference their unit by value.
    session.execute(insert(SpaceUnit), unit_values)
    session.execute(insert(Space), space_values)
    if lease_values:
        session.execute(insert(Lease), lease_values)
    if reservation_values:
        session.execute(insert(Reservation), reservation_values)
    session.commit()
    return expected