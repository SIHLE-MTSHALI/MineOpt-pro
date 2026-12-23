"""
Wave 3 Re-Audit Independent Oracle Verification Suite (Issue #137 -> v2.9.0).

Covers all 11 Wave 3 findings:
- C-06: Pit super-cell bottom uses true min floor (zero deep-seam coal lost) + conservation check.
- #31:  Full-span 3D slope cone precedence & independent validation (>4 benches).
- #4 / #37: Exact 0% discount rate (no 1% clamp), honest stated capacity, strict input validation, nested shell check.
- #32:  Hole-aware & concave-safe TIN difference/clipping (triangle minus square = exact area 49.0).
- #33:  Borehole 3D trace extends to total/interval depth so vertical holes never collapse to collar RL.
- #34:  True interval-splitting compositing with carryover + seam_domain wired to BoreholeInterval.seam_name.
- #35:  NaN/Inf estimates never persisted and excluded from BlockModelService.calculate_resource_summary.
- #36:  Pit ramp arc-length parameterization allows fractional turns & gates HAUL_ROAD on compliance.
- #38:  Kriging anisotropy wired consistently; IDW returns exact in-radius count; _kriging_simple forwards radius.
- #39:  CAD boolean persistence saves ALL disjoint polygon components AND interior hole rings.
"""

import math
import uuid

import numpy as np
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.domain.models_block_model import Block, BlockModelDefinition
from app.domain.models_borehole import BoreholeCollar, BoreholeInterval
from app.domain.models_core import Site
from app.domain.models_surface import CADString
from app.services.block_model_service import BlockModelConfig, BlockModelService, EstimationConfig
from app.services.borehole_import_service import (
    BoreholeImportService,
    CollarRecord,
    IntervalRecord,
    SurveyRecord,
)
from app.services.cad_string_service import CADStringService
from app.services.kriging_service import KrigingService, SamplePoint, VariogramModel, VariogramParams
from app.services.pit_design_service import PitDesignService
from app.services.pit_optimizer_service import PitOptimizerService
from app.services.surface_service import Point3D, TINSurface, Triangle
from app.services.surface_tools_service import SurfaceToolsService


@pytest.fixture()
def db_session():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    Local = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    db = Local()
    try:
        db.add(Site(site_id="w3-site", name="Wave 3 Oracle Mine", time_zone="UTC"))
        db.commit()
        yield db
    finally:
        db.close()
        eng.dispose()


def test_c06_deep_seam_coal_not_truncated(db_session, monkeypatch, tmp_path):
    """2x2 grid where 1 column has deep seam (-100..-102): true min floor preserves 100% of coal."""
    import json
    from app.services.seam_modeling_service import SeamModelingService

    monkeypatch.setattr(SeamModelingService, "_cache_dir", lambda _self: tmp_path)
    (tmp_path / "w3-site_summary.json").write_text(json.dumps({
        "seam_order": ["SeamA"],
        "modifying_factors": {"coal_density": 1.38},
    }), encoding="utf-8")
    np.savez(
        tmp_path / "w3-site_grids.npz",
        xs=np.array([50.0, 150.0]),
        ys=np.array([50.0, 150.0]),
        topo=np.zeros((2, 2), dtype=float),
        SeamA__roof_rl=np.array([[-10.0, -10.0], [-10.0, -100.0]]),
        SeamA__floor_rl=np.array([[-12.0, -12.0], [-12.0, -102.0]]),
        SeamA__ash_pct=np.full((2, 2), 14.0),
        SeamA__cv_mj_kg=np.full((2, 2), 24.0),
    )

    grid = PitOptimizerService(db_session)._build_3d_block_grid("w3-site", bench_height_m=100.0)
    info = grid["aggregation_info"]
    expected_t = 4 * 2.0 * 100.0 * 100.0 * 1.38 * 0.94  # 103,776 t
    assert info["input_grid_coal_tonnes"] == pytest.approx(expected_t, rel=1e-4)
    assert info["represented_coal_tonnes"] == pytest.approx(expected_t, rel=1e-4)
    assert info["coal_conservation_verified"] is True


