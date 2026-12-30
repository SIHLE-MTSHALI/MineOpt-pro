"""Fourth Deep Audit Wave 12 regression tests: PROD-R1..PROD-R4, SHIFT-R1..SHIFT-R2.

Verifies:
- PROD-R1: Fully-pinned successor & all-slice vertical pins & partial pins validate PrecedenceRule
  and vertical slice order against original pre-pin totals.
- PROD-R2: Overlapping HorizonTarget ambiguity guard runs BEFORE PINNED_ONLY early return.
- PROD-R3: /run-full and async job manager expose valuation_source, mass_conservation_verified,
  opening_tonnes, unmined_closing_tonnes, and total_penalty.
- PROD-R4: Explicit cross-site planning_horizon_id fails closed with INVALID_PLANNING_HORIZON.
- SHIFT-R1: validate_assignment_candidate accepts dated qualifications (no Period.tzinfo crash),
  checks unit maintenance windows, permits general-pool operators, and enforces full fatigue rules
  (min rest, consecutive shifts, consecutive nights, rolling 7-day hours).
- SHIFT-R2: Working calendar periods > 24.0h are excluded from shift staffing; calendar with only
  720h working monthly periods returns INVALID_CALENDAR_GRANULARITY (never fatigue-exempt staffing).
"""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.domain import (
    Activity,
    ActivityArea,
    Calendar,
    EquipmentUnit,
    FatigueRuleSet,
    HorizonTarget,
    LeaveAndMaintenanceWindow,
    MaterialType,
    Period,
    Personnel,
    PersonnelQualification,
    PlanningHorizon,
    PrecedenceRule,
    Qualification,
    Resource,
    ScheduleVersion,
    ShiftAssignment,
    Site,
    Task,
)
from app.routers import optimization_router
from app.services.job_manager import OptimizationJobManager
from app.services.production_optimizer import ProductionScheduleConfig, production_optimizer
from app.services.shift_scheduling_service import ShiftSchedulingService


def _make_db():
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
    return SL


def _seed_prod_site(db):
    db.add(Site(site_id="w12-site", name="W12 Mine"))
    db.add(Site(site_id="w12-other", name="Other Mine"))
    cal = Calendar(calendar_id="w12-cal", site_id="w12-site", name="Cal", period_granularity_type="Day", is_default=True)
    db.add(cal)
    db.flush()
    periods = []
    for i in range(4):
        p = Period(
            period_id=f"w12-p{i}",
            calendar_id="w12-cal",
            name=f"P{i}",
            start_datetime=datetime(2026, 1, 1 + i, 6, 0),
            end_datetime=datetime(2026, 1, 1 + i, 18, 0),
            duration_hours=12.0,
            group_shift="Day",
            is_working_period=True,
            sequence=i + 1,
        )
        periods.append(p)
    db.add_all(periods)
    db.add(MaterialType(material_type_id="w12-coal", site_id="w12-site", name="Coal", reporting_group="coal", default_density=1.4))
    db.add(Activity(activity_id="w12-act", site_id="w12-site", name="Mine"))
    db.add(Resource(resource_id="w12-res", site_id="w12-site", name="EX1", resource_type="excavator", base_rate=200.0))
    db.commit()
    return periods


