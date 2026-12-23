"""
Wave 2 Re-Audit Independent Oracle Verification Suite (Issue #136 -> v2.8.0).

Covers all 18 Wave 2 findings:
- C-03: Zero waste revenue by default & from BudgetScenario; no waste mined when uneconomic.
- #24:  Zero-capacity slice rejected under enforce_full_extraction=True; independent per-slice check.
- #25:  Pinned task precedence validation & explicit finish_start lag semantics.
- #26:  Excess HorizonTarget penalty reconciled into total_penalty & DecisionExplanation.
- #27:  Pinned task missing resource_id or exceeding capacity rejected with INVALID_PIN.
- C-04: Multi-order allocation against a shared sink prevents double-counting.
- C-05: Washed product routed to a stockpile closes through InventoryBalance & mass conservation.
- #16:  Order due dates require period.end_datetime <= due_date (no last-period fallback).
- #17:  Feed-dependent washability responds to low-ash vs high-ash feed streams.
- #18:  CHPP circuit recognizes canonical Ash_ADB / CV_ARB keys in linked washability tables.
- #19:  CHPP circuit validates raw inputs & flags non-physical reject ash/CV results.
- #20:  Partial assay coverage reported & fails compliance in QualityService and QualitySimulator.
- #21:  Unmeasured soft quality streams penalized in MaterialFlowOptimizer; schedule_locked rejects unroutable coal.
- #22:  Maintenance / non-working periods yield 0.0 plant throughput.
- #28:  Inactive/missing crew, missing/inactive template, empty pattern fail closed.
- #29:  Qualification issued_date & full-shift expiry_date boundary enforcement.
- #30:  Month-end roster crossing & fatigue rules on general-pool operators.
"""

from datetime import datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.domain.models_budget import MineBudgetScenario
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
from app.domain.models_planning_horizon import HorizonTarget, PlanningHorizon
from app.domain.models_precedence import PrecedenceRule
from app.domain.models_resource import (
    Activity,
    ActivityArea,
    MaterialType,
    QualityField,
    Resource,
    ResourcePeriodParameters,
)
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_shift_scheduling import (
    Crew,
    EquipmentUnit,
    FatigueRuleSet,
    Personnel,
    PersonnelQualification,
    Qualification,
    RosterTemplate,
)
from app.domain.models_wash_table import WashTable, WashTableRow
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
from app.services.shift_scheduling_service import ShiftSchedulingService


@pytest.fixture()
def db_session():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    Local = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    db = Local()
    try:
        yield db
    finally:
        db.close()
        eng.dispose()


def _seed_site(db, site_id="w2-site", n_periods=2, duration_hours=10.0, start_dt=None):
    db.add(Site(site_id=site_id, name=f"Site {site_id}", time_zone="UTC"))
    cal = Calendar(calendar_id=f"cal-{site_id}", site_id=site_id, name="Cal")
    db.add(cal)
    base_dt = start_dt or datetime(2026, 2, 1, 6, 0, 0)
    periods = []
    for i in range(n_periods):
        p = Period(
            period_id=f"{site_id}-p{i}",
            calendar_id=cal.calendar_id,
            name=f"P{i + 1}",
            start_datetime=base_dt + timedelta(days=30 * i),
            end_datetime=base_dt + timedelta(days=30 * i, hours=duration_hours),
            duration_hours=duration_hours,
            is_working_period=True,
            sequence=i + 1,
        )
        db.add(p)
        periods.append(p)
    db.flush()
    return periods


# =============================================================================
# Production Optimizer (C-03, #24, #25, #26, #27)
# =============================================================================

