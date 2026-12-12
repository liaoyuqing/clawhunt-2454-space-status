"""Integration & end-to-end tests against a live PostgreSQL 16 instance.

These go through the real ORM rows, the service layer and the FastAPI routes;
time is frozen with freezegun so the reservation clock is deterministic.
"""
from __future__ import annotations

import asyncio
import time
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from fastapi.testclient import TestClient
from freezegun import freeze_time

from sqlalchemy.orm import Session as OrmSession, sessionmaker

from app.core.config import Settings
from app.core.db import get_engine as app_engine
from app.main import create_app
from app.services.status_service import compute_space_status, render_stations

from app.api.deps import get_db

from tests.conftest import NOW, TODAY

pytestmark = pytest.mark.integration


def _client(settings: Settings) -> TestClient:
    """Clock injected through app.state: every call sees NOW, wall clock untouched.

    Injecting instead of patching the clock keeps the client usable after the
    helper returns, so the same client can be driven from worker threads.
    """
    app = create_app(settings=settings)
    app.state.clock = lambda: NOW
    return TestClient(app)


def _client_with_pool(settings: Settings, engine) -> TestClient:
    """Client whose requests never touch the (thread-shared) session of the test.

    Each request opens its own short-lived session from a bounded pool, which is
    what a real deployment does; sharing one Session object across 16 threads is
    not a meaningful concurrency test.
    """
    app = create_app(settings=settings)
    app.state.clock = lambda: NOW
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    def _db():
        session: OrmSession = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _db
    return TestClient(app)


def _seed_mixed_site(build, days):
    """3 rooms + 1 open workstation area (+1 demo unit) = 11 workstations, one of every rule."""
    floor_unit = build.unit(kind="floor", code="FS1", floor_no=3, product_type="hot_desk")
    stations = [build.space(floor_unit, code=f"FS1-{i:02d}") for i in range(8)]
    office = build.unit(kind="office", code="RM1", floor_no=2, product_type="private_office")
    office_space = build.space(office, code="RM1-01")
    suite = build.unit(kind="suite", code="RM2", floor_no=4, product_type="suite")
    suite_space = build.space(suite, code="RM2-01")
    closed = build.unit(kind="office", code="RM3", floor_no=4, product_type="private_office", rentable=False)
    closed_space = build.space(closed, code="RM3-01")
    # 0 leased long, 1 leased expiring exactly +30, 2 leased expiring +31 (not flagged),
    # 3 upcoming, 4 reserved(live), 5 reserved(expired), 6 vacant, 7 renewal-protected
    build.lease(stations[0], days(-200), days(300))
    build.lease(stations[1], days(-100), days(30))
    build.lease(stations[2], days(-100), days(31))
    build.lease(stations[3], days(7), days(372))
    build.reservation(stations[4], NOW + timedelta(hours=6))
    build.reservation(stations[5], NOW - timedelta(hours=6))
    build.lease(stations[7], days(-90), days(20))
    build.lease(stations[7], days(20), days(400))
    build.lease(office_space, days(-30), days(320))
    build.reservation(suite_space, NOW + timedelta(minutes=30))
    build.lease(closed_space, days(-30), days(320))
    return floor_unit, stations, office, suite, closed


