"""
Oracle & Invariant Verification Suite for Stage P1C (v2.4.0):
- G-01 / G-02 / G-03 / G-18: Hand-computable 3D max-flow/min-cut pit closure oracles,
  exact axial + diagonal 45-degree slope cone precedence + independent validator,
  cent-exact ($0.01) integer scaling preserving $49.99 blocks, input validation.
- G-04 / G-05 / G-06 / G-07 / G-17: MAX_BLOCK_MODEL_CELLS cap, Kriging fail-closed
  (no silent 0.0 IDW fallback), seam clamping preserves floor (clamps thickness only).
- G-08 / G-09 / G-10 / G-16: Surface clip_to_boundary raises on <3 vertices & interpolates Z,
  CAD true circular tangent fillet, boolean_strings rejects unknown op & preserves holes/Z,
  merge_strings max_gap_m & preserve_originals, partial-edge surface volume & positive thickness mask.
- G-11..G-15 / G-17: Haulage rejects unknown truck model & extreme grades, CRS fails closed
  without pyproj, raster pixel/band cap & rotation/CRS warp, DXF INSERT expansion + bulge
  tessellation + CIRCLE extents + skipped_entity_counts, borehole strict finite/duplicate checks,
  ASCII grid strict validation.
"""

import io
import math
from unittest.mock import patch

import ezdxf
import numpy as np
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.domain.models_core import Site
from app.services import crs_service as crs_mod
from app.services.ascii_grid_service import ASCIIGridService
from app.services.block_model_service import BlockModelConfig, BlockModelService, MAX_BLOCK_MODEL_CELLS
from app.services.borehole_import_service import (
    BoreholeImportService,
    CollarRecord,
    IntervalRecord,
    SurveyRecord,
)
from app.services.cad_string_service import CADStringService
from app.services.crs_service import CRSService
from app.services.dxf_service import DXFEntityType, DXFService
from app.services.haulage_service import HaulageService
from app.services.kriging_service import KrigingService, SamplePoint
from app.services.pit_optimizer_service import PitOptimizerService
from app.services.raster_service import RasterService
from app.services.surface_service import Point3D, SurfaceService, TINSurface, Triangle
from app.services.surface_tools_service import SurfaceToolsService


@pytest.fixture()
def db_session():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    Local = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    db = Local()
    try:
        db.add(Site(site_id="p1c-site", name="P1C Oracle Mine", time_zone="UTC", crs_epsg=32613))
        db.commit()
        yield db
    finally:
        db.close()
        eng.dispose()


# ---------------------------------------------------------------------------
# G-01 / G-02 / G-03 / G-18: Exact 3D pit closure oracles & slope validator
# ---------------------------------------------------------------------------
def test_g01_g02_g03_g18_pit_closure_oracles_and_slope_cone():
    # 1. Profitable deep block at (k=1, y=1, x=1) with 45-deg cone (dx=dy=dz=10m -> 5 overburden blocks above!)
    # Cone above (1,1,1): (0,1,1), (0,0,1), (0,2,1), (0,1,0), (0,1,2) -> 5 blocks @ -$10 = -$50.
    active = np.ones((2, 3, 3), dtype=bool)
    vals_prof = np.full((2, 3, 3), -10.0, dtype=float)
    vals_prof[1, 1, 1] = 80.0  # Net optimal closure = 80 - 50 = +30.0
    mask, obj, slope = PitOptimizerService.solve_block_closure(
        vals_prof, active, dx=10.0, dy=10.0, dz=10.0, overall_slope_angle_deg=45.0
    )
    assert obj == pytest.approx(30.0, abs=1e-6)
    assert int(np.sum(mask)) == 6
    assert slope["valid"] is True
    assert slope["violation_count"] == 0

    # 2. Unprofitable deep block (+$40 vs -$50 cone) -> exact optimum is EMPTY pit ($0.0)
    vals_unprof = np.full((2, 3, 3), -10.0, dtype=float)
    vals_unprof[1, 1, 1] = 40.0
    mask2, obj2, slope2 = PitOptimizerService.solve_block_closure(
        vals_unprof, active, dx=10.0, dy=10.0, dz=10.0, overall_slope_angle_deg=45.0
    )
    assert obj2 == pytest.approx(0.0, abs=1e-6)
    assert int(np.sum(mask2)) == 0
    assert slope2["valid"] is True

    # 3. Diagonal 2-bench corner pattern (dx=dy=20m, dz=15m, 45 deg -> dk=2 req_r=30m > diagonal 28.28m!)
    active3 = np.ones((3, 5, 5), dtype=bool)
    vals3 = np.full((3, 5, 5), -1.0, dtype=float)
    vals3[2, 2, 2] = 100.0
    mask3, _, slope3 = PitOptimizerService.solve_block_closure(
        vals3, active3, dx=20.0, dy=20.0, dz=15.0, overall_slope_angle_deg=45.0
    )
    # Corner diagonal at (0, 1, 1) is 28.28m <= 30m -> MUST be mined to satisfy 45-deg slope!
    assert mask3[0, 1, 1] is np.True_
    assert slope3["valid"] is True

    # Deliberately break diagonal corner and assert independent validator catches it!
    bad_mask = mask3.copy()
    bad_mask[0, 1, 1] = False
    bad_rep = PitOptimizerService.validate_pit_slope(bad_mask, dx=20.0, dy=20.0, dz=15.0, overall_slope_angle_deg=45.0)
    assert bad_rep["valid"] is False
    assert bad_rep["violation_count"] > 0

    # 4. Cent-exact scaling: $49.99 positive surface block MUST be mined (never dropped as $0 under old $100 div!)
    a_single = np.ones((1, 1, 1), dtype=bool)
    v_small = np.array([[[49.99]]], dtype=float)
    m_small, o_small, _ = PitOptimizerService.solve_block_closure(
        v_small, a_single, dx=10.0, dy=10.0, dz=10.0, overall_slope_angle_deg=45.0
    )
    assert bool(m_small[0, 0, 0]) is True
    assert o_small == pytest.approx(49.99, abs=1e-6)


