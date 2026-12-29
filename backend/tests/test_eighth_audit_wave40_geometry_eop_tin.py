"""Wave 40 (v2.51.0) regression tests: conformal PSLG EOP, exact plane clipping,
indexed TIN + degenerate-triangle guard, conformal pit carving, MultiPolygon
cut/fill & pit ops, GeoTIFF/.asc bounds, kriging allow_idw_fallback & 0-block fail,
SurpacPoint CRS transform, fractional seam reserves, and breakline CDT.
"""

from __future__ import annotations

import io
import json
import math
import time
import uuid
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.domain.models_block_model import Block, BlockModelDefinition
from app.domain.models_borehole import BoreholeCollar, BoreholeInterval
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Role, Site, User, UserSiteAccess
from app.domain.models_resource import Activity, ActivityArea, MaterialType
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_surface import Surface
from app.domain.models_surface_history import SurfaceVersion
from app.main import app
from app.services.auth_service import AuthService
from app.services.block_model_service import BlockModelService, EstimationConfig
from app.services.pit_design_service import PitDesignService
from app.services.playback_4d_service import Playback4DService
from app.services.seam_modeling_service import SeamModelingService
from app.services.security import session_manager
from app.services.surface_history_service import SurfaceHistoryService
from app.services.surface_service import Point3D, SurfaceService, TINSurface, Triangle


@pytest.fixture()
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


def _auth_headers(db, site_id: str, role_name: str = "admin"):
    uid = f"w40-{uuid.uuid4().hex[:8]}"
    uname = f"w40_{uuid.uuid4().hex[:8]}"
    u = User(
        user_id=uid,
        username=uname,
        email=f"{uname}@example.com",
        password_hash=AuthService.get_password_hash("StrongPass!123"),
        is_active=True,
    )
    db.add(u)
    db.flush()
    role = db.query(Role).filter(Role.name == role_name).first()
    if not role:
        role = Role(name=role_name)
        db.add(role)
        db.flush()
    u.roles.append(role)
    db.add(UserSiteAccess(user_id=uid, site_id=site_id, access_level=role_name))
    db.commit()
    sess = session_manager.create_session(db, user_id=uid, ip_address="127.0.0.1", user_agent="pytest")
    tok = AuthService.create_access_token(
        {"sub": uname, "user_id": uid, "roles": [role_name], "session_id": sess.session_id}
    )
    return {"Authorization": f"Bearer {tok}"}


def _make_site(db, name: str = "W40 Test Site") -> Site:
    s = Site(site_id=str(uuid.uuid4()), name=name, time_zone="UTC")
    db.add(s)
    db.flush()
    return s