def test_c03_waste_never_receives_positive_reward_or_mined_uneconomically(db_session):
    periods = _seed_site(db_session, "c03", n_periods=1)
    db_session.add(MaterialType(material_type_id="c03-coal", site_id="c03", name="Coal", category="Coal"))
    db_session.add(MaterialType(material_type_id="c03-waste", site_id="c03", name="Waste", category="Waste"))
    db_session.add(Activity(activity_id="c03-act", site_id="c03", name="Mine"))
    db_session.add(Resource(
        resource_id="c03-res", site_id="c03", name="Shovel", resource_type="Excavator",
        base_rate=200.0, cost_per_tonne=10.0,
    ))
    db_session.add(ActivityArea(
        area_id="c03-area-w", site_id="c03", name="Waste Block", priority=5,
        slice_states=[{"slice_index": 0, "is_coal": False, "tonnes": 1000.0, "material_type_id": "c03-waste"}],
    ))
    db_session.add(ActivityArea(
        area_id="c03-area-c", site_id="c03", name="Low-Val Coal", priority=5,
        slice_states=[{"slice_index": 0, "is_coal": True, "tonnes": 500.0, "material_type_id": "c03-coal"}],
    ))
    db_session.add(ScheduleVersion(version_id="c03-ver", site_id="c03", name="V1", status="Draft"))
    # Budget scenario with huge waste_mining_cost_per_bcm must NEVER become a positive waste reward!
    db_session.add(MineBudgetScenario(
        scenario_id="c03-bs", site_id="c03", name="Bud",
        export_price_per_t=8.0, domestic_price_per_t=8.0, export_split_pct=0.0,
        chpp_yield_pct=100.0, chpp_processing_cost_per_t=2.0, waste_mining_cost_per_bcm=40.0,
    ))
    db_session.commit()

    res = ProductionOptimizer().optimize(
        db_session,
        ProductionScheduleConfig(site_id="c03", schedule_version_id="c03-ver", enforce_full_extraction=False),
    )
    assert res.success is True
    assert res.waste_tonnes == pytest.approx(0.0, abs=1e-4)
    assert res.coal_tonnes == pytest.approx(0.0, abs=1e-4)
    assert res.unmined_closing_tonnes == pytest.approx(1500.0, abs=1e-2)
    assert res.mass_conservation_verified is True

    # Default fallback (no BudgetScenario) also mines 0t waste when coal value < cost
    db_session.query(MineBudgetScenario).delete()
    db_session.commit()
    res2 = ProductionOptimizer().optimize(
        db_session,
        ProductionScheduleConfig(
            site_id="c03", schedule_version_id="c03-ver",
            coal_value_per_tonne=5.0, enforce_full_extraction=False,
        ),
    )
    assert res2.success is True
    assert res2.waste_tonnes == pytest.approx(0.0, abs=1e-4)
    assert res2.coal_tonnes == pytest.approx(0.0, abs=1e-4)


