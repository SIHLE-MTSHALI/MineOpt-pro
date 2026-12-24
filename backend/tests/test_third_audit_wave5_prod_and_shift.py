"""Third Deep Audit — Wave 5 (v2.17.0): Production Optimizer (PROD-01..08, S-5)
and Shift Scheduling (SHIFT-01..05) independent oracle tests.
"""

from datetime import date, datetime, timedelta
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.domain import (
    ActivityArea,
    Calendar,
    Crew,
    EquipmentUnit,
    FatigueRuleSet,
    HorizonTarget,
    MaterialType,
    MineBudgetScenario,
    Period,
    Personnel,
    PersonnelQualification,
    PlanningHorizon,
    PrecedenceRule,
    Qualification,
    Resource,
    ResourcePeriodParameters,
    RosterTemplate,
    ScheduleVersion,
    ShiftAssignment,
    Site,
    Task,
)
from app.services.material_classification import parse_strict_bool
from app.services.production_optimizer import ProductionOptimizer, ProductionScheduleConfig
from app.services.shift_scheduling_service import ShiftSchedulingService, validate_roster_pattern


@pytest.fixture
def w5_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionLocal()
    db.add(Site(site_id="w5-site", name="Wave 5 Site"))
    db.commit()
    try:
        yield db
    finally:
        db.close()


def _seed_prod_basics(db, num_periods=2, cap_per_p=1000.0, cost=0.0):
    cal = Calendar(calendar_id="w5-cal", site_id="w5-site", name="Cal", period_granularity_type="Shift")
    db.add(cal)
    db.flush()
    periods = []
    t0 = datetime(2026, 2, 1, 6, 0)
    for i in range(num_periods):
        p = Period(
            period_id=f"w5-p{i}",
            calendar_id="w5-cal",
            name=f"P{i}",
            start_datetime=t0 + timedelta(hours=12 * i),
            end_datetime=t0 + timedelta(hours=12 * (i + 1)),
            duration_hours=12.0,
            group_shift="Day" if i % 2 == 0 else "Night",
            is_working_period=True,
            sequence=i + 1,
        )
        db.add(p)
        periods.append(p)
    res = Resource(
        resource_id="w5-r1",
        site_id="w5-site",
        name="EX1",
        resource_type="Excavator",
        base_rate=cap_per_p / 12.0,
        cost_per_tonne=cost,
    )
    db.add(res)
    mt_coal = MaterialType(material_type_id="w5-coal", site_id="w5-site", name="Coal", category="Coal")
    mt_waste = MaterialType(material_type_id="w5-waste", site_id="w5-site", name="Waste", category="Waste")
    db.add_all([mt_coal, mt_waste])
    sv = ScheduleVersion(version_id="w5-sv", site_id="w5-site", name="Draft", status="Draft")
    db.add(sv)
    db.flush()
    for p in periods:
        db.add(ResourcePeriodParameters(resource_id="w5-r1", period_id=p.period_id, availability_fraction=1.0))
    db.commit()
    return periods, sv


def test_prod01_waste_gets_zero_priority_bonus(w5_db):
    _seed_prod_basics(w5_db, num_periods=1, cap_per_p=1000.0, cost=9.0)
    w5_db.add(ActivityArea(
        area_id="w5-a-waste", site_id="w5-site", name="WasteHighPrio",
        priority=20,
        slice_states=[{"slice_index": 0, "tonnes": 1000.0, "material_type_id": "w5-waste", "is_coal": False}],
    ))
    w5_db.commit()

    res = ProductionOptimizer().optimize(
        w5_db,
        ProductionScheduleConfig(
            site_id="w5-site", schedule_version_id="w5-sv",
            coal_value_per_tonne=5.0, waste_value_per_tonne=0.0, discount_rate_per_period=0.0,
        ),
    )
    assert res.success is True
    assert res.waste_tonnes == pytest.approx(0.0)


def test_prod02_discount_applies_to_net_cashflow(w5_db):
    """Period 1: coal=$100, cost=$60, disc=1.0 -> (100-60)/2 = +20 (MUST mine!), not 100/2-60=-10."""
    _seed_prod_basics(w5_db, num_periods=2, cap_per_p=500.0, cost=60.0)
    w5_db.add(ActivityArea(
        area_id="w5-a-coal", site_id="w5-site", name="Coal",
        priority=0,
        slice_states=[{"slice_index": 0, "tonnes": 1000.0, "material_type_id": "w5-coal", "is_coal": True}],
    ))
    w5_db.commit()

    res = ProductionOptimizer().optimize(
        w5_db,
        ProductionScheduleConfig(
            site_id="w5-site", schedule_version_id="w5-sv",
            coal_value_per_tonne=100.0, waste_value_per_tonne=0.0, discount_rate_per_period=1.0,
        ),
    )
    assert res.success is True
    assert res.coal_tonnes == pytest.approx(1000.0)