def test_prod_r1_pinned_precedence_and_vertical_slice_order():
    sf = _make_db()
    db = sf()
    _seed_prod_site(db)

    # Area A -> Area B finish-to-start lag 1
    db.add_all([
        ActivityArea(
            area_id="w12-pred", site_id="w12-site", name="Pred", activity_id="w12-act", slice_count=1,
            slice_states=[{"index": 0, "quantity": 1000.0, "material_type_id": "w12-coal", "status": "Available"}],
        ),
        ActivityArea(
            area_id="w12-succ", site_id="w12-site", name="Succ", activity_id="w12-act", slice_count=1,
            slice_states=[{"index": 0, "quantity": 1000.0, "material_type_id": "w12-coal", "status": "Available"}],
        ),
        ScheduleVersion(version_id="w12-sv1", site_id="w12-site", name="SV1"),
    ])
    db.flush()
    db.add(
        PrecedenceRule(
            rule_id="w12-pr1", site_id="w12-site", name="FS1",
            predecessor_area_id="w12-pred", successor_area_id="w12-succ",
            rule_type="finish_start", lag_periods=1, min_completion_pct=100.0, is_active=True,
        )
    )
    db.flush()
    # Pin pred in P2 (index 2), succ unpinned — wait: pin pred in P2 AND succ pinned in P0 -> INVALID_PIN!
    db.add_all([
        Task(task_id="w12-pin-p", schedule_version_id="w12-sv1", period_id="w12-p2",
             activity_area_id="w12-pred", activity_id="w12-act", resource_id="w12-res",
             planned_quantity=1000.0, status="Pinned", kpi_tags={"slice_index": 0}),
        Task(task_id="w12-pin-s", schedule_version_id="w12-sv1", period_id="w12-p0",
             activity_area_id="w12-succ", activity_id="w12-act", resource_id="w12-res",
             planned_quantity=1000.0, status="Pinned", kpi_tags={"slice_index": 0}),
    ])
    db.commit()
    res1 = production_optimizer.optimize(
        db, ProductionScheduleConfig(site_id="w12-site", schedule_version_id="w12-sv1", calendar_id="w12-cal")
    )
    assert res1.success is False
    assert res1.solver_status == "INVALID_PIN"

    # Case 2: All-slice vertical pin violation (slice 0 and slice 1 both pinned in P0)
    db.add_all([
        ActivityArea(
            area_id="w12-v", site_id="w12-site", name="Vert", activity_id="w12-act", slice_count=2,
            slice_states=[
                {"index": 0, "quantity": 100.0, "material_type_id": "w12-coal", "status": "Available"},
                {"index": 1, "quantity": 100.0, "material_type_id": "w12-coal", "status": "Available"},
            ],
        ),
        ScheduleVersion(version_id="w12-sv2", site_id="w12-site", name="SV2"),
    ])
    db.flush()
    db.add_all([
        Task(task_id="w12-v0", schedule_version_id="w12-sv2", period_id="w12-p0",
             activity_area_id="w12-v", activity_id="w12-act", resource_id="w12-res",
             planned_quantity=100.0, status="Pinned", kpi_tags={"slice_index": 0}),
        Task(task_id="w12-v1", schedule_version_id="w12-sv2", period_id="w12-p0",
             activity_area_id="w12-v", activity_id="w12-act", resource_id="w12-res",
             planned_quantity=100.0, status="Pinned", kpi_tags={"slice_index": 1}),
    ])
    db.commit()
    res2 = production_optimizer.optimize(
        db, ProductionScheduleConfig(site_id="w12-site", schedule_version_id="w12-sv2", calendar_id="w12-cal")
    )
    assert res2.success is False
    assert res2.solver_status == "INVALID_PIN"

    # Case 3: Partial pin — pred 900/2000 pinned in P0, 1100 unpinned, succ fully pinned in P1 (lag=1)
    # Valid only if optimizer puts the remaining 1100t of pred into P0 so pred finishes by end of P0!
    # Put pred 500t pinned in P2 -> impossible to finish 100% by P0 -> INVALID_PIN!
    db.add_all([
        ActivityArea(
            area_id="w12-pp", site_id="w12-site", name="PartPred", activity_id="w12-act", slice_count=1,
            slice_states=[{"index": 0, "quantity": 2000.0, "material_type_id": "w12-coal", "status": "Available"}],
        ),
        ActivityArea(
            area_id="w12-ps", site_id="w12-site", name="FullSucc", activity_id="w12-act", slice_count=1,
            slice_states=[{"index": 0, "quantity": 500.0, "material_type_id": "w12-coal", "status": "Available"}],
        ),
        ScheduleVersion(version_id="w12-sv3", site_id="w12-site", name="SV3"),
    ])
    db.flush()
    db.add(
        PrecedenceRule(
            rule_id="w12-pr2", site_id="w12-site", name="FS1-Partial",
            predecessor_area_id="w12-pp", successor_area_id="w12-ps",
            rule_type="finish_start", lag_periods=1, min_completion_pct=100.0, is_active=True,
        )
    )
    db.flush()
    db.add_all([
        Task(task_id="w12-pp-late", schedule_version_id="w12-sv3", period_id="w12-p2",
             activity_area_id="w12-pp", activity_id="w12-act", resource_id="w12-res",
             planned_quantity=500.0, status="Pinned", kpi_tags={"slice_index": 0}),
        Task(task_id="w12-ps-p1", schedule_version_id="w12-sv3", period_id="w12-p1",
             activity_area_id="w12-ps", activity_id="w12-act", resource_id="w12-res",
             planned_quantity=500.0, status="Pinned", kpi_tags={"slice_index": 0}),
    ])
    db.commit()
    res3 = production_optimizer.optimize(
        db, ProductionScheduleConfig(site_id="w12-site", schedule_version_id="w12-sv3", calendar_id="w12-cal")
    )
    assert res3.success is False
    assert res3.solver_status == "INVALID_PIN"
    db.close()


