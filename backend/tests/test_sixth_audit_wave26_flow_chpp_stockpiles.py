"""Sixth Deep Audit — Wave 26 (v2.37.0): Material Flow, CHPP & Stockpile Fidelity tests."""

from datetime import datetime
import uuid

import pytest

from app.database import SessionLocal
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Site
from app.domain.models_flow import (
    FlowArc,
    FlowNetwork,
    FlowNode,
    StockpileConfig,
    WashPlantConfig,
)
from app.domain.models_resource import MaterialType
from app.domain.models_schedule_results import InventoryBalance
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_staged_stockpile import BuildSpec, StagedPileState, StagedStockpileConfig
from app.services.canonical_quality import lookup_ash, lookup_cv, resolve_coverage_field_value
from app.services.chpp_circuit_service import (
    DEFAULT_REF_FEED_ASH,
    adjust_wash_for_feed_quality_checked,
    evaluate_default_chpp_fallback,
    simulate_chpp_circuit,
)
from app.services.material_flow_optimizer import MaterialFlowConfig, material_flow_optimizer
from app.services.quality_service import QualityService
from app.services.staged_stockpile_service import StagedStockpileService
from app.services.stockpile_service import StockpileService


def _seed_flow_site(db, with_wash_plant=False, feed_quality=None):
    sid = f"w26-{uuid.uuid4().hex[:6]}"
    db.add(Site(site_id=sid, name=sid))
    db.flush()
    cal = Calendar(site_id=sid, name="Cal", is_default=True)
    db.add(cal)
    db.flush()
    p1 = Period(
        calendar_id=cal.calendar_id,
        name="P1",
        start_datetime=datetime(2026, 3, 1, 0, 0),
        end_datetime=datetime(2026, 3, 2, 0, 0),
        duration_hours=24.0,
        is_working_period=True,
        sequence=1,
    )
    coal = MaterialType(site_id=sid, name="Coal", category="Coal")
    sv = ScheduleVersion(site_id=sid, name="V1", status="Draft")
    net = FlowNetwork(site_id=sid, name="Net")
    db.add_all([p1, coal, sv, net])
    db.flush()

    src = FlowNode(network_id=net.network_id, name="Pit", node_type="SourcePit")
    sp = FlowNode(network_id=net.network_id, name="ROM", node_type="Stockpile", capacity_tonnes=5000.0)
    sink = FlowNode(network_id=net.network_id, name="Export", node_type="ProductSink")
    nodes = [src, sp, sink]
    wp = None
    if with_wash_plant:
        wp = FlowNode(network_id=net.network_id, name="CHPP", node_type="WashPlant", capacity_tonnes=5000.0)
        nodes.append(wp)
    db.add_all(nodes)
    db.flush()

    sc = StockpileConfig(
        node_id=sp.node_id,
        inventory_method="Aggregate",
        max_capacity_tonnes=5000.0,
        current_inventory_tonnes=100.0,
        current_grade_vector={"Ash": 10.0},
        current_quality_coverage={"Ash": 0.5},
    )
    db.add(sc)
    if wp is not None:
        db.add(WashPlantConfig(node_id=wp.node_id, feed_capacity_tph=500.0))
        db.add_all([
            FlowArc(network_id=net.network_id, from_node_id=src.node_id, to_node_id=wp.node_id, capacity_tonnes_per_period=5000.0),
            FlowArc(network_id=net.network_id, from_node_id=wp.node_id, to_node_id=sink.node_id, capacity_tonnes_per_period=5000.0),
            FlowArc(network_id=net.network_id, from_node_id=sp.node_id, to_node_id=sink.node_id, capacity_tonnes_per_period=5000.0),
        ])
    else:
        db.add_all([
            FlowArc(network_id=net.network_id, from_node_id=src.node_id, to_node_id=sp.node_id, capacity_tonnes_per_period=5000.0),
            FlowArc(network_id=net.network_id, from_node_id=sp.node_id, to_node_id=sink.node_id, capacity_tonnes_per_period=0.0),
        ])
    db.add(
        Task(
            schedule_version_id=sv.version_id,
            period_id=p1.period_id,
            material_type_id=coal.material_type_id,
            planned_quantity=1000.0 if with_wash_plant else 0.0,
            status="Scheduled",
            expected_quality_vector=feed_quality if feed_quality is not None else {"Ash": 24.0, "CV": 22.5},
            kpi_tags={"is_coal": True},
        )
    )
    db.commit()
    return sid, net, src, sp, wp, sink, sv, p1, sc


