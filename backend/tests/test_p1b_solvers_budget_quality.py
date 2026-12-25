"""
Oracle & Invariant Verification Suite for Stage P1B (v2.3.0):
- O-01 / O-02: ProductionOptimizer mass conservation, explicit valuation consistency,
  lowercase pinned task preservation, and unresolvable pin rejection.
- O-03 / O-04 / O-05 / O-06: MaterialFlowOptimizer CustomerOrder scoping, strict canonical
  quality lookup (no Ash_ADB/Ash_ARB conflation), fail-closed missing hard constraint,
  SyntheticFallback CHPP labeling, and non-empty feed_quality_vector.
- O-07 / O-12: BudgetService fail-closed on empty plan (422), zero-volume period preservation,
  correlated Monte Carlo metadata & convergence SE, zero duplicate OpenAPI routes on /budget/*.
- O-08 / O-13 / O-14: Three-state QualityService.evaluate_constraints (pass/fail/unknown),
  strict ISO basis conversion round-trips & validation (422), moisture non-scaling,
  QualitySimulator canonical names & zero-variance preservation.
- O-09 / O-15: WashPlantService Target selection bug fix, infeasible flag, CV-only enforcement,
  Tromp & CHPP circuit analyte mass-balance conservation and synthetic fallback warning.
- O-11: StockpileService over-reclaim rejection (422), depleted Parcel preservation,
  chronological Period.start_datetime ordering, negative balance rejection, StagedStockpile overflow
  rejection & BuildSpec Complete lifecycle.
"""

from datetime import datetime, timedelta
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Site
from app.domain.models_demand import CustomerOrder
from app.domain.models_flow import (
    ArcQualityObjective,
    FlowArc,
    FlowNetwork,
    FlowNode,
    StockpileConfig,
    WashPlantConfig,
)
from app.domain.models_parcel import Parcel
from app.domain.models_resource import (
    Activity,
    ActivityArea,
    MaterialType,
    QualityField,
    Resource,
    ResourcePeriodParameters,
)
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_staged_stockpile import BuildSpec, StagedPileState, StagedStockpileConfig
from app.domain.models_wash_table import WashPlantOperatingPoint, WashTable, WashTableRow
from app.main import app
from app.services.budget_service import BudgetService
from app.services.chpp_circuit_service import simulate_chpp_circuit
from app.services.material_flow_optimizer import MaterialFlowConfig, MaterialFlowOptimizer
from app.services.production_optimizer import ProductionOptimizer, ProductionScheduleConfig
from app.services.quality_service import QualityService
from app.services.quality_simulator import (
    ParcelQualityModel,
    QualityDistribution,
    QualitySimulator,
    QualitySpec,
)
from app.services.staged_stockpile_service import StagedStockpileService
from app.services.stockpile_service import StockpileService
from app.services.wash_plant_service import WashPlantService


@pytest.fixture()
def db_session():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    Local = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    db = Local()
    try:
        yield db, Local
    finally:
        db.close()
        eng.dispose()


def _seed_site_cal_periods(db, site_id="p1b-site", n_periods=3):
    db.add(Site(site_id=site_id, name="P1B Oracle Pit", time_zone="UTC"))
    cal_id = f"{site_id}-cal"
    db.add(Calendar(calendar_id=cal_id, site_id=site_id, name="Cal"))
    base_dt = datetime(2026, 1, 1)
    periods = []
    # Intentionally give non-lexicographic period_ids (p_b, p_a, p_c) to test chronological ordering!
    ids = ["p_z_first", "p_m_second", "p_a_third"][:n_periods]
    for idx, pid in enumerate(ids):
        p = Period(
            period_id=pid,
            calendar_id=cal_id,
            name=f"P{idx + 1}",
            start_datetime=base_dt + timedelta(days=30 * idx),
            end_datetime=base_dt + timedelta(days=30 * (idx + 1)),
            duration_hours=720.0,
        )
        db.add(p)
        periods.append(p)
    db.commit()
    return periods