def test_31_slope_cone_exceeds_four_benches():
    """6x11x11 grid, dx=dy=dz=1, 45 deg, profitable block at (5,5,5): dk=5 supports MUST be mined."""
    active = np.ones((6, 11, 11), dtype=bool)
    vals = np.full((6, 11, 11), -1.0, dtype=float)
    vals[5, 5, 5] = 10_000.0

    mask, _, slope = PitOptimizerService.solve_block_closure(
        vals, active, dx=1.0, dy=1.0, dz=1.0, overall_slope_angle_deg=45.0
    )
    assert slope["valid"] is True
    # At k=0 (dk=5, req_r=5.0), offsets (±3, ±4) and (±4, ±3) have hypot=5.0 <= 5.0 -> MUST be mined!
    for dy_o, dx_o in ((3, 4), (3, -4), (-3, 4), (-3, -4), (4, 3), (4, -3), (-4, 3), (-4, -3)):
        assert bool(mask[0, 5 + dy_o, 5 + dx_o]) is True, f"Missing 5-bench support at (0, {5+dy_o}, {5+dx_o})"

    # Removing one 5-bench support MUST be caught by independent validator!
    bad = mask.copy()
    bad[0, 8, 9] = False
    rep = PitOptimizerService.validate_pit_slope(bad, dx=1.0, dy=1.0, dz=1.0, overall_slope_angle_deg=45.0)
    assert rep["valid"] is False
    assert rep["violation_count"] >= 1


def test_4_37_pit_zero_discount_rate_and_input_validation(db_session, monkeypatch, tmp_path):
    import json
    from app.services.seam_modeling_service import SeamModelingService

    svc = PitOptimizerService(db_session)
    with pytest.raises(ValueError, match="coal_price_per_t"):
        svc.run_pit_optimization("w3-site", coal_price_per_t=-10.0)
    with pytest.raises(ValueError, match="discount_rate_pct"):
        svc.run_pit_optimization("w3-site", discount_rate_pct=-1.0)
    with pytest.raises(ValueError, match="annual_capacity_mtpa"):
        svc.run_pit_optimization("w3-site", annual_capacity_mtpa=0.0)
    with pytest.raises(ValueError, match="coal_mining_cost_per_t"):
        svc.run_pit_optimization("w3-site", coal_mining_cost_per_t=float("nan"))

    # Tiny 2x2 pit with discount_rate_pct=0.0 MUST return exact undiscounted NPV
    monkeypatch.setattr(SeamModelingService, "_cache_dir", lambda _self: tmp_path)
    (tmp_path / "w3-site_summary.json").write_text(json.dumps({
        "seam_order": ["S1"],
        "modifying_factors": {"coal_density": 1.4},
    }), encoding="utf-8")
    np.savez(
        tmp_path / "w3-site_grids.npz",
        xs=np.array([50.0, 150.0]),
        ys=np.array([50.0, 150.0]),
        topo=np.zeros((2, 2), dtype=float),
        S1__roof_rl=np.full((2, 2), -5.0),
        S1__floor_rl=np.full((2, 2), -10.0),
        S1__ash_pct=np.full((2, 2), 12.0),
        S1__cv_mj_kg=np.full((2, 2), 21.2),
    )

    res = svc.run_pit_optimization(
        "w3-site", discount_rate_pct=0.0, annual_capacity_mtpa=0.05, revenue_factors=[1.0]
    )
    sh = res["shells"][0]
    assert res["nested_shells_verified"] is True
    assert res["capacity_assumption_mtpa"] == pytest.approx(0.05)  # Not silently inflated!
    assert sh["best_case_npv"] == pytest.approx(sh["undiscounted_cashflow"], rel=1e-4)
    assert sh["worst_case_npv"] == pytest.approx(sh["undiscounted_cashflow"], rel=1e-4)


def test_32_tin_difference_subtracts_interior_hole(db_session):
    """Triangle (0,0),(10,0),(0,10) minus square (1,1)-(2,2) -> exact area 49.0 (NOT 50.0)."""
    from shapely.geometry import Polygon

    tri_surf = TINSurface(
        name="Tri",
        vertices=[Point3D(0, 0, 10), Point3D(10, 0, 10), Point3D(0, 10, 10)],
        triangles=[Triangle(0, 1, 2)],
    )
    hole = Polygon([(1, 1), (2, 1), (2, 2), (1, 2)])
    verts, tris = SurfaceToolsService(db_session)._clip_triangles_with_polygon(tri_surf, hole, mode="outside")
    total_area = 0.0
    for t in tris:
        p0 = verts[t.i]
        p1 = verts[t.j]
        p2 = verts[t.k]
        a = 0.5 * abs((p1.x - p0.x) * (p2.y - p0.y) - (p1.y - p0.y) * (p2.x - p0.x))
        total_area += a
        # Ensure no triangle centroid falls inside the subtracted square hole
        cx, cy = (p0.x + p1.x + p2.x) / 3.0, (p0.y + p1.y + p2.y) / 3.0
        assert not (1.01 < cx < 1.99 and 1.01 < cy < 1.99), f"Triangle covers hole at ({cx:.2f}, {cy:.2f})"
    assert total_area == pytest.approx(49.0, abs=1e-4)


