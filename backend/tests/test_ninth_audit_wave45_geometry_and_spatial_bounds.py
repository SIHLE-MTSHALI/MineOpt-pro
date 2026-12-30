"""Ninth Audit Wave 45 Oracle Tests — Conformal Clipping, Prismoidal Volumes, EOP Manifolds & Spatial Bounds.

Covers:
- GEO-8-04: Conformal 2D terrain-footprint clipping in project_pit_benches + non-tautological expected_cap_area_m2
- GEO-9-01: Vertical pillar Z-chain zip (0 T-junctions on staggered multi-RL blocks) + post-buffer(0) split registration
- GEO-9-02: MultiPolygon / GeometryCollection clipped edge-cell unpacking in compute_cut_fill_volume
- GEO-9-03: Exact triangle-pair prismoidal cut/fill volume integration in project_pit_benches (incl. Δz=0 split)
- GEO-9-04: Real _audit_mesh_manifold on both build_eop_surface early-return paths
- SEC-9-01: Finite/bounded coordinates across surface/string/haulage routes, atomic rollback, grid cell DoS budgets
- Missed Gaps M1, M2, M3, M5, M7
"""

from __future__ import annotations

import datetime as dt
import io
import math
import uuid

import pytest
from fastapi.testclient import TestClient
from shapely.geometry import Polygon as ShPolygon, box as sh_box
from shapely.ops import unary_union
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.domain.models_block_model import Block, BlockModelDefinition
from app.domain.models_borehole import BoreholeCollar, BoreholeInterval
from app.domain.models_calendar import Calendar, Period
from app.domain.models_resource import Activity, ActivityArea, MaterialType
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_core import Site
from app.domain.models_surface import Surface, SurfaceType
from app.main import app
from app.services.cad_string_service import CADStringService, StringGeometry, Vertex
from app.services.haulage_service import HaulageService
from app.services.pit_design_service import PitDesignService
from app.services.playback_4d_service import Playback4DService
from app.services.seam_modeling_service import SeamModelingService
from app.services.security import UserContext, get_current_user
from app.services.spatial_validation import (
    validate_coord_finite_bounded,
    validate_grid_cell_budget,
)
from app.services.surface_service import Point3D, SurfaceService, TINSurface, Triangle


@pytest.fixture()
def w45_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    site = Site(site_id="w45-site", name="Wave 45 Test Site")
    db.add(site)
    db.commit()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


@pytest.fixture()
def w45_client(w45_db):
    def _override_db():
        yield w45_db

    def _override_user():
        return UserContext(
            user_id="w45-admin",
            username="w45admin",
            email="w45@example.com",
            roles=["admin"],
            site_access=["w45-site"],
            session_id="w45-sess",
            token_exp=dt.datetime.utcnow() + dt.timedelta(hours=1),
            is_admin=True,
        )

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_user] = _override_user
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


def _make_grid_tin(name: str, x0: float, y0: float, x1: float, y1: float, nx: int, ny: int, z_fn) -> TINSurface:
    verts = []
    for j in range(ny + 1):
        y = y0 + (y1 - y0) * (j / ny)
        for i in range(nx + 1):
            x = x0 + (x1 - x0) * (i / nx)
            verts.append(Point3D(x=x, y=y, z=float(z_fn(x, y))))
    tris = []
    stride = nx + 1
    for j in range(ny):
        for i in range(nx):
            a = j * stride + i
            b = a + 1
            c = a + stride
            d = c + 1
            tris.append(Triangle(a, b, d))
            tris.append(Triangle(a, d, c))
    return TINSurface(name=name, vertices=verts, triangles=tris, surface_type=SurfaceType.TERRAIN.value)


# ---------------------------------------------------------------------------
# GEO-8-04 & GEO-9-03: Conformal terrain clipping + exact prismoidal volume
# ---------------------------------------------------------------------------


