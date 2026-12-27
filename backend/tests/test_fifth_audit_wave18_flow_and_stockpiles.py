"""
Fifth Deep Audit — Wave 18 Regression & Independent Oracle Tests (v2.30.0)

Covers:
- H-03: Reject stream obeys hard ArcQualityObjective constraints, persists accurate
        reject quality vectors in FlowResult & InventoryBalance, syncs closing state
        to StockpileConfig (reclaimable via StockpileService), and stays idempotent
        across repeated optimize() runs.
- H-04: Ordinary stockpile persists per-analyte quality_coverage across dump/reclaim
        (100 t {Ash:10} + 200 t {} + 100 t {Ash:10} -> coverage 0.5, NOT 1.0) and
        clears both grade and coverage when emptied.
- FLOW-R1: Delayed BuildSpec created after an Empty transition is auto-assigned on
        accept_material and FIFO-reclaimed cleanly.
- FLOW-R3: Clamped/non-conserving CHPP feed-quality adjustments return is_valid=False
        and are excluded by MaterialFlowOptimizer (CHPP_INVALID_OPERATING_POINT).
- FLOW-R5: Quality constraint evaluation enforces mandatory coverage unless
        allow_unassessed=True, rejects invalid/non-finite/bool coverage values, and
        gates partial coverage.
- FLOW-R6: Canonical quality rejects normalized key collisions, equal-value cross-basis
        conflicts, and never falls back silently from CV to GCV or TM to IM.
- FLOW-R7: Uncalibrated no-table synthetic fallback uses unified DEFAULT_REF_FEED_ASH (24.0)
        in both chpp_circuit_service and material_flow_optimizer.
"""

from __future__ import annotations

import datetime as dt
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.domain.models_calendar import Calendar, Period
from app.domain.models_flow import (
    ArcQualityObjective,
    FlowArc,
    FlowNetwork,
    FlowNode,
    StockpileConfig,
    WashPlantConfig,
)
from app.domain.models_resource import QualityField
from app.domain.models_schedule_results import FlowResult, InventoryBalance
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_core import Site
from app.domain.models_staged_stockpile import BuildSpec, StagedPileState, StagedStockpileConfig
from app.domain.models_wash_table import WashTable, WashTableRow
from app.main import app
from app.services.canonical_quality import lookup_cv, resolve_quality_field_value
from app.services.chpp_circuit_service import (
    DEFAULT_REF_FEED_ASH,
    adjust_wash_for_feed_quality_checked,
    simulate_chpp_circuit,
)
from app.services.material_flow_optimizer import MaterialFlowConfig, material_flow_optimizer
from app.services.quality_service import QualityService
from app.services.security import UserContext, get_current_user
from app.services.staged_stockpile_service import StagedStockpileService
from app.services.stockpile_service import StockpileService


@pytest.fixture()
def w18_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