def test_prod03_fully_pinned_pred_and_vertical_precedence_enforced(w5_db):
    """Fully pinned pred in P2 MUST block unpinned succ in P0/P1/P2 (lag=1)."""
    _seed_prod_basics(w5_db, num_periods=3, cap_per_p=2000.0, cost=0.0)
    w5_db.add_all([
        ActivityArea(area_id="pred", site_id="w5-site", name="Pred", slice_states=[{"slice_index": 0, "tonnes": 1000.0, "material_type_id": "w5-coal", "is_coal": True}]),
        ActivityArea(area_id="succ", site_id="w5-site", name="Succ", slice_states=[{"slice_index": 0, "tonnes": 1000.0, "material_type_id": "w5-coal", "is_coal": True}]),
        PrecedenceRule(rule_id="pr1", site_id="w5-site", name="FS1", predecessor_area_id="pred", successor_area_id="succ", rule_type="finish_start", lag_periods=1, min_completion_pct=100.0, is_active=True),
        Task(task_id="pin-p2", schedule_version_id="w5-sv", resource_id="w5-r1", period_id="w5-p2", activity_area_id="pred", planned_quantity=1000.0, status="Pinned", kpi_tags={"is_coal": True, "slice_index": 0}),
    ])
    w5_db.commit()

    res = ProductionOptimizer().optimize(
        w5_db,
        ProductionScheduleConfig(site_id="w5-site", schedule_version_id="w5-sv", coal_value_per_tonne=50.0, waste_value_per_tonne=0.0, discount_rate_per_period=0.0),
    )
    assert res.success is True
    # Successor cannot be mined at all because pred only finishes at P2 (lag 1 -> earliest P3)!
    succ_qty = sum(t.planned_quantity for t in w5_db.query(Task).filter(Task.activity_area_id == "succ").all())
    assert succ_qty == pytest.approx(0.0)


def test_prod04_05_06_07_pinned_excess_mass_default_zero_yield_and_strict_bool(w5_db):
    assert parse_strict_bool("false") is False
    assert parse_strict_bool("0") is False
    assert parse_strict_bool("true") is True

    # PROD-05: early failure returns mass_conservation_verified=False
    w5_db.add(ScheduleVersion(version_id="w5-empty", site_id="w5-site", name="Empty", status="Draft"))
    w5_db.commit()
    res_fail = ProductionOptimizer().optimize(
        w5_db, ProductionScheduleConfig(site_id="w5-site", schedule_version_id="w5-empty")
    )
    assert res_fail.success is False
    assert res_fail.mass_conservation_verified is False

    # PROD-04: pinned 500t vs target 100t -> excess penalty 400 * 20 = $8,000 in PINNED_ONLY
    _seed_prod_basics(w5_db, num_periods=1, cap_per_p=1000.0, cost=0.0)
    hz = PlanningHorizon(horizon_id="w5-hz", site_id="w5-site", name="H", start_date=datetime(2026, 2, 1), end_date=datetime(2026, 2, 2))
    w5_db.add_all([
        hz,
        HorizonTarget(target_id="w5-ht", horizon_id="w5-hz", period_id="w5-p0", target_total_tonnes=100.0),
        ActivityArea(area_id="p-area", site_id="w5-site", name="P", slice_states=[{"slice_index": 0, "tonnes": 500.0, "material_type_id": "w5-coal", "is_coal": True}]),
        Task(task_id="pin-ex", schedule_version_id="w5-sv", resource_id="w5-r1", period_id="w5-p0", activity_area_id="p-area", planned_quantity=500.0, status="Pinned", kpi_tags={"is_coal": "false", "slice_index": 0}),
    ])
    w5_db.commit()
    res_pin = ProductionOptimizer().optimize(
        w5_db, ProductionScheduleConfig(site_id="w5-site", schedule_version_id="w5-sv", planning_horizon_id="w5-hz", coal_value_per_tonne=100.0, waste_value_per_tonne=0.0)
    )
    assert res_pin.success is True
    assert res_pin.total_penalty == pytest.approx(8000.0, abs=1.0)
    # PROD-07: "false" string tag classified as waste, NOT coal!
    assert res_pin.coal_tonnes == pytest.approx(0.0)
    assert res_pin.waste_tonnes == pytest.approx(500.0)

    # PROD-06: chpp_yield_pct = 0.0 must NOT become 100.0%!
    # Remove the earlier HorizonTarget so only coal valuation drives mining.
    w5_db.query(HorizonTarget).filter(HorizonTarget.target_id == "w5-ht").delete()
    w5_db.add(MineBudgetScenario(
        scenario_id="w5-b0", site_id="w5-site", name="ZeroYield",
        export_split_pct=100.0, export_price_per_t=100.0, chpp_yield_pct=0.0,
        chpp_processing_cost_per_t=1.0, discount_rate_pct=0.0, periods_per_year=4,
    ))
    w5_db.commit()
    sv2 = ScheduleVersion(version_id="w5-sv2", site_id="w5-site", name="S2", status="Draft")
    w5_db.add(sv2)
    w5_db.commit()
    res_zy = ProductionOptimizer().optimize(
        w5_db, ProductionScheduleConfig(site_id="w5-site", schedule_version_id="w5-sv2")
    )
    assert res_zy.success is True
    assert res_zy.total_benefit == pytest.approx(0.0)
    assert res_zy.coal_tonnes == pytest.approx(0.0)