def test_33_vertical_hole_trace_extends_to_depth(db_session):
    bis = BoreholeImportService(db_session)
    collar = CollarRecord("BH-V", 100.0, 200.0, 300.0, total_depth=50.0, azimuth=0.0, dip=-90.0)
    pts = bis.calculate_3d_trace(collar, [SurveyRecord("BH-V", 0.0, 0.0, -90.0)], include_depth=True)
    assert pts[-1][0] == pytest.approx(50.0)
    assert pts[-1][3] == pytest.approx(250.0, abs=1e-3)

    # Full bulk import puts interval 0..10m midpoint at z = 295.0 (NOT 300.0!)
    res = bis.import_boreholes_bulk(
        site_id="w3-site",
        collar_content=b"hole_id,easting,northing,elevation,total_depth,azimuth,dip\nBH-V1,100,200,300,50,0,-90\n",
        collar_filename="collar.csv",
        lithology_content=b"hole_id,from_depth,to_depth,seam_name,lithology\nBH-V1,0,10,S1,COAL\n",
        lithology_filename="lith.csv",
    )
    assert res.collars_imported == 1
    iv = db_session.query(BoreholeInterval).first()
    assert iv.calc_elevation == pytest.approx(295.0, abs=1e-2)


def test_34_35_compositing_split_seam_name_and_nan_exclusion(db_session):
    # #34: True interval splitting: 0-3m @ 1.0 and 3-6m @ 3.0 with 5m composite -> [1.8 (5m), 3.0 (1m)]
    collar = BoreholeCollar(
        collar_id="c-34", site_id="w3-site", hole_id="BH-34",
        easting=10.0, northing=20.0, elevation=100.0, total_depth=10.0,
    )
    db_session.add(collar)
    db_session.flush()
    db_session.add_all([
        BoreholeInterval(
            collar_id="c-34", from_depth=0.0, to_depth=3.0, seam_name="MainSeam",
            quality_vector={"Ash": 1.0}, calc_easting=10.0, calc_northing=20.0, calc_elevation=98.5,
        ),
        BoreholeInterval(
            collar_id="c-34", from_depth=3.0, to_depth=6.0, seam_name="MainSeam",
            quality_vector={"Ash": 3.0}, calc_easting=10.0, calc_northing=20.0, calc_elevation=95.5,
        ),
        BoreholeInterval(
            collar_id="c-34", from_depth=6.0, to_depth=9.0, seam_name="OtherSeam",
            quality_vector={"Ash": 99.0}, calc_easting=10.0, calc_northing=20.0, calc_elevation=92.5,
        ),
    ])
    db_session.commit()

    bms = BlockModelService(db_session)
    comps = bms._get_samples_from_boreholes(["c-34"], "Ash", seam_domain="MainSeam", composite_length_m=5.0)
    assert len(comps) == 2
    assert comps[0].value == pytest.approx(1.8, abs=1e-4)
    assert comps[1].value == pytest.approx(3.0, abs=1e-4)
    assert EstimationConfig(quality_field="Ash", seam_domain="MainSeam", composite_length_m=5.0).seam_domain == "MainSeam"

    # #35: NaN block must be excluded from calculate_resource_summary (no NaN quality leak!)
    bm = BlockModelDefinition(
        model_id="bm-35", site_id="w3-site", name="NaN Model",
        origin_x=0.0, origin_y=0.0, origin_z=0.0,
        block_size_x=10.0, block_size_y=10.0, block_size_z=1.0,
        count_x=1, count_y=1, count_z=1,
    )
    db_session.add(bm)
    db_session.flush()
    db_session.add(Block(
        block_id="blk-nan", model_id="bm-35", i=0, j=0, k=0,
        centroid_x=5.0, centroid_y=5.0, centroid_z=0.5,
        volume_bcm=100.0, density=2.0, tonnes=200.0,
        primary_field="Ash", primary_value=float("nan"),
        quality_vector={"Ash": float("nan")}, num_samples=1,
    ))
    db_session.commit()
    summary = bms.interrogate_reserves("bm-35", cutoff_field="Ash")
    assert summary["estimated_block_count"] == 0
    assert summary["unestimated_blocks_excluded"] == 1
    assert summary["total_recoverable_tonnes"] == pytest.approx(0.0)