def _seed_flow_site(db, *, wash_table=True, with_reject_constraint=False, reject_to_stockpile=False):
    site = Site(site_id="w18-site", name="W18 Test Mine", time_zone="UTC")
    cal = Calendar(calendar_id="w18-cal", site_id=site.site_id, name="Main", timezone="UTC")
    p0 = Period(
        period_id="w18-p0",
        calendar_id=cal.calendar_id,
        name="Day 1",
        start_datetime=dt.datetime(2027, 1, 1, 0, 0),
        end_datetime=dt.datetime(2027, 1, 2, 0, 0),
        is_working_period=True,
        is_maintenance_window=False,
    )
    sv = ScheduleVersion(
        version_id="w18-ver",
        site_id=site.site_id,
        name="Draft 1",
        status="Draft",
    )
    qf_ash = QualityField(
        quality_field_id="w18-qf-ash",
        site_id=site.site_id,
        name="Ash",
        aggregation_rule="WeightedAverage",
    )
    net = FlowNetwork(network_id="w18-net", site_id=site.site_id, name="Main Net", is_active=True)
    src = FlowNode(node_id="w18-src", network_id=net.network_id, node_type="Source", name="Pit")
    wp = FlowNode(node_id="w18-wp", network_id=net.network_id, node_type="WashPlant", name="CHPP")
    sink = FlowNode(node_id="w18-sink", network_id=net.network_id, node_type="ProductSink", name="Product Port")
    if reject_to_stockpile:
        rej_node = FlowNode(
            node_id="w18-rej",
            network_id=net.network_id,
            node_type="Stockpile",
            name="Reject Stockpile",
            capacity_tonnes=5000.0,
        )
    else:
        rej_node = FlowNode(
            node_id="w18-rej",
            network_id=net.network_id,
            node_type="ProductSink" if with_reject_constraint else "Dump",
            name="Reject Sink" if with_reject_constraint else "Reject Dump",
        )
    db.add_all([site, cal, p0, sv, qf_ash, net, src, wp, sink, rej_node])
    db.flush()

    if reject_to_stockpile:
        db.add(
            StockpileConfig(
                config_id=str(uuid.uuid4()),
                node_id=rej_node.node_id,
                max_capacity_tonnes=5000.0,
                current_inventory_tonnes=0.0,
                current_grade_vector={},
                current_quality_coverage={},
            )
        )

    wt_id = None
    if wash_table:
        wt = WashTable(wash_table_id="w18-wt", site_id=site.site_id, name="Lab Wash")
        db.add(wt)
        db.flush()
        db.add_all(
            [
                WashTableRow(
                    row_id=str(uuid.uuid4()),
                    wash_table_id=wt.wash_table_id,
                    rd_cutpoint=1.40,
                    cumulative_yield_fraction=0.75,
                    product_quality_vector={"Ash": 12.0, "CV": 25.0},
                    reject_quality_vector={"Ash": 60.0, "CV": 8.0},
                ),
                WashTableRow(
                    row_id=str(uuid.uuid4()),
                    wash_table_id=wt.wash_table_id,
                    rd_cutpoint=1.60,
                    cumulative_yield_fraction=0.80,
                    product_quality_vector={"Ash": 14.0, "CV": 24.0},
                    reject_quality_vector={"Ash": 64.0, "CV": 6.0},
                ),
            ]
        )
        wt_id = wt.wash_table_id

    db.add(
        WashPlantConfig(
            config_id=str(uuid.uuid4()),
            node_id=wp.node_id,
            wash_table_id=wt_id,
            feed_capacity_tph=200.0,
            cutpoint_selection_mode="FixedRD" if wash_table else "OptimizeRD",
            default_rd_cutpoint=1.40 if wash_table else 1.50,
            reject_destination_node_id=rej_node.node_id,
        )
    )
    a_sw = FlowArc(
        arc_id="w18-a-sw",
        network_id=net.network_id,
        from_node_id=src.node_id,
        to_node_id=wp.node_id,
        is_enabled=True,
    )
    a_wp = FlowArc(
        arc_id="w18-a-wp",
        network_id=net.network_id,
        from_node_id=wp.node_id,
        to_node_id=sink.node_id,
        is_enabled=True,
    )
    a_wr = FlowArc(
        arc_id="w18-a-wr",
        network_id=net.network_id,
        from_node_id=wp.node_id,
        to_node_id=rej_node.node_id,
        is_enabled=True,
        cost_per_tonne=1.0,
    )
    db.add_all([a_sw, a_wp, a_wr])
    db.flush()

    if with_reject_constraint:
        # Hard Max-Ash-23 on the reject sink must reject ~60% Ash rejects!
        db.add(
            ArcQualityObjective(
                objective_id="w18-obj-rej",
                arc_id=a_wr.arc_id,
                quality_field_id=qf_ash.quality_field_id,
                objective_type="Max",
                max_value=23.0,
                hard_constraint=True,
                penalty_weight=100.0,
            )
        )
    db.commit()
    return site, cal, p0, sv, rej_node


def test_h03_reject_stream_respects_hard_quality_constraint(w18_db):
    site, cal, p0, sv, _rej = _seed_flow_site(w18_db, wash_table=True, with_reject_constraint=True)
    w18_db.add(
        Task(
            task_id="w18-t0",
            schedule_version_id=sv.version_id,
            period_id=p0.period_id,
            planned_quantity=1000.0,
            expected_quality_vector={"Ash": 24.0, "CV": 20.75},
            from_node_id="w18-src",
            kpi_tags={"is_coal": True},
        )
    )
    w18_db.commit()

    res = material_flow_optimizer.optimize(
        w18_db,
        MaterialFlowConfig(
            site_id=site.site_id,
            schedule_version_id=sv.version_id,
            calendar_id=cal.calendar_id,
            mode="schedule_locked",
        ),
    )
    # Schedule-locked must route 1000 t; with ~60% Ash reject unable to enter Max-Ash-23 sink,
    # the MILP MUST fail closed (INFEASIBLE) rather than silently bypassing with {}.
    assert res["success"] is False
    assert res["solver_status"] == "INFEASIBLE"


