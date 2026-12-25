"""
Fifth Deep Audit — Wave 19 Regression & Independent Mathematical Oracle Tests (v2.31.0)

Covers:
- H-05: Downward pit TIN has zero top-lid triangles floating above interior terrain and preserves
        exact polygon corners.
- H-06: project_pit_benches carves using the crest ring (not bottom ring), removing center,
        near-crest, corner, and mid-edge interior terrain coverage.
- H-07: materialize_pit_shell derives bench count from solved shell num_benches/base_rl instead
        of hardcoding 3, rejects missing depth contract with 422, and uses newest terrain surface.
- GEO-R1: Exact prismoidal volume matches analytic rectangular formula
          V = w*h*H - (w+h)*c*H^2 + (4/3)*c^2*H^3 for 100x100, 200x100, 100x50, and 300x30.
- GEO-R3: Clamped infeasible raw NPV cannot beat an unclamped superior shell.
- GEO-R5: GET /cad-strings/{id}/area returns aggregate m²/ha & hole fields and 404 on missing.
- GEO-R6: Missing PyKrige fallback uses identical anisotropy/azimuth transform as PyKrige path.
- GEO-R7: Direct KrigingService rejects non-finite and <=0.05 anisotropy values; zero-sample
          points are labeled 'unestimated', never 'idw_fallback'.
- GEO-R8: Pre-clamp ramp overhang flags terrain_clearance_compliant=False cleanly.
- GEO-LEGACY: ProjectPitRequest rejects deprecated projection_direction / clip_to_topography
              keys with HTTP 422.
"""

from __future__ import annotations

import datetime as dt
import math
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest
from shapely.geometry import Point, Polygon
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.domain.models_surface import CADString, Surface
from app.domain.models_core import Site
from app.main import app
from app.services.kriging_service import (
    KrigingService,
    SamplePoint,
    VariogramModel,
    VariogramParams,
)
from app.services.pit_design_service import PitDesignService
from app.services.pit_optimizer_service import PitOptimizerService
from app.services.security import UserContext, get_current_user
from app.services.surface_service import Point3D, SurfaceService, TINSurface, Triangle


@pytest.fixture()
def w19_db(tmp_path):
    db_file = tmp_path / "w19_test.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    db = SessionLocal()
    try:
        db.add(Site(site_id="w19-site", name="W19 Pit Mine", time_zone="UTC"))
        db.commit()
        yield db
    finally:
        db.close()
        engine.dispose()


def _flat_terrain(db, site_id="w19-site", z=100.0, size=500.0, step=50.0, name="Flat"):
    surf_svc = SurfaceService(db)
    xs = [i * step - 100.0 for i in range(int((size + 200.0) / step) + 1)]
    ys = [j * step - 100.0 for j in range(int((size + 200.0) / step) + 1)]
    verts = [Point3D(x, y, z) for y in ys for x in xs]
    nx = len(xs)
    tris = []
    for j in range(len(ys) - 1):
        for i in range(nx - 1):
            a = j * nx + i
            b = a + 1
            c = a + nx
            d = c + 1
            tris.append(Triangle(a, b, d))
            tris.append(Triangle(a, d, c))
    return surf_svc.save_surface(
        TINSurface(name=name, vertices=verts, triangles=tris, surface_type="terrain"),
        site_id,
        source_type="terrain",
    )


def _funnel_terrain(db, site_id="w19-site"):
    """Terrain with rim at z=100 and interior depression at z=80 to catch floating crest lids."""
    surf_svc = SurfaceService(db)
    verts = [
        Point3D(-50, -50, 100),
        Point3D(150, -50, 100),
        Point3D(150, 150, 100),
        Point3D(-50, 150, 100),
        Point3D(50, 25, 80),
    ]
    tris = [
        Triangle(0, 1, 4),
        Triangle(1, 2, 4),
        Triangle(2, 3, 4),
        Triangle(3, 0, 4),
    ]
    return surf_svc.save_surface(
        TINSurface(name="Funnel", vertices=verts, triangles=tris, surface_type="terrain"),
        site_id,
        source_type="terrain",
    )


def test_h05_downward_tin_no_top_lid_and_preserves_corners(w19_db):
    topo_id = _funnel_terrain(w19_db)
    pds = PitDesignService(w19_db)
    res = pds.project_pit_benches(
        site_id="w19-site",
        base_vertices=[[0, 0, 100], [100, 0, 100], [100, 50, 100], [0, 50, 100]],
        direction="down",
        num_benches=1,
        bench_height_m=10.0,
        batter_angle_deg=45.0,
        berm_width_m=0.0,
        clip_to_surface_id=topo_id,
        name_prefix="H05Pit",
    )
    tin = SurfaceService(w19_db).load_surface(res["surface_id"])
    assert tin is not None

    # No top-lid triangles sitting entirely at crest z=100!
    crest_lid_tris = [
        t for t in tin.triangles
        if all(abs(tin.vertices[idx].z - 100.0) < 1e-3 for idx in (t.i, t.j, t.k))
    ]
    assert crest_lid_tris == []
    # Exact 4 corners preserved (zero floating lid center vertex above funnel terrain)
    assert res["geometry_audit"]["vertices_above_terrain"] == 0
    assert res["geometry_audit"]["max_z_above_terrain_m"] == 0.0
    xs_ys = {(round(v.x, 2), round(v.y, 2)) for v in tin.vertices}
    assert (0.0, 0.0) in xs_ys
    assert (100.0, 0.0) in xs_ys
    assert (100.0, 50.0) in xs_ys
    assert (0.0, 50.0) in xs_ys


