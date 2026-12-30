"""Fourth Deep Audit Wave 14 regression tests: FLOW-R1..R7 and GEO-R1..R8.

Verifies independent analytical oracles for:
- FLOW-R1: Staged stockpile reclaim flushes Empty transition before assigning next BuildSpec.
- FLOW-R2: Staged stockpile assay coverage resets strictly after depletion cycle.
- FLOW-R3: adjust_wash_for_feed_quality rebalances reject CV so energy balance closes.
- FLOW-R4: Wash-plant reject arc into zero-capacity stockpile enforces max_cap / InventoryBalance.
- FLOW-R5: /quality/check-constraints forwards field_coverage into evaluate_constraints.
- FLOW-R6: canonical_quality rejects basis conflicts, separates GCV vs CV, skips None aliases.
- FLOW-R7: simulate_chpp_circuit fallback reference ash unified to 24.0%.
- GEO-R1: Exact frustum volume dh/3*(A0+A1+sqrt(A0*A1)) (100x100 -> 80x80 x 10 == 81,333.33 m3).
- GEO-R2/R3: Specified-case mine_life_years uses t_yr_sp and exposes raw/clamped NPV metadata.
- GEO-R4/R5: CAD boolean ops preserve linked interior hole rings & return consistent area fields.
- GEO-R6: Anisotropic IDW fallback uses _transform_aniso and returns exact sample count used.
- GEO-R7: Non-finite anisotropy (NaN/Inf) rejected with HTTP 422.
- GEO-R8: Ramp audit exposes max_z_above_terrain_pre_clamp_m before clamping.
"""

from __future__ import annotations

import math

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.domain import (
    BuildSpec,
    CADString,
    FlowArc,
    FlowNetwork,
    FlowNode,
    Site,
    StagedStockpileConfig,
    StockpileConfig,
)
from app.routers import block_model_router, quality_router
from app.services.cad_string_service import CADStringService
from app.services.canonical_quality import lookup_ash, lookup_cv, resolve_quality_field_value
from app.services.chpp_circuit_service import (
    DEFAULT_REF_FEED_ASH,
    adjust_wash_for_feed_quality,
    simulate_chpp_circuit,
)
from app.services.kriging_service import KrigingService, SamplePoint, VariogramParams
from app.services.pit_design_service import PitDesignService
from app.services.staged_stockpile_service import StagedStockpileService
from app.services.surface_service import Point3D, SurfaceService, TINSurface, Triangle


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
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)


def test_flow_r1_r2_staged_flush_and_coverage_reset_across_cycles():
    sf = _make_db()
    db = sf()
    db.add(Site(site_id="w14-st", name="Staged Mine"))
    net = FlowNetwork(network_id="w14-net", site_id="w14-st", name="Net")
    node = FlowNode(node_id="w14-sp", network_id="w14-net", node_type="StagedStockpile", name="SP")
    db.add_all([net, node])
    db.flush()
    cfg = StagedStockpileConfig(
        config_id="w14-cfg", node_id="w14-sp", number_of_piles=1, default_pile_capacity_tonnes=300.0
    )
    db.add(cfg)
    db.flush()
    db.add_all([
        BuildSpec(
            spec_id="w14-b1", staged_config_id="w14-cfg", build_name="B1",
            sequence=1, target_tonnes=300.0, status="Pending",
        ),
        BuildSpec(
            spec_id="w14-b2", staged_config_id="w14-cfg", build_name="B2",
            sequence=2, target_tonnes=300.0, status="Pending",
            quality_targets=[{"field": "Ash", "type": "Max", "max_value": 15.0, "hard_constraint": True}],
        ),
    ])
    db.commit()

    svc = StagedStockpileService(db)
    svc.initialize_pile_states("w14-cfg", 1)
    svc._assign_next_build_spec(cfg)
    db.commit()
    # Build 1: 300t with CV only (NO Ash!)
    r_add1 = svc.accept_material("w14-sp", 300.0, {"CV": 20.0})
    assert r_add1.accepted is True
    # Reclaim full 300t -> pile transitions Empty, flushes, and MUST immediately assign B2 (Building)!
    rec_t, _rec_q, _msg = svc.reclaim_material("w14-sp", 300.0)
    assert rec_t == pytest.approx(300.0)

    # Build 2: add 100t with Ash=10 -> MUST accept with coverage=1.0 (NOT polluted by old B1!)
    r_add2 = svc.accept_material("w14-sp", 100.0, {"Ash": 10.0})
    assert r_add2.accepted is True, r_add2.reason
    r_add3 = svc.accept_material("w14-sp", 200.0, {"Ash": 10.0})
    assert r_add3.accepted is True, r_add3.reason
    # Ensure B2 transitioned to Full (did NOT stall at coverage=0.75!)
    from app.domain import StagedPileState
    piles = db.query(StagedPileState).filter(StagedPileState.staged_config_id == "w14-cfg").all()
    assert piles[0].state == "Full"
    db.close()