def test_h03_reject_quality_stockpile_sync_reclaim_and_idempotency(w18_db):
    site, cal, p0, sv, rej_node = _seed_flow_site(
        w18_db, wash_table=True, with_reject_constraint=False, reject_to_stockpile=True
    )
    w18_db.add(
        Task(
            task_id="w18-t1",
            schedule_version_id=sv.version_id,
            period_id=p0.period_id,
            planned_quantity=1000.0,
            expected_quality_vector={"Ash": 24.0, "CV": 20.75},
            from_node_id="w18-src",
            kpi_tags={"is_coal": True},
        )
    )
    w18_db.commit()

    cfg = MaterialFlowConfig(
        site_id=site.site_id,
        schedule_version_id=sv.version_id,
        calendar_id=cal.calendar_id,
        mode="schedule_locked",
    )
    res1 = material_flow_optimizer.optimize(w18_db, cfg)
    assert res1["success"] is True, res1
    assert res1["total_reject_tonnes"] > 100.0

    # FlowResult for reject arc must carry accurate non-empty quality_vector
    rej_fr = (
        w18_db.query(FlowResult)
        .filter(
            FlowResult.schedule_version_id == sv.version_id,
            FlowResult.to_node_id == rej_node.node_id,
        )
        .first()
    )
    assert rej_fr is not None
    assert "Ash" in (rej_fr.quality_vector or {})
    assert rej_fr.quality_vector["Ash"] > 45.0

    # InventoryBalance must persist additions/closing quality AND coverage
    ib = (
        w18_db.query(InventoryBalance)
        .filter(
            InventoryBalance.schedule_version_id == sv.version_id,
            InventoryBalance.node_id == rej_node.node_id,
        )
        .first()
    )
    assert ib is not None
    assert ib.closing_tonnes == pytest.approx(res1["total_reject_tonnes"], rel=1e-3)
    assert ib.additions_quality_vector["Ash"] == pytest.approx(rej_fr.quality_vector["Ash"], abs=0.1)
    assert ib.additions_quality_coverage["Ash"] == pytest.approx(1.0, abs=1e-4)
    assert ib.closing_quality_coverage["Ash"] == pytest.approx(1.0, abs=1e-4)

    # StockpileService sees synced state immediately
    sp_svc = StockpileService(w18_db)
    state1 = sp_svc.get_stockpile_state(rej_node.node_id)
    assert state1 is not None
    assert state1.current_tonnes == pytest.approx(res1["total_reject_tonnes"], rel=1e-3)
    assert state1.current_quality["Ash"] == pytest.approx(rej_fr.quality_vector["Ash"], abs=0.1)
    assert state1.quality_coverage["Ash"] == pytest.approx(1.0, abs=1e-4)

    # Re-running optimize without intervening reclaim MUST be idempotent (no double-add!)
    res2 = material_flow_optimizer.optimize(w18_db, cfg)
    assert res2["success"] is True
    state2 = sp_svc.get_stockpile_state(rej_node.node_id)
    assert state2 is not None
    assert state2.current_tonnes == pytest.approx(state1.current_tonnes, rel=1e-3)

    # Reclaim round-trip succeeds against synced inventory
    reclaim_res = sp_svc.reclaim_material(rej_node.node_id, 100.0)
    assert reclaim_res.reclaimed_tonnes == pytest.approx(100.0, rel=1e-3)
    assert reclaim_res.remaining_tonnes == pytest.approx(state2.current_tonnes - 100.0, rel=1e-3)


def test_h04_ordinary_stockpile_persists_partial_coverage_and_clears_on_empty(w18_db):
    site = Site(site_id="h04-site", name="H04 Mine", time_zone="UTC")
    net = FlowNetwork(network_id="h04-net", site_id=site.site_id, name="Net", is_active=True)
    sp = FlowNode(
        node_id="h04-sp",
        network_id=net.network_id,
        node_type="Stockpile",
        name="ROM Pad",
        capacity_tonnes=1000.0,
    )
    w18_db.add_all([site, net, sp])
    w18_db.flush()
    w18_db.add(
        StockpileConfig(
            config_id=str(uuid.uuid4()),
            node_id=sp.node_id,
            max_capacity_tonnes=1000.0,
            current_inventory_tonnes=0.0,
            current_grade_vector={},
            current_quality_coverage={},
        )
    )
    w18_db.commit()

    svc = StockpileService(w18_db)
    assert svc.dump_material(sp.node_id, 100.0, {"Ash": 10.0})[0] is True
    assert svc.dump_material(sp.node_id, 200.0, {})[0] is True
    assert svc.dump_material(sp.node_id, 100.0, {"Ash": 10.0})[0] is True

    state = svc.get_stockpile_state(sp.node_id)
    assert state is not None
    assert state.current_tonnes == pytest.approx(400.0)
    assert state.current_quality["Ash"] == pytest.approx(10.0)
    assert state.quality_coverage["Ash"] == pytest.approx(0.5, abs=1e-6)

    # Emptying clears both grade and coverage
    rec_empty = svc.reclaim_material(sp.node_id, 400.0)
    assert rec_empty.reclaimed_tonnes == pytest.approx(400.0)
    empty_state = svc.get_stockpile_state(sp.node_id)
    assert empty_state is not None
    assert empty_state.current_tonnes == pytest.approx(0.0)
    assert empty_state.current_quality == {}
    assert empty_state.quality_coverage == {}


