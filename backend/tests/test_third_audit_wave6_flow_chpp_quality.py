"""Third Deep Audit — Wave 6 (v2.18.0): Material Flow, CHPP, Quality & Stockpile
(FLOW-01..12, S-5) independent oracle tests.
"""

from datetime import datetime, timedelta
import math
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.domain import (
    ArcQualityObjective,
    BuildSpec,
    Calendar,
    FlowArc,
    FlowNetwork,
    FlowNode,
    FlowResult,
    MaterialType,
    Period,
    QualityField,
    ScheduleVersion,
    Site,
    StagedPileState,
    StagedStockpileConfig,
    StockpileConfig,
    Task,
    WashPlantConfig,
)
from app.services.canonical_quality import lookup_canonical_value, resolve_quality_field_value
from app.services.chpp_circuit_service import adjust_wash_for_feed_quality, simulate_chpp_circuit
from app.services.material_flow_optimizer import MaterialFlowConfig, MaterialFlowOptimizer
from app.services.quality_service import QualityService
from app.services.staged_stockpile_service import StagedStockpileService
from app.services.stockpile_service import StockpileService


@pytest.fixture
def w6_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionLocal()
    db.add(Site(site_id="w6-site", name="Wave 6 Site"))
    db.add(Calendar(calendar_id="w6-cal", site_id="w6-site", name="Cal", is_default=True))
    db.add(Period(
        period_id="w6-p0", calendar_id="w6-cal", name="P0",
        start_datetime=datetime(2026, 2, 1, 6, 0),
        end_datetime=datetime(2026, 2, 1, 18, 0),
        duration_hours=12.0, is_working_period=True, sequence=1,
    ))
    db.add(ScheduleVersion(version_id="w6-sv", site_id="w6-site", name="Draft", status="Draft"))
    db.add(MaterialType(material_type_id="w6-coal", site_id="w6-site", name="Coal", category="Coal"))
    db.add(QualityField(quality_field_id="w6-ash", site_id="w6-site", name="Ash", units="%"))
    db.commit()
    try:
        yield db
    finally:
        db.close()


def test_flow06_07_canonical_basis_and_nan_rejection():
    # FLOW-06: non-finite rejected, conflicting bases rejected, explicit basis never silently cross-pulls
    assert lookup_canonical_value({"Ash": float("nan")}, ("ash",)) is None
    assert lookup_canonical_value({"Ash": float("inf")}, ("ash",)) is None
    val, err = resolve_quality_field_value({"Ash_ADB": 14.0, "Ash_ARB": 12.0}, "Ash")
    assert val is None and err is not None and "conflicting_bases" in err
    val_ok, err_ok = resolve_quality_field_value({"Ash_ADB": 14.0}, "Ash")
    assert val_ok == 14.0 and err_ok is None
    val_mismatch, _ = resolve_quality_field_value({"Ash_ARB": 12.0}, "Ash_ADB")
    assert val_mismatch is None

    # FLOW-07: NaN quality fails compliance (never passes!)
    chk = QualityService.evaluate_constraints(
        {"Ash": float("nan")},
        [{"field": "Ash", "type": "Max", "value": 15.0, "hard_constraint": True}],
    )
    assert chk.is_compliant is False
    assert chk.hard_constraint_violated is True
    assert chk.status == "fail"

    # Blend excludes NaN from measured coverage
    bl = QualityService.calculate_blend_quality([
        {"quantity_tonnes": 100.0, "quality_vector": {"Ash": 10.0}},
        {"quantity_tonnes": 100.0, "quality_vector": {"Ash": float("nan")}},
    ])
    assert bl.field_coverage["Ash"] == pytest.approx(0.5)
    assert "Ash" in bl.partial_fields


def test_flow08_stockpile_zero_capacity_is_not_unlimited(w6_db):
    net = FlowNetwork(network_id="w6-net-sp", site_id="w6-site", name="N", is_active=True)
    node = FlowNode(node_id="w6-sp0", network_id="w6-net-sp", name="ZeroSP", node_type="Stockpile", capacity_tonnes=None)
    cfg = StockpileConfig(config_id="w6-spc0", node_id="w6-sp0", max_capacity_tonnes=0.0, current_inventory_tonnes=0.0)
    w6_db.add_all([net, node, cfg])
    w6_db.commit()

    svc = StockpileService(w6_db)
    can_acc, avail = svc.check_capacity("w6-sp0", 10.0)
    assert can_acc is False
    assert avail == pytest.approx(0.0)
    ok, msg, _ = svc.dump_material("w6-sp0", 10.0, {"Ash": 10.0})
    assert ok is False
    assert "Capacity" in msg


