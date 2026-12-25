"""Fourth Deep Audit Wave 11 regression tests: CAL-01 through CAL-10.

Verifies:
- CAL-01: Immutable origin-anchored month/year arithmetic (Jan 31, Feb 29 leap year, Jan 31->Jan 31 quarter split).
- CAL-02: Preflight ALL period-referencing tables and IntegrityError -> HTTP 409 on split/merge/delete.
- CAL-03: Split recomputes working/maintenance flags from calendar template; merge refuses heterogeneous flags (422).
- CAL-04: Merge enforces exact 0s contiguity (rejects 30s gap and 30s overlap).
- CAL-05: Timezone validation + DST-aware elapsed duration (America/New_York 2026-03-08 01:30-13:30 == 11.0h).
- CAL-06: Manual CRUD rejects overlapping periods (409).
- CAL-07: Production optimizer honors config.calendar_id and rejects cross-site/missing calendars.
- CAL-08: BudgetService fails closed on mixed-calendar schedules (or flags excluded tasks & non-bankable when explicit).
- CAL-09: MaterialFlowOptimizer infers task calendar first, fails closed on mixed/out-of-calendar tasks.
- CAL-10: week_start_day is honored in week bucket labels.
"""

from __future__ import annotations

from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.domain.models_budget import MineBudgetScenario
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Site
from app.domain.models_flow import FlowArc, FlowNetwork, FlowNode
from app.domain.models_resource import Activity, ActivityArea, MaterialType, Resource
from app.domain.models_scheduling import ScheduleVersion, Task
from app.routers import calendar_router
from app.services import calendar_service
from app.services.budget_service import BudgetService
from app.services.material_flow_optimizer import MaterialFlowConfig, material_flow_optimizer
from app.services.production_optimizer import ProductionScheduleConfig, production_optimizer
from app.services.schedule_engine import ScheduleEngine, ScheduleRunConfig
from app.services.security import UserContext, get_current_user


def _make_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=engine)
    SL = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SL()
    db.add(Site(site_id="w11-site", name="W11 Mine"))
    db.add(Site(site_id="w11-other", name="Other Mine"))
    db.commit()
    db.close()

    app = FastAPI()
    app.include_router(calendar_router.router)

    def _get_db():
        s = SL()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_current_user] = lambda: UserContext(
        user_id="u1",
        username="eng",
        email=None,
        roles=["admin"],
        site_access=["*"],
        session_id="s1",
        token_exp=datetime(2099, 1, 1),
        is_admin=True,
    )
    return app, SL


def test_cal01_immutable_origin_month_and_leap_year_anchors():
    _app, sf = _make_env()
    db = sf()

    # Monthly starting 2026-01-31 -> Jan 31, Feb 28, Mar 31, Apr 30, May 31 (NO drift to 28th!)
    m_res = calendar_service.generate_flexible_calendar(
        db=db,
        site_id="w11-site",
        name="Month End Anchor",
        start_date="2026-01-31",
        granularity="Month",
        num_periods=5,
    )
    m_periods = (
        db.query(Period)
        .filter(Period.calendar_id == m_res["calendar_id"])
        .order_by(Period.start_datetime.asc())
        .all()
    )
    assert [p.start_datetime.date().isoformat() for p in m_periods] == [
        "2026-01-31",
        "2026-02-28",
        "2026-03-31",
        "2026-04-30",
        "2026-05-31",
    ]

    # Annual starting 2024-02-29 -> restores Feb 29 on 2028!
    y_res = calendar_service.generate_flexible_calendar(
        db=db,
        site_id="w11-site",
        name="Leap Anchor",
        start_date="2024-02-29",
        granularity="Year",
        num_periods=5,
    )
    y_periods = (
        db.query(Period)
        .filter(Period.calendar_id == y_res["calendar_id"])
        .order_by(Period.start_datetime.asc())
        .all()
    )
    assert [p.start_datetime.date().isoformat() for p in y_periods] == [
        "2024-02-29",
        "2025-02-28",
        "2026-02-28",
        "2027-02-28",
        "2028-02-29",
    ]

    # Splitting Jan 31 2026 -> Jan 31 2027 into Quarters produces EXACTLY 4 children (NOT 5!)
    cal = Calendar(site_id="w11-site", name="SplitAnchor", period_granularity_type="Year")
    db.add(cal)
    db.flush()
    yr = Period(
        calendar_id=cal.calendar_id,
        name="Y26",
        start_datetime=datetime(2026, 1, 31, 0, 0),
        end_datetime=datetime(2027, 1, 31, 0, 0),
        duration_hours=8760.0,
        is_working_period=True,
    )
    db.add(yr)
    db.commit()
    children = calendar_service.split_period(db, cal.calendar_id, yr.period_id, "Quarter")
    assert len(children) == 4
    assert children[0].start_datetime == datetime(2026, 1, 31, 0, 0)
    assert children[-1].end_datetime == datetime(2027, 1, 31, 0, 0)
    db.close()