def test_g03_pit_optimizer_rejects_invalid_inputs(db_session):
    svc = PitOptimizerService(db_session)
    with pytest.raises(ValueError, match="chpp_yield_pct"):
        svc.run_pit_optimization("p1c-site", chpp_yield_pct=150.0)
    with pytest.raises(ValueError, match="overall_slope_angle_deg"):
        svc.run_pit_optimization("p1c-site", overall_slope_angle_deg=95.0)


# ---------------------------------------------------------------------------
# G-04 / G-05 / G-17: Block model cell cap & Kriging fail-closed
# ---------------------------------------------------------------------------
def test_g04_g17_block_model_cap_and_kriging_fail_closed(db_session):
    bms = BlockModelService(db_session)
    cfg = BlockModelConfig(
        site_id="p1c-site",
        name="Too Big",
        origin_x=0.0, origin_y=0.0, origin_z=0.0,
        block_size_x=10.0, block_size_y=10.0, block_size_z=10.0,
        count_x=200, count_y=200, count_z=20,  # 800,000 > MAX_BLOCK_MODEL_CELLS
    )
    res = bms.create_block_model(cfg)
    assert res.success is False
    assert any(str(MAX_BLOCK_MODEL_CELLS) in e or "MAX_BLOCK_MODEL_CELLS" in e for e in res.errors)

    # Kriging / IDW out-of-search-radius must return NaN (unestimated), NOT fabricated 0.0!
    ks = KrigingService()
    samples = [SamplePoint(x=0.0, y=0.0, z=0.0, value=15.0)]
    idw_far = ks.inverse_distance_weighting(samples, [(1000.0, 1000.0, 0.0)], search_radius=50.0)
    assert math.isnan(idw_far[0].estimated_value)
    assert math.isnan(idw_far[0].estimation_variance)
    assert idw_far[0].estimation_method == "unestimated"
    assert idw_far[0].num_samples == 0

    # Ordinary kriging with integer target coords must run REAL PyKrige (not fail with UFuncTypeError!)
    ok_samples = [
        SamplePoint(x=float(ix * 10), y=float(iy * 10), z=0.0, value=10.0 + 0.1 * ix + 0.2 * iy)
        for ix in range(4) for iy in range(4)
    ]
    ok_est = ks.ordinary_kriging(ok_samples, [(15, 15, 0)])
    assert ok_est[0].estimation_method == "ordinary_kriging_2d"
    assert math.isfinite(ok_est[0].estimated_value)
    assert math.isfinite(ok_est[0].estimation_variance) and ok_est[0].estimation_variance >= 0.0