def test_prod_r2_r4_horizon_ambiguity_before_pinned_only_and_site_check():
    sf = _make_db()
    db = sf()
    _seed_prod_site(db)
    db.add_all([
        ActivityArea(
            area_id="w12-a", site_id="w12-site", name="A", activity_id="w12-act", slice_count=1,
            slice_states=[{"index": 0, "quantity": 1000.0, "material_type_id": "w12-coal", "status": "Available"}],
        ),
        ScheduleVersion(version_id="w12-sv-hz", site_id="w12-site", name="SV HZ"),
        PlanningHorizon(horizon_id="w12-h1", site_id="w12-site", name="H1", granularity="Day", start_date=datetime(2026, 1, 1), end_date=datetime(2026, 1, 5)),
        PlanningHorizon(horizon_id="w12-h2", site_id="w12-site", name="H2", granularity="Day", start_date=datetime(2026, 1, 1), end_date=datetime(2026, 1, 5)),
        PlanningHorizon(horizon_id="w12-h-other", site_id="w12-other", name="HOther", granularity="Day", start_date=datetime(2026, 1, 1), end_date=datetime(2026, 1, 5)),
    ])
    db.flush()
    db.add_all([
        Task(task_id="w12-hp", schedule_version_id="w12-sv-hz", period_id="w12-p0",
             activity_area_id="w12-a", activity_id="w12-act", resource_id="w12-res",
             planned_quantity=1000.0, status="Pinned", kpi_tags={"slice_index": 0}),
        HorizonTarget(target_id="w12-t1", horizon_id="w12-h1", period_id="w12-p0", target_total_tonnes=100.0),
        HorizonTarget(target_id="w12-t2", horizon_id="w12-h2", period_id="w12-p0", target_total_tonnes=200.0),
    ])
    db.commit()

    # PROD-R2: Fully pinned task MUST still flag AMBIGUOUS_HORIZON_TARGETS!
    res_amb = production_optimizer.optimize(
        db, ProductionScheduleConfig(site_id="w12-site", schedule_version_id="w12-sv-hz", calendar_id="w12-cal")
    )
    assert res_amb.success is False
    assert res_amb.solver_status == "AMBIGUOUS_HORIZON_TARGETS"

    # PROD-R4: Cross-site planning_horizon_id rejected!
    res_xs = production_optimizer.optimize(
        db,
        ProductionScheduleConfig(
            site_id="w12-site", schedule_version_id="w12-sv-hz",
            calendar_id="w12-cal", planning_horizon_id="w12-h-other",
        ),
    )
    assert res_xs.success is False
    assert res_xs.solver_status == "INVALID_PLANNING_HORIZON"
    db.close()