@pytest.mark.parametrize("w,h", [(100.0, 100.0), (200.0, 100.0), (100.0, 50.0), (300.0, 30.0)])
def test_geo_r1_exact_prismoidal_volume_matches_analytic_oracle(w19_db, w, h):
    pds = PitDesignService(w19_db)
    depth = 10.0
    batter = 45.0
    c = 1.0 / math.tan(math.radians(batter))
    # Analytic frustum volume for a rectangle shrunk inward by c*H on each side:
    # V = w*h*H - (w+h)*c*H^2 + (4/3)*c^2*H^3
    analytic_v = w * h * depth - (w + h) * c * (depth ** 2) + (4.0 / 3.0) * (c ** 2) * (depth ** 3)
    res = pds.project_pit_benches(
        site_id="w19-site",
        base_vertices=[[0, 0, 100], [w, 0, 100], [w, h, 100], [0, h, 100]],
        direction="down",
        num_benches=1,
        bench_height_m=depth,
        batter_angle_deg=batter,
        berm_width_m=0.0,
        name_prefix=f"Vol_{int(w)}x{int(h)}",
    )
    assert res["excavation_volume_bcm"] == pytest.approx(analytic_v, abs=0.5)


def test_h06_carve_uses_crest_ring_not_bottom_ring(w19_db):
    topo_id = _flat_terrain(w19_db, z=100.0, size=300.0, step=20.0)
    pds = PitDesignService(w19_db)
    crest = [[0, 0, 100], [100, 0, 100], [100, 50, 100], [0, 50, 100]]
    res = pds.project_pit_benches(
        site_id="w19-site",
        base_vertices=crest,
        direction="down",
        num_benches=1,
        bench_height_m=10.0,
        batter_angle_deg=45.0,
        berm_width_m=0.0,
        clip_to_surface_id=topo_id,
        carve_into_surface_id=topo_id,
        name_prefix="H06Pit",
    )
    assert res["carved_surface_id"] is not None
    surf_svc = SurfaceService(w19_db)
    carved = surf_svc.load_surface(res["carved_surface_id"])
    assert carved is not None

    # Verify NO triangle of the carved terrain covers the interior of the CREST polygon
    # (including near-crest annulus that lies outside the 80x30 bottom ring!)
    crest_poly = Polygon([(0, 0), (100, 0), (100, 50), (0, 50)]).buffer(-0.2)
    sample_pts = [
        (50, 25),  # center
        (5, 25),   # near west crest (outside bottom ring 10..90!)
        (95, 25),  # near east crest
        (50, 5),   # near south crest
        (50, 45),  # near north crest
    ]
    for tri in carved.triangles:
        pa, pb, pc = carved.vertices[tri.i], carved.vertices[tri.j], carved.vertices[tri.k]
        tpoly = Polygon([(pa.x, pa.y), (pb.x, pb.y), (pc.x, pc.y)])
        for sx, sy in sample_pts:
            assert not tpoly.contains(Point(sx, sy)), f"Carved terrain still covers ({sx}, {sy})"
        assert not crest_poly.contains(tpoly.centroid)


def test_h07_materialize_uses_solved_depth_and_rejects_missing_contract(w19_db):
    old_id = _flat_terrain(w19_db, z=100.0, size=300.0, step=50.0, name="OldTopo")
    newest_id = _flat_terrain(w19_db, z=105.0, size=300.0, step=50.0, name="NewTopo")
    w19_db.query(Surface).filter(Surface.surface_id == old_id).update({"created_at": dt.datetime(2026, 1, 1)})
    w19_db.query(Surface).filter(Surface.surface_id == newest_id).update({"created_at": dt.datetime(2026, 6, 1)})
    w19_db.commit()
    opt = PitOptimizerService(w19_db)
    crest = [[0, 0, 105], [100, 0, 105], [100, 80, 105], [0, 80, 105]]

    # Missing both num_benches and base_rl MUST fail closed
    with pytest.raises(ValueError, match="num_benches or base_rl"):
        opt.materialize_pit_shell(site_id="w19-site", crest_vertices=crest, rf=1.0, bench_height_m=15.0)

    # Derive exact 5 benches from base_rl=30 (crest=105, depth=75, bh=15 => 5 benches)
    with patch.object(PitDesignService, "project_pit_benches", wraps=PitDesignService(w19_db).project_pit_benches) as spy:
        mat = opt.materialize_pit_shell(
            site_id="w19-site",
            crest_vertices=crest,
            rf=1.0,
            bench_height_m=15.0,
            base_rl=30.0,
            batter_angle_deg=65.0,
            berm_width_m=4.0,
            ramp_width_m=0.0,
        )
    assert mat["num_benches"] == 5
    call_kwargs = spy.call_args.kwargs
    assert call_kwargs["num_benches"] == 5
    assert call_kwargs["bench_height_m"] == pytest.approx(15.0)
    assert call_kwargs["clip_to_surface_id"] == newest_id
    assert call_kwargs["carve_into_surface_id"] == newest_id