def test_geo8_04_partial_overlap_pit_conformally_clipped(w45_db):
    """Upward pit expanding beyond terrain box must clip triangles conformally with non-tautological cap area."""
    surf_svc = SurfaceService(w45_db)
    topo_tin = _make_grid_tin("SmallTopo", 15.0, 15.0, 85.0, 85.0, 4, 4, lambda x, y: 100.0)
    topo_id = surf_svc.save_surface(topo_tin, "w45-site", source_type="test")

    pds = PitDesignService(w45_db)
    base = [[20, 20, 80], [80, 20, 80], [80, 80, 80], [20, 80, 80]]
    res = pds.project_pit_benches(
        site_id="w45-site",
        base_vertices=base,
        direction="up",
        num_benches=3,
        bench_height_m=10.0,
        batter_angle_deg=60.0,
        berm_width_m=8.0,
        clip_to_surface_id=topo_id,
    )
    audit = res["geometry_audit"]
    assert audit["vertices_above_terrain"] == 0
    assert audit["triangles_clipped_to_terrain"] > 0
    assert audit["volume_basis"] == "exact_tin_prismoidal_clipped"

    # Every emitted triangle centroid & vertex must stay strictly within exact terrain footprint
    pit_tin = surf_svc.load_surface(res["surface_id"])
    fp = sh_box(15.0, 15.0, 85.0, 85.0)
    for v in pit_tin.vertices:
        assert 15.0 - 1e-3 <= v.x <= 85.0 + 1e-3
        assert 15.0 - 1e-3 <= v.y <= 85.0 + 1e-3
    for tri in pit_tin.triangles:
        tpg = ShPolygon([
            (pit_tin.vertices[tri.i].x, pit_tin.vertices[tri.i].y),
            (pit_tin.vertices[tri.j].x, pit_tin.vertices[tri.j].y),
            (pit_tin.vertices[tri.k].x, pit_tin.vertices[tri.k].y),
        ])
        assert fp.buffer(1e-2).covers(tpg)
    assert audit["expected_cap_area_m2"] is not None
    # Non-tautological check: cap ring is completely inside [15..85]^2 so expected == 60x60 = 3600 m2
    assert audit["expected_cap_area_m2"] == pytest.approx(3600.0, abs=1.0)
    assert audit["cap_missing_area_m2"] <= 0.5


def test_geo8_04_downward_pit_partial_cap_clip_non_tautological(w45_db):
    """Downward pit whose floor cap extends partially beyond terrain records clipped_to_terrain_footprint and exact expected_cap_area_m2."""
    surf_svc = SurfaceService(w45_db)
    topo_tin = _make_grid_tin("ClippedDownTopo", 0.0, 0.0, 80.0, 100.0, 4, 4, lambda x, y: 100.0)
    topo_id = surf_svc.save_surface(topo_tin, "w45-site", source_type="test")

    pds = PitDesignService(w45_db)
    # Crest [20..120] x [20..80] overhangs x=80 boundary; floor cap shrinks by dx (~3.64m) to [23.64..116.36] x [23.64..76.36]
    # Intersection of floor cap with terrain [0..80]x[0..100] is [23.64..80] x [23.64..76.36]
    base = [[20, 20, 100], [120, 20, 100], [120, 80, 100], [20, 80, 100]]
    res = pds.project_pit_benches(
        site_id="w45-site",
        base_vertices=base,
        direction="down",
        num_benches=1,
        bench_height_m=10.0,
        batter_angle_deg=70.0,
        berm_width_m=0.0,
        clip_to_surface_id=topo_id,
    )
    audit = res["geometry_audit"]
    assert audit["cap_coverage_basis"] == "clipped_to_terrain_footprint"
    dx = 10.0 / math.tan(math.radians(70.0))
    oracle_cap_area = (80.0 - (20.0 + dx)) * (60.0 - 2.0 * dx)
    assert audit["expected_cap_area_m2"] == pytest.approx(oracle_cap_area, abs=2.0)
    assert audit["cap_missing_area_m2"] is not None
    assert audit["cap_missing_area_m2"] <= 2.0
    assert audit["triangles_clipped_to_terrain"] > 0


def test_geo9_03_exact_prismoidal_volume_zero_crossing_split():
    """Analytic oracle: horizontal plane z=10 crossing tilted plane z=8 + 0.04*x over [0,100]x[0,50]."""
    # Δz = terrain - design = (8 + 0.04*x) - 10 = 0.04*(x - 50)
    # Cut region (x in [50, 100]): Δz in [0, 2], avg = 1.0, area = 50*50 = 2500 -> cut = 2500 m3
    # Fill region (x in [0, 50]): Δz in [-2, 0], avg = -1.0, area = 50*50 = 2500 -> fill = 2500 m3
    terrain = _make_grid_tin("Tilt", 0.0, 0.0, 100.0, 50.0, 2, 2, lambda x, y: 8.0 + 0.04 * x)
    design = _make_grid_tin("Flat", 0.0, 0.0, 100.0, 50.0, 2, 2, lambda x, y: 10.0)
    res = PitDesignService._integrate_tin_prismoidal_volume(design, terrain, None)
    assert res["cut_bcm"] == pytest.approx(2500.0, abs=1e-2)
    assert res["fill_bcm"] == pytest.approx(2500.0, abs=1e-2)
    assert res["net_bcm"] == pytest.approx(0.0, abs=1e-2)
    assert res["footprint_coverage_ratio"] == pytest.approx(1.0, abs=1e-5)