def test_flow_r1_delayed_build_spec_after_empty_transition(w18_db):
    site = Site(site_id="r1-site", name="R1 Mine", time_zone="UTC")
    net = FlowNetwork(network_id="r1-net", site_id=site.site_id, name="Net", is_active=True)
    sp = FlowNode(
        node_id="r1-sp",
        network_id=net.network_id,
        node_type="StagedStockpile",
        name="Staged Pad",
        capacity_tonnes=2000.0,
    )
    w18_db.add_all([site, net, sp])
    w18_db.flush()
    cfg = StagedStockpileConfig(
        config_id="r1-sscfg",
        node_id=sp.node_id,
        number_of_piles=2,
        default_pile_capacity_tonnes=300.0,
    )
    w18_db.add(cfg)
    w18_db.flush()
    w18_db.add_all(
        [
            StagedPileState(
                state_id="r1-ps0",
                staged_config_id=cfg.config_id,
                pile_index=0,
                pile_name="Pile 0",
                state="Empty",
                current_tonnes=0.0,
                current_quality_vector={},
            ),
            StagedPileState(
                state_id="r1-ps1",
                staged_config_id=cfg.config_id,
                pile_index=1,
                pile_name="Pile 1",
                state="Empty",
                current_tonnes=0.0,
                current_quality_vector={},
            ),
        ]
    )
    w18_db.commit()

    svc = StagedStockpileService(w18_db)
    b1 = BuildSpec(
        spec_id="r1-b1",
        staged_config_id=cfg.config_id,
        build_name="Build 1",
        sequence=1,
        target_tonnes=300.0,
        quality_targets=[],
        status="Pending",
    )
    w18_db.add(b1)
    w18_db.commit()

    acc1 = svc.accept_material(sp.node_id, 300.0, {"Ash": 12.0})
    assert acc1.accepted is True, acc1.reason
    assert acc1.tonnes_accepted == pytest.approx(300.0)

    rec1_t, _rec1_q, rec1_msg = svc.reclaim_material(sp.node_id, 300.0)
    assert rec1_t == pytest.approx(300.0), rec1_msg

    # Create B2 AFTER the Empty transition — previously stalled forever
    b2 = BuildSpec(
        spec_id="r1-b2",
        staged_config_id=cfg.config_id,
        build_name="Build 2",
        sequence=2,
        target_tonnes=250.0,
        quality_targets=[],
        status="Pending",
    )
    w18_db.add(b2)
    w18_db.commit()

    acc2 = svc.accept_material(sp.node_id, 250.0, {"Ash": 14.0})
    assert acc2.accepted is True, acc2.reason
    assert acc2.tonnes_accepted == pytest.approx(250.0)


def test_flow_r3_clamped_invalid_chpp_cv_excluded_by_optimizer(w18_db):
    ey, pq, rq, is_valid, viols = adjust_wash_for_feed_quality_checked(
        yield_frac=0.90,
        prod_q={"Ash": 10.0, "CV": 24.0},
        rej_q={"Ash": 55.0, "CV": 6.0},
        feed_q={"Ash": 26.0, "CV": 10.0},
        ref_feed_ash=24.0,
    )
    assert is_valid is False
    assert any("CV" in v for v in viols)
    assert 0.05 <= ey <= 0.99
    assert "Ash" in pq and "CV" in rq

    site, cal, p0, sv, _rej = _seed_flow_site(w18_db, wash_table=True, with_reject_constraint=False)
    w18_db.add(
        Task(
            task_id="r3-t0",
            schedule_version_id=sv.version_id,
            period_id=p0.period_id,
            planned_quantity=1000.0,
            expected_quality_vector={"Ash": 26.0, "CV": 10.0},
            from_node_id="w18-src",
            kpi_tags={"is_coal": True},
        )
    )
    w18_db.commit()

    res = material_flow_optimizer.optimize(
        w18_db,
        MaterialFlowConfig(
            site_id=site.site_id,
            schedule_version_id=sv.version_id,
            calendar_id=cal.calendar_id,
            mode="schedule_locked",
        ),
    )
    # Invalid CV cutpoint MUST be excluded (never silently emitting 21 MJ/kg product from 10 MJ/kg feed)
    assert res["success"] is False or any(
        "CHPP_INVALID_OPERATING_POINT" in d for d in res.get("diagnostics", [])
    )


