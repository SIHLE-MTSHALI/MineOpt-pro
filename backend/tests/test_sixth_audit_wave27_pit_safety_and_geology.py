"""Sixth Deep Audit — Wave 27 (v2.38.0): Pit Safety, Terrain Conformance, Surface & Kriging tests."""

import math
import uuid

from fastapi.testclient import TestClient
import pytest

from app.database import SessionLocal
from app.domain.models_core import Role, Site, User
from app.domain.models_surface import Surface
from app.main import app
from app.services import kriging_service as ks_mod
from app.services.auth_service import AuthService
from app.services.kriging_service import KrigingService, SamplePoint, VariogramModel, VariogramParams
from app.services.pit_design_service import PitDesignService
from app.services.pit_optimizer_service import PitOptimizerService
from app.services.security import session_manager
from app.services.surface_service import SurfaceService


def _admin_headers(db):
    uid = f"w27-adm-{uuid.uuid4().hex[:8]}"
    uname = f"w27_adm_{uuid.uuid4().hex[:6]}"
    u = User(
        user_id=uid,
        username=uname,
        email=f"{uname}@example.com",
        password_hash=AuthService.get_password_hash("StrongPass!123"),
        is_active=True,
    )
    db.add(u)
    db.flush()
    role = db.query(Role).filter(Role.name == "admin").first()
    if role is None:
        role = Role(role_id=f"role-{uuid.uuid4().hex[:6]}", name="admin", permissions=["ALL"])
        db.add(role)
        db.flush()
    u.roles.append(role)
    db.commit()
    sess = session_manager.create_session(db, user_id=uid, ip_address="127.0.0.1", user_agent="pytest")
    tok = AuthService.create_access_token(
        {"sub": uname, "user_id": uid, "roles": ["admin"], "session_id": sess.session_id}
    )
    return {"Authorization": f"Bearer {tok}"}


def _make_funnel_terrain(db, site_id: str, half: float = 100.0, rim_z: float = 100.0, center_z: float = 80.0):
    pts = []
    steps = 10
    for ix in range(-steps, steps + 1):
        for iy in range(-steps, steps + 1):
            x = (ix / steps) * half
            y = (iy / steps) * half
            r = min(1.0, math.hypot(x, y) / half)
            z = center_z + (rim_z - center_z) * r
            pts.append((x, y, z))
    svc = SurfaceService(db)
    tin = svc.create_tin_from_points(pts, name="ConcaveFunnel", surface_type="terrain")
    sid = svc.save_surface(tin, site_id, source_type="survey")
    db.commit()
    return sid, tin


def test_six05_concave_funnel_floor_and_interior_clearance():
    db = SessionLocal()
    try:
        sid = f"w27-fun-{uuid.uuid4().hex[:6]}"
        db.add(Site(site_id=sid, name=sid))
        db.commit()
        topo_id, topo_tin = _make_funnel_terrain(db, sid, half=100.0, rim_z=100.0, center_z=80.0)

        pds = PitDesignService(db)
        res = pds.project_pit_benches(
            site_id=sid,
            base_vertices=[[-50, -50, 100], [50, -50, 100], [50, 50, 100], [-50, 50, 100]],
            direction="down",
            num_benches=1,
            bench_height_m=10.0,
            batter_angle_deg=60.0,
            berm_width_m=5.0,
            clip_to_surface_id=topo_id,
            name_prefix="FunnelPit",
        )
        audit = res["geometry_audit"]
        assert audit["vertices_above_terrain"] == 0, audit
        assert audit["interior_samples_above_terrain"] == 0, audit
        assert audit["max_z_above_terrain_m"] <= 1e-3, audit

        # Independent triangle-interior verification across the saved pit TIN
        ss = SurfaceService(db)
        pit_tin = ss.load_surface(res["surface_id"])
        checked = 0
        max_pen = 0.0
        for tri in pit_tin.triangles:
            a, b, c = pit_tin.vertices[tri.i], pit_tin.vertices[tri.j], pit_tin.vertices[tri.k]
            for w0, w1, w2 in ((0.333, 0.333, 0.334), (0.5, 0.25, 0.25), (0.25, 0.5, 0.25)):
                sx = w0 * a.x + w1 * b.x + w2 * c.x
                sy = w0 * a.y + w1 * b.y + w2 * c.y
                sz = w0 * a.z + w1 * b.z + w2 * c.z
                tz = ss.query_elevation(topo_tin, sx, sy)
                if tz is not None:
                    checked += 1
                    max_pen = max(max_pen, sz - float(tz))
        assert checked >= 50
        assert max_pen <= 1e-2, f"Interior penetration {max_pen:.3f}m > 0.01m"
    finally:
        db.close()


def test_six06_repeated_materialize_and_base_rl_consistency():
    db = SessionLocal()
    try:
        sid = f"w27-mat-{uuid.uuid4().hex[:6]}"
        db.add(Site(site_id=sid, name=sid))
        db.commit()
        ss = SurfaceService(db)
        pts = [(x, y, 100.0) for x in (-120, 0, 120) for y in (-120, 0, 120)]
        tin = ss.create_tin_from_points(pts, name="FlatTopo", surface_type="terrain")
        orig_topo_id = ss.save_surface(tin, sid, source_type="survey")
        db.commit()

        opt_svc = PitOptimizerService(db)
        crest = [[-60, -60, 100], [60, -60, 100], [60, 60, 100], [-60, 60, 100]]
        r1 = opt_svc.materialize_pit_shell(
            site_id=sid, crest_vertices=crest, rf=1.0, num_benches=1, bench_height_m=10.0, base_rl=90.0
        )
        assert r1["carved_from_surface_id"] == orig_topo_id
        assert r1["carved_surface_id"] is not None

        # Second call with NO top_surface_id MUST NOT select the pit_carved surface!
        r2 = opt_svc.materialize_pit_shell(
            site_id=sid, crest_vertices=crest, rf=1.0, num_benches=1, bench_height_m=10.0, base_rl=90.0
        )
        assert r2["carved_from_surface_id"] == orig_topo_id

        # Inconsistent num_benches=1 with base_rl=0 MUST fail loudly with ValueError!
        with pytest.raises(ValueError, match="Inconsistent shell geometry"):
            opt_svc.materialize_pit_shell(
                site_id=sid, crest_vertices=crest, rf=1.0, num_benches=1, bench_height_m=10.0, base_rl=0.0
            )
    finally:
        db.close()