def test_geo9_03_partial_coverage_warning_emitted(w45_db):
    """Unclipped design partially outside terrain reports footprint_coverage_ratio < 1 and warning."""
    terrain = _make_grid_tin("Half", 0.0, 0.0, 50.0, 50.0, 2, 2, lambda x, y: 100.0)
    design = _make_grid_tin("Full", 0.0, 0.0, 100.0, 50.0, 2, 2, lambda x, y: 90.0)
    res = PitDesignService._integrate_tin_prismoidal_volume(design, terrain, None)
    assert res["cut_bcm"] == pytest.approx(50.0 * 50.0 * 10.0, abs=1e-2)
    assert res["footprint_coverage_ratio"] == pytest.approx(0.5, abs=1e-4)


# ---------------------------------------------------------------------------
# GEO-9-02: MultiPolygon / GeometryCollection edge-cell unpacking
# ---------------------------------------------------------------------------


def test_geo9_02_compute_cut_fill_volume_u_shape_multipolygon_edge_cell(w45_db):
    """U-shaped polygon where one coarse grid cell intersects two disjoint arms matches exact analytic area & volume."""
    surf_svc = SurfaceService(w45_db)
    base_id = surf_svc.save_surface(
        _make_grid_tin("Base", 0.0, 0.0, 100.0, 100.0, 2, 2, lambda x, y: 100.0), "w45-site"
    )
    des_id = surf_svc.save_surface(
        _make_grid_tin("Des", 0.0, 0.0, 100.0, 100.0, 2, 2, lambda x, y: 90.0), "w45-site"
    )
    # U-shape: bottom bar [0..40]x[0..10], left arm [0..10]x[10..40], right arm [30..40]x[10..40]
    u_ring = [
        [0, 0], [40, 0], [40, 40], [30, 40], [30, 10], [10, 10], [10, 40], [0, 40]
    ]
    oracle_area = ShPolygon(u_ring).area  # 400 + 300 + 300 = 1000 m2
    oracle_cut = oracle_area * 10.0
    pds = PitDesignService(w45_db)
    cf = pds.compute_cut_fill_volume(
        "w45-site", base_id, des_id, boundary_vertices=u_ring, grid_spacing_m=50.0
    )
    assert cf["plan_area_m2"] == pytest.approx(oracle_area, abs=0.5)
    assert cf["cut_volume_bcm"] == pytest.approx(oracle_cut, abs=1.0)


# ---------------------------------------------------------------------------
# GEO-9-01 & GEO-9-04: EOP staggered multi-RL Z-chain zip & early-return audit
# ---------------------------------------------------------------------------


def _setup_eop_fixture(db, topo_tin: TINSurface, blocks: list):
    surf_svc = SurfaceService(db)
    surf_svc.save_surface(topo_tin, "w45-site", source_type="test")

    cal = Calendar(calendar_id="w45-cal", site_id="w45-site", name="Cal")
    p1 = Period(
        period_id="w45-p1",
        calendar_id="w45-cal",
        name="M1",
        sequence=1,
        start_datetime=dt.datetime(2026, 1, 1),
        end_datetime=dt.datetime(2026, 1, 31),
        duration_hours=720.0,
    )
    sv = ScheduleVersion(
        version_id="w45-sv",
        site_id="w45-site",
        calendar_id="w45-cal",
        name="V1",
        status="Draft",
        horizon_start_period_id="w45-p1",
        horizon_end_period_id="w45-p1",
    )
    mat = MaterialType(
        material_type_id="w45-waste",
        site_id="w45-site",
        name="Waste",
        category="Waste",
        reporting_group="Waste",
    )
    act = Activity(activity_id="w45-act", site_id="w45-site", name="Dig")
    db.add_all([cal, p1, sv, mat, act])
    db.flush()

    for idx, (name, poly, top_rl, bot_rl, tonnes) in enumerate(blocks):
        area = ActivityArea(
            area_id=f"w45-a{idx}",
            site_id="w45-site",
            activity_id="w45-act",
            name=name,
            elevation_rl=bot_rl,
            geometry={"polygon": poly, "top_rl": top_rl, "bottom_rl": bot_rl},
            slice_count=1,
            slice_states=[{"slice_index": 0, "status": "Available", "tonnes": tonnes, "material_type_id": "w45-waste"}],
        )
        task = Task(
            task_id=f"w45-t{idx}",
            schedule_version_id="w45-sv",
            activity_id="w45-act",
            activity_area_id=area.area_id,
            period_id="w45-p1",
            planned_quantity=tonnes,
            status="Completed",
        )
        db.add_all([area, task])
    db.commit()