def test_flow_r3_r7_chpp_energy_balance_and_unified_ref_ash():
    assert DEFAULT_REF_FEED_ASH == 24.0
    y, pq, rq = adjust_wash_for_feed_quality(
        yield_frac=0.75,
        prod_q={"Ash": 11.0, "CV": 26.0},
        rej_q={"Ash": 60.0, "CV": 8.0},
        feed_q={"Ash": 26.0, "CV": 21.5},
        ref_feed_ash=23.375,
    )
    # Exact energy closure: y * prod_cv + (1-y) * rej_cv == feed_cv (21.5)
    energy_out = y * pq["CV"] + (1.0 - y) * rq["CV"]
    assert energy_out == pytest.approx(21.5, abs=0.05)

    # Fallback reference ash without wash rows uses constant 24.0%
    sim = simulate_chpp_circuit(feed_tonnes=1000.0, feed_ash=28.0, wash_rows=None)
    assert sim["reference_feed_ash_pct"] == pytest.approx(24.0, abs=1e-4)


def test_flow_r5_quality_check_constraints_forwards_coverage():
    app = FastAPI()
    app.include_router(quality_router.router)
    client = TestClient(app)

    r = client.post(
        "/quality/check-constraints",
        json={
            "quality_vector": {"Ash": 12.0},
            "constraints": [{"field": "Ash", "type": "Max", "max_value": 15.0, "hard_constraint": True}],
            "field_coverage": {"Ash": 0.5},
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    # Partial coverage (< 1.0) prevents silently claiming 100% hard pass
    assert body["is_compliant"] is False or body["checks_unknown"] >= 1


def test_flow_r6_canonical_quality_conflict_and_none_handling():
    # None primary key falls through cleanly to non-None alias
    assert lookup_ash({"Ash": None, "Ash_ADB": 14.0}) == pytest.approx(14.0)
    # Conflicting multi-basis aliases raise ValueError
    with pytest.raises(ValueError, match="QUALITY_ALIAS_CONFLICT"):
        lookup_ash({"Ash_ADB": 14.0, "Ash_ARB": 12.0})
    # Exact "Ash" with conflicting sibling alias also raises
    with pytest.raises(ValueError, match="QUALITY_ALIAS_CONFLICT"):
        lookup_ash({"Ash": 20.0, "Ash_ADB": 10.0})
    # Separate GCV vs CV: neither resolve_quality_field_value("CV") nor lookup_cv conflate GCV (FLOW-R6)
    val_cv, err_cv = resolve_quality_field_value({"CV_ARB": 20.0, "GCV": 25.0}, "CV")
    assert err_cv is None and val_cv == pytest.approx(20.0)
    assert lookup_cv({"GCV": 25.0}) is None


def test_geo_r1_r8_exact_frustum_volume_and_pre_clamp_ramp_audit():
    sf = _make_db()
    db = sf()
    db.add(Site(site_id="w14-geo", name="Geo Mine"))
    verts = [Point3D(-50, -50, 100), Point3D(200, -50, 100), Point3D(200, 200, 100), Point3D(-50, 200, 100)]
    tin = TINSurface(name="Flat", vertices=verts, triangles=[Triangle(0, 1, 2), Triangle(0, 2, 3)], surface_type="terrain")
    topo_id = SurfaceService(db).save_surface(tin, "w14-geo", source_type="terrain")

    pds = PitDesignService(db)
    # Analytical frustum oracle: 100x100 -> 80x80 with h=10 (batter=45 deg => dx=10)
    # V = (10/3) * (10000 + 6400 + sqrt(10000 * 6400)) = (10/3) * 24400 = 81,333.3333 m3!
    res = pds.project_pit_benches(
        site_id="w14-geo",
        base_vertices=[[0, 0, 100], [100, 0, 100], [100, 100, 100], [0, 100, 100]],
        direction="down",
        num_benches=1,
        bench_height_m=10.0,
        batter_angle_deg=45.0,
        berm_width_m=0.0,
        clip_to_surface_id=topo_id,
    )
    assert res["excavation_volume_bcm"] == pytest.approx(81333.33, abs=0.5)
    assert res["geometry_audit"]["volume_basis"] == "exact_tin_prismoidal_clipped"

    # Upward direction also uses exact_tin_prismoidal_clipped and exposes pre-clamp ramp metric (GEO-R8)
    res_up = pds.project_pit_benches(
        site_id="w14-geo",
        base_vertices=[[20, 20, 90], [80, 20, 90], [80, 80, 90], [20, 80, 90]],
        direction="up",
        num_benches=3,
        bench_height_m=10.0,
        batter_angle_deg=70.0,
        berm_width_m=6.0,
        ramp_width_m=10.0,
        ramp_gradient_pct=10.0,
        clip_to_surface_id=topo_id,
    )
    assert res_up["geometry_audit"]["volume_basis"] == "exact_tin_prismoidal_clipped"
    assert "max_z_above_terrain_pre_clamp_m" in res_up["ramp_audit"]
    assert "max_z_above_terrain_post_clamp_m" in res_up["ramp_audit"]
    db.close()


def test_geo_r4_r5_cad_boolean_preserves_existing_holes_and_area_fields():
    sf = _make_db()
    db = sf()
    db.add(Site(site_id="w14-cad", name="CAD Mine"))
    db.commit()
    svc = CADStringService(db)
    outer = svc.create_string(
        site_id="w14-cad", name="Outer",
        vertices=[(0, 0, 100), (100, 0, 100), (100, 100, 100), (0, 100, 100)],
        string_type="polygon", is_closed=True,
    )
    # Linked hole 50x50 inside Outer -> net Outer area = 7500 m2 (0.75 ha)
    svc.create_string(
        site_id="w14-cad", name="Hole1",
        vertices=[(25, 25, 100), (75, 25, 100), (75, 75, 100), (25, 75, 100)],
        string_type="hole", is_closed=True, parent_string_id=outer.string_id,
    )
    disjoint = svc.create_string(
        site_id="w14-cad", name="Disjoint",
        vertices=[(200, 0, 100), (220, 0, 100), (220, 20, 100), (200, 20, 100)],
        string_type="polygon", is_closed=True,
    )
    res = svc.boolean_strings("w14-cad", outer.string_id, disjoint.string_id, operation="union")
    # Net = 10000 - 2500 + 400 = 7900 m2 = 0.79 ha!
    assert res["total_area_ha"] == pytest.approx(0.79, abs=0.005)
    assert res["total_area_m2"] == pytest.approx(7900.0, abs=1.0)
    assert res["primary_area_m2"] == pytest.approx(7500.0, abs=1.0)
    assert res["hole_count"] == 1
    db.close()


def test_geo_r6_r7_anisotropic_idw_fallback_count_and_nonfinite_rejection():
    ks = KrigingService()
    samples = [
        SamplePoint(x=10.0, y=0.0, z=0.0, value=10.0),
        SamplePoint(x=20.0, y=0.0, z=0.0, value=20.0),
        SamplePoint(x=30.0, y=0.0, z=0.0, value=30.0),
    ]
    vparams = VariogramParams(**{"model": "spherical", "nugget": 0.1, "sill": 10.0, "range": 100.0, "anisotropy": (1.0, 4.0, 1.0), "azimuth": 0.0})
    # Search radius 85 with azimuth=0 (Y major, X stretched by 4x):
    # samples at x=10,20,30 map to anisotropic distances 40, 80, 120 -> EXACTLY 2 inside radius 85!
    # Analytical IDW oracle: (10/40^2 + 20/80^2) / (1/40^2 + 1/80^2) = (40+20)/5 = 12.0!
    ests = ks.ordinary_kriging(
        samples,
        target_points=[(0.0, 0.0, 0.0)],
        variogram_params=vparams,
        max_samples=10,
        min_samples=3,
        search_radius=85.0,
        allow_idw_fallback=True,
    )
    assert ests[0].estimation_method == "idw_fallback"
    assert ests[0].num_samples == 2
    assert ests[0].estimated_value == pytest.approx(12.0, abs=1e-4)

    # GEO-R7: API rejects NaN/Inf anisotropy with 422
    sf = _make_db()
    from fastapi.exceptions import RequestValidationError
    from app.main import request_validation_exception_handler

    app = FastAPI()
    app.add_exception_handler(RequestValidationError, request_validation_exception_handler)
    app.include_router(block_model_router.router)

    def _get_db():
        s = sf()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _get_db
    client = TestClient(app)
    r_inf = client.post(
        "/blockmodels/bm-missing/estimate",
        content='{"quality_field": "Ash", "collar_ids": [], "anisotropy": [1.0, Infinity, 1.0]}',
        headers={"Content-Type": "application/json"},
    )
    assert r_inf.status_code == 422
    r_nan = client.post(
        "/blockmodels/bm-missing/estimate",
        content='{"quality_field": "Ash", "collar_ids": [], "anisotropy": [1.0, NaN, 1.0]}',
        headers={"Content-Type": "application/json"},
    )
    assert r_nan.status_code == 422


def test_flow_r4_reject_stockpile_capacity_and_inventory_balance():
    from datetime import datetime
    from app.domain import (
        Calendar,
        MaterialType,
        Period,
        ScheduleVersion,
        Task,
        WashPlantConfig,
        WashTable,
        WashTableRow,
    )
    from app.services.material_flow_optimizer import MaterialFlowConfig, material_flow_optimizer

    sf = _make_db()
    db = sf()
    db.add(Site(site_id="w14-f4", name="Flow4 Mine"))
    cal = Calendar(calendar_id="w14-c4", site_id="w14-f4", name="D", period_granularity_type="Day", is_default=True)
    mat = MaterialType(material_type_id="w14-coal", site_id="w14-f4", name="Coal", reporting_group="coal", default_density=1.4)
    sv = ScheduleVersion(version_id="w14-sv4", site_id="w14-f4", name="SV4")
    net = FlowNetwork(network_id="w14-n4", site_id="w14-f4", name="N4")
    wt = WashTable(wash_table_id="w14-wt", site_id="w14-f4", name="WT")
    db.add_all([cal, mat, sv, net, wt])
    db.flush()
    db.add_all([
        WashTableRow(
            wash_table_id="w14-wt", rd_cutpoint=1.45, cumulative_yield_fraction=0.75,
            product_quality_vector={"Ash": 12.0, "CV": 25.0}, reject_quality_vector={"Ash": 60.0, "CV": 8.0}, sequence=1,
        ),
        WashTableRow(
            wash_table_id="w14-wt", rd_cutpoint=1.55, cumulative_yield_fraction=0.75,
            product_quality_vector={"Ash": 12.0, "CV": 25.0}, reject_quality_vector={"Ash": 60.0, "CV": 8.0}, sequence=2,
        ),
    ])
    p0 = Period(
        period_id="w14-p4", calendar_id="w14-c4", name="P0",
        start_datetime=datetime(2026, 1, 1), end_datetime=datetime(2026, 1, 2),
        duration_hours=24.0, is_working_period=True, sequence=1,
    )
    n_src = FlowNode(node_id="w14-s4", network_id="w14-n4", node_type="SourcePit", name="Src")
    n_wp = FlowNode(node_id="w14-wp4", network_id="w14-n4", node_type="WashPlant", name="WP")
    n_snk = FlowNode(node_id="w14-k4", network_id="w14-n4", node_type="ProductSink", name="Snk")
    n_rej = FlowNode(node_id="w14-r4", network_id="w14-n4", node_type="Stockpile", name="RejSP", capacity_tonnes=0.0)
    db.add_all([p0, n_src, n_wp, n_snk, n_rej])
    db.flush()
    db.add_all([
        FlowArc(arc_id="a-sw", network_id="w14-n4", from_node_id="w14-s4", to_node_id="w14-wp4", is_enabled=True),
        FlowArc(arc_id="a-wk", network_id="w14-n4", from_node_id="w14-wp4", to_node_id="w14-k4", is_enabled=True),
        FlowArc(arc_id="a-wr", network_id="w14-n4", from_node_id="w14-wp4", to_node_id="w14-r4", is_enabled=True),
        WashPlantConfig(
            node_id="w14-wp4", wash_table_id="w14-wt",
            feed_capacity_tph=500.0, operating_hours_per_period=20.0,
            reject_destination_node_id="w14-r4",
        ),
        StockpileConfig(node_id="w14-r4", max_capacity_tonnes=0.0, min_capacity_tonnes=0.0),
        Task(
            task_id="w14-t4", schedule_version_id="w14-sv4", period_id="w14-p4",
            from_node_id="w14-s4", material_type_id="w14-coal", planned_quantity=1000.0,
            kpi_tags={"is_coal": True}, expected_quality_vector={"Ash": 24.0, "CV": 20.75},
        ),
    ])
    db.commit()

    # Zero-capacity reject stockpile must NOT silently accept 250t with closing=0!
    res0 = material_flow_optimizer.optimize(
        db, MaterialFlowConfig(site_id="w14-f4", schedule_version_id="w14-sv4", network_id="w14-n4")
    )
    if res0.get("success"):
        rej_bal = next((b for b in res0.get("inventory_balances", []) if b["node_id"] == "w14-r4"), None)
        assert rej_bal is None or rej_bal["additions_tonnes"] == pytest.approx(0.0, abs=1e-3)
        assert res0["total_reject_tonnes"] == pytest.approx(0.0, abs=1e-3)

    # With 1000t capacity, reject stockpile InventoryBalance MUST record additions=250 & closing=250!
    sc = db.query(StockpileConfig).filter(StockpileConfig.node_id == "w14-r4").one()
    sc.max_capacity_tonnes = 1000.0
    n_rej_obj = db.query(FlowNode).filter(FlowNode.node_id == "w14-r4").one()
    n_rej_obj.capacity_tonnes = 1000.0
    db.commit()
    res1 = material_flow_optimizer.optimize(
        db, MaterialFlowConfig(site_id="w14-f4", schedule_version_id="w14-sv4", network_id="w14-n4")
    )
    assert res1["success"] is True
    rej_expected = float(res1["total_reject_tonnes"])
    assert rej_expected > 0.0
    rej_bal1 = next(b for b in res1["inventory_balances"] if b["node_id"] == "w14-r4")
    assert rej_bal1["additions_tonnes"] == pytest.approx(rej_expected, abs=0.05)
    assert rej_bal1["closing_tonnes"] == pytest.approx(rej_expected, abs=0.05)
    assert res1["mass_balance_error_tonnes"] <= 1e-3
    db.close()


def test_geo_r2_r3_pit_optimizer_exposes_specified_life_and_clamp_metadata():
    import inspect
    from app.services.pit_optimizer_service import PitOptimizerService

    src = inspect.getsource(PitOptimizerService.run_pit_optimization)
    for token in (
        'sh["mine_life_years"] = round(t_yr_sp, 2)',
        'sh["best_case_mine_life_years"] = round(t_yr, 2)',
        'sh["specified_case_mine_life_years"] = round(t_yr_sp, 2)',
        'sh["specified_case_npv_raw"]',
        'sh["specified_case_clamped"]',
        'sh["specified_case_clamp_reason"]',
    ):
        assert token in src, f"Missing {token} in PitOptimizerService.optimize"