def test_indexed_tin_degenerate_triangle_guard_and_perf(db_session):
    """P2: Degenerate collinear triangles never hijack query_elevation; STRtree stays fast."""
    svc = SurfaceService(db_session)
    verts = [
        Point3D(0.0, 0.0, 999.0),
        Point3D(5.0, 5.0, 999.0),
        Point3D(10.0, 10.0, 999.0),
        Point3D(0.0, 0.0, 100.0),
        Point3D(100.0, 0.0, 100.0),
        Point3D(100.0, 100.0, 200.0),
        Point3D(0.0, 100.0, 200.0),
    ]
    tris = [
        Triangle(0, 1, 2),  # Collinear degenerate triangle!
        Triangle(3, 4, 5),
        Triangle(3, 5, 6),
    ]
    tin = TINSurface(name="DegenerateTest", vertices=verts, triangles=tris)
    assert svc.query_elevation(tin, 50.0, 50.0) == pytest.approx(150.0, abs=1e-6)
    assert svc.query_elevation(tin, 200.0, 200.0) is None
    assert svc._point_in_triangle(50.0, 50.0, 0.0, 0.0, 5.0, 5.0, 10.0, 10.0) is False

    bad_tin = TINSurface(name="BadIdx", vertices=verts, triangles=[Triangle(-1, 3, 4)])
    val = svc.validate_surface(bad_tin)
    assert val["valid"] is False
    assert any("out of range" in e for e in val["errors"])

    grid = np.zeros((40, 40), dtype=float)
    for r in range(40):
        for c in range(40):
            grid[r, c] = 100.0 + 0.5 * c + 0.3 * r
    big_tin = svc.create_tin_from_grid(grid, 0.0, 0.0, 10.0, name="PerfGrid")
    t0 = time.perf_counter()
    for q in range(250):
        z = svc.query_elevation(big_tin, 15.0 + (q % 30) * 10.0, 15.0 + (q // 30) * 20.0)
        assert z is not None
    elapsed = time.perf_counter() - t0
    assert elapsed < 1.5, f"Indexed query_elevation too slow: {elapsed:.3f}s"


def test_breakline_tin_preserves_ridge_edge(db_session):
    """Constrained Delaunay triangulation preserves explicit breakline ridge edges."""
    svc = SurfaceService(db_session)
    pts = [
        (0.0, 0.0, 100.0),
        (100.0, 0.0, 100.0),
        (100.0, 100.0, 100.0),
        (0.0, 100.0, 100.0),
    ]
    ridge = [(10.0, 50.0, 150.0), (90.0, 50.0, 150.0)]
    tin = svc.create_tin_with_breaklines(pts, [ridge], name="RidgeTIN")
    idx_a = next(i for i, v in enumerate(tin.vertices) if math.hypot(v.x - 10.0, v.y - 50.0) < 1e-4)
    idx_b = next(i for i, v in enumerate(tin.vertices) if math.hypot(v.x - 90.0, v.y - 50.0) < 1e-4)
    edges = {
        (min(t.i, t.j), max(t.i, t.j)) for t in tin.triangles
    } | {
        (min(t.j, t.k), max(t.j, t.k)) for t in tin.triangles
    } | {
        (min(t.k, t.i), max(t.k, t.i)) for t in tin.triangles
    }
    assert (min(idx_a, idx_b), max(idx_a, idx_b)) in edges
    assert svc.query_elevation(tin, 50.0, 50.0) == pytest.approx(150.0, abs=1e-4)


def test_eop_conformal_sloping_partial_cut_watertight(db_session):
    """GEO-8-01 & GEO-8-02: Sloping partial cut clips exactly at z_i(x,y)=z_k, conformal, 0 T-junctions."""
    site = _make_site(db_session, "W40 EOP")
    cal = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="Cal", period_granularity_type="Month")
    db_session.add(cal)
    db_session.flush()
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    p1 = Period(
        period_id=str(uuid.uuid4()),
        calendar_id=cal.calendar_id,
        name="M1",
        sequence=1,
        start_datetime=t0,
        end_datetime=t0 + timedelta(days=30),
        duration_hours=720.0,
    )
    db_session.add(p1)
    db_session.flush()

    surf = Surface(
        surface_id=str(uuid.uuid4()),
        site_id=site.site_id,
        name="SlopingDTM",
        surface_type="terrain",
        source_type="manual",
    )
    surf.set_geometry(
        [(0.0, 0.0, 100.0), (100.0, 0.0, 120.0), (100.0, 100.0, 120.0), (0.0, 100.0, 100.0)],
        [(0, 1, 2), (0, 2, 3)],
    )
    db_session.add(surf)

    mat = MaterialType(site_id=site.site_id, name="Waste", category="Waste", reporting_group="Waste", default_density=2.2)
    act = Activity(site_id=site.site_id, name="Dig")
    db_session.add_all([mat, act])
    db_session.flush()

    # Block covers x=[20, 80] (terrain 104..116), cut floor at RL=110 (HALF below terrain, HALF above!)
    area = ActivityArea(
        area_id=str(uuid.uuid4()),
        site_id=site.site_id,
        name="PartialHillCut",
        activity_id=act.activity_id,
        geometry={
            "polygon": [[20.0, 20.0], [80.0, 20.0], [80.0, 80.0], [20.0, 80.0]],
            "top_rl": 116.0,
            "bottom_rl": 110.0,
        },
        slice_states=[{
            "index": 0,
            "status": "Available",
            "quantity": 10000.0,
            "material_type_id": mat.material_type_id,
        }],
        bench_level="110",
        elevation_rl=110.0,
        priority=1,
    )
    db_session.add(area)
    sv = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="V1", status="Draft")
    db_session.add(sv)
    db_session.flush()
    task = Task(
        task_id=str(uuid.uuid4()),
        schedule_version_id=sv.version_id,
        period_id=p1.period_id,
        activity_id=act.activity_id,
        activity_area_id=area.area_id,
        planned_quantity=10000.0,
    )
    db_session.add(task)
    db_session.commit()

    svc = Playback4DService(db_session)
    eop = svc.build_eop_surface(sv.version_id, p1.period_id)
    audit = eop["manifold_audit"]
    assert audit["degenerate_triangles"] == 0
    assert audit["duplicate_index_triangles"] == 0
    assert audit["non_manifold_edges"] == 0
    assert audit["t_junction_count"] == 0
    assert audit["is_conformal"] is True
    assert eop["depressed_vertex_count"] > 0

    for vx, vy, vz in eop["vertices"]:
        terrain_z = 100.0 + 0.2 * vx
        assert vz <= terrain_z + 1e-2, f"Floating vertex above terrain: ({vx}, {vy}, {vz}) > {terrain_z}"
    has_cut_floor = any(vx >= 79.0 and abs(vz - 110.0) < 1e-2 for vx, vy, vz in eop["vertices"])
    assert has_cut_floor, "Expected uphill half of partial cut block to be excavated down to RL 110"