# ---------------------------------------------------------------------------
# O-01 / O-02: ProductionOptimizer conservation, valuation & pins
# ---------------------------------------------------------------------------
def test_o01_o02_production_optimizer_conservation_and_pins(db_session):
    db, _ = db_session
    periods = _seed_site_cal_periods(db, "opt-site", n_periods=2)
    db.add(MaterialType(material_type_id="mat-coal", site_id="opt-site", name="ROM Coal", category="Coal"))
    db.add(Activity(activity_id="act-mine", site_id="opt-site", name="Coal Mining"))
    db.add(Resource(
        resource_id="res-ex1", site_id="opt-site", name="EX-1", resource_type="Excavator",
        base_rate=100.0, cost_per_tonne=10.0,
    ))
    for p in periods:
        p.duration_hours = 10.0
        db.add(ResourcePeriodParameters(
            param_id=str(uuid.uuid4()), resource_id="res-ex1", period_id=p.period_id,
            availability_fraction=1.0, utilisation_fraction=1.0, efficiency_fraction=1.0,
            rate_factor=1.0,
        ))  # 10h * 100 t/h = 1000 t per period capacity
    db.add(ActivityArea(
        area_id="area-1", site_id="opt-site", name="Strip 1", priority=0,
        slice_states=[{"slice_index": 0, "is_coal": True, "tonnes": 1500.0, "material_type_id": "mat-coal"}],
    ))
    ver = ScheduleVersion(version_id="ver-1", site_id="opt-site", name="Draft 1", status="Draft")
    db.add(ver)
    # Add lowercase "pinned" task that MUST be preserved across re-solve
    db.add(Task(
        task_id="pin-lower-1",
        schedule_version_id="ver-1",
        resource_id="res-ex1",
        activity_id="act-mine",
        period_id=periods[0].period_id,
        activity_area_id="area-1",
        start_datetime=periods[0].start_datetime,
        end_datetime=periods[0].end_datetime,
        planned_quantity=200.0,
        material_type_id="mat-coal",
        status="pinned",
        kpi_tags={"is_coal": True, "slice_index": 0},
    ))
    db.commit()

    opt = ProductionOptimizer()
    res = opt.optimize(db, ProductionScheduleConfig(
        site_id="opt-site",
        schedule_version_id="ver-1",
        coal_value_per_tonne=80.0,
        waste_value_per_tonne=0.0,
        discount_rate_per_period=0.0,
        enforce_full_extraction=True,
    ))
    assert res.success is True
    assert res.opening_tonnes == pytest.approx(1500.0)
    assert res.scheduled_tonnes == pytest.approx(1500.0)
    assert res.unmined_closing_tonnes == pytest.approx(0.0)
    assert res.mass_conservation_verified is True
    assert res.valuation_source == "explicit_config"
    # Persisted benefit == 1500 * 80 = 120000; solver objective covers unpinned 1300 * (80 - 10) = 91000
    assert res.total_benefit == pytest.approx(120000.0)
    assert res.solver_objective_value == pytest.approx(91000.0)
    # Verify lowercase pinned task survived deletion!
    assert db.query(Task).filter(Task.task_id == "pin-lower-1").first() is not None

    # Unresolvable pinned area MUST be rejected with INVALID_PIN
    db.add(Task(
        task_id="pin-bad-area",
        schedule_version_id="ver-1",
        resource_id="res-ex1",
        activity_id="act-mine",
        period_id=periods[0].period_id,
        activity_area_id="nonexistent-area",
        start_datetime=periods[0].start_datetime,
        end_datetime=periods[0].end_datetime,
        planned_quantity=50.0,
        status="Pinned",
    ))
    db.commit()
    bad_res = opt.optimize(db, ProductionScheduleConfig(site_id="opt-site", schedule_version_id="ver-1"))
    assert bad_res.success is False
    assert bad_res.solver_status == "INVALID_PIN"