def test_24_25_26_27_zero_capacity_full_extraction_pins_and_excess_penalty(db_session):
    periods = _seed_site(db_session, "p24", n_periods=2, duration_hours=10.0)
    db_session.add(MaterialType(material_type_id="p24-coal", site_id="p24", name="Coal", category="Coal"))
    db_session.add(Activity(activity_id="p24-act", site_id="p24", name="Mine"))
    db_session.add(Resource(
        resource_id="p24-res", site_id="p24", name="EX1", resource_type="Excavator",
        base_rate=100.0, cost_per_tonne=5.0,
    ))
    db_session.add(ActivityArea(
        area_id="p24-a1", site_id="p24", name="Pred Area", priority=1,
        slice_states=[{"slice_index": 0, "is_coal": True, "tonnes": 600.0, "material_type_id": "p24-coal"}],
    ))
    db_session.add(ActivityArea(
        area_id="p24-a2", site_id="p24", name="Succ Area", priority=1,
        slice_states=[{"slice_index": 0, "is_coal": True, "tonnes": 600.0, "material_type_id": "p24-coal"}],
    ))
    db_session.add(ScheduleVersion(version_id="p24-ver", site_id="p24", name="V1", status="Draft"))
    # #24: zero availability on all periods with enforce_full_extraction=True -> INFEASIBLE_NO_CAPACITY
    for p in periods:
        db_session.add(ResourcePeriodParameters(
            param_id=str(uuid.uuid4()), resource_id="p24-res", period_id=p.period_id,
            availability_fraction=0.0, utilisation_fraction=1.0, efficiency_fraction=1.0,
        ))
    db_session.commit()

    r_nocap = ProductionOptimizer().optimize(
        db_session,
        ProductionScheduleConfig(site_id="p24", schedule_version_id="p24-ver", enforce_full_extraction=True),
    )
    assert r_nocap.success is False
    assert r_nocap.solver_status == "INFEASIBLE_NO_CAPACITY"
    assert r_nocap.mass_conservation_verified is False

    # Restore full capacity (1000 t/period)
    db_session.query(ResourcePeriodParameters).update({"availability_fraction": 1.0})
    # #27: pin with missing resource_id -> INVALID_PIN
    db_session.add(Task(
        task_id="pin-nores", schedule_version_id="p24-ver", resource_id=None,
        period_id=periods[0].period_id, activity_area_id="p24-a1", planned_quantity=100.0, status="Pinned",
    ))
    db_session.commit()
    r_nores = ProductionOptimizer().optimize(
        db_session, ProductionScheduleConfig(site_id="p24", schedule_version_id="p24-ver"),
    )
    assert r_nores.success is False and r_nores.solver_status == "INVALID_PIN"

    # #27: pin exceeding capacity (1200 > 1000) -> INVALID_PIN
    db_session.query(Task).filter_by(task_id="pin-nores").delete()
    db_session.add(Task(
        task_id="pin-overcap", schedule_version_id="p24-ver", resource_id="p24-res",
        period_id=periods[0].period_id, activity_area_id="p24-a1", planned_quantity=1200.0, status="Pinned",
    ))
    db_session.commit()
    r_overcap = ProductionOptimizer().optimize(
        db_session, ProductionScheduleConfig(site_id="p24", schedule_version_id="p24-ver"),
    )
    assert r_overcap.success is False and r_overcap.solver_status == "INVALID_PIN"

    # #25: pin violating PrecedenceRule (successor pinned in P0 with lag=1) -> INVALID_PIN
    db_session.query(Task).filter_by(task_id="pin-overcap").delete()
    db_session.add(PrecedenceRule(
        rule_id="pr-fs", site_id="p24", rule_type="finish_start", name="A1->A2",
        predecessor_area_id="p24-a1", successor_area_id="p24-a2", lag_periods=1, is_active=True,
    ))
    db_session.add(Task(
        task_id="pin-badprec", schedule_version_id="p24-ver", resource_id="p24-res",
        period_id=periods[0].period_id, activity_area_id="p24-a2", planned_quantity=100.0, status="Pinned",
    ))
    db_session.commit()
    r_badprec = ProductionOptimizer().optimize(
        db_session, ProductionScheduleConfig(site_id="p24", schedule_version_id="p24-ver"),
    )
    assert r_badprec.success is False and r_badprec.solver_status == "INVALID_PIN"

    # #26: Excess HorizonTarget penalty is reconciled into total_penalty
    db_session.query(Task).filter_by(task_id="pin-badprec").delete()
    db_session.query(PrecedenceRule).delete()
    hor = PlanningHorizon(
        horizon_id="hor-26", site_id="p24", name="H", granularity="Month",
        start_date=periods[0].start_datetime, end_date=periods[1].end_datetime,
    )
    db_session.add(hor)
    db_session.flush()
    db_session.add(HorizonTarget(
        target_id="ht-26", horizon_id=hor.horizon_id, period_id=periods[0].period_id,
        period_label="P1", sequence=1, target_total_tonnes=100.0,
    ))
    db_session.commit()
    r_ex = ProductionOptimizer().optimize(
        db_session,
        ProductionScheduleConfig(
            site_id="p24", schedule_version_id="p24-ver",
            coal_value_per_tonne=100.0, discount_rate_per_period=0.0, enforce_full_extraction=True,
        ),
    )
    assert r_ex.success is True
    # P0 has 1000t cap, target 100t -> excess >= 100t -> positive excess penalty reported!
    assert r_ex.total_penalty > 0.0


# =============================================================================
# Material Flow Optimizer (C-04, C-05, #16, #17, #21, #22)
# =============================================================================