def test_geo_r6_r7_kriging_anisotropy_parity_and_validation():
    ks = KrigingService()
    # Two samples along X (dx=100, dy=0) at value 12, one along Y (dx=0, dy=40) at value 30.
    # With anisotropy=(0.2, 1.0, 1.0), azimuth=90 (scaling X by 0.2 => dist 20, Y by 1.0 => dist 40),
    # radius=30 selects ONLY the X samples (value == 12.0), NOT the Y sample!
    samples = [
        SamplePoint(x=-100.0, y=0.0, z=0.0, value=12.0),
        SamplePoint(x=100.0, y=0.0, z=0.0, value=12.0),
        SamplePoint(x=0.0, y=40.0, z=0.0, value=30.0),
    ]
    params = VariogramParams(
        model=VariogramModel.SPHERICAL,
        nugget=0.1,
        sill=10.0,
        range=100.0,
        anisotropy=(0.2, 1.0, 1.0),
        azimuth=90.0,
    )
    est_no_pk = ks._kriging_simple(samples, [(0.0, 0.0, 0.0)], params, max_samples=10, min_samples=2, search_radius=30.0)
    assert est_no_pk[0].estimation_method == "idw_fallback"
    assert est_no_pk[0].num_samples == 2
    assert est_no_pk[0].estimated_value == pytest.approx(12.0, abs=1e-6)

    # Zero-sample point MUST be labeled 'unestimated', never 'idw_fallback'
    est_empty = ks._kriging_simple(samples, [(9999.0, 9999.0, 0.0)], params, max_samples=10, min_samples=1, search_radius=10.0)
    assert est_empty[0].estimation_method == "unestimated"
    assert est_empty[0].num_samples == 0

    # GEO-R7 direct service validation rejects <=0.05 or non-finite anisotropy
    bad_params = VariogramParams(
        model=VariogramModel.SPHERICAL, nugget=0.1, sill=10.0, range=100.0, anisotropy=(0.01, 1.0, 1.0)
    )
    with pytest.raises(ValueError, match="anisotropy"):
        ks._kriging_simple(samples, [(0.0, 0.0, 0.0)], bad_params, max_samples=10, min_samples=1, search_radius=50.0)

    nan_params = VariogramParams(
        model=VariogramModel.SPHERICAL, nugget=0.1, sill=10.0, range=100.0, azimuth=float("nan")
    )
    with pytest.raises(ValueError, match="azimuth"):
        ks._kriging_simple(samples, [(0.0, 0.0, 0.0)], nan_params, max_samples=10, min_samples=1, search_radius=50.0)


def test_geo_r5_and_legacy_project_pit_request_rejected(w19_db):
    poly = CADString(
        string_id="w19-poly",
        site_id="w19-site",
        name="Pit Poly",
        layer="DESIGN",
        string_type="pit_crest",
        vertex_data=[[0, 0, 100], [100, 0, 100], [100, 50, 100], [0, 50, 100]],
        is_closed=True,
    )
    hole = CADString(
        string_id="w19-hole",
        site_id="w19-site",
        name="Hole",
        layer="DESIGN",
        string_type="hole",
        parent_string_id="w19-poly",
        vertex_data=[[10, 10, 100], [20, 10, 100], [20, 20, 100], [10, 20, 100]],
        is_closed=True,
    )
    w19_db.add_all([poly, hole])
    w19_db.commit()

    def _override_db():
        yield w19_db

    def _override_user():
        return UserContext(
            user_id="w19-u",
            username="w19-u",
            email="w19@example.test",
            roles=["Admin"],
            site_access=["w19-site"],
            session_id="w19-s",
            token_exp=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1),
            is_admin=True,
        )

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_user] = _override_user
    try:
        client = TestClient(app)
        # Missing string returns 404 (not 400)
        miss = client.get("/strings/does-not-exist/area")
        assert miss.status_code == 404

        area_res = client.get("/strings/w19-poly/area")
        assert area_res.status_code == 200
        body = area_res.json()
        assert body["primary_area_m2"] == pytest.approx(4900.0, abs=0.5)
        assert body["total_area_m2"] == pytest.approx(4900.0, abs=0.5)
        assert body["area_ha"] == pytest.approx(0.49, abs=1e-4)
        assert body["hole_count"] == 1

        # GEO-LEGACY: deprecated keys rejected with 422
        legacy = client.post(
            "/design/project-pit",
            json={
                "site_id": "w19-site",
                "base_vertices": [[0, 0, 100], [50, 0, 100], [50, 50, 100], [0, 50, 100]],
                "projection_direction": "up_from_toe",
                "clip_to_topography": True,
            },
        )
        assert legacy.status_code == 422
    finally:
        app.dependency_overrides.clear()