# ---------------------------------------------------------------------------
# O-03 / O-05 / O-06: MaterialFlowOptimizer strict lookup, orders & CHPP
# ---------------------------------------------------------------------------
def test_o03_o05_o06_material_flow_strict_lookup_orders_and_chpp(db_session):
    db, _ = db_session
    periods = _seed_site_cal_periods(db, "flow-site", n_periods=2)
    db.add(MaterialType(material_type_id="mf-coal", site_id="flow-site", name="ROM", category="Coal"))
    db.add(QualityField(
        quality_field_id="qf-ash-arb", site_id="flow-site", name="Ash_ARB", basis="ARB", aggregation_rule="WeightedAverage"
    ))
    db.add(FlowNetwork(network_id="net-1", site_id="flow-site", name="Main Net", is_active=True))
    db.add_all([
        FlowNode(node_id="n-src", network_id="net-1", name="Pit Src", node_type="Source"),
        FlowNode(node_id="n-wp", network_id="net-1", name="CHPP", node_type="WashPlant"),
        FlowNode(node_id="n-sink-exp", network_id="net-1", name="Export Port", node_type="ProductSink"),
        FlowNode(node_id="n-sink-dom", network_id="net-1", name="Domestic Power", node_type="ProductSink"),
    ])
    db.add(WashPlantConfig(config_id="wpc-1", node_id="n-wp", feed_capacity_tph=500.0))  # No wash table -> SyntheticFallback!
    db.add_all([
        FlowArc(arc_id="a-src-wp", network_id="net-1", from_node_id="n-src", to_node_id="n-wp", is_enabled=True, cost_per_tonne=1.0),
        FlowArc(arc_id="a-wp-exp", network_id="net-1", from_node_id="n-wp", to_node_id="n-sink-exp", is_enabled=True, benefit_per_tonne=120.0),
        FlowArc(arc_id="a-src-dom", network_id="net-1", from_node_id="n-src", to_node_id="n-sink-dom", is_enabled=True, benefit_per_tonne=80.0),
    ])
    db.add(ScheduleVersion(version_id="fv-1", site_id="flow-site", name="Draft", status="Draft"))
    # Task only carries Ash_ADB (NOT Ash_ARB!)
    db.add(Task(
        task_id="ft-1", schedule_version_id="fv-1", period_id=periods[0].period_id,
        planned_quantity=1000.0, material_type_id="mf-coal",
        expected_quality_vector={"Ash_ADB": 14.0, "CV_ARB": 26.0},
        kpi_tags={"is_coal": True},
    ))
    # Hard constraint referencing Ash_ARB must FAIL CLOSED (must NOT conflate with Ash_ADB)
    db.add(ArcQualityObjective(
        objective_id="aqo-1", arc_id="a-src-dom", quality_field_id="qf-ash-arb",
        objective_type="Max", max_value=15.0, hard_constraint=True,
    ))
    db.commit()

    mf = MaterialFlowOptimizer()
    bad = mf.optimize(db, MaterialFlowConfig(site_id="flow-site", schedule_version_id="fv-1"))
    assert bad["success"] is False
    assert bad["solver_status"] == "VALIDATION_ERROR"
    assert "Ash_ARB" in bad["diagnostics"][0]

    # Relax to soft constraint & add destination-specific CustomerOrder for Export Port
    db.query(ArcQualityObjective).filter_by(objective_id="aqo-1").update({"hard_constraint": False})
    db.add(CustomerOrder(
        order_id="ord-exp-1", site_id="flow-site", customer_name="Export Buyer",
        product_id="EXP", product_name="Export", order_tonnes=500.0,
        due_date=periods[0].end_datetime, status="open", penalty_if_missed=5000.0,
    ))
    db.commit()

    ok = mf.optimize(db, MaterialFlowConfig(site_id="flow-site", schedule_version_id="fv-1"))
    assert ok["success"] is True
    assert ok["stockpile_mixing_mode"] == "SegregatedStreamLP"
    assert len(ok["order_fulfillment"]) == 1
    assert ok["order_fulfillment"][0]["delivered_tonnes"] >= 499.0
    assert ok["order_fulfillment"][0]["shortfall_tonnes"] == pytest.approx(0.0, abs=1e-2)
    # CHPP without wash table must be labeled SyntheticFallback and persist feed_quality_vector
    ops = db.query(WashPlantOperatingPoint).filter_by(schedule_version_id="fv-1").all()
    assert ops
    assert ops[0].cutpoint_selection_mode == "SyntheticFallback"
    assert ops[0].feed_quality_vector.get("Ash_ADB") == pytest.approx(14.0)