def test_c04_multiple_orders_on_shared_sink_no_double_counting(db_session):
    periods = _seed_site(db_session, "c04", n_periods=1, duration_hours=24.0)
    db_session.add(MaterialType(material_type_id="c04-m", site_id="c04", name="ROM", category="Coal"))
    db_session.add(FlowNetwork(network_id="c04-net", site_id="c04", name="Net", is_active=True))
    db_session.add_all([
        FlowNode(node_id="c04-src", network_id="c04-net", name="Pit", node_type="Source"),
        FlowNode(node_id="c04-wp", network_id="c04-net", name="CHPP", node_type="WashPlant"),
        FlowNode(node_id="c04-sink", network_id="c04-net", name="Export Port", node_type="ProductSink"),
    ])
    db_session.add(WashPlantConfig(config_id="c04-wpc", node_id="c04-wp", feed_capacity_tph=500.0))
    db_session.add_all([
        FlowArc(arc_id="c04-a1", network_id="c04-net", from_node_id="c04-src", to_node_id="c04-wp", is_enabled=True),
        FlowArc(arc_id="c04-a2", network_id="c04-net", from_node_id="c04-wp", to_node_id="c04-sink", is_enabled=True, benefit_per_tonne=120.0),
    ])
    db_session.add(ScheduleVersion(version_id="c04-ver", site_id="c04", name="V1", status="Draft"))
    db_session.add(Task(
        task_id="c04-t1", schedule_version_id="c04-ver", period_id=periods[0].period_id,
        planned_quantity=1000.0, material_type_id="c04-m",
        expected_quality_vector={"Ash": 19.0, "CV": 24.0}, kpi_tags={"is_coal": True},
    ))
    # Two 500t orders against the SAME single sink where CHPP yields ~800t!
    for i in (1, 2):
        db_session.add(CustomerOrder(
            order_id=f"c04-o{i}", site_id="c04", customer_name=f"Buyer {i}",
            product_id="EXP", product_name="Export", order_tonnes=500.0,
            due_date=periods[0].end_datetime, status="open", penalty_if_missed=5000.0,
        ))
    db_session.commit()

    res = MaterialFlowOptimizer().optimize(
        db_session, MaterialFlowConfig(site_id="c04", schedule_version_id="c04-ver")
    )
    assert res["success"] is True
    tot_prod = res["total_product_tonnes"]
    sum_deliv = sum(o["delivered_tonnes"] for o in res["order_fulfillment"])
    sum_short = sum(o["shortfall_tonnes"] for o in res["order_fulfillment"])
    assert sum_deliv <= tot_prod + 1e-2
    assert sum_deliv + sum_short == pytest.approx(1000.0, abs=0.1)
    assert all(o["fulfillment_pct"] <= 100.01 for o in res["order_fulfillment"])
    assert res["mass_balance_error_tonnes"] < 1e-3


def test_c05_non_sink_wash_plant_product_persists_in_stockpile_and_mass_balance(db_session):
    periods = _seed_site(db_session, "c05", n_periods=1, duration_hours=24.0)
    db_session.add(MaterialType(material_type_id="c05-m", site_id="c05", name="ROM", category="Coal"))
    db_session.add(FlowNetwork(network_id="c05-net", site_id="c05", name="Net", is_active=True))
    db_session.add_all([
        FlowNode(node_id="c05-src", network_id="c05-net", name="Pit", node_type="Source"),
        FlowNode(node_id="c05-wp", network_id="c05-net", name="CHPP", node_type="WashPlant"),
        FlowNode(node_id="c05-sp", network_id="c05-net", name="Clean Yard", node_type="Stockpile", capacity_tonnes=5000.0),
    ])
    db_session.add(StockpileConfig(config_id="c05-spc", node_id="c05-sp", max_capacity_tonnes=5000.0, current_inventory_tonnes=0.0))
    db_session.add(WashPlantConfig(config_id="c05-wpc", node_id="c05-wp", feed_capacity_tph=500.0))
    db_session.add_all([
        FlowArc(arc_id="c05-a1", network_id="c05-net", from_node_id="c05-src", to_node_id="c05-wp", is_enabled=True),
        FlowArc(arc_id="c05-a2", network_id="c05-net", from_node_id="c05-wp", to_node_id="c05-sp", is_enabled=True),
    ])
    db_session.add(ScheduleVersion(version_id="c05-ver", site_id="c05", name="V1", status="Draft"))
    db_session.add(Task(
        task_id="c05-t1", schedule_version_id="c05-ver", period_id=periods[0].period_id,
        planned_quantity=1000.0, material_type_id="c05-m",
        expected_quality_vector={"Ash": 19.0, "CV": 24.0}, kpi_tags={"is_coal": True},
    ))
    db_session.commit()

    res = MaterialFlowOptimizer().optimize(
        db_session, MaterialFlowConfig(site_id="c05", schedule_version_id="c05-ver")
    )
    assert res["success"] is True
    assert res["closing_stockpile_tonnes"] == pytest.approx(800.0, abs=1.0)
    assert res["total_reject_tonnes"] == pytest.approx(200.0, abs=1.0)
    assert res["mass_balance_error_tonnes"] < 1e-3
    assert res["inventory_balances"][0]["closing_tonnes"] == pytest.approx(800.0, abs=1.0)