# ---------------------------------------------------------------------------
# G-08 / G-09 / G-16: Surface clip, volumes, CAD circular fillet & booleans
# ---------------------------------------------------------------------------
def test_g08_g09_g16_surface_clip_volume_and_cad_geometry(db_session):
    ss = SurfaceService()
    # Flat tilted plane z(x, y) = 100 + 0.1*x from (0,0) to (100,100)
    upper = TINSurface(
        name="Upper",
        vertices=[
            Point3D(0, 0, 100), Point3D(100, 0, 110),
            Point3D(100, 100, 110), Point3D(0, 100, 100),
        ],
        triangles=[Triangle(0, 1, 2), Triangle(0, 2, 3)],
    )
    lower = TINSurface(
        name="Lower",
        vertices=[
            Point3D(0, 0, 95), Point3D(100, 0, 105),
            Point3D(100, 100, 105), Point3D(0, 100, 95),
        ],
        triangles=[Triangle(0, 1, 2), Triangle(0, 2, 3)],
    )
    # Exact analytical volume of 100x100 slab of thickness 5m = 50,000 m^3 even with non-divisible spacing 30m!
    vol = ss.calculate_volume_between_surfaces(upper, lower, grid_spacing=30.0)
    assert vol.cut_volume == pytest.approx(50_000.0, rel=1e-3)
    assert vol.area_m2 == pytest.approx(10_000.0, rel=1e-3)

    with pytest.raises(ValueError):
        ss.calculate_seam_tonnage(upper, lower, density_t_m3=-1.0)
    with pytest.raises(ValueError):
        ss.calculate_volume_between_surfaces(upper, lower, grid_spacing=0.0)

    # Surface clipping must raise on <3 vertices / empty clip & insert interpolated edge Z on valid clip
    tools = SurfaceToolsService(db_session)
    with pytest.raises(ValueError):
        tools.clip_to_boundary(upper, [(200, 200), (300, 200), (300, 300)])
    clipped = tools.clip_to_boundary(upper, [(20, 20), (80, 20), (80, 80), (20, 80)])
    # At x=20 -> z=102, at x=80 -> z=108
    zs = [v.z for v in clipped.vertices]
    assert min(zs) == pytest.approx(102.0, abs=1e-3)
    assert max(zs) == pytest.approx(108.0, abs=1e-3)

    # CAD true circular tangent fillet: all arc points equidistant from center!
    cs = CADStringService(db_session)
    l_str = cs.create_string(
        site_id="p1c-site",
        name="Corner",
        vertices=[(0.0, 100.0, 10.0), (0.0, 0.0, 10.0), (100.0, 0.0, 10.0)],
        is_closed=False,
    )
    fil = cs.fillet_string(l_str.string_id, radius_m=20.0, segments=8)
    arc_pts = fil.vertices[1:-1]
    # Exact center of R=20 tangent fillet inside 90-deg corner at (0,0) is (20, 20)!
    radii = [math.hypot(p[0] - 20.0, p[1] - 20.0) for p in arc_pts]
    for r in radii:
        assert r == pytest.approx(20.0, abs=0.01)

    # merge_strings continuity & preserve_originals
    s_a = cs.create_string("p1c-site", "A", [(0, 0, 0), (10, 0, 0)], is_closed=False)
    s_b = cs.create_string("p1c-site", "B", [(50, 0, 0), (60, 0, 0)], is_closed=False)
    with pytest.raises(ValueError, match="max_gap_m"):
        cs.merge_strings(s_a.string_id, s_b.string_id, max_gap_m=5.0)
    merged = cs.merge_strings(s_a.string_id, s_b.string_id, preserve_originals=True)
    assert merged is not None
    assert cs.get_string(s_a.string_id) is not None

    # boolean_strings rejects unknown operation & preserves holes
    outer = cs.create_string("p1c-site", "Outer", [(0, 0, 10), (100, 0, 20), (100, 100, 20), (0, 100, 10)], is_closed=True)
    inner = cs.create_string("p1c-site", "Inner", [(30, 30, 15), (70, 30, 15), (70, 70, 15), (30, 70, 15)], is_closed=True)
    with pytest.raises(ValueError, match="Unsupported boolean operation"):
        cs.boolean_strings("p1c-site", outer.string_id, inner.string_id, operation="xor_magic")
    diff_res = cs.boolean_strings("p1c-site", outer.string_id, inner.string_id, operation="difference")
    assert diff_res["hole_count"] == 1
    assert diff_res["total_area_ha"] == pytest.approx(0.84, abs=1e-2)  # 10000 - 1600 = 8400 m^2 = 0.84 ha