def test_cal02_split_merge_delete_return_409_when_referenced():
    app, sf = _make_env()
    client = TestClient(app)
    db = sf()
    res = calendar_service.generate_flexible_calendar(
        db=db,
        site_id="w11-site",
        name="InUseCal",
        start_date="2026-01-01",
        granularity="Month",
        num_periods=2,
    )
    ps = (
        db.query(Period)
        .filter(Period.calendar_id == res["calendar_id"])
        .order_by(Period.start_datetime.asc())
        .all()
    )
    sv = ScheduleVersion(version_id="w11-sv", site_id="w11-site", name="SV")
    db.add(sv)
    db.flush()
    db.add(
        Task(
            task_id="w11-t1",
            schedule_version_id="w11-sv",
            period_id=ps[0].period_id,
            planned_quantity=500.0,
        )
    )
    db.commit()
    cid, p0_id, p1_id = res["calendar_id"], ps[0].period_id, ps[1].period_id
    db.close()

    assert (
        client.post(f"/calendar/{cid}/periods/{p0_id}/split", json={"target_granularity": "Day"}).status_code
        == 409
    )
    assert (
        client.post(f"/calendar/{cid}/periods/merge", json={"period_ids": [p0_id, p1_id]}).status_code
        == 409
    )
    assert client.delete(f"/calendar/periods/{p0_id}").status_code == 409
    assert client.delete(f"/calendar/{cid}").status_code == 409


def test_cal03_split_recomputes_flags_and_merge_refuses_heterogeneous():
    app, sf = _make_env()
    client = TestClient(app)
    db = sf()
    # Working days Mon-Fri only (0..4); 2026-01-05 is Monday, so Jan 10-11 are Sat-Sun!
    res = calendar_service.generate_flexible_calendar(
        db=db,
        site_id="w11-site",
        name="MonFriCal",
        start_date="2026-01-05",
        granularity="Week",
        num_periods=1,
        working_days_of_week=[0, 1, 2, 3, 4],
    )
    wk = db.query(Period).filter(Period.calendar_id == res["calendar_id"]).one()
    children = calendar_service.split_period(db, res["calendar_id"], wk.period_id, "Day")
    assert len(children) == 7
    assert sum(1 for c in children if c.is_working_period) == 5
    assert sum(1 for c in children if not c.is_working_period) == 2

    # Merging working Friday + non-working Saturday fails 422 without allow_heterogeneous
    fri = children[4]
    sat = children[5]
    cid, fri_id, sat_id = res["calendar_id"], fri.period_id, sat.period_id
    db.close()

    r_het = client.post(
        f"/calendar/{cid}/periods/merge",
        json={"period_ids": [fri_id, sat_id]},
    )
    assert r_het.status_code == 422

    # Fifth Audit CAL-F05: heterogeneous merges are forbidden even with allow_heterogeneous=True
    r_block = client.post(
        f"/calendar/{cid}/periods/merge",
        json={"period_ids": [fri_id, sat_id], "allow_heterogeneous": True},
    )
    assert r_block.status_code == 422
    assert "HETEROGENEOUS_MERGE_FORBIDDEN" in r_block.text


def test_cal04_merge_requires_exact_zero_second_contiguity():
    _app, sf = _make_env()
    db = sf()
    cal = Calendar(site_id="w11-site", name="GapCal", period_granularity_type="Day")
    db.add(cal)
    db.flush()
    p1 = Period(
        calendar_id=cal.calendar_id,
        name="D1",
        start_datetime=datetime(2026, 1, 1, 0, 0, 0),
        end_datetime=datetime(2026, 1, 2, 0, 0, 0),
        duration_hours=24.0,
    )
    p_gap = Period(
        calendar_id=cal.calendar_id,
        name="D2-gap",
        start_datetime=datetime(2026, 1, 2, 0, 0, 30),  # 30s gap!
        end_datetime=datetime(2026, 1, 3, 0, 0, 30),
        duration_hours=24.0,
    )
    db.add_all([p1, p_gap])
    db.commit()
    with pytest.raises(ValueError, match="gap"):
        calendar_service.merge_periods(db, cal.calendar_id, [p1.period_id, p_gap.period_id])

    p_gap.start_datetime = datetime(2026, 1, 1, 23, 59, 30)  # 30s overlap!
    db.commit()
    with pytest.raises(ValueError, match="overlap"):
        calendar_service.merge_periods(db, cal.calendar_id, [p1.period_id, p_gap.period_id])
    db.close()