def test_geo9_01_staggered_multi_rl_blocks_zero_t_junctions(w45_db):
    """Two adjacent mined blocks cut to different RLs (80m vs 90m) inside RL 100m terrain stay conformal."""
    topo = _make_grid_tin("Flat100", 0.0, 0.0, 100.0, 100.0, 4, 4, lambda x, y: 100.0)
    _setup_eop_fixture(
        w45_db,
        topo,
        blocks=[
            ("Deep", [[20, 20], [50, 20], [50, 60], [20, 60]], 100.0, 80.0, 1000.0),
            ("Shallow", [[50, 20], [80, 20], [80, 60], [50, 60]], 100.0, 90.0, 1000.0),
        ],
    )
    eop = Playback4DService(w45_db).build_eop_surface("w45-sv", "w45-p1")
    audit = eop["manifold_audit"]
    assert audit["degenerate_triangles"] == 0
    assert audit["t_junction_count"] == 0
    assert audit["non_manifold_edges"] == 0
    assert audit["is_conformal"] is True


def test_geo9_04_early_returns_run_real_manifold_audit(w45_db):
    """Both early-return paths in build_eop_surface must audit defective source terrain honestly."""
    # Source terrain with a duplicate-index degenerate triangle
    bad_topo = TINSurface(
        name="DefectiveTopo",
        vertices=[Point3D(0, 0, 100), Point3D(100, 0, 100), Point3D(0, 100, 100)],
        triangles=[Triangle(0, 1, 2), Triangle(0, 0, 1)],  # duplicate index!
        surface_type=SurfaceType.TERRAIN.value,
    )
    # Case 1: no excavated items at all
    _setup_eop_fixture(w45_db, bad_topo, blocks=[])
    eop1 = Playback4DService(w45_db).build_eop_surface("w45-sv", "w45-p1")
    assert eop1["manifold_audit"]["duplicate_index_triangles"] == 1
    assert eop1["manifold_audit"]["is_conformal"] is False

    # Case 2: excavated item entirely above terrain (not eff_items)
    a2 = ActivityArea(
        area_id="w45-above",
        site_id="w45-site",
        activity_id="w45-act",
        name="AirBlock",
        elevation_rl=120.0,
        geometry={"polygon": [[10, 10], [20, 10], [20, 20], [10, 20]], "top_rl": 130.0, "bottom_rl": 120.0},
        slice_count=1,
        slice_states=[{"slice_index": 0, "status": "Available", "tonnes": 100.0, "material_type_id": "w45-waste"}],
    )
    t2 = Task(
        task_id="w45-tabove",
        schedule_version_id="w45-sv",
        activity_id="w45-act",
        activity_area_id="w45-above",
        period_id="w45-p1",
        planned_quantity=100.0,
        status="Completed",
    )
    w45_db.add_all([a2, t2])
    w45_db.commit()
    eop2 = Playback4DService(w45_db).build_eop_surface("w45-sv", "w45-p1")
    assert eop2["manifold_audit"]["duplicate_index_triangles"] == 1
    assert eop2["manifold_audit"]["is_conformal"] is False


# ---------------------------------------------------------------------------
# SEC-9-01: Spatial bounds, atomic rollback & grid-cell CPU budgets
# ---------------------------------------------------------------------------