def test_end_to_end_via_http(build, settings, days, site_id) -> None:
    floor_unit, stations, office, suite, closed = _seed_mixed_site(build, days)
    build.s.commit()
    client = _client(settings)
    resp = client.get(f"/api/v1/sites/{site_id}/space-status")
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert resp.headers["X-Compute-Ms"]

    assert payload["at_date"] == TODAY.isoformat()
    flags = {s["code"]: (s["status"], s["upcoming"], s["expiring_30d"]) for s in payload["stations"]}
    assert flags["FS1-00"] == ("leased", False, False)
    assert flags["FS1-01"] == ("leased", False, True)   # ends exactly at +30
    assert flags["FS1-02"] == ("leased", False, False)  # +31 is outside the window
    assert flags["FS1-03"] == ("leased", True, False)
    assert flags["FS1-04"] == ("reserved", False, False)
    assert flags["FS1-05"] == ("vacant", False, False)  # reservation already expired
    assert flags["FS1-06"] == ("vacant", False, False)
    assert flags["FS1-07"] == ("leased", False, False)  # renewal suppresses the flag
    assert flags["RM1-01"] == ("leased", False, False)
    assert flags["RM2-01"] == ("reserved", False, False)
    assert flags["RM3-01"] == ("unavailable", False, False)

    totals = payload["totals"]
    # 6 leased = ① 5 covered + ② 1 upcoming (FS1-03); only ① enters occupancy.
    assert totals == {
        "leased": 6,
        "leased_current": 5,
        "vacant": 2,
        "reserved": 2,
        "unavailable": 1,
        "upcoming": 1,
        "expiring_30d": 1,
    }
    assert payload["rates"]["occupancy"] == {"numerator": 5, "denominator": 10, "percent": "50.0"}
    assert payload["rates"]["contracted"] == {"numerator": 6, "denominator": 10, "percent": "60.0"}

    units = {u["code"]: u for u in payload["units"]}
    assert units["RM1"]["status"] == "leased" and units["RM3"]["status"] == "unavailable"
    assert units["FS1"]["status"] == "vacant"
    assert units["FS1"]["space_counts"]["leased"] == 5
    assert units["FS1"]["space_counts"]["leased_current"] == 4  # FS1-03 is ②

    floors = {g["key"]: g for g in payload["by_floor"]}
    assert floors[3]["space_counts"]["leased"] == 5
    assert floors[3]["space_counts"]["leased_current"] == 4
    products = {g["key"]: g for g in payload["by_product_type"]}
    assert set(products) == {"hot_desk", "private_office", "suite"}
    assert products["suite"]["rates"]["occupancy"] == {"numerator": 0, "denominator": 1, "percent": "0.0"}


def test_post_variant_and_explicit_date(build, settings, days, site_id) -> None:
    _seed_mixed_site(build, days)
    build.s.commit()
    client = _client(settings)
    body = {"site_id": str(site_id), "at_date": (TODAY + timedelta(days=0)).isoformat()}
    resp = client.post("/api/v1/sites/space-status", json=body)
    assert resp.status_code == 200
    assert resp.json()["totals"]["leased"] == 6


def test_soft_deleted_rows_are_ignored(build, settings, days, site_id) -> None:
    unit = build.unit(kind="floor", code="FS9")
    space = build.space(unit, code="FS9-01")
    build.lease(space, days(-10), days(20))
    build.lease(space, days(20), days(400), deleted=True)
    build.s.commit()
    client = _client(settings)
    payload = client.get(f"/api/v1/sites/{site_id}/space-status", params={"at_date": TODAY.isoformat()}).json()
    assert payload["stations"][0]["expiring_30d"] is True  # the deleted renewal does not count


def test_other_site_is_not_leaked(build, settings, days, site_id) -> None:
    import uuid

    other = uuid.uuid4()
    _seed_mixed_site(build, days)
    build.s.commit()
    client = _client(settings)
    payload = client.get(f"/api/v1/sites/{other}/space-status", params={"at_date": TODAY.isoformat()}).json()
    assert payload["stations"] == []
    assert payload["rates"]["occupancy"]["denominator"] == 0