# ---------------------------------------------------------------------------
# O-07 / O-12: Budget fail-closed, zero-volume preservation, correlated MC & unique routes
# ---------------------------------------------------------------------------
def test_o07_o12_budget_fail_closed_zero_periods_and_unique_routes(db_session):
    db, _ = db_session
    periods = _seed_site_cal_periods(db, "bud-empty", n_periods=3)
    svc = BudgetService(db)
    sc = svc.list_scenarios("bud-empty")[0]

    # Empty site MUST fail closed instead of inventing 1.2 Mt coal / 4.8 Mt waste
    with pytest.raises(ValueError, match="INSUFFICIENT_PLAN_DATA"):
        svc.evaluate_scenario(sc.scenario_id)

    # Seed tasks in period 0 and period 2 ONLY -> period 1 (zero-volume) MUST be preserved!
    db.add(MaterialType(material_type_id="bm-coal", site_id="bud-empty", name="Coal", category="Coal"))
    db.add(ScheduleVersion(version_id="bv-1", site_id="bud-empty", name="Plan", status="Draft"))
    db.add(Task(
        task_id="bt-0", schedule_version_id="bv-1", period_id=periods[0].period_id,
        planned_quantity=100_000.0, material_type_id="bm-coal", kpi_tags={"is_coal": True},
    ))
    db.add(Task(
        task_id="bt-2", schedule_version_id="bv-1", period_id=periods[2].period_id,
        planned_quantity=120_000.0, material_type_id="bm-coal", kpi_tags={"is_coal": True},
    ))
    db.commit()

    ev = svc.evaluate_scenario(sc.scenario_id)
    assert ev["provenance"]["volume_source"] == "schedule_tasks"
    assert ev["provenance"]["zero_volume_periods_preserved"] == 1
    assert ev["provenance"]["shift_hours_source"] == "none"
    assert len(ev["periods"]) == 3
    assert ev["periods"][1]["rom_coal_tonnes"] == 0.0

    mc = svc.run_monte_carlo(sc.scenario_id, iterations=400, seed=123, price_opex_corr=0.4)
    assert mc["seed"] == 123
    assert mc["convergence_se_npv"] > 0
    assert mc["correlations"]["price_opex_corr"] == pytest.approx(0.4)
    assert "not a calibrated statistical risk measure" in mc["model_disclaimer"].lower()

    # Verify zero duplicate operation IDs / duplicate routes on /budget/*
    schema = app.openapi()
    op_ids = []
    for path, methods in schema["paths"].items():
        if path.startswith("/budget"):
            for m, spec in methods.items():
                op_ids.append((m, path, spec.get("operationId")))
    seen = set()
    for _, _, oid in op_ids:
        assert oid not in seen, f"Duplicate OpenAPI operationId on /budget: {oid}"
        seen.add(oid)