def test_sec9_01_extreme_coords_rejected_atomically_across_routes(w45_client, w45_db):
    """Huge coordinates (1e150, 1e9) return 422 and persist zero corrupt Surface / CADString rows."""
    before_surfs = w45_db.query(Surface).count()

    r1 = w45_client.post(
        "/surfaces/create-from-points",
        json={"site_id": "w45-site", "name": "Huge", "points": [[0, 0, 0], [1e150, 0, 0], [0, 1e150, 0]]},
    )
    assert r1.status_code == 422

    r2 = w45_client.post(
        "/surfaces/create-from-grid",
        json={
            "site_id": "w45-site",
            "name": "HugeGrid",
            "grid_data": [[10, 10], [10, 10]],
            "x_origin": 1e9,
            "y_origin": 0,
            "cell_size": 10.0,
        },
    )
    assert r2.status_code == 422

    csv_huge = b"0,0,10\n1e150,0,10\n0,1e150,10\n"
    r3 = w45_client.post(
        "/surfaces/import/file",
        data={"site_id": "w45-site", "name": "HugeCSV", "surface_type": "terrain"},
        files={"file": ("huge.csv", io.BytesIO(csv_huge), "text/csv")},
    )
    assert r3.status_code == 422

    r4 = w45_client.post(
        "/strings/",
        json={"site_id": "w45-site", "name": "HugeStr", "vertices": [[0, 0, 0], [1e9, 0, 0]]},
    )
    assert r4.status_code in (400, 422)

    assert w45_db.query(Surface).count() == before_surfs

    # HaulageService bound check
    with pytest.raises(ValueError, match="safe spatial bound"):
        HaulageService(w45_db).evaluate_haul_route([[0, 0, 0], [1e12, 0, 0]])

    # Grid cell DoS budget guard
    upper = _make_grid_tin("U", 0.0, 0.0, 10000.0, 10000.0, 1, 1, lambda x, y: 100.0)
    lower = _make_grid_tin("L", 0.0, 0.0, 10000.0, 10000.0, 1, 1, lambda x, y: 90.0)
    with pytest.raises(ValueError, match="exceeds safe limit"):
        SurfaceService(w45_db).calculate_volume_between_surfaces(upper, lower, grid_spacing=0.5)

    # Overflow-safe hypot distances
    v0, v1 = Vertex(0.0, 0.0, 0.0), Vertex(3.0e200, 4.0e200, 0.0)
    assert math.isfinite(v0.distance_to(v1))
    assert v0.distance_to(v1) == pytest.approx(5.0e200, rel=1e-12)
    sg = StringGeometry(vertices=[(0.0, 0.0, 0.0), (3.0e200, 4.0e200, 0.0)], is_closed=False)
    assert math.isfinite(sg.length_3d)
    assert sg.length_2d == pytest.approx(5.0e200, rel=1e-12)


# ---------------------------------------------------------------------------
# Missed Gaps M3 & M7
# ---------------------------------------------------------------------------


def test_m3_dump_lifts_top_capped_prismoidal_zero_berm_and_pinch_out(w45_db):
    """design_dump_lifts caps top platform, uses exact prismoidal frustum, handles zero berm & lift-1 pinch-out."""
    pds = PitDesignService(w45_db)
    toe = [[0, 0, 100], [100, 0, 100], [100, 100, 100], [0, 100, 100]]
    res = pds.design_dump_lifts(
        "w45-site", toe, num_lifts=2, lift_height_m=10.0, batter_angle_deg=45.0, berm_width_m=0.0, swell_factor=1.25
    )
    assert res["surface_id"] is not None
    # Analytic 100x100 -> 80x80 -> 60x60 exact frustum sum:
    v1 = (10.0 / 3.0) * (100**2 + 80**2 + 100 * 80)
    v2 = (10.0 / 3.0) * (80**2 + 60**2 + 80 * 60)
    assert res["total_loose_m3"] == pytest.approx(v1 + v2, abs=1.0)
    dump_tin = SurfaceService(w45_db).load_surface(res["surface_id"])
    top_tris = [
        t for t in dump_tin.triangles
        if all(abs(dump_tin.vertices[i].z - 120.0) < 1e-3 for i in (t.i, t.j, t.k))
    ]
    assert len(top_tris) >= 2  # top platform capped!

    # Lift-1 pinch-out returns structured response without crashing
    tiny_toe = [[0, 0, 100], [5, 0, 100], [5, 5, 100], [0, 5, 100]]
    pinched = pds.design_dump_lifts(
        "w45-site", tiny_toe, num_lifts=2, lift_height_m=20.0, batter_angle_deg=35.0, berm_width_m=5.0
    )
    assert pinched["surface_id"] is None
    assert pinched["pinched_out"] is True
    assert pinched["total_loose_m3"] == 0.0


def test_m7_slice_polygon_into_blocks_exact_containment(w45_db):
    """Block model point inside polygon AABB but outside triangle polygon must be excluded from grade average."""
    mat = MaterialType(
        material_type_id="w45-m",
        site_id="w45-site",
        name="Coal",
        category="ROM",
        reporting_group="Coal",
    )
    act = Activity(activity_id="w45-sa", site_id="w45-site", name="Strip")
    bm = BlockModelDefinition(model_id="w45-bm", site_id="w45-site", name="BM", origin_x=0, origin_y=0, origin_z=0, block_size_x=10, block_size_y=10, block_size_z=10, count_x=10, count_y=10, count_z=1)
    # Inside lower-left triangle [(0,0),(100,0),(0,100)]: (10,10) -> CV=25.0
    # Outside triangle but INSIDE AABB [0..100]x[0..100]: (90,90) -> CV=5.0 (must be excluded!)
    b_in = Block(block_id="b-in", model_id="w45-bm", i=1, j=1, k=0, centroid_x=10.0, centroid_y=10.0, centroid_z=15.0, density=1.4, quality_vector={"cv": 25.0})
    b_out = Block(block_id="b-out", model_id="w45-bm", i=9, j=9, k=0, centroid_x=90.0, centroid_y=90.0, centroid_z=15.0, density=1.4, quality_vector={"cv": 5.0})
    w45_db.add_all([mat, act, bm, b_in, b_out])
    w45_db.commit()

    pds = PitDesignService(w45_db)
    tri = [[0, 0, 20], [100, 0, 20], [0, 100, 20]]
    res = pds.slice_polygon_into_blocks(
        "w45-site",
        tri,
        strip_width_m=200.0,
        block_length_m=200.0,
        top_rl=20.0,
        bottom_rl=10.0,
        block_model_id="w45-bm",
        material_type_id="w45-m",
    )
    assert res["blocks_created"] == 1
    area = w45_db.query(ActivityArea).filter(ActivityArea.area_id == res["area_ids"][0]).first()
    assert area.slice_states[0]["quality_vector"]["cv"] == pytest.approx(25.0, abs=1e-3)