def test_carve_pit_concave_conformal_and_multipolygon_cut_fill(db_session):
    """GEO-8-04 & GEO-8-05: Concave CDT carving preserves crest; MultiPolygon cut/fill integrates all parts."""
    site = _make_site(db_session, "W40 Carve")
    surf_svc = SurfaceService(db_session)
    grid = np.full((11, 11), 100.0, dtype=float)
    topo = surf_svc.create_tin_from_grid(grid, 0.0, 0.0, 10.0, name="FlatTopo")
    topo_id = surf_svc.save_surface(topo, site.site_id, source_type="manual")

    pit = TINSurface(
        name="Pit",
        vertices=[Point3D(20, 20, 80), Point3D(80, 20, 80), Point3D(80, 80, 80), Point3D(20, 80, 80)],
        triangles=[Triangle(0, 1, 2), Triangle(0, 2, 3)],
        surface_type="pit_design",
    )
    pit_id = surf_svc.save_surface(pit, site.site_id, source_type="pit_design")

    l_ring = [[20, 20], [80, 20], [80, 45], [45, 45], [45, 80], [20, 80]]
    pds = PitDesignService(db_session)
    res = pds.carve_pit_into_surface(site.site_id, topo_id, pit_id, outer_ring_2d=l_ring)
    carved = surf_svc.load_surface(res["surface_id"])
    assert carved is not None
    assert surf_svc.query_elevation(carved, 30.0, 60.0) is None
    assert surf_svc.query_elevation(carved, 65.0, 65.0) == pytest.approx(100.0, abs=1e-4)

    lower = surf_svc.create_tin_from_grid(np.full((11, 11), 90.0, dtype=float), 0.0, 0.0, 10.0, name="Lower")
    mp_geojson = {
        "type": "MultiPolygon",
        "coordinates": [
            [[[10, 10], [30, 10], [30, 30], [10, 30], [10, 10]]],
            [[[60, 60], [80, 60], [80, 80], [60, 80], [60, 60]]],
        ],
    }
    vol = surf_svc.calculate_volume_between_surfaces(topo, lower, grid_spacing=5.0, boundary=mp_geojson)
    assert vol.area_m2 == pytest.approx(800.0, abs=1e-3)
    assert vol.cut_volume == pytest.approx(8000.0, abs=1e-2)

    lower_id = surf_svc.save_surface(lower, site.site_id, source_type="manual")
    v1 = SurfaceVersion(
        version_id=str(uuid.uuid4()), surface_id=topo_id, version_number=1, version_name="V1",
        version_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    v2 = SurfaceVersion(
        version_id=str(uuid.uuid4()), surface_id=lower_id, version_number=2, version_name="V2",
        version_date=datetime(2026, 2, 1, tzinfo=timezone.utc),
    )
    db_session.add_all([v1, v2])
    db_session.commit()
    cmp_res = SurfaceHistoryService(db_session).compare_surfaces(v1.version_id, v2.version_id, boundary_geojson=mp_geojson)
    assert cmp_res.cut_volume_bcm == pytest.approx(8000.0, abs=1e-1)


def test_asc_half_pixel_and_geotiff_west_up_orientation(db_session):
    """GEO-8-07: .asc origin adds +0.5*cellsize; west-up GeoTIFF flips horizontally."""
    site = _make_site(db_session, "W40 Raster")
    hdrs = _auth_headers(db_session, site.site_id)
    client = TestClient(app)

    asc_text = (
        "ncols 3\n"
        "nrows 3\n"
        "xllcorner 100.0\n"
        "yllcorner 200.0\n"
        "cellsize 10.0\n"
        "NODATA_value -9999\n"
        "10 20 30\n"
        "10 20 30\n"
        "10 20 30\n"
    )
    resp = client.post(
        "/surfaces/import/file",
        headers=hdrs,
        data={"site_id": site.site_id, "name": "AscHalfPx"},
        files={"file": ("grid.asc", asc_text.encode("utf-8"), "text/plain")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["extent_min"][0] == pytest.approx(105.0, abs=1e-3)
    assert body["extent_min"][1] == pytest.approx(205.0, abs=1e-3)
    assert body["extent_max"][0] == pytest.approx(125.0, abs=1e-3)
    assert body["extent_max"][1] == pytest.approx(225.0, abs=1e-3)

    rasterio = pytest.importorskip("rasterio")
    from rasterio.transform import Affine
    arr = np.array([[30.0, 20.0, 10.0], [30.0, 20.0, 10.0], [30.0, 20.0, 10.0]], dtype=np.float32)
    buf = io.BytesIO()
    with rasterio.open(
        buf, "w", driver="GTiff", height=3, width=3, count=1, dtype="float32",
        transform=Affine(-10.0, 0.0, 130.0, 0.0, -10.0, 230.0),
    ) as dst:
        dst.write(arr, 1)
    r_tif = client.post(
        "/surfaces/import/file",
        headers=hdrs,
        data={"site_id": site.site_id, "name": "WestUpTif"},
        files={"file": ("west_up.tif", buf.getvalue(), "image/tiff")},
    )
    assert r_tif.status_code == 200, r_tif.text
    surf_svc = SurfaceService(db_session)
    tin = surf_svc.load_surface(r_tif.json()["surface_id"])
    assert surf_svc.query_elevation(tin, 105.0, 215.0) == pytest.approx(10.0, abs=0.5)
    assert surf_svc.query_elevation(tin, 125.0, 215.0) == pytest.approx(30.0, abs=0.5)


def test_block_model_zero_blocks_fails_and_allow_idw_fallback_wired(db_session):
    """GEO-7-06: 0-block estimation never marks Completed; allow_idw_fallback wires end-to-end."""
    site = _make_site(db_session, "W40 BM")
    collars = []
    for i, (x, y, val) in enumerate([(0, 0, 10.0), (50, 0, 12.0), (0, 50, 14.0), (50, 50, 16.0), (25, 25, 13.0)]):
        c = BoreholeCollar(
            collar_id=str(uuid.uuid4()), site_id=site.site_id, hole_id=f"BH{i}",
            easting=float(x), northing=float(y), elevation=100.0, total_depth=20.0,
        )
        iv = BoreholeInterval(
            interval_id=str(uuid.uuid4()), collar_id=c.collar_id,
            from_depth=0.0, to_depth=10.0, lithology_code="COAL",
            quality_vector={"ash_pct": val},
            calc_easting=float(x), calc_northing=float(y), calc_elevation=95.0,
        )
        db_session.add_all([c, iv])
        collars.append(c.collar_id)

    bm = BlockModelDefinition(
        model_id=str(uuid.uuid4()), site_id=site.site_id, name="EmptyBM",
        origin_x=0.0, origin_y=0.0, origin_z=80.0,
        block_size_x=10.0, block_size_y=10.0, block_size_z=10.0,
        count_x=1, count_y=1, count_z=1, status="Draft",
    )
    db_session.add(bm)
    db_session.commit()

    bm_svc = BlockModelService(db_session)
    r0 = bm_svc.estimate_grades(bm.model_id, collars, EstimationConfig(quality_field="ash_pct", method="kriging"))
    assert r0.success is False
    assert any("0 blocks" in e for e in r0.errors)

    blk = Block(
        block_id=str(uuid.uuid4()), model_id=bm.model_id, i=0, j=0, k=0,
        centroid_x=500.0, centroid_y=500.0, centroid_z=95.0,
        density=1.4,
    )
    db_session.add(blk)
    db_session.commit()

    r_strict = bm_svc.estimate_grades(
        bm.model_id, collars,
        EstimationConfig(quality_field="ash_pct", method="kriging", search_radius=5.0, allow_idw_fallback=False),
    )
    assert r_strict.success is True
    assert r_strict.blocks_estimated == 0
    assert bm.status == "Draft"
    from app.domain.models_block_model import BlockModelRun
    run_strict = db_session.query(BlockModelRun).filter(BlockModelRun.run_id == r_strict.run_id).first()
    assert run_strict.status == "NoEstimates"

    blk.centroid_x = 1.0
    blk.centroid_y = 1.0
    db_session.commit()
    r_fb = bm_svc.estimate_grades(
        bm.model_id, collars,
        EstimationConfig(
            quality_field="ash_pct", method="kriging", min_samples=3,
            search_radius=5.0, allow_idw_fallback=True, run_cross_validation=False,
        ),
    )
    assert r_fb.success is True
    assert r_fb.blocks_estimated == 1
    assert any("IDW fallback" in w for w in r_fb.warnings)


def test_surpac_point_crs_transform_and_seam_fractional_reserves(db_session, tmp_path, monkeypatch):
    """SurpacPoint CRS transform uses .easting/.northing/.rl; seam reserves integrate fractional cells."""
    site = _make_site(db_session, "W40 Surpac")
    hdrs = _auth_headers(db_session, site.site_id)
    client = TestClient(app)
    str_data = (
        "MINEOPT,29-Dec-26,Test,\n"
        "0, 0.000, 0.000, 0.000, 0.000\n"
        "1, 7000000.0, 500000.0, 1200.0, A\n"
        "1, 7000100.0, 500100.0, 1210.0, B\n"
        "0, 0.000, 0.000, 0.000, END\n"
    )
    r = client.post(
        "/files/parse/surpac?source_crs=32735&target_crs=4326",
        headers=hdrs,
        files={"file": ("bench.str", str_data.encode("utf-8"), "text/plain")},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["strings"]) >= 1

    svc = SeamModelingService(db_session)
    monkeypatch.setattr(svc, "_cache_dir", lambda: tmp_path)
    xs = np.array([50.0, 150.0])
    ys = np.array([50.0, 150.0])
    shape = (2, 2)
    (tmp_path / f"{site.site_id}_summary.json").write_text(json.dumps({"seam_order": ["S1"]}), encoding="utf-8")
    np.savez(
        tmp_path / f"{site.site_id}_grids.npz",
        xs=xs,
        ys=ys,
        S1__valid_mask=np.ones(shape, dtype=bool),
        S1__insitu_t=np.full(shape, 10000.0),
        S1__loss_t=np.full(shape, 500.0),
        S1__dil_t=np.full(shape, 200.0),
        S1__rom_t=np.full(shape, 9700.0),
        S1__ob_bcm=np.full(shape, 20000.0),
        S1__ash_pct=np.full(shape, 18.0),
        S1__cv_mj_kg=np.full(shape, 24.0),
        S1__thickness_m=np.full(shape, 2.0),
        S1__meas_mask=np.ones(shape, dtype=bool),
        S1__ind_mask=np.zeros(shape, dtype=bool),
        S1__inf_mask=np.zeros(shape, dtype=bool),
    )
    res = svc.evaluate_polygon_reserves(site.site_id, [[10, 10], [60, 10], [60, 60], [10, 60]])
    assert res["rom_tonnes"] == pytest.approx(9700.0 * 0.25, abs=1.0)
    assert res["waste_bcm"] == pytest.approx(20000.0 * 0.25, abs=1.0)


def test_partial_terrain_pit_clipping_and_kriging_single_fit(db_session, monkeypatch):
    """GEO-8-04 partial-terrain pit clip handles overhanging pit cleanly; kriging fits variogram once."""
    site = _make_site(db_session, "W40 PartialClip")
    surf_svc = SurfaceService(db_session)
    # Terrain only covers [0, 100] x [0, 100] at RL 100
    grid = np.full((11, 11), 100.0, dtype=float)
    topo = surf_svc.create_tin_from_grid(grid, 0.0, 0.0, 10.0, name="HalfTopo")
    topo_id = surf_svc.save_surface(topo, site.site_id, source_type="manual")

    # Pit base partially overlaps terrain [60..140] x [20..80] (half overhangs outside terrain!)
    pds = PitDesignService(db_session)
    res = pds.project_pit_benches(
        site_id=site.site_id,
        base_vertices=[[60.0, 20.0, 100.0], [140.0, 20.0, 100.0], [140.0, 80.0, 100.0], [60.0, 80.0, 100.0]],
        bench_height_m=10.0,
        batter_angle_deg=65.0,
        berm_width_m=5.0,
        num_benches=2,
        clip_to_surface_id=topo_id,
        direction="down",
        name_prefix="PartialPit",
    )
    assert res["triangle_count"] > 0
    assert res["geometry_audit"]["vertices_above_terrain"] == 0
    assert res["geometry_audit"]["interior_samples_above_terrain"] == 0
    assert res["geometry_audit"]["triangles_dropped_outside_terrain"] > 0

    # Verify cross_validate fits variogram ONCE instead of N times
    from app.services.kriging_service import KrigingService, SamplePoint
    ksvc = KrigingService()
    fit_calls = []
    orig_fit = ksvc.auto_fit_variogram

    def _counting_fit(samples):
        fit_calls.append(len(samples))
        return orig_fit(samples)

    monkeypatch.setattr(ksvc, "auto_fit_variogram", _counting_fit)
    samples = [
        SamplePoint(x=0.0, y=0.0, z=10.0, value=12.0),
        SamplePoint(x=50.0, y=0.0, z=10.0, value=14.0),
        SamplePoint(x=0.0, y=50.0, z=10.0, value=15.0),
        SamplePoint(x=50.0, y=50.0, z=10.0, value=17.0),
        SamplePoint(x=25.0, y=25.0, z=10.0, value=14.5),
        SamplePoint(x=75.0, y=25.0, z=10.0, value=16.0),
    ]
    rmse = ksvc.cross_validate(samples, variogram_params=None, method="kriging", allow_idw_fallback=True)
    assert len(fit_calls) == 1, f"Expected single variogram fit, got {len(fit_calls)}"
    assert math.isfinite(rmse)


def test_wave40_round1_datum_zero_walls_collinear_breakline_and_seam_nan(db_session, tmp_path, monkeypatch):
    """Round-1 audit regressions: H1 datum-zero 0.0 RL bench walls, M2 collinear breakline split, M6 seam empty/NaN."""
    # H1: terrain at exactly z=0.0, block cut to z=-20.0 MUST emit vertical bench walls
    site = _make_site(db_session, "W40 DatumZero")
    cal = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="Cal0", period_granularity_type="Month")
    db_session.add(cal)
    db_session.flush()
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    p1 = Period(
        period_id=str(uuid.uuid4()), calendar_id=cal.calendar_id, name="M1", sequence=1,
        start_datetime=t0, end_datetime=t0 + timedelta(days=30), duration_hours=720.0,
    )
    db_session.add(p1)
    surf = Surface(
        surface_id=str(uuid.uuid4()), site_id=site.site_id, name="SeaLevelDTM",
        surface_type="terrain", source_type="manual",
    )
    surf.set_geometry(
        [(0.0, 0.0, 0.0), (100.0, 0.0, 0.0), (100.0, 100.0, 0.0), (0.0, 100.0, 0.0)],
        [(0, 1, 2), (0, 2, 3)],
    )
    mat = MaterialType(site_id=site.site_id, name="Waste", category="Waste", reporting_group="Waste", default_density=2.2)
    act = Activity(site_id=site.site_id, name="Dig")
    db_session.add_all([surf, mat, act])
    db_session.flush()
    area = ActivityArea(
        area_id=str(uuid.uuid4()), site_id=site.site_id, name="SubSeaCut", activity_id=act.activity_id,
        geometry={"polygon": [[20.0, 20.0], [80.0, 20.0], [80.0, 80.0], [20.0, 80.0]], "top_rl": 0.0, "bottom_rl": -20.0},
        slice_states=[{"index": 0, "status": "Available", "quantity": 5000.0, "material_type_id": mat.material_type_id}],
        bench_level="-20", elevation_rl=-20.0, priority=1,
    )
    sv = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="V0", status="Draft")
    db_session.add_all([area, sv])
    db_session.flush()
    db_session.add(Task(
        task_id=str(uuid.uuid4()), schedule_version_id=sv.version_id, period_id=p1.period_id,
        activity_id=act.activity_id, activity_area_id=area.area_id, planned_quantity=5000.0,
    ))
    db_session.commit()
    eop = Playback4DService(db_session).build_eop_surface(sv.version_id, p1.period_id)
    assert eop["manifold_audit"]["is_conformal"] is True
    # Confirm at least 8 vertical wall triangles connect z=0.0 down to z=-20.0
    wall_tris = [
        t for t in eop["triangles"]
        if len({round(eop["vertices"][i][2], 1) for i in t}) == 2
    ]
    assert len(wall_tris) >= 8, f"Expected vertical bench walls at datum zero, got {len(wall_tris)}"

    # M2: Breakline passing through a collinear interior vertex locks sub-edges
    ssvc = SurfaceService(db_session)
    pts = [(0.0, 0.0, 0.0), (100.0, 0.0, 0.0), (100.0, 100.0, 0.0), (0.0, 100.0, 0.0), (50.0, 50.0, 20.0)]
    bl1 = [(10.0, 50.0, 20.0), (90.0, 50.0, 20.0)]  # collinear through (50, 50)
    bl2 = [(50.0, 10.0, 0.0), (50.0, 40.0, 0.0)]
    tin_bl = ssvc.create_tin_with_breaklines(pts, [bl1, bl2], name="CollinearBL")
    edges = {
        (min(t.i, t.j), max(t.i, t.j)) for t in tin_bl.triangles
    } | {(min(t.j, t.k), max(t.j, t.k)) for t in tin_bl.triangles} | {(min(t.k, t.i), max(t.k, t.i)) for t in tin_bl.triangles}
    i_l = next(i for i, v in enumerate(tin_bl.vertices) if math.hypot(v.x - 10.0, v.y - 50.0) < 1e-4)
    i_m = next(i for i, v in enumerate(tin_bl.vertices) if math.hypot(v.x - 50.0, v.y - 50.0) < 1e-4)
    i_r = next(i for i, v in enumerate(tin_bl.vertices) if math.hypot(v.x - 90.0, v.y - 50.0) < 1e-4)
    assert (min(i_l, i_m), max(i_l, i_m)) in edges
    assert (min(i_m, i_r), max(i_m, i_r)) in edges

    # M6: Degenerate empty polygon returns zeroed reserves; NaN thickness never poisons JSON
    seam_svc = SeamModelingService(db_session)
    monkeypatch.setattr(seam_svc, "_cache_dir", lambda: tmp_path)
    (tmp_path / f"{site.site_id}_summary.json").write_text(json.dumps({"seam_order": ["S1"]}), encoding="utf-8")
    np.savez(
        tmp_path / f"{site.site_id}_grids.npz",
        xs=np.array([50.0, 150.0]), ys=np.array([50.0, 150.0]),
        S1__valid_mask=np.ones((2, 2), dtype=bool),
        S1__insitu_t=np.full((2, 2), 1000.0), S1__loss_t=np.zeros((2, 2)),
        S1__dil_t=np.zeros((2, 2)), S1__rom_t=np.full((2, 2), 1000.0),
        S1__ob_bcm=np.full((2, 2), 2000.0), S1__ash_pct=np.full((2, 2), 15.0),
        S1__cv_mj_kg=np.full((2, 2), 24.0),
        S1__thickness_m=np.array([[2.0, np.nan], [2.0, 2.0]]),
        S1__meas_mask=np.ones((2, 2), dtype=bool),
        S1__ind_mask=np.zeros((2, 2), dtype=bool), S1__inf_mask=np.zeros((2, 2), dtype=bool),
    )
    empty_res = seam_svc.evaluate_polygon_reserves(site.site_id, [[0, 0], [10, 0], [20, 0]])
    assert empty_res["rom_tonnes"] == 0.0
    nan_res = seam_svc.evaluate_polygon_reserves(site.site_id, [[0, 0], [200, 0], [200, 200], [0, 200]])
    assert math.isfinite(nan_res["seams"][0]["avg_thickness_m"])
    assert nan_res["seams"][0]["avg_thickness_m"] == pytest.approx(2.0, abs=1e-4)


def test_wave40_round2_empty_geojson_boundary_and_steep_carve(db_session):
    """Round-2 audit regressions: empty FeatureCollection / Feature(geometry=None) return 0.0 volume; steep pit carve stays watertight."""
    site = _make_site(db_session, "W40 R2")
    surf_svc = SurfaceService(db_session)
    # Steep 5:1 terrain slope
    grid = np.array([[5.0 * c for c in range(11)] for _ in range(11)], dtype=float)
    topo = surf_svc.create_tin_from_grid(grid, 0.0, 0.0, 10.0, name="SteepTop")
    lower = surf_svc.create_tin_from_grid(grid - 10.0, 0.0, 0.0, 10.0, name="SteepBot")
    topo_id = surf_svc.save_surface(topo, site.site_id, source_type="manual")
    lower_id = surf_svc.save_surface(lower, site.site_id, source_type="manual")
    v1 = SurfaceVersion(version_id=str(uuid.uuid4()), surface_id=topo_id, version_number=1, version_name="V1", version_date=datetime(2026, 1, 1, tzinfo=timezone.utc))
    v2 = SurfaceVersion(version_id=str(uuid.uuid4()), surface_id=lower_id, version_number=2, version_name="V2", version_date=datetime(2026, 2, 1, tzinfo=timezone.utc))
    db_session.add_all([v1, v2])
    db_session.commit()

    hs = SurfaceHistoryService(db_session)
    for bad_gj in (
        {"type": "FeatureCollection", "features": []},
        {"type": "Feature", "geometry": None, "properties": {}},
        {"type": "Polygon", "coordinates": [[[0, 0], [10, 0], [20, 0], [0, 0]]]},
        {"type": "Polygon", "coordinates": None},
        {"type": "Polygon", "coordinates": [[[0, 0], [10, 0]]]},
    ):
        c_res = hs.compare_surfaces(v1.version_id, v2.version_id, boundary_geojson=bad_gj)
        assert c_res.cut_volume_bcm == 0.0
        assert c_res.comparison_area_m2 == 0.0

    # Steep-slope carve with non-grid-aligned rim vertices stays non-degenerate & watertight
    pit = TINSurface(
        name="SteepPit",
        vertices=[Point3D(20.0004, 20.0004, -50), Point3D(60.0004, 20.0004, -50), Point3D(60.0004, 60.0004, -50), Point3D(20.0004, 60.0004, -50)],
        triangles=[Triangle(0, 1, 2), Triangle(0, 2, 3)],
        surface_type="pit_design",
    )
    pit_id = surf_svc.save_surface(pit, site.site_id, source_type="pit_design")
    carve_res = PitDesignService(db_session).carve_pit_into_surface(
        site.site_id, topo_id, pit_id,
        outer_ring_2d=[[20.0004, 20.0004], [60.0004, 20.0004], [60.0004, 60.0004], [20.0004, 60.0004]],
    )
    carved = surf_svc.load_surface(carve_res["surface_id"])
    assert carved is not None
    val = surf_svc.validate_surface(carved)
    assert val["valid"] is True
    assert val["stats"]["degenerate_triangles"] == 0

    # Round-3 M1: Fractional ridge crest keeps SINGLE shared Z across opposite slopes (no 4mm ridge tear!)
    ridge_tin = TINSurface(
        name="FracRidge",
        vertices=[
            Point3D(0.0, 0.0, 0.0),
            Point3D(20.0004, 0.0, 100.0),
            Point3D(40.0, 0.0, 0.0),
            Point3D(0.0, 40.0, 0.0),
            Point3D(20.0004, 40.0, 100.0),
            Point3D(40.0, 40.0, 0.0),
        ],
        triangles=[Triangle(0, 1, 4), Triangle(0, 4, 3), Triangle(1, 2, 5), Triangle(1, 5, 4)],
        surface_type="terrain",
    )
    rt_id = surf_svc.save_surface(ridge_tin, site.site_id, source_type="manual")
    tiny_pit = TINSurface(
        name="SmallCut",
        vertices=[Point3D(5, 5, -10), Point3D(10, 5, -10), Point3D(10, 10, -10), Point3D(5, 10, -10)],
        triangles=[Triangle(0, 1, 2), Triangle(0, 2, 3)],
        surface_type="pit_design",
    )
    tp_id = surf_svc.save_surface(tiny_pit, site.site_id, source_type="pit_design")
    c_ridge = PitDesignService(db_session).carve_pit_into_surface(site.site_id, rt_id, tp_id)
    cr = surf_svc.load_surface(c_ridge["surface_id"])
    crest_vs = [v for v in cr.vertices if abs(v.x - 20.0) < 0.01 and abs(v.y - 40.0) < 0.01]
    assert len(crest_vs) == 1 and crest_vs[0].z == pytest.approx(100.0, abs=1e-6)