def test_cal05_timezone_validation_and_dst_elapsed_duration():
    _app, sf = _make_env()
    db = sf()
    with pytest.raises(ValueError, match="Invalid IANA timezone"):
        calendar_service.generate_flexible_calendar(
            db=db,
            site_id="w11-site",
            name="BadTZ",
            start_date="2026-03-08T01:30:00",
            granularity="Shift",
            num_periods=1,
            timezone="Mars/Olympus_Mons",
        )

    # US spring-forward DST: 2026-03-08 01:30 -> 13:30 America/New_York is 11.0 elapsed hours!
    ny = calendar_service.generate_flexible_calendar(
        db=db,
        site_id="w11-site",
        name="NY DST",
        start_date="2026-03-08T01:30:00",
        granularity="Shift",
        num_periods=1,
        shift_hours=12.0,
        timezone="America/New_York",
    )
    ny_p = db.query(Period).filter(Period.calendar_id == ny["calendar_id"]).one()
    assert ny_p.duration_hours == pytest.approx(11.0, abs=1e-4)
    db.close()


def test_cal06_manual_crud_rejects_overlapping_periods():
    app, sf = _make_env()
    client = TestClient(app)
    db = sf()
    cal = Calendar(site_id="w11-site", name="OverlapCRUD", period_granularity_type="Custom")
    db.add(cal)
    db.commit()
    cid = cal.calendar_id
    db.close()

    r1 = client.post(
        f"/calendar/{cid}/periods",
        json={"name": "Jan", "start_datetime": "2026-01-01T00:00:00", "end_datetime": "2026-02-01T00:00:00"},
    )
    assert r1.status_code == 201
    r2 = client.post(
        f"/calendar/{cid}/periods",
        json={"name": "MidJan", "start_datetime": "2026-01-15T00:00:00", "end_datetime": "2026-02-15T00:00:00"},
    )
    assert r2.status_code == 409

    # Non-overlapping contiguous period succeeds
    r3 = client.post(
        f"/calendar/{cid}/periods",
        json={"name": "Feb", "start_datetime": "2026-02-01T00:00:00", "end_datetime": "2026-03-01T00:00:00"},
    )
    assert r3.status_code == 201
    p3_id = r3.json()["period_id"]
    # Updating Feb to overlap Jan returns 409
    assert (
        client.put(f"/calendar/periods/{p3_id}", json={"start_datetime": "2026-01-20T00:00:00"}).status_code
        == 409
    )