def test_m1_m2_pit_optimizer_barren_perimeter_and_clipped_crest_lobes(w45_db, monkeypatch, tmp_path):
    """M1: barren perimeter columns stay active to bench_bots[-1]; M2: crest clipped to terrain box & secondary_lobe_count reported."""
    import json
    import numpy as np
    from app.services.pit_optimizer_service import PitOptimizerService

    xs = np.array([0.0, 50.0, 100.0, 150.0, 200.0])
    ys = np.array([0.0, 50.0, 100.0, 150.0, 200.0])
    topo = np.full((5, 5), 100.0)
    # Deep seam only in two isolated cells (0, 0) and (4, 4) -> perimeter cells are barren, two disjoint lobes!
    roof = np.full((5, 5), np.nan)
    floor = np.full((5, 5), np.nan)
    for (iy, ix) in ((0, 0), (4, 4)):
        roof[iy, ix] = 65.0
        floor[iy, ix] = 55.0

    fake_summary = {
        "seam_order": ["Upper"],
        "modifying_factors": {"coal_density": 1.4},
    }
    (tmp_path / "w45-site_summary.json").write_text(json.dumps(fake_summary), encoding="utf-8")
    np.savez(
        tmp_path / "w45-site_grids.npz",
        xs=xs,
        ys=ys,
        topo=topo,
        Upper__roof_rl=roof,
        Upper__floor_rl=floor,
        Upper__ash_pct=np.full((5, 5), 10.0),
        Upper__cv_mj_kg=np.full((5, 5), 24.0),
    )
    monkeypatch.setattr(SeamModelingService, "_cache_dir", staticmethod(lambda: tmp_path))

    opt = PitOptimizerService(w45_db)
    grid = opt._build_3d_block_grid("w45-site", bench_height_m=10.0, max_nx=10, max_ny=10)
    # M1: Barren center column (2, 2) must be active down to the deepest bench (not truncated 2 benches below surface!)
    active = grid["active"]
    assert bool(active[-1, 2, 2]) is True

    # M2: Run pit optimization and verify crest vertices lie within [0..200]^2 and secondary_lobe_count >= 0
    res = opt.run_pit_optimization(
        "w45-site",
        coal_price_per_t=250.0,
        coal_mining_cost_per_t=5.0,
        waste_mining_cost_per_bcm=1.0,
        chpp_cost_per_t=2.0,
        chpp_yield_pct=90.0,
        overall_slope_angle_deg=70.0,
        bench_height_m=10.0,
        revenue_factors=[1.0],
    )
    shell = res["shells"][0]
    assert "secondary_lobe_count" in shell
    for vx, vy, _vz in shell["crest_vertices"]:
        assert 0.0 - 1e-6 <= vx <= 200.0 + 1e-6
        assert 0.0 - 1e-6 <= vy <= 200.0 + 1e-6
    assert shell["secondary_lobe_count"] >= 1