def test_six23_kriging_fallback_parity_with_and_without_pykrige(monkeypatch):
    samples = [
        SamplePoint(x=0.0, y=0.0, z=0.0, value=10.0),
        SamplePoint(x=40.0, y=0.0, z=0.0, value=14.0),
        SamplePoint(x=200.0, y=0.0, z=0.0, value=50.0),
    ]
    targets = [(20.0, 0.0, 0.0)]
    params = VariogramParams(model=VariogramModel.SPHERICAL, nugget=0.1, sill=5.0, range=100.0)
    ks = KrigingService()

    for min_s in (2, 3):
        monkeypatch.setattr(ks_mod, "PYKRIGE_AVAILABLE", True)
        est_with = ks.ordinary_kriging(
            samples, targets, variogram_params=params, min_samples=min_s, search_radius=85.0, allow_idw_fallback=True
        )[0]
        monkeypatch.setattr(ks_mod, "PYKRIGE_AVAILABLE", False)
        est_without = ks.ordinary_kriging(
            samples, targets, variogram_params=params, min_samples=min_s, search_radius=85.0, allow_idw_fallback=True
        )[0]
        # For min_s=3 (only 2 samples inside radius 85), BOTH branches must return idw_fallback=12.0!
        if min_s == 3:
            assert est_with.estimation_method == est_without.estimation_method == "idw_fallback"
            assert est_with.num_samples == est_without.num_samples == 2
            assert est_with.estimated_value == pytest.approx(est_without.estimated_value, abs=1e-6)
            assert est_without.estimated_value == pytest.approx(12.0, abs=1e-6)


def test_pinched_polygon_cut_fill_edges_blast_ppv_and_surface_response():
    db = SessionLocal()
    client = TestClient(app)
    try:
        sid = f"w27-geo-{uuid.uuid4().hex[:6]}"
        db.add(Site(site_id=sid, name=sid))
        db.commit()
        hdrs = _admin_headers(db)

        pds = PitDesignService(db)
        # Very narrow polygon pinches immediately on first bench offset — must NOT crash!
        pinched = pds.project_pit_benches(
            site_id=sid,
            base_vertices=[[0, 0, 100], [50, 0, 100], [50, 2, 100], [0, 2, 100]],
            direction="down",
            num_benches=3,
            bench_height_m=15.0,
            batter_angle_deg=45.0,
            berm_width_m=5.0,
        )
        assert pinched["benches_projected"] == 0
        assert pinched["pinched_out"] is True
        assert pinched["surface_id"] is None

        # Cut/fill includes edge remainder strips on a 75x75 block with 60m grid (no 64% truncation!)
        ss = SurfaceService(db)
        b_tin = ss.create_tin_from_points([(x, y, 100.0) for x in (0, 75) for y in (0, 75)], name="Base", surface_type="terrain")
        d_tin = ss.create_tin_from_points([(x, y, 90.0) for x in (0, 75) for y in (0, 75)], name="Des", surface_type="pit_design")
        b_id = ss.save_surface(b_tin, sid, source_type="survey")
        d_id = ss.save_surface(d_tin, sid, source_type="pit_design")
        db.commit()
        cf = pds.compute_cut_fill_volume(sid, b_id, d_id, grid_spacing_m=60.0)
        assert cf["cut_volume_bcm"] == pytest.approx(75.0 * 75.0 * 10.0, rel=0.05)

        # SurfaceResponse exposes source_type and does NOT drop falsy-zero extent [0.0, ...]
        z_tin = ss.create_tin_from_points([(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.0, 10.0, 0.0)], name="ZeroOrig", surface_type="terrain")
        z_id = ss.save_surface(z_tin, sid, source_type="survey")
        db.commit()
        r = client.get(f"/surfaces/{z_id}", headers=hdrs)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["source_type"] == "survey"
        assert body["extent_min"] == [0.0, 0.0, 0.0]

        # Blast PPV on a large block (>900 holes) uses designed burden x spacing, not downsampled holes
        blast = pds.design_blast_pattern(
            site_id=sid,
            boundary_vertices=[[0, 0], [180, 0], [180, 180], [0, 180]],
            bench_height_m=10.0,
            burden_m=4.0,
            spacing_m=4.5,
            hole_diameter_mm=165.0,
            row_delay_ms=25.0,
            hole_delay_ms=17.0,
            tie_in_pattern="row_by_row",
            monitor_distance_m=300.0,
        )
        assert blast["total_holes"] > 900
        assert len(blast["holes"]) <= 900
        # row_by_row fires entire row simultaneously (~40 holes at 180m / 4.5m spacing!), NOT downsampled ~25 holes!
        assert blast["timing_and_vibration"]["max_simultaneous_holes_8ms"] >= 35
    finally:
        db.close()