def test_cal07_cal08_cal09_single_calendar_selection_and_no_silent_drops():
    _app, sf = _make_env()
    db = sf()
    cal_a = calendar_service.generate_flexible_calendar(
        db=db, site_id="w11-site", name="CalA", start_date="2026-01-01",
        granularity="Day", num_periods=1, is_default=True,
    )
    cal_b = calendar_service.generate_flexible_calendar(
        db=db, site_id="w11-site", name="CalB", start_date="2026-01-02",
        granularity="Day", num_periods=1, is_default=False,
    )
    cal_other = calendar_service.generate_flexible_calendar(
        db=db, site_id="w11-other", name="OtherCal", start_date="2026-01-01",
        granularity="Day", num_periods=1, is_default=True,
    )
    pa = db.query(Period).filter(Period.calendar_id == cal_a["calendar_id"]).one()
    pb = db.query(Period).filter(Period.calendar_id == cal_b["calendar_id"]).one()

    mat = MaterialType(material_type_id="w11-coal", site_id="w11-site", name="Coal", reporting_group="coal", default_density=1.4)
    act = Activity(activity_id="w11-act", site_id="w11-site", name="Mine")
    area = ActivityArea(
        area_id="w11-area",
        site_id="w11-site",
        name="A1",
        activity_id="w11-act",
        slice_count=1,
        slice_states=[{"index": 0, "quantity": 2000.0, "material_type_id": "w11-coal", "status": "Available"}],
    )
    res = Resource(resource_id="w11-res", site_id="w11-site", name="EX1", resource_type="excavator", base_rate=200.0)
    sv = ScheduleVersion(version_id="w11-sv-prod", site_id="w11-site", name="SV Prod")
    db.add_all([mat, act, area, res, sv])
    db.commit()

    # CAL-07: Production optimizer honors config.calendar_id=CalA (only 1 period, NOT 2!)
    prod_res = production_optimizer.optimize(
        db,
        ProductionScheduleConfig(
            site_id="w11-site",
            schedule_version_id="w11-sv-prod",
            calendar_id=cal_a["calendar_id"],
        ),
    )
    assert prod_res.success is True
    created_pids = {t.period_id for t in db.query(Task).filter(Task.schedule_version_id == "w11-sv-prod").all()}
    assert created_pids == {pa.period_id}

    # Cross-site calendar rejected
    bad_cal = production_optimizer.optimize(
        db,
        ProductionScheduleConfig(
            site_id="w11-site",
            schedule_version_id="w11-sv-prod",
            calendar_id=cal_other["calendar_id"],
        ),
    )
    assert bad_cal.success is False
    assert bad_cal.solver_status == "INVALID_CALENDAR"

    # ScheduleEngine default bounds stay within CalA
    eng = ScheduleEngine(db)
    s_id, e_id = eng._resolve_horizon_bounds(
        ScheduleRunConfig(site_id="w11-site", schedule_version_id="w11-sv-prod", calendar_id=cal_a["calendar_id"])
    )
    assert s_id == pa.period_id and e_id == pa.period_id

    # CAL-08: BudgetService fails closed on mixed-calendar tasks when no calendar_id passed
    sv_mix = ScheduleVersion(version_id="w11-sv-mix", site_id="w11-site", name="Mix")
    db.add(sv_mix)
    db.flush()
    sc = MineBudgetScenario(scenario_id="w11-sc", site_id="w11-site", name="Base", schedule_version_id="w11-sv-mix")
    db.add_all([
        sc,
        Task(task_id="w11-ma", schedule_version_id="w11-sv-mix", period_id=pa.period_id, material_type_id="w11-coal", planned_quantity=500.0, kpi_tags={"is_coal": True}),
        Task(task_id="w11-mb", schedule_version_id="w11-sv-mix", period_id=pb.period_id, material_type_id="w11-coal", planned_quantity=500.0, kpi_tags={"is_coal": True}),
    ])
    db.commit()
    bs = BudgetService(db)
    with pytest.raises(ValueError, match="MIXED_CALENDAR_SCHEDULE"):
        bs.evaluate_scenario("w11-sc")

    # Explicit calendar_id discloses excluded tasks and marks non-bankable
    ev = bs.evaluate_scenario("w11-sc", calendar_id=cal_a["calendar_id"])
    assert ev["provenance"]["excluded_other_calendar_tasks_count"] == 1
    assert ev["provenance"]["excluded_other_calendar_task_tonnes"] == pytest.approx(500.0)
    assert ev["is_bankable"] is False
    assert any("EXCLUDED_OTHER_CALENDAR_TASKS" in w for w in ev["warnings"])

    # CAL-09: MaterialFlowOptimizer fails closed on mixed calendars or explicit calendar mismatch
    net = FlowNetwork(network_id="w11-net", site_id="w11-site", name="Net")
    n_src = FlowNode(node_id="w11-src", network_id="w11-net", node_type="SourcePit", name="Src")
    n_snk = FlowNode(node_id="w11-snk", network_id="w11-net", node_type="ProductSink", name="Snk")
    arc = FlowArc(arc_id="w11-arc", network_id="w11-net", from_node_id="w11-src", to_node_id="w11-snk", is_enabled=True)
    db.add_all([net, n_src, n_snk, arc])
    db.commit()

    mix_flow = material_flow_optimizer.optimize(
        db,
        MaterialFlowConfig(site_id="w11-site", schedule_version_id="w11-sv-mix", network_id="w11-net"),
    )
    assert mix_flow["success"] is False
    assert mix_flow["solver_status"] == "VALIDATION_ERROR"

    excl_flow = material_flow_optimizer.optimize(
        db,
        MaterialFlowConfig(
            site_id="w11-site", schedule_version_id="w11-sv-mix",
            network_id="w11-net", calendar_id=cal_a["calendar_id"],
        ),
    )
    assert excl_flow["success"] is False
    assert excl_flow["solver_status"] == "VALIDATION_ERROR"
    assert "cannot be silently omitted" in excl_flow["diagnostics"][0]
    db.close()


def test_cal10_week_start_day_honored_in_labels():
    # 2026-01-12 is Monday: Mon-start ISO week is W03, Sunday-start week is W02
    mon_lbl = calendar_service.week_bucket_label(datetime(2026, 1, 12), week_start_day=0)
    sun_lbl = calendar_service.week_bucket_label(datetime(2026, 1, 12), week_start_day=6)
    assert mon_lbl == "2026-W03"
    assert sun_lbl == "2026-W02"
    assert mon_lbl != sun_lbl