def test_m5_absent_upper_seam_preserves_overburden_cover(w45_db, monkeypatch, tmp_path):
    """M5: Where an upper seam pinches out / is absent, lower seam overburden stays measured from topography."""
    import numpy as np

    # Grid of boreholes covering [0..200]x[0..200]:
    # Upper seam present ONLY on western strip (x=0..40, 6 holes) -> absent at x=200!
    # Lower seam present everywhere (all 9 holes) at RL 60..55m, topography RL 100m.
    coords = [
        (0, 0), (40, 0), (200, 0),
        (0, 100), (40, 100), (200, 100),
        (0, 200), (40, 200), (200, 200),
    ]
    for idx, (x, y) in enumerate(coords):
        cid = f"w45-bh-{idx}"
        collar = BoreholeCollar(
            collar_id=cid,
            site_id="w45-site",
            hole_id=f"BH{idx}",
            easting=float(x),
            northing=float(y),
            elevation=100.0,
            total_depth=60.0,
        )
        w45_db.add(collar)
        if x <= 40:
            w45_db.add(
                BoreholeInterval(
                    collar_id=cid,
                    from_depth=10.0,
                    to_depth=15.0,
                    seam_name="Upper",
                    lithology_code="COAL",
                )
            )
        else:
            # Pinched out below min_mining_thickness_m=0.5 so Upper is invalid at x=200
            w45_db.add(
                BoreholeInterval(
                    collar_id=cid,
                    from_depth=10.0,
                    to_depth=10.1,
                    seam_name="Upper",
                    lithology_code="COAL",
                )
            )
        w45_db.add(
            BoreholeInterval(
                collar_id=cid,
                from_depth=40.0,
                to_depth=45.0,
                seam_name="Lower",
                lithology_code="COAL",
            )
        )
    w45_db.commit()

    monkeypatch.setattr(SeamModelingService, "_cache_dir", staticmethod(lambda: tmp_path))
    sms = SeamModelingService(w45_db)
    sms.build_stratigraphic_model(
        "w45-site",
        seam_order=["Upper", "Lower"],
        grid_spacing_m=20.0,
        save_surfaces=False,
    )

    data = np.load(tmp_path / "w45-site_grids.npz")
    ob_lower = data["Lower__overburden_m"]
    xs = data["xs"]
    # Where Upper is valid (x<=20): interburden = 85 - 60 = 25m
    # Where Upper is pinched out / invalid (x==200): overburden MUST be full depth from topo = 100 - 60 = 40m!
    west_vals = ob_lower[:, xs <= 20.0]
    west_vals = west_vals[np.isfinite(west_vals)]
    east_vals = ob_lower[:, xs >= 199.0]
    east_vals = east_vals[np.isfinite(east_vals)]
    assert west_vals.size > 0 and east_vals.size > 0
    assert float(np.median(west_vals)) == pytest.approx(25.0, abs=1.0)
    assert float(np.median(east_vals)) == pytest.approx(40.0, abs=1.0)


# ---------------------------------------------------------------------------
# Wave 45 Round-1 Self-Audit Regression Oracles
# ---------------------------------------------------------------------------


def test_r1_high1_coplanar_zero_dz_half_overhang_no_double_count():
    """Coplanar Δz==0 half-overhang must report footprint_coverage_ratio=0.5 (never 1.0) and zero cut/fill."""
    terrain = _make_grid_tin("CoplanarHalf", 0.0, 0.0, 50.0, 50.0, 2, 2, lambda x, y: 100.0)
    design = _make_grid_tin("CoplanarFull", 0.0, 0.0, 100.0, 50.0, 2, 2, lambda x, y: 100.0)
    res = PitDesignService._integrate_tin_prismoidal_volume(design, terrain, None)
    assert res["cut_bcm"] == pytest.approx(0.0, abs=1e-6)
    assert res["fill_bcm"] == pytest.approx(0.0, abs=1e-6)
    assert res["covered_area_m2"] == pytest.approx(2500.0, abs=1e-3)
    assert res["design_plan_area_m2"] == pytest.approx(5000.0, abs=1e-3)
    assert res["footprint_coverage_ratio"] == pytest.approx(0.5, abs=1e-5)
    assert res["has_overlapping_design_faces"] is False


def test_r1_med4_med5_tiny_grid_spacing_422_not_overflow(w45_client, w45_db):
    """Tiny positive grid_spacing (1e-308) raises ValueError (no OverflowError) and returns HTTP 422."""
    with pytest.raises(ValueError, match="exceeds safe limit"):
        validate_grid_cell_budget(0.0, 100.0, 0.0, 100.0, 1e-308)

    surf_svc = SurfaceService(w45_db)
    u_id = surf_svc.save_surface(
        _make_grid_tin("U422", 0.0, 0.0, 100.0, 100.0, 2, 2, lambda x, y: 100.0), "w45-site"
    )
    l_id = surf_svc.save_surface(
        _make_grid_tin("L422", 0.0, 0.0, 100.0, 100.0, 2, 2, lambda x, y: 90.0), "w45-site"
    )
    r_vol = w45_client.post(
        "/surfaces/volume-between",
        json={"upper_surface_id": u_id, "lower_surface_id": l_id, "grid_spacing": 1e-308},
    )
    assert r_vol.status_code == 422

    r_ton = w45_client.post(
        "/surfaces/seam-tonnage",
        json={"roof_surface_id": u_id, "floor_surface_id": l_id, "grid_spacing": 1e-308},
    )
    assert r_ton.status_code == 422