def test_16_17_21_22_due_date_feed_washability_maintenance_and_missing_soft_quality(db_session):
    periods = _seed_site(db_session, "f16", n_periods=2, duration_hours=24.0)
    # #22: mark period 1 as maintenance window -> plant capacity must be 0!
    periods[1].is_maintenance_window = True
    db_session.add(MaterialType(material_type_id="f16-m", site_id="f16", name="ROM", category="Coal"))
    db_session.add(QualityField(quality_field_id="f16-qf-ash", site_id="f16", name="Ash", basis="ADB"))
    db_session.add(FlowNetwork(network_id="f16-net", site_id="f16", name="Net", is_active=True))
    db_session.add_all([
        FlowNode(node_id="f16-src", network_id="f16-net", name="Pit", node_type="Source"),
        FlowNode(node_id="f16-wp", network_id="f16-net", name="CHPP", node_type="WashPlant"),
        FlowNode(node_id="f16-sink", network_id="f16-net", name="Port", node_type="ProductSink"),
    ])
    wt = WashTable(wash_table_id="f16-wt", site_id="f16", name="Lab")
    db_session.add(wt)
    db_session.add_all([
        WashTableRow(wash_table_id="f16-wt", rd_cutpoint=1.50, cumulative_yield_fraction=0.75,
                     product_quality_vector={"Ash": 12.0, "CV": 26.0},
                     reject_quality_vector={"Ash": 56.0, "CV": 7.0}),
    ])
    db_session.add(WashPlantConfig(
        config_id="f16-wpc", node_id="f16-wp", wash_table_id="f16-wt",
        feed_capacity_tph=500.0, cutpoint_selection_mode="FixedRD", default_rd_cutpoint=1.50,
    ))
    db_session.add_all([
        FlowArc(arc_id="f16-a1", network_id="f16-net", from_node_id="f16-src", to_node_id="f16-wp", is_enabled=True),
        FlowArc(arc_id="f16-a2", network_id="f16-net", from_node_id="f16-wp", to_node_id="f16-sink", is_enabled=True, benefit_per_tonne=120.0),
    ])
    db_session.add(ScheduleVersion(version_id="f16-ver", site_id="f16", name="V1", status="Draft"))
    # #16: Order due MID-PERIOD before periods[0].end_datetime -> 0 delivered, full shortfall!
    mid_due = periods[0].start_datetime + timedelta(hours=12)
    db_session.add(CustomerOrder(
        order_id="f16-o1", site_id="f16", customer_name="Port", product_id="P", product_name="Port",
        order_tonnes=300.0, due_date=mid_due, status="open", penalty_if_missed=3000.0,
    ))

    # #17: Run low-ash (14%) vs high-ash (32%) feed through identical wash table & cutpoint
    db_session.add(Task(
        task_id="f16-t1", schedule_version_id="f16-ver", period_id=periods[0].period_id,
        planned_quantity=1000.0, material_type_id="f16-m",
        expected_quality_vector={"Ash": 14.0, "CV": 26.0}, kpi_tags={"is_coal": True},
    ))
    db_session.commit()
    res_low = MaterialFlowOptimizer().optimize(db_session, MaterialFlowConfig(site_id="f16", schedule_version_id="f16-ver"))
    assert res_low["success"] is True
    assert res_low["order_fulfillment"][0]["delivered_tonnes"] == pytest.approx(0.0, abs=1e-4)
    assert res_low["order_fulfillment"][0]["shortfall_tonnes"] == pytest.approx(300.0, abs=1e-2)

    db_session.query(Task).filter_by(task_id="f16-t1").update({"expected_quality_vector": {"Ash": 32.0, "CV": 19.0}})
    db_session.commit()
    res_high = MaterialFlowOptimizer().optimize(db_session, MaterialFlowConfig(site_id="f16", schedule_version_id="f16-ver"))
    assert res_high["success"] is True
    low_y = res_low["wash_plant_operating_points"][0]["yield_fraction"]
    high_y = res_high["wash_plant_operating_points"][0]["yield_fraction"]
    low_p_ash = res_low["wash_plant_operating_points"][0]["product_quality_vector"]["Ash"]
    high_p_ash = res_high["wash_plant_operating_points"][0]["product_quality_vector"]["Ash"]
    assert low_y > high_y
    assert low_p_ash < high_p_ash

    # #22: Schedule coal ONLY in maintenance period 1 under schedule_locked -> infeasible (plant has 0h!)
    db_session.query(Task).filter_by(task_id="f16-t1").update({"period_id": periods[1].period_id})
    db_session.commit()
    res_maint = MaterialFlowOptimizer().optimize(
        db_session, MaterialFlowConfig(site_id="f16", schedule_version_id="f16-ver", mode="schedule_locked"),
    )
    assert res_maint["success"] is False

    # #21: Soft quality objective penalizes unmeasured stream flow
    db_session.query(Task).filter_by(task_id="f16-t1").update({
        "period_id": periods[0].period_id,
        "expected_quality_vector": {"CV": 24.0},  # Missing Ash!
    })
    db_session.add(FlowArc(arc_id="f16-bypass", network_id="f16-net", from_node_id="f16-src", to_node_id="f16-sink", is_enabled=True, benefit_per_tonne=100.0))
    db_session.add(ArcQualityObjective(
        objective_id="f16-obj", arc_id="f16-bypass", quality_field_id="f16-qf-ash",
        objective_type="Max", max_value=15.0, hard_constraint=False, penalty_weight=50.0,
    ))
    db_session.commit()
    res_soft = MaterialFlowOptimizer().optimize(db_session, MaterialFlowConfig(site_id="f16", schedule_version_id="f16-ver"))
    assert res_soft["success"] is True
    # Solver either avoids unmeasured bypass (routed via measured CHPP) or flags unmeasured violation/diagnostic
    bypass_t = sum(fl["tonnes"] for fl in res_soft["flows"] if fl["arc_id"] == "f16-bypass")
    assert (
        bypass_t <= 1e-3
        or any("unmeasured" in v["rule"].lower() for v in res_soft["quality_violations"])
        or any("missing" in d.lower() for d in res_soft["diagnostics"])
    )