def test_prod_r3_run_full_and_async_job_expose_valuation_and_mass_fields(tmp_path):
    db_file = tmp_path / "w12_r3.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=engine)
    sf = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = sf()
    _seed_prod_site(db)
    db.add_all([
        ActivityArea(
            area_id="w12-rf-a", site_id="w12-site", name="RFA", activity_id="w12-act", slice_count=1,
            slice_states=[{"index": 0, "quantity": 500.0, "material_type_id": "w12-coal", "status": "Available"}],
        ),
        ScheduleVersion(version_id="w12-sv-rf", site_id="w12-site", name="SV RF"),
    ])
    db.commit()
    db.close()

    app = FastAPI()
    app.include_router(optimization_router.router)

    def _get_db():
        s = sf()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _get_db
    client = TestClient(app)
    try:
        r = client.post(
            "/optimization/run-full",
            json={"site_id": "w12-site", "schedule_version_id": "w12-sv-rf", "calendar_id": "w12-cal"},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        for field in (
            "valuation_source",
            "mass_conservation_verified",
            "opening_tonnes",
            "unmined_closing_tonnes",
            "total_penalty",
        ):
            assert field in body, f"Missing {field} in /run-full top-level response"
            assert field in body["result"], f"Missing {field} in /run-full nested result"

        # Async job manager exposes the same fields (DB-backed since Wave 33)
        jm = OptimizationJobManager(max_workers=1)
        with sf() as jm_db:
            state = jm.submit_production_job(
                db=jm_db,
                site_id="w12-site",
                schedule_version_id="w12-sv-rf",
                mode="fast",
                session_factory=sf,
                calendar_id="w12-cal",
            )
        import time
        for _ in range(50):
            with sf() as poll_db:
                j = jm.get_job(poll_db, state["job_id"])
            if j and j["status"] in ("completed", "failed"):
                break
            time.sleep(0.1)
        assert j["status"] == "completed", j
        for field in (
            "valuation_source",
            "mass_conservation_verified",
            "opening_tonnes",
            "unmined_closing_tonnes",
            "total_penalty",
        ):
            assert field in j["result"]
    finally:
        engine.dispose()


def test_shift_r1_validator_dated_cert_fatigue_general_pool_and_maint():
    sf = _make_db()
    db = sf()
    db.add(Site(site_id="s-sh", name="Shift Mine"))
    cal = Calendar(calendar_id="c-sh", site_id="s-sh", name="DayShifts", period_granularity_type="Shift", is_default=True)
    db.add(cal)
    db.flush()

    shifts = []
    for i in range(6):
        shifts.append(
            Period(
                period_id=f"sh-p{i}",
                calendar_id="c-sh",
                name=f"D{i+1} Day",
                start_datetime=datetime(2026, 1, 1 + i, 6, 0),
                end_datetime=datetime(2026, 1, 1 + i, 18, 0),
                duration_hours=12.0,
                group_shift="Day",
                is_working_period=True,
                sequence=i + 1,
            )
        )
    db.add_all(shifts)
    res_sh = Resource(resource_id="r-sh", site_id="s-sh", name="EX Fleet", resource_type="excavator", base_rate=200.0)
    qual = Qualification(qualification_id="q-ex", site_id="s-sh", code="EX-CERT", name="Excavator Cert")
    db.add_all([res_sh, qual])
    db.flush()
    unit = EquipmentUnit(unit_id="u-ex", site_id="s-sh", resource_id="r-sh", unit_code="EX01", name="EX 1", required_qualification_id="q-ex")
    # General-pool operator (crew_id=None) with dated active certification
    op = Personnel(personnel_id="p-op", site_id="s-sh", employee_code="OP1", full_name="Op One", crew_id=None, is_active=True)
    rule = FatigueRuleSet(
        rule_set_id="fr-sh", site_id="s-sh", name="Strict", is_default=True,
        max_consecutive_shifts=4, max_consecutive_nights=3,
        min_rest_hours_between_shifts=12.0, max_hours_per_rolling_week=60.0,
    )
    db.add_all([unit, op, rule])
    db.flush()
    db.add(
        PersonnelQualification(
            personnel_id="p-op", qualification_id="q-ex",
            issued_date=datetime(2025, 1, 1), expiry_date=datetime(2027, 1, 1), is_active=True,
        )
    )
    # Assign shifts 0..4 (5 already assigned -> 6th shift must fail BOTH consecutive & weekly!)
    for i in range(5):
        db.add(
            ShiftAssignment(
                assignment_id=f"sa-{i}", site_id="s-sh", period_id=f"sh-p{i}",
                equipment_unit_id="u-ex", personnel_id="p-op", planned_productive_hours=11.5,
            )
        )
    db.commit()

    svc = ShiftSchedulingService()
    # Must NOT crash with AttributeError: 'Period' object has no attribute 'tzinfo'
    errs = svc.validate_assignment_candidate(db, "s-sh", shifts[5], unit, op)
    assert any("consecutive" in e.lower() for e in errs), errs
    assert any("7-day" in e.lower() or "rolling" in e.lower() for e in errs), errs
    # General pool (crew_id=None) must NOT be rejected for missing crew
    assert not any("not rostered on duty" in e.lower() for e in errs), errs

    # Equipment maintenance window must be caught
    db.add(
        LeaveAndMaintenanceWindow(
            window_id="mw-1", site_id="s-sh", target_type="equipment", target_id="u-ex",
            start_datetime=datetime(2026, 1, 6, 8, 0), end_datetime=datetime(2026, 1, 6, 12, 0),
        )
    )
    db.commit()
    errs_m = svc.validate_assignment_candidate(db, "s-sh", shifts[5], unit, op)
    assert any("maintenance" in e.lower() for e in errs_m), errs_m
    db.close()


def test_shift_r2_monthly_720h_working_period_rejected_not_exempt():
    sf = _make_db()
    db = sf()
    db.add(Site(site_id="s-mon", name="Monthly Mine"))
    cal = Calendar(calendar_id="c-mon", site_id="s-mon", name="Monthly", period_granularity_type="Month", is_default=True)
    db.add(cal)
    db.flush()
    p_mon = Period(
        period_id="mon-p0",
        calendar_id="c-mon",
        name="Jan 2026",
        start_datetime=datetime(2026, 1, 1, 0, 0),
        end_datetime=datetime(2026, 1, 31, 0, 0),
        duration_hours=720.0,
        group_shift="Month",
        is_working_period=True,
        is_maintenance_window=False,
        sequence=1,
    )
    res_m = Resource(resource_id="r-m", site_id="s-mon", name="EX Mon", resource_type="excavator", base_rate=200.0)
    db.add(res_m)
    db.flush()
    unit = EquipmentUnit(unit_id="u-m", site_id="s-mon", resource_id="r-m", unit_code="EXM", name="EX M")
    op = Personnel(personnel_id="p-m", site_id="s-mon", employee_code="OPM", full_name="Op M", is_active=True)
    rule = FatigueRuleSet(
        rule_set_id="fr-m", site_id="s-mon", name="Tight", is_default=True,
        max_consecutive_shifts=1, max_consecutive_nights=1,
        min_rest_hours_between_shifts=12.0, max_hours_per_rolling_week=12.0,
    )
    db.add_all([p_mon, unit, op, rule])
    db.commit()

    svc = ShiftSchedulingService()
    res = svc.solve_roster(db, site_id="s-mon", calendar_id="c-mon", persist=True)
    assert res["status"] == "INVALID_CALENDAR_GRANULARITY"
    assert res["assignments_created"] == 0
    assert db.query(ShiftAssignment).filter(ShiftAssignment.site_id == "s-mon").count() == 0
    db.close()