def test_r1_med6_m5_zero_bow_no_phantom_standoff(w45_db, monkeypatch, tmp_path):
    """M5 with bow_depth_m=0.0: pinched-out upper seam must NOT push shallow lower seam 0.3m below topo."""
    import numpy as np

    coords = [
        (0, 0), (40, 0), (200, 0),
        (0, 100), (40, 100), (200, 100),
        (0, 200), (40, 200), (200, 200),
    ]
    for idx, (x, y) in enumerate(coords):
        cid = f"w45-nb-{idx}"
        w45_db.add(
            BoreholeCollar(
                collar_id=cid,
                site_id="w45-site",
                hole_id=f"NB{idx}",
                easting=float(x),
                northing=float(y),
                elevation=100.0,
                total_depth=50.0,
            )
        )
        if x <= 40:
            w45_db.add(BoreholeInterval(collar_id=cid, from_depth=2.0, to_depth=4.0, seam_name="TopS", lithology_code="COAL"))
        else:
            w45_db.add(BoreholeInterval(collar_id=cid, from_depth=2.0, to_depth=2.1, seam_name="TopS", lithology_code="COAL"))
        # Shallow Lower seam right at surface (depth 0.0 -> 5.0m) where TopS is absent
        w45_db.add(BoreholeInterval(collar_id=cid, from_depth=0.0 if x > 40 else 10.0, to_depth=5.0 if x > 40 else 15.0, seam_name="BotS", lithology_code="COAL"))
    w45_db.commit()

    monkeypatch.setattr(SeamModelingService, "_cache_dir", staticmethod(lambda: tmp_path))
    SeamModelingService(w45_db).build_stratigraphic_model(
        "w45-site",
        seam_order=["TopS", "BotS"],
        grid_spacing_m=20.0,
        bow_depth_m=0.0,
        save_surfaces=False,
    )
    data = np.load(tmp_path / "w45-site_grids.npz")
    xs = data["xs"]
    east_roof = data["BotS__roof_rl"][:, xs >= 199.0]
    east_roof = east_roof[np.isfinite(east_roof)]
    assert east_roof.size > 0
    # Must stay at 100.0 (NOT artificially clamped to 99.7!)
    assert float(np.median(east_roof)) == pytest.approx(100.0, abs=0.05)


def test_r1_med7_densify_segment_budget_and_multipolygon_carve(w45_db):
    """densify_string rejects tiny max_segment_length; carve_pit_into_surface carves BOTH disjoint lobes."""
    from shapely.geometry import MultiPolygon as ShMultiPolygon

    cad_svc = CADStringService(w45_db)
    s = cad_svc.create_string("w45-site", "LongLine", [(0.0, 0.0, 100.0), (1000.0, 0.0, 100.0)])
    with pytest.raises(ValueError, match="safe limit"):
        cad_svc.densify_string(s.string_id, 1e-6)

    # MultiPolygon carve: two disjoint 20x20 holes in a 100x100 flat topo (10,000 - 800 = 9,200 m2 remaining)
    surf_svc = SurfaceService(w45_db)
    topo_id = surf_svc.save_surface(
        _make_grid_tin("MPCarveTopo", 0.0, 0.0, 100.0, 100.0, 4, 4, lambda x, y: 100.0), "w45-site"
    )
    pit_id = surf_svc.save_surface(
        _make_grid_tin("MPCarvePit", 10.0, 10.0, 90.0, 90.0, 2, 2, lambda x, y: 80.0), "w45-site"
    )
    lobe1 = sh_box(10.0, 10.0, 30.0, 30.0)
    lobe2 = sh_box(60.0, 60.0, 80.0, 80.0)
    mp = ShMultiPolygon([lobe1, lobe2])

    carved = PitDesignService(w45_db).carve_pit_into_surface(
        "w45-site", topo_id, pit_id, outer_boundary_geom=mp, name="DualLobeCarved"
    )
    carved_tin = surf_svc.load_surface(carved["surface_id"])
    # Both lobe centers must be carved open (query_elevation returns None!)
    assert surf_svc.query_elevation(carved_tin, 20.0, 20.0) is None
    assert surf_svc.query_elevation(carved_tin, 70.0, 70.0) is None
    assert surf_svc.query_elevation(carved_tin, 50.0, 50.0) == pytest.approx(100.0, abs=1e-2)
    assert surf_svc.calculate_surface_area(carved_tin) == pytest.approx(9200.0, abs=1.0)