# ---------------------------------------------------------------------------
# O-08 / O-13 / O-14: Quality three-state, basis conversion & simulator
# ---------------------------------------------------------------------------
def test_o08_o13_o14_quality_compliance_basis_and_simulator():
    # O-08: missing mandatory field -> unknown, NOT compliant, stays in denominator
    res = QualityService.evaluate_constraints(
        {"CV_ARB": 24.0},
        [
            {"field": "CV_ARB", "type": "Min", "value": 22.0, "hard_constraint": True},
            {"field": "Ash_ADB", "type": "Max", "value": 15.0, "hard_constraint": True},
        ],
        allow_unassessed=True,
    )
    assert res.is_compliant is False
    assert res.hard_constraint_violated is True
    assert res.checks_total == 2
    assert res.checks_passed == 1
    assert res.checks_unknown == 1
    assert res.compliance_percent == pytest.approx(50.0)
    assert "Ash_ADB" in res.missing_fields

    # Incremental blend must NOT substitute 0.0 for missing analytes
    blended = QualityService.calculate_incremental_blend(
        {"CV_ARB": 24.0}, 100.0, {"CV_ARB": 22.0, "Ash_ADB": 12.0}, 100.0
    )
    assert blended["CV_ARB"] == pytest.approx(23.0)
    assert blended["Ash_ADB"] == pytest.approx(12.0)

    # O-14: round-trip basis conversions ADB <-> DB <-> ARB <-> DAF
    cv_adb = 24.0
    cv_db = QualityService.convert_basis(cv_adb, "ADB", "DB", moisture_adb=5.0)
    cv_arb = QualityService.convert_basis(cv_db, "DB", "ARB", moisture_arb=12.0, moisture_adb=5.0)
    cv_daf = QualityService.convert_basis(cv_arb, "ARB", "DAF", moisture_arb=12.0, moisture_adb=5.0, ash_adb=14.0)
    back_adb = QualityService.convert_basis(cv_daf, "DAF", "ADB", moisture_adb=5.0, ash_adb=14.0)
    assert back_adb == pytest.approx(cv_adb, abs=1e-2)

    with pytest.raises(ValueError):
        QualityService.convert_basis(24.0, "ADB", "ARB")  # missing moisture
    with pytest.raises(ValueError):
        QualityService.convert_basis(24.0, "INVALID", "ADB", moisture_adb=5.0)
    with pytest.raises(ValueError):
        QualityService.convert_basis(24.0, "ADB", "DB", moisture_adb=100.0)

    # O-14: moisture fields must not be scaled by solid ratio
    class _F:
        def __init__(self, name, unit_basis):
            self.name = name
            self.unit_basis = unit_basis

    vec_out = QualityService.convert_quality_vector_basis(
        {"CV_ARB": 22.0, "TM": 12.0},
        [_F("CV_ARB", "ARB"), _F("TM", "ARB")],
        target_basis="DB",
        moisture_arb=12.0,
        moisture_adb=4.0,
    )
    assert vec_out["TM"] == pytest.approx(12.0)
    assert vec_out["CV_ARB"] > 22.0

    # O-13: zero variance preserved deterministically + canonical wash fields + missing spec fails
    p = ParcelQualityModel(
        parcel_id="p1",
        source_reference="Pit 1",
        quantity_tonnes=1000.0,
        quality_distributions={
            "Ash_ADB": QualityDistribution("Ash_ADB", mean=16.0, std_dev=0.0, distribution_type="normal"),
            "CV_ARB": QualityDistribution("CV_ARB", mean=23.0, std_dev=0.0, distribution_type="normal"),
            "TM": QualityDistribution("TM", mean=8.0, std_dev=0.0, distribution_type="normal"),
        },
    )
    sim = QualitySimulator(n_simulations=50, random_seed=7, quantiles=(10.0, 50.0, 90.0))
    sr = sim.simulate_with_wash_plant(
        [p], yield_mean=0.80, yield_std=0.0,
        specs=[QualitySpec("MissingField", max_value=10.0, is_hard_constraint=True)],
    )
    assert sr.random_seed == 7
    assert sr.quality_stats["Ash_ADB"]["std"] == pytest.approx(0.0)
    assert sr.quality_stats["Ash_ADB"]["mean"] < 16.0  # Wash actually acted on Ash_ADB!
    assert sr.quality_stats["CV_ARB"]["mean"] > 23.0   # Wash actually acted on CV_ARB!
    assert "p10" in sr.quality_stats["Ash_ADB"]
    assert sr.spec_compliance["MissingField"] == 0.0
    assert sr.overall_compliance == 0.0