def test_concurrent_requests_return_identical_payloads(db, settings, days, site_id) -> None:
    """16 parallel calls (asyncio + TestClient thread pool) must agree exactly."""
    from tests.conftest import Builder

    b = Builder(db, site_id)
    _seed_mixed_site(b, days)
    db.commit()
    # Bounded pool: 16 concurrent requests share 4 connections (+4 overflow). Opening
    # a fresh connection per request times out on this remote instance.
    engine = app_engine(settings.database_url, settings.db_schema, pool_size=4, max_overflow=4)
    client = _client_with_pool(settings, engine)
    url = f"/api/v1/sites/{site_id}/space-status"
    params = {"at_date": TODAY.isoformat()}

    def fetch() -> dict:
        response = client.get(url, params=params)
        assert response.status_code == 200, response.text
        return response.json()

    async def call() -> dict:
        return await asyncio.to_thread(fetch)

    async def main() -> list[dict]:
        return await asyncio.gather(*(call() for _ in range(16)))

    results = asyncio.run(main())
    fingerprints = {tuple(sorted((s["code"], s["status"], s["expiring_30d"]) for s in r["stations"])) for r in results}
    nums = {(r["rates"]["occupancy"]["numerator"], r["rates"]["contracted"]["numerator"]) for r in results}
    assert len(results) == 16
    assert len(fingerprints) == 1
    assert nums == {(5, 6)}


def test_service_layer_without_http(build, settings, days, site_id) -> None:
    _seed_mixed_site(build, days)
    build.s.commit()
    payload = compute_space_status(build.s, site_id, at_date=TODAY, now=NOW)
    render_stations(payload)
    assert payload["meta"]["station_count"] == 11
    assert payload["meta"]["unit_count"] == 4  # FS1 + RM1 + RM2 + RM3


def test_wall_clock_inside_narrow_budget(build, settings, days, site_id) -> None:
    """Small guard: the 11-station site must not regress into per-row queries."""
    _seed_mixed_site(build, days)
    build.s.commit()
    started = time.perf_counter()
    for _ in range(20):
        compute_space_status(build.s, site_id, at_date=TODAY, now=NOW)
    avg_ms = (time.perf_counter() - started) * 1000 / 20
    # Generous ceiling for a shared remote instance; the real 300 ms budget is
    # measured on the 3000-workstation dataset in tests/test_performance.py and
    # benchmarks/run_perf.py, not here.
    assert avg_ms < 400, avg_ms


def test_business_date_picks_different_rules(db, settings, site_id, build, days) -> None:
    """Same rows, one date-driven story: covered, flagged, expired, upcoming."""
    unit = build.unit(kind="suite", code="RM9", floor_no=2, product_type="suite")
    space = build.space(unit, code="RM9-01")
    build.lease(space, days(0), days(60))  # covers TODAY .. TODAY+59, nothing renews it
    db.commit()
    client = _client(settings)

    def station(day: date) -> tuple:
        payload = client.get(
            f"/api/v1/sites/{site_id}/space-status", params={"at_date": day.isoformat()}
        ).json()
        row = payload["stations"][0]
        return row["status"], row["upcoming"], row["expiring_30d"]

    assert station(TODAY) == ("leased", False, False)  # 60 days left: outside the window
    assert station(days(20)) == ("leased", False, False)  # 40 days left: still outside
    assert station(days(30)) == ("leased", False, True)  # end date is exactly day 30: flagged
    assert station(days(59)) == ("leased", False, True)  # last covered day: still flagged
    assert station(days(60)) == ("vacant", False, False)  # end date reached: lease is over

def test_reconnection_after_backend_termination(settings) -> None:
    """A backend killed under the pool must be replaced, not handed out broken."""
    from sqlalchemy import create_engine

    engine = create_engine(
        settings.database_url,
        pool_pre_ping=True,
        # pool_size=1: the kill below must not be routed to a second slot.
        pool_size=1,
        connect_args={"options": f"-csearch_path={settings.db_schema},public"},
    )
    with engine.connect() as conn:
        victim = conn.exec_driver_sql("select pg_backend_pid()").scalar()
    # The single pooled slot now holds `victim`; kill it from a separate engine.
    killer = create_engine(settings.database_url)
    with killer.connect() as conn:
        assert conn.exec_driver_sql(f"select pg_terminate_backend({victim})").scalar() is True
    killer.dispose()
    pids = []
    for _ in range(3):  # pool_pre_ping discards the dead connection on checkout
        with engine.connect() as conn:
            assert conn.exec_driver_sql("select 42").scalar() == 42
            pids.append(conn.exec_driver_sql("select pg_backend_pid()").scalar())
    assert victim not in pids
    engine.dispose()