def test_flow02_09_staged_stockpile_coverage_and_period_end(w6_db):
    net = FlowNetwork(network_id="w6-net-st", site_id="w6-site", name="N", is_active=True)
    node = FlowNode(node_id="w6-st1", network_id="w6-net-st", name="Staged", node_type="StagedStockpile")
    sc = StagedStockpileConfig(config_id="w6-sc1", node_id="w6-st1", number_of_piles=2)
    bs_q = BuildSpec(
        spec_id="w6-bs1", staged_config_id="w6-sc1", build_name="SpecQ",
        target_tonnes=300.0, sequence=1, switching_rule="quality_met", status="Active",
        quality_targets=[{"field": "Ash", "type": "Max", "value": 15.0, "hard_constraint": True}],
    )
    pile1 = StagedPileState(
        state_id="w6-ps1", staged_config_id="w6-sc1", pile_index=0, pile_name="P1",
        state="Building", current_tonnes=0.0, current_quality_vector={}, current_build_spec_id="w6-bs1",
    )
    w6_db.add_all([net, node, sc, bs_q, pile1])
    w6_db.commit()

    svc = StagedStockpileService(w6_db)
    # FLOW-02: +100t Ash 10, then +200t unassayed {} -> coverage 33.3% -> CANNOT mark Full!
    r1 = svc.accept_material("w6-st1", 100.0, {"Ash": 10.0}, period_id="w6-p0")
    assert r1.accepted is True
    r2 = svc.accept_material("w6-st1", 200.0, {}, period_id="w6-p0")
    assert r2.accepted is True
    w6_db.refresh(pile1)
    assert pile1.state == "Building"  # MUST NOT transition to Full with 2/3 unassayed!

    # FLOW-09: period_end switches pile even when under target (100t < 300t)
    bs_pe = BuildSpec(
        spec_id="w6-bs2", staged_config_id="w6-sc1", build_name="SpecPE",
        target_tonnes=300.0, sequence=2, switching_rule="period_end",
        planned_end_period_id="w6-p0", status="Active",
    )
    pile2 = StagedPileState(
        state_id="w6-ps2", staged_config_id="w6-sc1", pile_index=1, pile_name="P2",
        state="Building", current_tonnes=0.0, current_quality_vector={}, current_build_spec_id="w6-bs2",
    )
    pile1.state = "Full"
    w6_db.add_all([bs_pe, pile2])
    w6_db.commit()
    r3 = svc.accept_material("w6-st1", 100.0, {"Ash": 10.0}, period_id="w6-p0")
    assert r3.accepted is True
    w6_db.refresh(pile2)
    assert pile2.state == "Full"
    assert "under target" in r3.reason.lower()


def test_flow04_12_chpp_bypass_validation_and_shared_feed_adjustment():
    # FLOW-04: out-of-range bypass overrides rejected
    with pytest.raises(ValueError, match="bypass_ash_pct"):
        simulate_chpp_circuit(
            feed_tonnes=1000.0, feed_ash=24.0, feed_cv=21.5,
            stages=[
                {"stage_name": "BP", "stream_type": "bypass", "feed_fraction": 1.0, "bypass_ash_pct": 150.0, "bypass_cv_mj_kg": 20.0}
            ],
        )
    # FLOW-04: physically inconsistent bypass Ash=5/CV=30 on 24% feed flagged invalid
    bad = simulate_chpp_circuit(
        feed_tonnes=1000.0, feed_ash=24.0, feed_cv=21.5,
        stages=[
            {"stage_name": "BP", "stream_type": "bypass", "feed_fraction": 1.0, "bypass_ash_pct": 5.0, "bypass_cv_mj_kg": 30.0}
        ],
    )
    assert bad["is_physically_valid"] is False

    # FLOW-12: shared helper returns exact deterministic feed-adjusted values
    y_adj, pq_adj, rq_adj = adjust_wash_for_feed_quality(
        0.70, {"Ash": 10.0, "CV": 27.0}, {"Ash": 56.67, "CV": 8.0}, {"Ash": 28.0, "CV": 20.0}, 24.0
    )
    assert y_adj == pytest.approx(0.66)
    assert pq_adj["Ash"] == pytest.approx(10.6)
    assert 0.0 <= rq_adj["Ash"] <= 100.0