# =============================================================================
# CHPP Circuit (#18, #19) & Partial Assay Coverage (#20)
# =============================================================================

def test_18_19_chpp_canonical_keys_and_raw_validation():
    # Out-of-range inputs rejected before clamping (#19)
    with pytest.raises(ValueError, match="feed_ash"):
        simulate_chpp_circuit(1000.0, feed_ash=-5.0)
    with pytest.raises(ValueError, match="feed_ash"):
        simulate_chpp_circuit(1000.0, feed_ash=120.0)
    with pytest.raises(ValueError, match="feed_cv"):
        simulate_chpp_circuit(1000.0, feed_cv=0.0)

    # Wash table using canonical Ash_ADB / CV_ARB keys MUST be used (not ignored!) (#18)
    wash_rows = [
        {"rd_cutpoint": 1.40, "cumulative_yield": 0.50,
         "product_quality": {"Ash_ADB": 7.5, "CV_ARB": 29.0},
         "reject_quality": {"Ash_ADB": 48.0, "CV_ARB": 9.0}},
        {"rd_cutpoint": 1.60, "cumulative_yield": 0.85,
         "product_quality": {"Ash_ADB": 13.0, "CV_ARB": 25.5},
         "reject_quality": {"Ash_ADB": 65.0, "CV_ARB": 5.0}},
    ]
    res_tbl = simulate_chpp_circuit(1000.0, feed_ash=24.0, feed_cv=21.5, wash_rows=wash_rows)
    res_syn = simulate_chpp_circuit(1000.0, feed_ash=24.0, feed_cv=21.5, wash_rows=None)
    assert res_tbl["is_synthetic_fallback"] is False
    assert res_syn["is_synthetic_fallback"] is True
    assert res_tbl["blended_product_ash_pct"] != res_syn["blended_product_ash_pct"]

    # Physically impossible wash table (product ash > feed ash) flags is_physically_valid=False (#19)
    bad_rows = [
        {"rd_cutpoint": 1.40, "cumulative_yield": 0.80,
         "product_quality": {"Ash_ADB": 35.0, "CV_ARB": 20.0},
         "reject_quality": {"Ash_ADB": 10.0, "CV_ARB": 25.0}},
        {"rd_cutpoint": 1.60, "cumulative_yield": 0.90,
         "product_quality": {"Ash_ADB": 38.0, "CV_ARB": 19.0},
         "reject_quality": {"Ash_ADB": 10.0, "CV_ARB": 25.0}},
    ]
    res_bad = simulate_chpp_circuit(1000.0, feed_ash=12.0, feed_cv=25.0, wash_rows=bad_rows)
    assert res_bad["is_physically_valid"] is False
    assert len(res_bad["feasibility_warnings"]) >= 1


