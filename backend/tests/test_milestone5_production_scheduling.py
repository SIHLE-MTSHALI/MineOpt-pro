"""
Milestone 5 Verification Tests — Pillar 2: Unified Production Scheduling (OR-Tools MILP)

Covers:
1. Exact mass conservation & partial slice carryover across periods (no dropped remainders)
2. Vertical slice ordering (slice 0 before slice 1) + explicit PrecedenceRule lag
3. End-to-end M4 -> M5 coupling: ShiftSchedulingService PM outage rolls up 0.0
   availability into ResourcePeriodParameters, and ProductionOptimizer strictly
   schedules 0 tonnes on that resource during the PM period
4. Chronological Period.start_datetime horizon filtering with non-lexicographic UUIDs
5. Immutable Published versions (409 on edit/optimize), Fork to Draft, DB-backed
   ScheduleRunRequest status, DecisionExplanation & diagnostics endpoints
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
from app.domain.models_precedence import PrecedenceRule
from app.domain.models_resource import (
    Activity,
    ActivityArea,
    MaterialType,
    Resource,
    ResourcePeriodParameters,
)
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_shift_scheduling import (
    EquipmentUnit,
    LeaveAndMaintenanceWindow,
    Personnel,
)
from app.main import app
from app.services.production_optimizer import (
    ProductionOptimizer,
    ProductionScheduleConfig,
)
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
    db_file = tmp_path / "m5_api.db"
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


def _seed_basic_pit(db, site_id="site-m5", num_periods=3):
    site = Site(site_id=site_id, name="MILP Coal Pit")
    cal = Calendar(calendar_id=f"cal-{site_id}", site_id=site_id, name="10h Shifts")
    coal_mat = MaterialType(
        material_type_id=f"mat-coal-{site_id}",
        site_id=site_id,
        name="Thermal Coal",
        category="Coal",
    )
    waste_mat = MaterialType(
        material_type_id=f"mat-waste-{site_id}",
        site_id=site_id,
        name="Overburden",
        category="Waste",
    )
    act = Activity(activity_id=f"act-mine-{site_id}", site_id=site_id, name="Excavation")
    res = Resource(
        resource_id=f"res-ex-{site_id}",
        site_id=site_id,
        name="Shovel 01",
        resource_type="Excavator",
        base_rate=100.0,  # 100 t/h * 10h = 1,000 t per period
        cost_per_tonne=2.0,
    )
    sv = ScheduleVersion(
        version_id=f"ver-{site_id}", site_id=site_id, name="Base Draft", status="Draft"
    )
    db.add_all([site, cal, coal_mat, waste_mat, act, res, sv])

    # Non-lexicographic period IDs to prove Period.start_datetime ordering is used
    custom_pids = ["zzz-p0", "aaa-p1", "mmm-p2", "bbb-p3"]
    base_dt = datetime(2026, 7, 1, 6, 0, 0)
    periods = []
    for i in range(num_periods):
        pid = custom_pids[i] if i < len(custom_pids) else f"p-{i}"
        p = Period(
            period_id=pid,
            calendar_id=cal.calendar_id,
            name=f"Period {i+1}",
            start_datetime=base_dt + timedelta(hours=12 * i),
            end_datetime=base_dt + timedelta(hours=12 * i + 10),
            duration_hours=10.0,
            is_working_period=True,
            sequence=i + 1,
        )
        periods.append(p)
        db.add(p)
    db.flush()
    return site, cal, coal_mat, waste_mat, act, res, sv, periods


def test_mass_conservation_and_vertical_and_explicit_precedence(db_session):
    """
    Verify exact partial-slice carryover, vertical slice ordering (slice 0 before slice 1),
    and explicit PrecedenceRule lag_periods=1.
    """
    site, cal, coal_mat, waste_mat, act, res, sv, periods = _seed_basic_pit(
        db_session, site_id="site-prec", num_periods=3
    )

    # Bench 1 has 2 vertical slices of 600 t each (1,200 t total). Capacity = 1,000 t/period!
    # Therefore: P1 mines Slice 0 (600t) + part of Slice 1 (400t); P2 finishes Slice 1 (200t)!
    bench_upper = ActivityArea(
        area_id="area-upper",
        site_id=site.site_id,
        name="Upper Overburden",
        activity_id=act.activity_id,
        priority=10,
        slice_count=2,
        slice_states=[
            {"slice_index": 0, "tonnes": 600.0, "material_type_id": waste_mat.material_type_id},
            {"slice_index": 1, "tonnes": 600.0, "material_type_id": waste_mat.material_type_id},
        ],
    )
    # Lower Coal Seam (500t) must wait 1 period after Upper Overburden finishes (P2 -> P3!)
    bench_coal = ActivityArea(
        area_id="area-coal",
        site_id=site.site_id,
        name="Lower Seam Coal",
        activity_id=act.activity_id,
        priority=5,
        slice_count=1,
        slice_states=[
            {
                "slice_index": 0,
                "tonnes": 500.0,
                "material_type_id": coal_mat.material_type_id,
                "quality_vector": {"cv": 24.5, "ash": 11.0},
            }
        ],
    )
    rule = PrecedenceRule(
        site_id=site.site_id,
        rule_type="bench_sequence",
        name="Strip Overburden before Coal (+1 period lag)",
        predecessor_area_id="area-upper",
        successor_area_id="area-coal",
        lag_periods=1,
        min_completion_pct=100.0,
        is_active=True,
    )
    db_session.add_all([bench_upper, bench_coal, rule])
    db_session.commit()

    res_opt = ProductionOptimizer().optimize(
        db_session,
        ProductionScheduleConfig(site_id=site.site_id, schedule_version_id=sv.version_id, mode="full"),
    )

    assert res_opt.success is True
    assert res_opt.total_tonnes == pytest.approx(1700.0, abs=0.1)
    assert res_opt.coal_tonnes == pytest.approx(500.0, abs=0.1)
    assert res_opt.waste_tonnes == pytest.approx(1200.0, abs=0.1)

    tasks = (
        db_session.query(Task)
        .filter(Task.schedule_version_id == sv.version_id)
        .all()
    )
    p_index = {p.period_id: idx for idx, p in enumerate(periods)}

    # Check vertical slice order: Slice 0 finishes in P0, Slice 1 runs in P0 (<=400) & finishes in P1
    upper_s0_periods = {p_index[t.period_id] for t in tasks if t.activity_area_id == "area-upper" and t.kpi_tags["slice_index"] == 0}
    upper_s1_periods = {p_index[t.period_id] for t in tasks if t.activity_area_id == "area-upper" and t.kpi_tags["slice_index"] == 1}
    assert upper_s0_periods == {0}
    assert max(upper_s1_periods) == 1

    # Check explicit lag_periods=1: Upper finishes in Period 1 -> Coal can only start in Period 2
    coal_periods = {p_index[t.period_id] for t in tasks if t.activity_area_id == "area-coal"}
    assert coal_periods == {2}


def test_m4_shift_pm_rollup_constrains_m5_production_capacity(db_session):
    """
    M4 -> M5 end-to-end coupling:
    An equipment PM window in Period 1 rolls up 0.0 availability into
    ResourcePeriodParameters, forcing ProductionOptimizer to mine 0 tonnes in Period 1
    and defer production to Period 0 and Period 2.
    """
    site, cal, coal_mat, waste_mat, act, res, sv, periods = _seed_basic_pit(
        db_session, site_id="site-m4m5", num_periods=3
    )
    unit = EquipmentUnit(
        unit_id="u-shv1",
        site_id=site.site_id,
        resource_id=res.resource_id,
        unit_code="SHV-01",
        name="Primary Shovel",
        min_operators_required=1,
        rated_hours_per_shift=10.0,
    )
    op = Personnel(
        personnel_id="op-m5",
        site_id=site.site_id,
        employee_code="OP-501",
        full_name="Shift Operator",
    )
    # Put SHV-01 in PM during periods[1] (aaa-p1)
    pm = LeaveAndMaintenanceWindow(
        site_id=site.site_id,
        target_type="equipment",
        target_id="u-shv1",
        start_datetime=periods[1].start_datetime,
        end_datetime=periods[1].end_datetime,
        reason="Scheduled Preventive Maintenance",
    )
    coal_bench = ActivityArea(
        area_id="area-m5-coal",
        site_id=site.site_id,
        name="Main Coal Block",
        activity_id=act.activity_id,
        slice_count=1,
        slice_states=[
            {"slice_index": 0, "tonnes": 1600.0, "material_type_id": coal_mat.material_type_id}
        ],
    )
    db_session.add_all([unit, op, pm, coal_bench])
    db_session.commit()

    # Step 1: Run Milestone 4 CP-SAT Shift Roster -> rolls up ResourcePeriodParameters
    shift_out = ShiftSchedulingService().solve_roster(
        db=db_session,
        site_id=site.site_id,
        calendar_id=cal.calendar_id,
        respect_crew_rosters=False,
        persist=True,
        roll_up_capacity=True,
    )
    assert shift_out["maintenance_unit_shifts"] == 1

    # Step 2: Run Milestone 5 OR-Tools Production Optimizer
    prod_out = ProductionOptimizer().optimize(
        db_session,
        ProductionScheduleConfig(site_id=site.site_id, schedule_version_id=sv.version_id),
    )
    assert prod_out.success is True
    assert prod_out.total_tonnes == pytest.approx(1600.0, abs=0.1)

    tasks = (
        db_session.query(Task)
        .filter(Task.schedule_version_id == sv.version_id)
        .all()
    )
    qty_by_pid = {}
    for t in tasks:
        qty_by_pid[t.period_id] = qty_by_pid.get(t.period_id, 0.0) + t.planned_quantity

    # Period 1 (aaa-p1) had PM -> 0 tonnes mined; split across Period 0 and Period 2!
    assert qty_by_pid.get(periods[1].period_id, 0.0) == 0.0
    assert qty_by_pid.get(periods[0].period_id, 0.0) > 0.0
    assert qty_by_pid.get(periods[2].period_id, 0.0) > 0.0


def test_chronological_horizon_slicing_with_non_lexicographic_uuids(db_session):
    """Horizon slicing from 'aaa-p1' to 'mmm-p2' must keep only periods 1 & 2 based on datetime."""
    site, cal, coal_mat, waste_mat, act, res, sv, periods = _seed_basic_pit(
        db_session, site_id="site-hor", num_periods=3
    )
    bench = ActivityArea(
        area_id="area-hor",
        site_id=site.site_id,
        name="Coal Bench",
        activity_id=act.activity_id,
        slice_count=1,
        slice_states=[{"slice_index": 0, "tonnes": 1500.0, "material_type_id": coal_mat.material_type_id}],
    )
    db_session.add(bench)
    db_session.commit()

    # Notice periods[1].period_id == "aaa-p1" and periods[2].period_id == "mmm-p2",
    # whereas periods[0].period_id == "zzz-p0" (lexicographically > "mmm-p2"!).
    res_opt = ProductionOptimizer().optimize(
        db_session,
        ProductionScheduleConfig(
            site_id=site.site_id,
            schedule_version_id=sv.version_id,
            horizon_start_period_id=periods[1].period_id,
            horizon_end_period_id=periods[2].period_id,
        ),
    )
    assert res_opt.success is True
    tasks = db_session.query(Task).filter(Task.schedule_version_id == sv.version_id).all()
    used_pids = {t.period_id for t in tasks}
    assert periods[0].period_id not in used_pids
    assert used_pids == {periods[1].period_id, periods[2].period_id}


def test_published_immutability_fork_runs_and_diagnostics_api(api_client):
    """Test Published immutability (409), Fork -> Draft editing, DB run status, and diagnostics."""
    client, SessionLocal = api_client
    client.post(
        "/auth/register",
        json={"username": "planner_m5", "password": "StrongPassword!555"},
    )
    from tests.conftest import grant_role_in_db
    grant_role_in_db(SessionLocal, "planner_m5", "admin")
    tok = client.post(
        "/auth/token",
        data={"username": "planner_m5", "password": "StrongPassword!555"},
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}

    with SessionLocal() as db:
        site, cal, coal_mat, waste_mat, act, res, sv, periods = _seed_basic_pit(
            db, site_id="site-pub", num_periods=2
        )
        db.add(
            ActivityArea(
                area_id="area-api",
                site_id=site.site_id,
                name="API Seam",
                activity_id=act.activity_id,
                slice_count=1,
                slice_states=[
                    {"slice_index": 0, "tonnes": 800.0, "material_type_id": coal_mat.material_type_id}
                ],
            )
        )
        db.commit()
        ver_id = sv.version_id

    # Optimize Draft via /schedule/run/full-pass
    run_resp = client.post(
        "/schedule/run/full-pass",
        headers=headers,
        json={"schedule_version_id": ver_id, "mode": "full"},
    )
    assert run_resp.status_code == 200
    run_data = run_resp.json()
    assert run_data["status"] == "completed"
    assert run_data["total_tonnes"] == 800.0

    # DB-backed run status check
    status_resp = client.get(f"/schedule/run/{run_data['run_id']}/status", headers=headers)
    assert status_resp.status_code == 200
    assert status_resp.json()["status"] == "complete"

    # Diagnostics & Explanations
    diag_resp = client.get(f"/schedule/versions/{ver_id}/diagnostics", headers=headers)
    assert diag_resp.status_code == 200
    diag = diag_resp.json()
    assert diag["summary"]["totalTonnes"] == 800.0
    assert len(diag["decisions"]) == 1

    exp_resp = client.get(f"/optimization/explanations/{ver_id}", headers=headers)
    assert exp_resp.status_code == 200
    assert exp_resp.json()["explanation_count"] == 1

    # Publish -> Immutable
    pub_resp = client.post(f"/schedule/versions/{ver_id}/publish", headers=headers)
    assert pub_resp.status_code == 200
    assert pub_resp.json()["status"] == "Published"

    # Mutations on Published version must return 409
    assert (
        client.post(
            "/optimization/run-fast",
            headers=headers,
            json={"site_id": "site-pub", "schedule_version_id": ver_id},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/schedule/versions/{ver_id}/tasks",
            headers=headers,
            json={"planned_quantity": 100.0},
        ).status_code
        == 409
    )

    # Fork creates an editable Draft with copied tasks & parent lineage
    fork_resp = client.post(f"/schedule/versions/{ver_id}/fork", headers=headers)
    assert fork_resp.status_code == 200
    forked = fork_resp.json()
    assert forked["status"] == "Draft"
    assert forked["parent_schedule_version_id"] == ver_id
    fork_tasks = client.get(
        f"/schedule/versions/{forked['version_id']}/tasks", headers=headers
    ).json()
    assert len(fork_tasks) == 1