# ---------------------------------------------------------------------------
# O-09 / O-15: WashPlant Target bug, infeasible flag, CV-only, analyte balance
# ---------------------------------------------------------------------------
def test_o09_o15_wash_plant_target_infeasible_and_mass_balance(db_session):
    db, _ = db_session
    _seed_site_cal_periods(db, "wash-site", n_periods=1)
    wt = WashTable(wash_table_id="wt-1", site_id="wash-site", name="Lab Wash")
    db.add(wt)
    db.add_all([
        WashTableRow(
            row_id="r1", wash_table_id="wt-1", rd_cutpoint=1.35, cumulative_yield_fraction=0.50,
            product_quality_vector={"Ash_ADB": 8.0, "CV_ARB": 28.0},
            reject_quality_vector={"Ash_ADB": 40.0, "CV_ARB": 10.0},
        ),
        WashTableRow(
            row_id="r2", wash_table_id="wt-1", rd_cutpoint=1.50, cumulative_yield_fraction=0.75,
            product_quality_vector={"Ash_ADB": 12.0, "CV_ARB": 25.0},
            reject_quality_vector={"Ash_ADB": 50.0, "CV_ARB": 8.0},
        ),
        WashTableRow(
            row_id="r3", wash_table_id="wt-1", rd_cutpoint=1.70, cumulative_yield_fraction=0.90,
            product_quality_vector={"Ash_ADB": 18.0, "CV_ARB": 21.0},
            reject_quality_vector={"Ash_ADB": 60.0, "CV_ARB": 6.0},
        ),
    ])
    db.commit()

    ws = WashPlantService(db)
    # "Target" bug fix: closest to Ash 12.0 MUST pick RD 1.50 (NOT first RD 1.35!)
    t_res = ws.select_cutpoint_target_quality("wt-1", "Ash_ADB", 12.0, "Target", 1000.0)
    assert t_res.feasible is True
    assert t_res.cutpoint_rd == pytest.approx(1.50, abs=0.02)

    # Infeasible Max Ash 5.0 MUST return feasible=False with violation
    inf_res = ws.select_cutpoint_target_quality("wt-1", "Ash_ADB", 5.0, "Max", 1000.0)
    assert inf_res.feasible is False
    assert inf_res.violations
    assert inf_res.rationale.startswith("INFEASIBLE:")

    # Tromp mass balance conservation when yield_adjustment != 1.0
    yf, pq, rq = ws.evaluate_tromp_cutpoint(wt, rd_cutpoint=1.50, ep=0.04, yield_adjustment=0.90)
    _, _, rq_base = ws.evaluate_tromp_cutpoint(wt, rd_cutpoint=1.50, ep=0.04, yield_adjustment=1.0)
    yf_base, pq_base, _ = ws.evaluate_tromp_cutpoint(wt, rd_cutpoint=1.50, ep=0.04, yield_adjustment=1.0)
    feed_ash_base = yf_base * pq_base["Ash_ADB"] + (1.0 - yf_base) * rq_base["Ash_ADB"]
    feed_ash_adj = yf * pq["Ash_ADB"] + (1.0 - yf) * rq["Ash_ADB"]
    assert feed_ash_adj == pytest.approx(feed_ash_base, abs=0.05)

    # CHPP circuit synthetic fallback disclosure + exact analyte balance
    circ = simulate_chpp_circuit(feed_tonnes=1000.0, feed_ash=24.0, feed_cv=21.5, wash_rows=None)
    assert circ["is_synthetic_fallback"] is True
    assert "model_warning" in circ
    assert circ["analyte_mass_balance"]["ash_mass_residual_t"] < 1e-3
    assert circ["analyte_mass_balance"]["energy_residual_gj"] < 1e-3