def test_six03_rerun_preserves_partial_opening_coverage():
    db = SessionLocal()
    try:
        sid, net, _src, sp, _wp, _sink, sv, p1, sc = _seed_flow_site(db)
        cfg = MaterialFlowConfig(site_id=sid, schedule_version_id=sv.version_id, network_id=net.network_id)

        r1 = material_flow_optimizer.optimize(db, cfg)
        assert r1["success"] is True, r1
        db.refresh(sc)
        ib1 = db.query(InventoryBalance).filter_by(schedule_version_id=sv.version_id, node_id=sp.node_id).one()
        assert ib1.opening_quality_coverage == pytest.approx({"Ash": 0.5}, abs=1e-4)
        assert ib1.closing_quality_coverage.get("Ash") == pytest.approx(0.5, abs=1e-4)

        # Second optimize MUST keep Ash coverage at 0.5, NEVER synthesize 1.0!
        r2 = material_flow_optimizer.optimize(db, cfg)
        assert r2["success"] is True, r2
        db.refresh(sc)
        ib2 = db.query(InventoryBalance).filter_by(schedule_version_id=sv.version_id, node_id=sp.node_id).one()
        assert ib2.opening_quality_coverage == pytest.approx({"Ash": 0.5}, abs=1e-4)
        if sc.current_inventory_tonnes > 1e-6:
            assert sc.current_quality_coverage.get("Ash") == pytest.approx(0.5, abs=1e-4)
    finally:
        db.close()


def test_six04_and_six22_chpp_validation_and_shared_fallback():
    # SIX-04: yield > 1 rejected
    _y, _pq, _rq, ok, viols = adjust_wash_for_feed_quality_checked(
        yield_frac=1.5,
        prod_q={"Ash": 10.0, "CV": 24.0},
        rej_q={"Ash": 55.0, "CV": 6.0},
        feed_q={},
        ref_feed_ash=24.0,
    )
    assert ok is False and any("yield_frac" in v for v in viols)

    # SIX-04: empty feed_q marked unverified/invalid
    _y, _pq, _rq, ok_empty, _v = adjust_wash_for_feed_quality_checked(
        yield_frac=0.8,
        prod_q={"Ash": 10.0, "CV": 24.0},
        rej_q={"Ash": 55.0, "CV": 6.0},
        feed_q={},
        ref_feed_ash=24.0,
    )
    assert ok_empty is False

    # SIX-04: ash gap at feed_ash == ref_feed_ash rejected (0.8*10 + 0.2*55 = 19 != 24)
    _y, _pq, _rq, ok_ash, viols_ash = adjust_wash_for_feed_quality_checked(
        yield_frac=0.8,
        prod_q={"Ash": 10.0, "CV": 27.0},
        rej_q={"Ash": 55.0, "CV": 6.0},
        feed_q={"Ash": 24.0, "CV": 22.8},
        ref_feed_ash=24.0,
    )
    assert ok_ash is False and any("Ash conservation" in v for v in viols_ash)

    # SIX-04: base yield 0.0 rejected
    _y, _pq, _rq, ok_zero, _v = adjust_wash_for_feed_quality_checked(
        yield_frac=0.0,
        prod_q={"Ash": 10.0, "CV": 27.0},
        rej_q={"Ash": 55.0, "CV": 6.0},
        feed_q={"CV": 20.0},
        ref_feed_ash=24.0,
    )
    assert ok_zero is False

    # SIX-22: Shared fallback matches simulate_chpp_circuit(wash_rows=None) identically
    fb = evaluate_default_chpp_fallback(feed_ash=24.0, feed_cv=22.5)
    sim = simulate_chpp_circuit(feed_tonnes=1000.0, feed_ash=24.0, feed_cv=22.5, wash_rows=None)
    assert fb["yield_frac"] == pytest.approx(sim["overall_dry_yield_pct"] / 100.0, abs=1e-4)
    assert fb["prod_q"]["Ash"] == pytest.approx(sim["blended_product_ash_pct"], abs=1e-4)
    assert fb["prod_q"]["CV"] == pytest.approx(sim["blended_product_cv_mj_kg"], abs=1e-4)

    # Optimizer-level test: missing CV in feed causes synthetic CHPP option to be blocked!
    db = SessionLocal()
    try:
        sid, net, _src, _sp, _wp, _sink, sv, _p1, _sc = _seed_flow_site(
            db, with_wash_plant=True, feed_quality={"Ash": 24.0}
        )
        res = material_flow_optimizer.optimize(
            db,
            MaterialFlowConfig(
                site_id=sid,
                schedule_version_id=sv.version_id,
                network_id=net.network_id,
                mode="co_optimized",
            ),
        )
        assert any("CHPP_INVALID_OPERATING_POINT" in d for d in res.get("diagnostics", [])), res.get("diagnostics")
        # Only the 100t pre-existing ROM stockpile reached Export; 0t passed through the invalid CHPP point!
        assert res.get("wash_plant_operating_points", []) == []
        assert res.get("total_product_tonnes", 0.0) == pytest.approx(100.0, abs=1e-4)
    finally:
        db.close()

    # Optimizer-level test: full feed quality matches shared fallback plant yield!
    db = SessionLocal()
    try:
        sid, net, _src, _sp, _wp, _sink, sv, _p1, _sc = _seed_flow_site(
            db, with_wash_plant=True, feed_quality={"Ash": DEFAULT_REF_FEED_ASH, "CV": 22.5}
        )
        res = material_flow_optimizer.optimize(
            db, MaterialFlowConfig(site_id=sid, schedule_version_id=sv.version_id, network_id=net.network_id)
        )
        assert res["success"] is True, res
        # 100t pre-existing ROM stockpile + 1000t * fallback dry yield
        assert res["total_product_tonnes"] == pytest.approx(100.0 + 1000.0 * fb["yield_frac"], abs=1.0)
    finally:
        db.close()