def test_flow_r5_coverage_required_unless_allow_unassessed(w18_db):
    qs = QualityService(w18_db)
    # Without field_coverage and without allow_unassessed, constrained field is denied/flagged
    r_denied = qs.evaluate_constraints(
        quality_vector={"Ash": 10.0},
        constraints=[{"field": "Ash", "max_value": 15.0, "hard_constraint": True}],
    )
    assert r_denied.is_compliant is False

    # Explicit allow_unassessed=True permits assessment without coverage metadata
    r_allowed = qs.evaluate_constraints(
        quality_vector={"Ash": 10.0},
        constraints=[{"field": "Ash", "max_value": 15.0, "hard_constraint": True}],
        allow_unassessed=True,
    )
    assert r_allowed.is_compliant is True

    # HTTP validation rejects invalid coverage values (bool, <0, >1, non-finite)
    def _override_db():
        yield w18_db

    def _override_user():
        return UserContext(
            user_id="u1",
            username="u1",
            email="u1@example.test",
            roles=["Admin"],
            site_access=["w18-site"],
            session_id="s1",
            token_exp=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1),
            is_admin=True,
        )

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_user] = _override_user
    try:
        client = TestClient(app)
        bad_cov = client.post(
            "/quality/check-constraints",
            json={
                "quality_vector": {"Ash": 10.0},
                "constraints": [{"field": "Ash", "max_value": 15.0, "hard": True}],
                "field_coverage": {"Ash": 1.5},
            },
        )
        assert bad_cov.status_code == 422

        bool_cov = client.post(
            "/quality/check-constraints",
            json={
                "quality_vector": {"Ash": 10.0},
                "constraints": [{"field": "Ash", "max_value": 15.0, "hard": True}],
                "field_coverage": {"Ash": True},
            },
        )
        assert bool_cov.status_code == 422
    finally:
        app.dependency_overrides.clear()


def test_flow_r6_canonical_quality_strictness():
    # Equal-value cross-basis conflict rejected
    val, err = resolve_quality_field_value({"Ash": 20.0, "Ash_ADB": 20.0}, "Ash")
    assert val is None and err is not None

    # Normalized key collision rejected
    val2, err2 = resolve_quality_field_value({"Ash_ADB": 10.0, " Ash_ADB ": 12.0}, "Ash_ADB")
    assert val2 is None and err2 is not None

    # No silent fallback from CV to GCV
    assert lookup_cv({"GCV": 28.0}) is None
    val3, err3 = resolve_quality_field_value({"GCV": 28.0}, "CV")
    assert val3 is None

    # TM and IM strictly separated
    val_tm, _ = resolve_quality_field_value({"IM": 4.0}, "TM")
    assert val_tm is None


def test_flow_r7_no_table_fallback_uses_unified_ref_ash(w18_db):
    assert DEFAULT_REF_FEED_ASH == pytest.approx(24.0)
    chpp = simulate_chpp_circuit(feed_tonnes=1000.0, feed_ash=24.0, feed_cv=22.5, wash_rows=None)
    assert chpp["is_synthetic_fallback"] is True

    site, cal, p0, sv, _rej = _seed_flow_site(w18_db, wash_table=False, with_reject_constraint=False)
    w18_db.add(
        Task(
            task_id="r7-t0",
            schedule_version_id=sv.version_id,
            period_id=p0.period_id,
            planned_quantity=1000.0,
            expected_quality_vector={"Ash": 24.0, "CV": 22.5},
            from_node_id="w18-src",
            kpi_tags={"is_coal": True},
        )
    )
    w18_db.commit()

    res = material_flow_optimizer.optimize(
        w18_db,
        MaterialFlowConfig(
            site_id=site.site_id,
            schedule_version_id=sv.version_id,
            calendar_id=cal.calendar_id,
            mode="schedule_locked",
        ),
    )
    assert res["success"] is True, res
    op = res["wash_plant_operating_points"][0]
    # SIX-22: Optimizer no-table fallback shares evaluate_default_chpp_fallback() with simulate_chpp_circuit().
    assert op["yield_fraction"] == pytest.approx(0.8317, abs=1e-3)
    assert op["product_quality_vector"]["Ash"] == pytest.approx(14.41, abs=0.05)