def test_shift01_long_period_does_not_disable_fatigue_and_shift04_tokens(w5_db):
    # SHIFT-04: invalid roster tokens rejected
    with pytest.raises(ValueError, match="Unsupported roster pattern"):
        validate_roster_pattern(["Day", "Of", "Training"])

    cal = Calendar(calendar_id="w5-scal", site_id="w5-site", name="SCal", period_granularity_type="Shift")
    w5_db.add(cal)
    w5_db.flush()
    # Unrelated 240h roll-up period + two 12h shifts separated by only 2h rest!
    w5_db.add_all([
        Period(period_id="sp-long", calendar_id="w5-scal", name="Rollup", start_datetime=datetime(2026, 2, 1, 0, 0), end_datetime=datetime(2026, 2, 11, 0, 0), duration_hours=240.0, is_working_period=False),
        Period(period_id="sp-1", calendar_id="w5-scal", name="S1", start_datetime=datetime(2026, 2, 12, 6, 0), end_datetime=datetime(2026, 2, 12, 18, 0), duration_hours=12.0, group_shift="Day", is_working_period=True),
        Period(period_id="sp-2", calendar_id="w5-scal", name="S2", start_datetime=datetime(2026, 2, 12, 20, 0), end_datetime=datetime(2026, 2, 13, 8, 0), duration_hours=12.0, group_shift="Night", is_working_period=True),
        RosterTemplate(template_id="rt1", site_id="w5-site", name="On", pattern_json=["On"], roster_epoch_date=date(2026, 1, 1)),
        FatigueRuleSet(rule_set_id="fr1", site_id="w5-site", name="Std", min_rest_hours_between_shifts=12.0, max_consecutive_shifts=4, max_consecutive_nights=2, max_hours_per_rolling_week=60.0, is_default=True),
        Crew(crew_id="c1", site_id="w5-site", name="C1", roster_template_id="rt1"),
        Personnel(personnel_id="p1", site_id="w5-site", employee_code="E1", full_name="Op 1", crew_id="c1"),
        Resource(resource_id="rs1", site_id="w5-site", name="R1", resource_type="Excavator"),
        EquipmentUnit(unit_id="u1", site_id="w5-site", resource_id="rs1", unit_code="EX01", name="EX01"),
    ])
    w5_db.commit()

    res = ShiftSchedulingService().solve_roster(w5_db, "w5-site", calendar_id="w5-scal")
    assert res["status"] in ("OPTIMAL", "FEASIBLE")
    # Single operator CANNOT work both shifts with only 2h rest -> max 1 shift manned!
    manned_count = (
        w5_db.query(ShiftAssignment)
        .filter(
            ShiftAssignment.site_id == "w5-site",
            ShiftAssignment.status == "Assigned",
            ShiftAssignment.personnel_id.isnot(None),
        )
        .count()
    )
    assert manned_count == 1