def test_six19_parcel_tracked_reclaim_recomputes_coverage():
    db = SessionLocal()
    try:
        sid, net, _src, sp, _wp, _sink, _sv, p1, sc = _seed_flow_site(db)
        sc.inventory_method = "ParcelTracked"
        sc.current_inventory_tonnes = 0.0
        sc.current_grade_vector = {}
        sc.current_quality_coverage = {}
        sc.parcel_ids = []
        db.commit()

        svc = StockpileService(db)
        svc.dump_material(sp.node_id, 100.0, {"Ash": 10.0}, period_id=p1.period_id)
        svc.dump_material(sp.node_id, 200.0, {}, period_id=p1.period_id)
        svc.dump_material(sp.node_id, 100.0, {"Ash": 10.0}, period_id=p1.period_id)
        db.refresh(sc)
        assert sc.current_quality_coverage["Ash"] == pytest.approx(0.5, abs=1e-4)

        # Reclaim 150 FIFO -> leaves 150 unassayed + 100 assayed => 0.4
        svc.reclaim_material(sp.node_id, 150.0, reclaim_method="FIFO")
        db.refresh(sc)
        assert sc.current_quality_coverage["Ash"] == pytest.approx(0.4, abs=1e-4)

        # Reclaim 150 FIFO -> leaves 100 all assayed => 1.0
        svc.reclaim_material(sp.node_id, 150.0, reclaim_method="FIFO")
        db.refresh(sc)
        assert sc.current_quality_coverage["Ash"] == pytest.approx(1.0, abs=1e-4)

        # Final reclaim -> empty => {}
        svc.reclaim_material(sp.node_id, 100.0, reclaim_method="FIFO")
        db.refresh(sc)
        assert sc.current_grade_vector == {}
        assert sc.current_quality_coverage == {}
    finally:
        db.close()


def test_six20_staged_stockpile_validate_before_mutating():
    db = SessionLocal()
    try:
        sid = f"w26-stg-{uuid.uuid4().hex[:6]}"
        db.add(Site(site_id=sid, name=sid))
        db.flush()
        net = FlowNetwork(site_id=sid, name="SNet")
        db.add(net)
        db.flush()
        node = FlowNode(network_id=net.network_id, name="Staged", node_type="StagedStockpile")
        db.add(node)
        db.flush()
        cfg = StagedStockpileConfig(node_id=node.node_id, number_of_piles=2, default_pile_capacity_tonnes=300.0)
        db.add(cfg)
        db.flush()
        spec = BuildSpec(
            staged_config_id=cfg.config_id, build_name="B1", sequence=1,
            status="Pending", max_capacity_tonnes=300.0, target_tonnes=300.0,
        )
        p0 = StagedPileState(staged_config_id=cfg.config_id, pile_index=0, pile_name="P0", state="Empty", current_tonnes=0.0)
        p1 = StagedPileState(staged_config_id=cfg.config_id, pile_index=1, pile_name="P1", state="Full", current_tonnes=200.0)
        db.add_all([spec, p0, p1])
        db.commit()

        svc = StagedStockpileService(db)
        # Over-capacity accept MUST NOT activate spec or move Empty -> Building!
        res = svc.accept_material(node.node_id, 400.0, {"Ash": 12.0})
        assert res.accepted is False
        db.commit()
        db.refresh(spec)
        db.refresh(p0)
        assert spec.status == "Pending"
        assert p0.state == "Empty"
        assert p0.current_build_spec_id is None

        # Over-reclaim MUST NOT transition Full -> Depleting!
        with pytest.raises(ValueError, match="Over-reclaim"):
            svc.reclaim_material(node.node_id, 500.0)
        db.refresh(p1)
        assert p1.state == "Full"
        assert p1.current_tonnes == pytest.approx(200.0)
    finally:
        db.close()


def test_six21_and_canonical_quality_flow_low_items():
    qs = QualityService(SessionLocal())
    res = QualityService.evaluate_constraints(
        {"Ash_ADB": 10.0},
        [{"field": "Ash", "type": "Max", "value": 15.0, "hard_constraint": True}],
        field_coverage={"Ash_ADB": 1.0},
        allow_unassessed=False,
    )
    assert res.is_compliant is True, res.violations

    cov_val, cov_err = resolve_coverage_field_value({"TM_ARB": 0.9}, "TM")
    assert cov_err is None and cov_val == pytest.approx(0.9)

    # Equal-value normalized duplicate key rejected
    with pytest.raises(ValueError, match="duplicate_key"):
        lookup_ash({"Ash": 10.0, " ash ": 10.0})

    # required_basis='ADB' does NOT accept sole different-basis ARB entry
    assert lookup_ash({"Ash_ARB": 12.0}, required_basis="ADB") is None
    assert lookup_cv({"CV_ARB": 22.0}, required_basis="ADB") is None
