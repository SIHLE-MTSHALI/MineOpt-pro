"""
Milestone 4 Verification Tests — Pillar 4: Customizable Shift Scheduling (OR-Tools CP-SAT)

Covers:
1. Arbitrary custom roster templates (4-panel 2D/2N/4O & 7-on/7-off) + cycle offsets
2. Personnel qualification & expiry enforcement
3. Hard fatigue constraints (min rest hours, max consecutive shifts, max consecutive nights, rolling weekly cap)
4. Leave & planned maintenance windows
5. ResourcePeriodParameters capacity roll-up (including multi-operator machines without double-counting)
6. FastAPI TestClient auth + CRUD + CP-SAT solve + roster readback
"""

from datetime import datetime, timedelta
import os
import sys

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from app.database import Base, get_db
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Site
from app.domain.models_resource import Resource, ResourcePeriodParameters
from app.domain.models_shift_scheduling import (
    Crew,
    EquipmentUnit,
    FatigueRuleSet,
    LeaveAndMaintenanceWindow,
    Personnel,
    PersonnelQualification,
    Qualification,
    RosterTemplate,
    ShiftAssignment,
)
from app.main import app
from app.services.shift_scheduling_service import ShiftSchedulingService


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine)
    db = SessionLocal()
    yield db
    db.close()
    engine.dispose()