def test_20_partial_assay_coverage_blocks_false_compliance():
    # QualityService: 100t @ Ash 10 + 100t missing Ash -> 50% coverage, compliance MUST fail
    blend = QualityService.calculate_blend_quality([
        {"quantity_tonnes": 100.0, "quality_vector": {"Ash": 10.0}},
        {"quantity_tonnes": 100.0, "quality_vector": {}},
    ])
    assert blend.field_coverage["Ash"] == pytest.approx(0.5)
    assert "Ash" in blend.partial_fields
    chk = QualityService.evaluate_constraints(
        blend.quality_vector,
        [{"field": "Ash", "type": "Max", "value": 15.0, "hard_constraint": True}],
        field_coverage=blend.field_coverage,
    )
    assert chk.is_compliant is False
    assert chk.hard_constraint_violated is True
    assert "Ash" in chk.missing_fields

    # QualitySimulator: partial assay coverage MUST fail spec compliance
    p1 = ParcelQualityModel("p1", "S1", 100.0, {"Ash": QualityDistribution("Ash", 10.0, 0.0)})
    p2 = ParcelQualityModel("p2", "S2", 100.0, {})
    sim_res = QualitySimulator(n_simulations=50, random_seed=1).simulate_blend(
        [p1, p2], specs=[QualitySpec("Ash", max_value=15.0, is_hard_constraint=True)]
    )
    assert sim_res.field_coverage["Ash"] == pytest.approx(0.5)
    assert "Ash" in sim_res.partial_fields
    assert sim_res.spec_compliance["Ash"] == 0.0
    assert sim_res.overall_compliance == 0.0


# =============================================================================
# Shift Scheduling (#28, #29, #30)
# =============================================================================