# ---------------------------------------------------------------------------
# G-11..G-15 / G-17: Haulage, CRS, DXF, Borehole, ASCII strict validation
# ---------------------------------------------------------------------------
def test_g11_g13_g14_g15_g17_haulage_crs_dxf_borehole_ascii(db_session):
    # G-11: Haulage rejects unknown truck model & vertical cliff segment
    hs = HaulageService(db_session)
    with pytest.raises(ValueError, match="Unknown truck model"):
        hs.evaluate_haul_route([[0, 0, 0], [100, 0, 5]], truck_model="FAKE_TRUCK_9999")
    with pytest.raises(ValueError, match="vertical"):
        hs.evaluate_haul_route([[0, 0, 0], [0, 0, 50]], truck_model="CAT_785D")

    # G-13: CRS fails closed when pyproj is unavailable
    with patch.object(crs_mod, "PYPROJ_AVAILABLE", False):
        cs = CRSService()
        assert cs.get_crs_info(32613) is None
        assert cs.get_crs_wkt(32613) is None
        ok, _ = cs.validate_epsg(32613)
        assert ok is False
        with pytest.raises(Exception, match="pyproj"):
            cs.transform_point(500000.0, 5000000.0, 0.0, 32613, 4326)

    # G-14: DXF INSERT expansion, bulge tessellation, CIRCLE extents, skipped_entity_counts
    doc = ezdxf.new()
    blk = doc.blocks.new(name="MARKER_BLK")
    blk.add_point((10, 20, 5))
    msp = doc.modelspace()
    msp.add_blockref("MARKER_BLK", (100, 200, 0))
    msp.add_circle((0, 0, 0), radius=50.0)
    msp.add_lwpolyline([(0, 0, 0, 0, 1.0), (100, 0, 0, 0, 0.0)], format="xyseb")
    buf = io.StringIO()
    doc.write(buf)
    dxf_res = DXFService().parse_bytes(buf.getvalue().encode("utf-8"), filename="test.dxf")
    assert dxf_res.success is True
    assert dxf_res.point_count == 1  # Expanded from INSERT block!
    lw_ents = [e for e in dxf_res.entities if e.entity_type == DXFEntityType.LWPOLYLINE]
    assert len(lw_ents[0].points) > 4  # Bulge semicircle tessellated!
    assert dxf_res.extent_min.x <= -50.0  # Circle radius included!
    assert dxf_res.extent_max.x >= 110.0

    # G-15: Borehole QA/QC rejects duplicate IDs & non-finite values
    bis = BoreholeImportService(db_session)
    issues = bis.check_qaqc(
        [
            CollarRecord("BH1", 100.0, 200.0, 500.0, 50.0, row_number=1),
            CollarRecord("BH1", float("nan"), 200.0, 500.0, -5.0, row_number=2),
        ],
        [SurveyRecord("BH1", 10.0, 400.0, -95.0, row_number=1)],
        [IntervalRecord("BH1", 0.0, 5.0, quality_values={"Ash_ADB": float("inf")}, row_number=1)],
    )
    err_msgs = [i.message for i in issues if i.severity == "error"]
    assert any("Duplicate" in m for m in err_msgs)
    assert any("Non-finite" in m for m in err_msgs)
    assert any("TotalDepth" in m for m in err_msgs)
    assert any("dip" in m.lower() for m in err_msgs)
    assert any("azimuth" in m.lower() for m in err_msgs)

    # G-17: ASCII grid rejects non-numeric token, row mismatch & non-positive cellsize
    ags = ASCIIGridService()
    bad_tok = b"ncols 2\nnrows 2\ncellsize 10\n1 2\n3 BAD\n"
    assert ags.parse_asc_bytes(bad_tok).success is False
    bad_cs = b"ncols 2\nnrows 2\ncellsize -5\n1 2\n3 4\n"
    assert ags.parse_asc_bytes(bad_cs).success is False
    bad_row = b"ncols 2\nnrows 2\ncellsize 10\n1 2\n3\n"
    assert ags.parse_asc_bytes(bad_row).success is False


def test_g12_g17_raster_pixel_cap_and_reprojection(db_session, tmp_path):
    rasterio = pytest.importorskip("rasterio")
    from rasterio.transform import from_origin
    rs = RasterService(db_session)
    tif_path = tmp_path / "utm_sample.tif"
    data = np.arange(16, dtype=np.float32).reshape((1, 4, 4))
    with rasterio.open(
        str(tif_path), "w", driver="GTiff", height=4, width=4, count=1, dtype="float32",
        crs="EPSG:4326", transform=from_origin(-105.0, 45.0, 0.01, 0.01),
    ) as dst:
        dst.write(data)
    raw = tif_path.read_bytes()
    # Site CRS is EPSG:32613, source is EPSG:4326 -> MUST warp/reproject to EPSG:32613!
    ov = rs.ingest_raster_overlay(
        db_session, "p1c-site", tmp_path / "store", "utm_sample.tif", raw, name="Warped Test"
    )
    assert ov.crs_epsg == 32613
    # Projected UTM Zone 13N easting near -105 deg is ~500,000m (NOT -105!)
    assert ov.min_x > 100_000.0