# ---------------------------------------------------------------------------
# O-11: Stockpile & StagedStockpile integrity
# ---------------------------------------------------------------------------
def test_o11_stockpile_and_staged_stockpile_integrity(db_session):
    db, _ = db_session
    periods = _seed_site_cal_periods(db, "sp-site", n_periods=3)
    db.add(MaterialType(material_type_id="sp-coal", site_id="sp-site", name="ROM", category="Coal"))
    db.add(FlowNetwork(network_id="sp-net", site_id="sp-site", name="SP Net", is_active=True))
    db.add(FlowNode(node_id="sp-1", network_id="sp-net", name="ROM SP", node_type="Stockpile"))
    db.add(StockpileConfig(config_id="spc-1", node_id="sp-1", inventory_method="ParcelTracked", max_capacity_tonnes=5000.0))
    db.add(ScheduleVersion(version_id="sp-ver", site_id="sp-site", name="V1", status="Draft"))
    db.commit()

    ss = StockpileService(db)
    ok, _, _ = ss.dump_material("sp-1", 1000.0, {"Ash_ADB": 12.0}, material_type_id="sp-coal")
    assert ok is True
    # Over-reclaim MUST raise ValueError (no clamping!)
    with pytest.raises(ValueError, match="Over-reclaim rejected"):
        ss.reclaim_material("sp-1", 1500.0, reclaim_method="FIFO")
    # Negative closing balance MUST raise ValueError
    with pytest.raises(ValueError, match="negative"):
        ss.create_balance_record("sp-ver", periods[0].period_id, "sp-1", 100.0, 0.0, 200.0, {})
    # Reclaim exact 1000t preserves depleted Parcel row (never deleted!)
    rec = ss.reclaim_material("sp-1", 1000.0, reclaim_method="FIFO")
    assert rec.reclaimed_tonnes == pytest.approx(1000.0)
    assert rec.remaining_tonnes == pytest.approx(0.0)
    parcels = db.query(Parcel).filter_by(site_id="sp-site").all()
    assert len(parcels) == 1
    assert parcels[0].status == "Depleted"
    assert parcels[0].quantity_tonnes == 0.0

    # Chronological balance history ordering (p_z_first -> p_m_second -> p_a_third)
    ss.create_balance_record("sp-ver", periods[2].period_id, "sp-1", 0.0, 300.0, 0.0, {})
    ss.create_balance_record("sp-ver", periods[0].period_id, "sp-1", 0.0, 100.0, 0.0, {})
    ss.create_balance_record("sp-ver", periods[1].period_id, "sp-1", 100.0, 200.0, 0.0, {})
    db.commit()
    hist = ss.get_balance_history("sp-ver", "sp-1")
    assert [h.period_id for h in hist] == [periods[0].period_id, periods[1].period_id, periods[2].period_id]

    # StagedStockpile: reject overflow & mark BuildSpec Complete when target reached
    db.add(FlowNode(node_id="st-node", network_id="sp-net", name="Product Yard", node_type="StagedStockpile"))
    db.add(StagedStockpileConfig(config_id="st-cfg", node_id="st-node", number_of_piles=2, default_pile_capacity_tonnes=500.0))
    db.add(BuildSpec(
        spec_id="bs-1", staged_config_id="st-cfg", build_name="Build 1", sequence=1,
        target_tonnes=400.0, max_capacity_tonnes=500.0, status="Active",
    ))
    db.add(StagedPileState(
        state_id="ps-0", staged_config_id="st-cfg", pile_index=0, state="Building",
        current_build_spec_id="bs-1", current_tonnes=0.0, current_quality_vector={},
    ))
    db.commit()

    stg = StagedStockpileService(db)
    ov = stg.accept_material("st-node", 600.0, {"Ash_ADB": 11.0})
    assert ov.accepted is False
    assert "capacity" in ov.reason.lower()
    acc = stg.accept_material("st-node", 400.0, {"Ash_ADB": 11.0})
    assert acc.accepted is True
    assert db.query(BuildSpec).filter_by(spec_id="bs-1").first().status == "Complete"
    with pytest.raises(ValueError, match="Over-reclaim rejected"):
        stg.reclaim_material("st-node", 500.0)