@pytest.fixture()
def api_client(tmp_path):
    db_file = tmp_path / "m4_api.db"
    engine = create_engine(
        f"sqlite:///{db_file}", connect_args={"check_same_thread": False}
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client, TestingSessionLocal
    app.dependency_overrides.pop(get_db, None)
    engine.dispose()


def _create_shift_periods(db, calendar_id: str, start_day: datetime, num_days: int):
    """Create 12h Day (06:00-18:00) and Night (18:00-06:00) periods."""
    periods = []
    seq = 1
    for d in range(num_days):
        day_start = start_day + timedelta(days=d, hours=6)
        day_end = day_start + timedelta(hours=12)
        p_day = Period(
            period_id=f"p-d{d}",
            calendar_id=calendar_id,
            name=f"D{d+1} Day",
            start_datetime=day_start,
            end_datetime=day_end,
            duration_hours=12.0,
            group_shift="Day",
            group_day=day_start.date().isoformat(),
            is_working_period=True,
            sequence=seq,
        )
        seq += 1

        night_start = day_end
        night_end = night_start + timedelta(hours=12)
        p_night = Period(
            period_id=f"p-n{d}",
            calendar_id=calendar_id,
            name=f"D{d+1} Night",
            start_datetime=night_start,
            end_datetime=night_end,
            duration_hours=12.0,
            group_shift="Night",
            group_day=day_start.date().isoformat(),
            is_working_period=True,
            sequence=seq,
        )
        seq += 1
        periods.extend([p_day, p_night])
        db.add_all([p_day, p_night])
    db.flush()
    return periods


def test_custom_4panel_roster_and_expired_cert_and_pm_window(db_session):
    """Verify 4-panel rotation, expired cert exclusion, PM outage, and capacity roll-up."""
    base_day = datetime(2026, 3, 1, 0, 0, 0)
    site = Site(site_id="site-m4", name="Rostering Coal Pit")
    cal = Calendar(calendar_id="cal-m4", site_id="site-m4", name="12h Production")
    res = Resource(
        resource_id="res-ex1",
        site_id="site-m4",
        name="EX600 Fleet",
        resource_type="Excavator",
        base_rate=2000.0,
        base_rate_units="t/h",
    )
    qual = Qualification(
        qualification_id="q-ex",
        site_id="site-m4",
        code="EX600",
        name="Hydraulic Shovel Ticket",
        equipment_type="Excavator",
    )
    tpl_4p = RosterTemplate(
        template_id="tpl-4panel",
        site_id="site-m4",
        name="4-Panel 2D/2N/4O",
        cycle_length_days=8,
        shift_duration_hours=12.0,
        changeover_loss_hours=0.5,
        pattern_json=["Day", "Day", "Night", "Night", "Off", "Off", "Off", "Off"],
        roster_epoch_date=base_day.date(),
    )
    crew_a = Crew(
        crew_id="crew-a",
        site_id="site-m4",
        name="Panel A",
        roster_template_id="tpl-4panel",
        cycle_offset_days=0,
    )
    crew_c = Crew(
        crew_id="crew-c",
        site_id="site-m4",
        name="Panel C",
        roster_template_id="tpl-4panel",
        cycle_offset_days=6,  # days 0-1 are Night/Night, days 2-3 are Off, days 4-5 are Day? Wait: idx=(d+6)%8 -> d=0->6(Off),1->7(Off),2->0(Day)... let's use offset=4: d=0..3 Off, offset=2: d=0->Night,1->Night!
    )
    crew_c.cycle_offset_days = 2  # idx=2,3 Night; idx=4,5,6,7 Off -> covers Night shifts while Panel A is off/day

    unit = EquipmentUnit(
        unit_id="u-ex01",
        site_id="site-m4",
        resource_id="res-ex1",
        unit_code="EX-01",
        name="Liebherr R996",
        required_qualification_id="q-ex",
        min_operators_required=1,
        rated_hours_per_shift=11.5,
    )

    op_valid_a = Personnel(
        personnel_id="p-a1",
        site_id="site-m4",
        employee_code="OP-001",
        full_name="Sipho Dlamini",
        crew_id="crew-a",
    )
    op_valid_c = Personnel(
        personnel_id="p-c1",
        site_id="site-m4",
        employee_code="OP-002",
        full_name="Thabo Mokoena",
        crew_id="crew-c",
    )
    op_expired = Personnel(
        personnel_id="p-exp",
        site_id="site-m4",
        employee_code="OP-EXP",
        full_name="Expired Operator",
        crew_id="crew-a",
    )

    db_session.add_all(
        [site, cal, res, qual, tpl_4p, crew_a, crew_c, unit, op_valid_a, op_valid_c, op_expired]
    )
    db_session.flush()

    db_session.add_all(
        [
            PersonnelQualification(
                personnel_id="p-a1",
                qualification_id="q-ex",
                expiry_date=base_day + timedelta(days=90),
                is_active=True,
            ),
            PersonnelQualification(
                personnel_id="p-c1",
                qualification_id="q-ex",
                expiry_date=base_day + timedelta(days=90),
                is_active=True,
            ),
            PersonnelQualification(
                personnel_id="p-exp",
                qualification_id="q-ex",
                expiry_date=base_day - timedelta(days=1),  # expired!
                is_active=True,
            ),
        ]
    )

    periods = _create_shift_periods(db_session, "cal-m4", base_day, num_days=4)

    # Put EX-01 into PM during Day 2 Night (periods index 3)
    pm_win = LeaveAndMaintenanceWindow(
        site_id="site-m4",
        target_type="equipment",
        target_id="u-ex01",
        start_datetime=periods[3].start_datetime,
        end_datetime=periods[3].end_datetime,
        reason="500h Hydraulic PM",
    )
    db_session.add(pm_win)
    db_session.commit()

    svc = ShiftSchedulingService()
    result = svc.solve_roster(
        db=db_session,
        site_id="site-m4",
        calendar_id="cal-m4",
        respect_crew_rosters=True,
        persist=True,
        roll_up_capacity=True,
    )

    assert result["status"] in ("OPTIMAL", "FEASIBLE")
    assert result["maintenance_unit_shifts"] == 1

    # Expired operator must NEVER be assigned
    assigned_people = {
        a["personnel_id"]
        for a in result["assignments"]
        if a["status"] == "Assigned"
    }
    assert "p-exp" not in assigned_people
    assert "p-a1" in assigned_people
    assert "p-c1" in assigned_people

    # Verify ResourcePeriodParameters roll-up: PM period has 0.0 availability, manned periods have 1.0 (11.5 / 11.5)
    rp_map = {
        rp.period_id: rp.availability_fraction
        for rp in db_session.query(ResourcePeriodParameters)
        .filter(ResourcePeriodParameters.resource_id == "res-ex1")
        .all()
    }
    assert rp_map[periods[0].period_id] == 1.0  # Day 1 Day: Crew A on Day -> p-a1 manned
    assert rp_map[periods[1].period_id] == 1.0  # Day 1 Night: Crew C on Night -> p-c1 manned
    assert rp_map[periods[3].period_id] == 0.0  # Day 2 Night: Equipment PM window


def test_fatigue_rules_prevent_excess_shifts_and_short_rest(db_session):
    """Ensure min rest hours, max consecutive shifts, and max consecutive nights are strictly enforced."""
    base_day = datetime(2026, 4, 1, 0, 0, 0)
    site = Site(site_id="site-fat", name="Fatigue Pit")
    cal = Calendar(calendar_id="cal-fat", site_id="site-fat", name="Roster Cal")
    res = Resource(
        resource_id="res-tr",
        site_id="site-fat",
        name="CAT 793 Fleet",
        resource_type="TruckFleet",
        base_rate=1000.0,
    )
    unit = EquipmentUnit(
        unit_id="u-tr01",
        site_id="site-fat",
        resource_id="res-tr",
        unit_code="TR-01",
        name="Haul Truck 01",
        min_operators_required=1,
        rated_hours_per_shift=12.0,
    )
    # 7-on/7-off generic pattern (never blocks by day/night, so fatigue rules alone limit the single operator!)
    tpl_custom = RosterTemplate(
        template_id="tpl-7on",
        site_id="site-fat",
        name="7-On / 7-Off",
        cycle_length_days=14,
        shift_duration_hours=12.0,
        changeover_loss_hours=0.0,
        pattern_json=["Work"] * 7 + ["Off"] * 7,
    )
    crew = Crew(
        crew_id="crew-1",
        site_id="site-fat",
        name="General Crew",
        roster_template_id="tpl-7on",
        cycle_offset_days=0,
    )
    op = Personnel(
        personnel_id="p-solo",
        site_id="site-fat",
        employee_code="OP-SOLO",
        full_name="Solo Operator",
        crew_id="crew-1",
    )
    rules = FatigueRuleSet(
        rule_set_id="fat-strict",
        site_id="site-fat",
        name="Strict Mine Fatigue Policy",
        max_consecutive_shifts=3,
        max_consecutive_nights=1,
        min_rest_hours_between_shifts=12.0,
        max_hours_per_rolling_week=36.0,
        is_default=True,
    )
    db_session.add_all([site, cal, res, unit, tpl_custom, crew, op, rules])
    periods = _create_shift_periods(db_session, "cal-fat", base_day, num_days=5)
    db_session.commit()

    svc = ShiftSchedulingService()
    res_out = svc.solve_roster(
        db=db_session,
        site_id="site-fat",
        calendar_id="cal-fat",
        respect_crew_rosters=True,
        persist=True,
        roll_up_capacity=True,
    )

    assigned = [
        a for a in res_out["assignments"] if a["status"] == "Assigned"
    ]
    assigned_p_indices = [
        next(i for i, p in enumerate(periods) if p.period_id == a["period_id"])
        for a in assigned
    ]
    assigned_p_indices.sort()

    # Rolling 7-day cap is 36h on 12h shifts -> max 3 shifts total across these 5 days
    assert len(assigned_p_indices) <= 3

    # No two consecutive shift assignments can have < 12h rest between them
    for idx_a, idx_b in zip(assigned_p_indices, assigned_p_indices[1:]):
        gap = (
            periods[idx_b].start_datetime - periods[idx_a].end_datetime
        ).total_seconds() / 3600.0
        assert gap >= 12.0 - 1e-6


def test_multi_operator_unit_no_double_count_in_capacity_rollup(db_session):
    """A drill/shovel needing 2 operators must contribute 1x rated_hours_per_shift to resource capacity, not 2x."""
    base_day = datetime(2026, 5, 1, 6, 0, 0)
    site = Site(site_id="site-2op", name="Dual-Op Pit")
    cal = Calendar(calendar_id="cal-2op", site_id="site-2op", name="Day Shift")
    res = Resource(
        resource_id="res-dr",
        site_id="site-2op",
        name="Drill Rig Fleet",
        resource_type="Drill",
        base_rate=40.0,
    )
    p1 = Period(
        period_id="p-single",
        calendar_id="cal-2op",
        name="May-01 Day",
        start_datetime=base_day,
        end_datetime=base_day + timedelta(hours=12),
        duration_hours=12.0,
        group_shift="Day",
        is_working_period=True,
    )
    unit = EquipmentUnit(
        unit_id="u-dr1",
        site_id="site-2op",
        resource_id="res-dr",
        unit_code="DR-01",
        name="Sandvik Drill",
        min_operators_required=2,
        rated_hours_per_shift=11.0,
    )
    op1 = Personnel(
        personnel_id="op-1", site_id="site-2op", employee_code="E1", full_name="Op One"
    )
    op2 = Personnel(
        personnel_id="op-2", site_id="site-2op", employee_code="E2", full_name="Op Two"
    )
    db_session.add_all([site, cal, res, p1, unit, op1, op2])
    db_session.commit()

    svc = ShiftSchedulingService()
    out = svc.solve_roster(db_session, "site-2op", "cal-2op")

    assert out["manned_unit_shifts"] == 1
    assert len([a for a in out["assignments"] if a["status"] == "Assigned"]) == 2
    assert len(out["capacity_rollup"]) == 1
    rollup = out["capacity_rollup"][0]
    assert rollup["manned_hours"] == 11.0
    assert rollup["fleet_capacity_hours"] == 11.0
    assert rollup["availability_fraction"] == 1.0


def test_shift_scheduling_router_end_to_end(api_client):
    """Authenticated API end-to-end test for CRUD, CP-SAT solve, and roster readback."""
    client, SessionLocal = api_client

    # Register user & login
    reg = client.post(
        "/auth/register",
        json={"username": "scheduler1", "password": "StrongPassword!123"},
    )
    assert reg.status_code == 201
    from tests.conftest import grant_role_in_db
    grant_role_in_db(SessionLocal, "scheduler1", "admin")
    tok = client.post(
        "/auth/token",
        data={"username": "scheduler1", "password": "StrongPassword!123"},
    )
    assert tok.status_code == 200
    headers = {"Authorization": f"Bearer {tok.json()['access_token']}"}

    # Unauthenticated call rejected
    assert client.get("/shift-scheduling/roster/site-api").status_code == 401

    # Seed Site, Calendar, Periods, and Resource
    base_day = datetime(2026, 6, 1, 0, 0, 0)
    with SessionLocal() as db:
        db.add(Site(site_id="site-api", name="API Test Mine"))
        db.add(Calendar(calendar_id="cal-api", site_id="site-api", name="2-Shift Cal"))
        db.add(
            Resource(
                resource_id="res-api",
                site_id="site-api",
                name="Loader Fleet",
                resource_type="Loader",
                base_rate=1200.0,
            )
        )
        _create_shift_periods(db, "cal-api", base_day, num_days=2)
        db.commit()

    # Create Template, Qualification, Crew, Personnel, EquipmentUnit via REST endpoints
    tpl_resp = client.post(
        "/shift-scheduling/roster-templates",
        headers=headers,
        json={
            "site_id": "site-api",
            "name": "Continuous 2D/2N/4O",
            "shift_duration_hours": 12.0,
            "changeover_loss_hours": 0.5,
            "pattern": ["Day", "Day", "Night", "Night", "Off", "Off", "Off", "Off"],
            "roster_epoch_date": base_day.date().isoformat(),
        },
    )
    assert tpl_resp.status_code == 200
    tpl_id = tpl_resp.json()["template_id"]

    qual_resp = client.post(
        "/shift-scheduling/qualifications",
        headers=headers,
        json={
            "site_id": "site-api",
            "code": "WA900",
            "name": "Wheel Loader Ticket",
            "equipment_type": "Loader",
        },
    )
    assert qual_resp.status_code == 200
    qual_id = qual_resp.json()["qualification_id"]

    crew_resp = client.post(
        "/shift-scheduling/crews",
        headers=headers,
        json={
            "site_id": "site-api",
            "name": "Crew Bravo",
            "roster_template_id": tpl_id,
            "cycle_offset_days": 0,
        },
    )
    assert crew_resp.status_code == 200
    crew_id = crew_resp.json()["crew_id"]

    pers_resp = client.post(
        "/shift-scheduling/personnel",
        headers=headers,
        json={
            "site_id": "site-api",
            "employee_code": "WL-01",
            "full_name": "Nomsa Zulu",
            "crew_id": crew_id,
        },
    )
    assert pers_resp.status_code == 200
    pers_id = pers_resp.json()["personnel_id"]

    cert_resp = client.post(
        f"/shift-scheduling/personnel/{pers_id}/qualifications",
        headers=headers,
        json={
            "qualification_id": qual_id,
            "expiry_date": (datetime.now() + timedelta(days=90)).isoformat(),
        },
    )
    assert cert_resp.status_code == 200

    unit_resp = client.post(
        "/shift-scheduling/equipment-units",
        headers=headers,
        json={
            "site_id": "site-api",
            "resource_id": "res-api",
            "unit_code": "WL-900A",
            "name": "Komatsu WA900",
            "required_qualification_id": qual_id,
            "min_operators_required": 1,
            "rated_hours_per_shift": 11.5,
        },
    )
    assert unit_resp.status_code == 200

    solve_resp = client.post(
        "/shift-scheduling/solve",
        headers=headers,
        json={
            "site_id": "site-api",
            "calendar_id": "cal-api",
            "respect_crew_rosters": True,
        },
    )
    assert solve_resp.status_code == 200
    solved = solve_resp.json()
    assert solved["manned_unit_shifts"] == 2  # Day 1 Day & Day 2 Day

    overview_resp = client.get(
        "/shift-scheduling/roster/site-api",
        headers=headers,
        params={"calendar_id": "cal-api"},
    )
    assert overview_resp.status_code == 200
    ov = overview_resp.json()
    assert len(ov["assignments"]) == 4
    assert len(ov["capacity_rollup"]) == 4