def test_flow01_03_10_11_and_s5_optimizer(w6_db):
    net = FlowNetwork(network_id="w6-net", site_id="w6-site", name="N", is_active=True)
    src = FlowNode(node_id="w6-src", network_id="w6-net", name="Pit", node_type="Source")
    wp = FlowNode(node_id="w6-wp", network_id="w6-net", name="CHPP", node_type="WashPlant", capacity_tonnes=None)
    sink = FlowNode(node_id="w6-snk", network_id="w6-net", name="Port", node_type="ProductSink")
    dump = FlowNode(node_id="w6-dmp", network_id="w6-net", name="RejectDump", node_type="Dump")
    a_sw = FlowArc(arc_id="w6-a1", network_id="w6-net", from_node_id="w6-src", to_node_id="w6-wp", is_enabled=True, cost_per_tonne=1.0)
    a_ws = FlowArc(arc_id="w6-a2", network_id="w6-net", from_node_id="w6-wp", to_node_id="w6-snk", is_enabled=True, benefit_per_tonne=100.0)
    a_wd = FlowArc(arc_id="w6-a3", network_id="w6-net", from_node_id="w6-wp", to_node_id="w6-dmp", is_enabled=True)
    w6_db.add_all([net, src, wp, sink, dump, a_sw, a_ws, a_wd])
    w6_db.flush()
    w6_db.add(WashPlantConfig(config_id="w6-wpc", node_id="w6-wp", reject_destination_node_id="w6-dmp", feed_capacity_tph=None))
    # S-5: "false" string tag is waste (should NOT be routed!)
    w6_db.add(Task(
        task_id="w6-t-waste", schedule_version_id="w6-sv", period_id="w6-p0",
        from_node_id="w6-src", material_type_id="w6-coal", planned_quantity=500.0,
        kpi_tags={"is_coal": "false"}, expected_quality_vector={"Ash": 12.0},
    ))
    w6_db.add(Task(
        task_id="w6-t-coal", schedule_version_id="w6-sv", period_id="w6-p0",
        from_node_id="w6-src", material_type_id="w6-coal", planned_quantity=1000.0,
        kpi_tags={"is_coal": True}, expected_quality_vector={},  # unassayed for FLOW-01!
    ))
    w6_db.commit()

    opt = MaterialFlowOptimizer()
    # FLOW-10: missing plant capacity MUST return VALIDATION_ERROR
    res_nocap = opt.optimize(w6_db, MaterialFlowConfig(site_id="w6-site", schedule_version_id="w6-sv"))
    assert res_nocap["success"] is False
    assert res_nocap["solver_status"] == "VALIDATION_ERROR"

    # Give CHPP capacity & add soft Ash rule on product arc -> FLOW-01 unassayed stream penalized!
    w6_db.query(WashPlantConfig).filter(WashPlantConfig.config_id == "w6-wpc").update({"feed_capacity_tph": 500.0})
    w6_db.add(ArcQualityObjective(
        objective_id="w6-obj", arc_id="w6-a2", quality_field_id="w6-ash",
        objective_type="Max", max_value=15.0, penalty_weight=50.0, hard_constraint=False,
    ))
    w6_db.commit()

    res = opt.optimize(w6_db, MaterialFlowConfig(site_id="w6-site", schedule_version_id="w6-sv"))
    assert res["success"] is True
    # S-5: 500t "false" task counted as waste, NOT coal!
    assert res["total_waste_tonnes"] == pytest.approx(500.0)
    assert res["total_mined_coal_tonnes"] == pytest.approx(1000.0)
    # FLOW-03: CHPP reject routed explicitly to dump destination!
    assert res["total_reject_tonnes"] > 0.0
    rej_flows = [f for f in res["flows"] if f.get("stream_type") == "reject" and f["to_node_id"] == "w6-dmp"]
    assert len(rej_flows) >= 1
    assert rej_flows[0]["tonnes"] == pytest.approx(res["total_reject_tonnes"], abs=0.1)
    assert "penalty_breakdown" in res
    assert res["penalty_breakdown"]["total_penalty"] == pytest.approx(res["total_penalty"])

    # FLOW-01 + FLOW-11: direct unassayed ROM stream into soft-constrained sink MUST charge penalty!
    net2 = FlowNetwork(network_id="w6-net2", site_id="w6-site", name="DirectNet", is_active=False)
    src2 = FlowNode(node_id="w6-src2", network_id="w6-net2", name="Pit2", node_type="Source")
    snk2 = FlowNode(node_id="w6-snk2", network_id="w6-net2", name="RawPort", node_type="ProductSink")
    a_dir = FlowArc(arc_id="w6-adir", network_id="w6-net2", from_node_id="w6-src2", to_node_id="w6-snk2", is_enabled=True, benefit_per_tonne=100.0)
    sv2 = ScheduleVersion(version_id="w6-sv2", site_id="w6-site", name="Draft2", status="Draft")
    w6_db.add_all([net2, src2, snk2, a_dir, sv2])
    w6_db.flush()
    w6_db.add(ArcQualityObjective(
        objective_id="w6-obj2", arc_id="w6-adir", quality_field_id="w6-ash",
        objective_type="Max", max_value=15.0, penalty_weight=50.0, hard_constraint=False,
    ))
    w6_db.add(Task(
        task_id="w6-t-raw", schedule_version_id="w6-sv2", period_id="w6-p0",
        from_node_id="w6-src2", material_type_id="w6-coal", planned_quantity=1000.0,
        kpi_tags={"is_coal": True}, expected_quality_vector={},  # NO Ash on ANY stream!
    ))
    w6_db.commit()
    res_unassayed = opt.optimize(w6_db, MaterialFlowConfig(site_id="w6-site", schedule_version_id="w6-sv2", network_id="w6-net2"))
    assert res_unassayed["success"] is True
    assert res_unassayed["total_penalty"] > 0.0
    assert res_unassayed["penalty_breakdown"]["total_penalty"] == pytest.approx(res_unassayed["total_penalty"])
    # Either unassayed coal is charged $50/t quality penalty OR left unrouted at $5,000/t (never free!).
    assert (
        res_unassayed["penalty_breakdown"]["quality_penalty"] > 0.0
        or res_unassayed["penalty_breakdown"]["unrouted_penalty"] > 0.0
    )