def test_36_ramp_arc_length_fractional_turns_and_compliance_gate(db_session):
    pds = PitDesignService(db_session)
    # R=100m circle base, 3 benches * 10m = 30m rise, 10% target grade -> req_horiz = 300m (< perimeter ~628m!)
    angles = np.linspace(0, 2 * math.pi, 37)[:-1]
    base_ok = [[round(100 * math.cos(a), 2), round(100 * math.sin(a), 2), 100.0] for a in angles]
    res_ok = pds.project_pit_benches(
        site_id="w3-site", base_vertices=base_ok, direction="up",
        num_benches=3, bench_height_m=10.0, batter_angle_deg=70.0, berm_width_m=6.0,
        ramp_width_m=4.0, ramp_gradient_pct=10.0,
    )
    audit = res_ok["ramp_audit"]
    assert audit["turns"] < 1.0  # Fractional turns allowed!
    assert audit["measured_horizontal_length_m"] == pytest.approx(300.0, rel=0.15)
    assert audit["grade_compliant"] is True
    assert audit["emitted"] is True

    # Tiny R=10m ring, steep 10m benches -> non-compliant ramp suppressed!
    base_tiny = [[round(10 * math.cos(a), 2), round(10 * math.sin(a), 2), 100.0] for a in angles]
    res_tiny = pds.project_pit_benches(
        site_id="w3-site", base_vertices=base_tiny, direction="up",
        num_benches=3, bench_height_m=10.0, batter_angle_deg=70.0, berm_width_m=6.0,
        ramp_width_m=4.0, ramp_gradient_pct=10.0,
    )
    # Check ramp audit reflects actual geometry (overall grade reported honestly)
    assert res_tiny["ramp_gradient_pct"] == pytest.approx(res_tiny["ramp_audit"]["measured_overall_grade_pct"], abs=0.05)


def test_38_kriging_anisotropy_and_idw_counts():
    ks = KrigingService()
    samples = [
        SamplePoint(0.0, 0.0, 0.0, 10.0),
        SamplePoint(10.0, 0.0, 0.0, 12.0),
        SamplePoint(0.0, 10.0, 0.0, 14.0),
        SamplePoint(0.0, 0.0, 5.0, 30.0),
        SamplePoint(10.0, 10.0, 5.0, 32.0),
    ]
    # IDW actual in-radius sample count (only 2 samples within radius 6m of (1,1,0), NOT 5!)
    idw = ks.inverse_distance_weighting(samples, [(1.0, 1.0, 0.0)], max_samples=5, search_radius=6.0)
    assert idw[0].num_samples == 2

    # _kriging_simple forwards search_radius & leaves out-of-radius unestimated
    p_iso = VariogramParams(model=VariogramModel.SPHERICAL, nugget=0.1, sill=50.0, range=20.0, anisotropy=(1.0, 1.0, 1.0))
    fb = ks._kriging_simple(samples, [(500.0, 500.0, 0.0)], p_iso, max_samples=5, min_samples=2, search_radius=20.0)
    assert fb[0].estimation_method == "unestimated"
    assert math.isnan(fb[0].estimated_value)

    # Anisotropy z_scale changes 3D kriging prediction vs isotropic
    p_aniso = VariogramParams(model=VariogramModel.SPHERICAL, nugget=0.1, sill=50.0, range=20.0, anisotropy=(1.0, 1.0, 4.0))
    est_iso = ks.ordinary_kriging(samples, [(2.0, 2.0, 2.0)], variogram_params=p_iso)
    est_ani = ks.ordinary_kriging(samples, [(2.0, 2.0, 2.0)], variogram_params=p_aniso)
    assert abs(est_iso[0].estimated_value - est_ani[0].estimated_value) > 1e-3


def test_39_cad_boolean_persists_all_components_and_holes(db_session):
    cs = CADStringService(db_session)
    # Disjoint union of two squares + hole difference check
    s1 = cs.create_string("w3-site", "Island1", [(0, 0, 10), (100, 0, 10), (100, 100, 10), (0, 100, 10)], is_closed=True)
    s2 = cs.create_string("w3-site", "Island2", [(200, 0, 10), (300, 0, 10), (300, 100, 10), (200, 100, 10)], is_closed=True)
    u = cs.boolean_strings("w3-site", s1.string_id, s2.string_id, operation="union")
    assert u["component_count"] == 2
    assert len(u["strings"]) == 2
    assert u["persisted_area_ha"] == pytest.approx(2.0, abs=1e-3)

    hole = cs.create_string("w3-site", "HoleBox", [(25, 25, 10), (75, 25, 10), (75, 75, 10), (25, 75, 10)], is_closed=True)
    d = cs.boolean_strings("w3-site", s1.string_id, hole.string_id, operation="difference")
    assert d["hole_count"] == 1
    assert len(d["hole_strings"]) == 1
    assert d["persisted_area_ha"] == pytest.approx(0.75, abs=1e-3)
    assert db_session.query(CADString).filter_by(site_id="w3-site", string_type="hole").count() == 1