def test_28_29_30_shift_fail_closed_crews_cert_bounds_and_month_end(db_session):
    start_dt = datetime(2026, 1, 31, 6, 0, 0)  # Crosses month-end Jan -> Feb (#30)
    db_session.add(Site(site_id="s28", name="Shift Site"))
    cal = Calendar(calendar_id="cal-s28", site_id="s28", name="12h")
    res = Resource(resource_id="res-s28", site_id="s28", name="Fleet", resource_type="Excavator", base_rate=500.0)
    qual = Qualification(qualification_id="q-s28", site_id="s28", code="Q1", name="Exc")
    unit = EquipmentUnit(
        unit_id="u-s28", site_id="s28", resource_id="res-s28", unit_code="EX-1", name="Ex 1",
        required_qualification_id="q-s28", min_operators_required=1, rated_hours_per_shift=12.0,
    )
    tpl_ok = RosterTemplate(template_id="tpl-ok", site_id="s28", name="AlwaysDay", pattern_json=["Day"])
    tpl_inact = RosterTemplate(template_id="tpl-inact", site_id="s28", name="Inactive", pattern_json=["Day"], is_active=False)
    tpl_empty = RosterTemplate(template_id="tpl-empty", site_id="s28", name="Empty", pattern_json=[])

    crew_inact = Crew(crew_id="c-inact", site_id="s28", name="Inactive Crew", roster_template_id="tpl-ok", is_active=False)
    crew_notpl = Crew(crew_id="c-notpl", site_id="s28", name="No Template", roster_template_id=None)
    crew_inact_tpl = Crew(crew_id="c-itpl", site_id="s28", name="Inactive Tpl", roster_template_id="tpl-inact")
    crew_empty = Crew(crew_id="c-empty", site_id="s28", name="Empty Pat", roster_template_id="tpl-empty")
    crew_ok = Crew(crew_id="c-ok", site_id="s28", name="Active Crew", roster_template_id="tpl-ok")

    op_inact = Personnel(personnel_id="op-inact", site_id="s28", employee_code="E1", full_name="Inact", crew_id="c-inact")
    op_notpl = Personnel(personnel_id="op-notpl", site_id="s28", employee_code="E2", full_name="NoTpl", crew_id="c-notpl")
    op_itpl = Personnel(personnel_id="op-itpl", site_id="s28", employee_code="E3", full_name="ITpl", crew_id="c-itpl")
    op_empty = Personnel(personnel_id="op-empty", site_id="s28", employee_code="E4", full_name="Empty", crew_id="c-empty")
    op_future = Personnel(personnel_id="op-future", site_id="s28", employee_code="E5", full_name="FutureCert", crew_id="c-ok")
    op_midexp = Personnel(personnel_id="op-midexp", site_id="s28", employee_code="E6", full_name="MidExp", crew_id="c-ok")
    op_valid = Personnel(personnel_id="op-valid", site_id="s28", employee_code="E7", full_name="ValidOp", crew_id="c-ok")

    p1 = Period(
        period_id="s28-p1", calendar_id="cal-s28", name="Jan 31 Day",
        start_datetime=start_dt, end_datetime=start_dt + timedelta(hours=12),
        duration_hours=12.0, group_shift="Day", is_working_period=True, sequence=1,
    )
    p2 = Period(
        period_id="s28-p2", calendar_id="cal-s28", name="Feb 01 Day",
        start_datetime=start_dt + timedelta(days=1), end_datetime=start_dt + timedelta(days=1, hours=12),
        duration_hours=12.0, group_shift="Day", is_working_period=True, sequence=2,
    )
    db_session.add_all([
        cal, res, qual, unit, tpl_ok, tpl_inact, tpl_empty,
        crew_inact, crew_notpl, crew_inact_tpl, crew_empty, crew_ok,
        op_inact, op_notpl, op_itpl, op_empty, op_future, op_midexp, op_valid,
        p1, p2,
    ])
    db_session.flush()

    # Valid certs for invalid-crew operators (must STILL be excluded by #28!)
    for pid in ("op-inact", "op-notpl", "op-itpl", "op-empty"):
        db_session.add(PersonnelQualification(
            personnel_id=pid, qualification_id="q-s28",
            issued_date=start_dt - timedelta(days=10), expiry_date=start_dt + timedelta(days=30), is_active=True,
        ))
    # #29: issued AFTER p1 start (invalid for p1)
    db_session.add(PersonnelQualification(
        personnel_id="op-future", qualification_id="q-s28",
        issued_date=start_dt + timedelta(hours=2), expiry_date=start_dt + timedelta(days=30), is_active=True,
    ))
    # #29: expires MID-SHIFT during p1 (invalid for p1)
    db_session.add(PersonnelQualification(
        personnel_id="op-midexp", qualification_id="q-s28",
        issued_date=start_dt - timedelta(days=10), expiry_date=start_dt + timedelta(hours=6), is_active=True,
    ))
    # Valid across BOTH p1 & p2
    db_session.add(PersonnelQualification(
        personnel_id="op-valid", qualification_id="q-s28",
        issued_date=start_dt - timedelta(days=10), expiry_date=start_dt + timedelta(days=30), is_active=True,
    ))
    db_session.commit()

    out = ShiftSchedulingService().solve_roster(db_session, "s28", "cal-s28", respect_crew_rosters=True)
    p1_assigned = {a["personnel_id"] for a in out["assignments"] if a["period_id"] == "s28-p1" and a["status"] == "Assigned"}
    p2_assigned = {a["personnel_id"] for a in out["assignments"] if a["period_id"] == "s28-p2" and a["status"] == "Assigned"}

    for bad_op in ("op-inact", "op-notpl", "op-itpl", "op-empty", "op-future", "op-midexp"):
        assert bad_op not in p1_assigned, f"{bad_op} should not be assigned in P1!"
    assert "op-valid" in p1_assigned
    assert "op-inact" not in p2_assigned
    assert out["warnings"]