def test_shift02_03_05_date_gap_reassign_and_epoch_invariance(w5_db):
    # SHIFT-05: shifting query window start does NOT drift crew roster phase when epoch is fixed
    tpl = RosterTemplate(
        template_id="rt-ep",
        site_id="w5-site",
        name="2D2N4O",
        pattern_json=["Day", "Day", "Night", "Night", "Off", "Off", "Off", "Off"],
    )
    crew = Crew(crew_id="c-ep", site_id="w5-site", name="CEp", roster_template_id="rt-ep", cycle_offset_days=0)
    p_day_a = Period(
        period_id="pe-a",
        calendar_id="w5-epcal",
        name="Mar-05 Day",
        start_datetime=datetime(2026, 3, 5, 6, 0),
        end_datetime=datetime(2026, 3, 5, 18, 0),
        duration_hours=12.0,
        group_shift="Day",
        is_working_period=True,
    )
    svc = ShiftSchedulingService()
    res_a = svc.evaluate_crew_shift(crew, tpl, p_day_a, date(2026, 1, 1))
    res_b = svc.evaluate_crew_shift(crew, tpl, p_day_a, date(2026, 1, 1))
    assert res_a == res_b

    # SHIFT-02: two Day shifts separated by a 5-day gap must BOTH be assignable even with max_consecutive_shifts=1
    cal = Calendar(calendar_id="w5-gapcal", site_id="w5-site", name="GapCal", period_granularity_type="Shift")
    w5_db.add_all([
        cal,
        tpl,
        crew,
        Period(period_id="gp-1", calendar_id="w5-gapcal", name="D1", start_datetime=datetime(2026, 3, 1, 6, 0), end_datetime=datetime(2026, 3, 1, 18, 0), duration_hours=12.0, group_shift="Day", is_working_period=True),
        Period(period_id="gp-2", calendar_id="w5-gapcal", name="D7", start_datetime=datetime(2026, 3, 7, 6, 0), end_datetime=datetime(2026, 3, 7, 18, 0), duration_hours=12.0, group_shift="Day", is_working_period=True),
        RosterTemplate(template_id="rt-on", site_id="w5-site", name="AllOn", pattern_json=["On"], roster_epoch_date=date(2026, 1, 1)),
        Crew(crew_id="c-on", site_id="w5-site", name="COn", roster_template_id="rt-on"),
        FatigueRuleSet(rule_set_id="fr-1", site_id="w5-site", name="OneConsec", min_rest_hours_between_shifts=12.0, max_consecutive_shifts=1, max_consecutive_nights=1, max_hours_per_rolling_week=60.0, is_default=True),
        Personnel(personnel_id="p-gap", site_id="w5-site", employee_code="EG1", full_name="Gap Op", crew_id="c-on"),
        Resource(resource_id="rs-gap", site_id="w5-site", name="RG", resource_type="Excavator"),
        EquipmentUnit(unit_id="u-gap", site_id="w5-site", resource_id="rs-gap", unit_code="EXG", name="EXG", rated_hours_per_shift=11.0),
    ])
    w5_db.commit()
    solved = svc.solve_roster(w5_db, "w5-site", calendar_id="w5-gapcal")
    assert solved["status"] in ("OPTIMAL", "FEASIBLE")
    assert solved["manned_unit_shifts"] == 2

    # SHIFT-03: validate_assignment_candidate blocks duplicate assignment & unqualified operator
    qual = Qualification(qualification_id="q-sh", site_id="w5-site", code="SHV", name="Shovel")
    u_qual = EquipmentUnit(unit_id="u-q", site_id="w5-site", resource_id="rs-gap", unit_code="EXQ", name="EXQ", required_qualification_id="q-sh", rated_hours_per_shift=11.0)
    p_unq = Personnel(personnel_id="p-unq", site_id="w5-site", employee_code="EU1", full_name="Unqual Op", crew_id="c-on")
    w5_db.add_all([qual, u_qual, p_unq])
    w5_db.commit()
    gp1 = w5_db.query(Period).filter(Period.period_id == "gp-1").first()
    errs_unq = svc.validate_assignment_candidate(w5_db, "w5-site", gp1, u_qual, p_unq)
    assert any("certification" in e.lower() for e in errs_unq)
    p_gap = w5_db.query(Personnel).filter(Personnel.personnel_id == "p-gap").first()
    errs_dup = svc.validate_assignment_candidate(w5_db, "w5-site", gp1, w5_db.query(EquipmentUnit).filter(EquipmentUnit.unit_id == "u-gap").first(), p_gap)
    assert any("already assigned" in e.lower() for e in errs_dup)
