"""Wave 35 (v2.46.0) — True 4D Playback, Clipped CDT EOP TIN & Watertight Pit/Cut-Fill Geometry."""

from datetime import datetime, timedelta
import io
import uuid

from fastapi.testclient import TestClient
import numpy as np
import pytest
from shapely.geometry import Polygon

from app.database import SessionLocal
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Role, Site, User, UserSiteAccess
from app.domain.models_resource import ActivityArea, MaterialType, Resource
from app.domain.models_scheduling import ScheduleVersion, Task
from app.main import app
from app.services.auth_service import AuthService
from app.services.cad_string_service import CADStringService
from app.services.kriging_service import KrigingService, SamplePoint
from app.services.pit_design_service import PitDesignService
from app.services.playback_4d_service import Playback4DService
from app.services.security import session_manager
from app.services.surface_service import Point3D, SurfaceService, TINSurface, Triangle


def _auth_headers(db, site_id: str, role_name: str = "planner"):
    uid = f"w35-{uuid.uuid4().hex[:6]}"
    uname = f"w35_{uuid.uuid4().hex[:6]}"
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


def _flat_terrain(svc: SurfaceService, site_id: str, size: float = 200.0, z: float = 100.0, step: float = 40.0) -> str:
    xs = np.arange(0.0, size + 1e-6, step)
    ys = np.arange(0.0, size + 1e-6, step)
    grid = np.full((len(ys), len(xs)), z, dtype=float)
    tin = svc.create_tin_from_grid(grid, x_origin=0.0, y_origin=0.0, cell_size=step, name="FlatTopo", surface_type="terrain")
    return svc.save_surface(tin, site_id, source_type="survey", source_reference="flat.xyz")


def test_playback_4d_actual_fraction_multical_horizon_strict_bool_and_cdt_eop():
    with SessionLocal() as db:
        sfx = uuid.uuid4().hex[:6]
        site = Site(site_id=f"w35-s-{sfx}", name="W35 Mine")
        db.add(site)
        db.flush()

        cal_a = Calendar(site_id=site.site_id, name="Cal-A", is_default=True)
        cal_b = Calendar(site_id=site.site_id, name="Cal-B", is_default=False)
        db.add_all([cal_a, cal_b])
        db.flush()

        pa1 = Period(calendar_id=cal_a.calendar_id, name="A-P1", start_datetime=datetime(2026, 1, 1), end_datetime=datetime(2026, 2, 1), duration_hours=744.0, working_hours=600.0, is_working_period=True)
        pa2 = Period(calendar_id=cal_a.calendar_id, name="A-P2", start_datetime=datetime(2026, 2, 1), end_datetime=datetime(2026, 3, 1), duration_hours=672.0, working_hours=550.0, is_working_period=True)
        pa3 = Period(calendar_id=cal_a.calendar_id, name="A-P3", start_datetime=datetime(2026, 3, 1), end_datetime=datetime(2026, 4, 1), duration_hours=744.0, working_hours=600.0, is_working_period=True)
        pb1 = Period(calendar_id=cal_b.calendar_id, name="B-P1", start_datetime=datetime(2026, 1, 15), end_datetime=datetime(2026, 2, 15), duration_hours=744.0, working_hours=600.0, is_working_period=True)
        db.add_all([pa1, pa2, pa3, pb1])
        db.flush()

        mt_waste = MaterialType(site_id=site.site_id, name="Overburden", category="Waste")
        res = Resource(site_id=site.site_id, name="EX-1", resource_type="Excavator", base_rate=500.0)
        # Small 6x6 block INSIDE a single 40x40 terrain cell (contains NO terrain vertices!)
        area = ActivityArea(
            site_id=site.site_id,
            name="OB-Small",
            bench_level="B100",
            elevation_rl=100.0,
            geometry={"polygon": [[52, 52], [58, 52], [58, 58], [52, 58]], "top_rl": 100.0, "bottom_rl": 80.0},
            slice_states=[{"slice_index": 0, "tonnes": 1000.0, "is_coal": "false"}],
        )
        # Horizon P1..P2 on Cal-A must exclude A-P3 (SOL-7-03) while keeping B-P1 (Option A!)
        sv = ScheduleVersion(
            site_id=site.site_id,
            name="W35 Plan",
            status="Draft",
            horizon_start_period_id=pa1.period_id,
            horizon_end_period_id=pa2.period_id,
        )
        db.add_all([mt_waste, res, area, sv])
        db.flush()
        db.add_all([
            # Only 400 / 1000 t scheduled in A-P1 with string bool "false" (PLAY-7-01 & PLAY-7-04)
            Task(
                schedule_version_id=sv.version_id,
                activity_area_id=area.area_id,
                period_id=pa1.period_id,
                resource_id=res.resource_id,
                material_type_id=mt_waste.material_type_id,
                planned_quantity=400.0,
                kpi_tags={"is_coal": "false"},
            ),
            # Task in Calendar B (Option A unified multi-calendar timeline!)
            Task(
                schedule_version_id=sv.version_id,
                activity_area_id=area.area_id,
                period_id=pb1.period_id,
                resource_id=res.resource_id,
                material_type_id=mt_waste.material_type_id,
                planned_quantity=100.0,
                kpi_tags={"is_coal": "false"},
            ),
        ])
        db.commit()

        svc = SurfaceService(db)
        _flat_terrain(svc, site.site_id, size=200.0, z=100.0, step=40.0)

        pb = Playback4DService(db).build_playback_4d(sv.version_id)
        p_names = [p["name"] for p in pb["periods"]]
        # Horizon intersection excludes A-P3; unified timeline includes B-P1 chronologically between A-P1 and A-P2!
        assert p_names == ["A-P1", "B-P1", "A-P2"], p_names
        assert pb["is_multi_calendar"] is True
        assert pb["lom_total_tonnes"] == pytest.approx(500.0)
        assert all(p["calendar_id"] and p["calendar_name"] for p in pb["periods"])

        # String bool "false" must classify as WASTE (coal=0, waste=400 in A-P1)
        f_a1 = pb["period_frames"][0]
        assert f_a1["kpis"]["period_coal_t"] == 0.0
        assert f_a1["kpis"]["period_waste_t"] == pytest.approx(400.0)
        assert f_a1["area_states"][area.area_id]["is_coal"] is False

        # After last task (A-P2), 500/1000 t MUST stay "partial" at mined_fraction=0.5 (NOT forced to 1.0!)
        f_a2 = pb["period_frames"][2]
        st_a2 = f_a2["area_states"][area.area_id]
        assert st_a2["state"] == "partial", st_a2
        assert st_a2["mined_fraction"] == pytest.approx(0.5, abs=1e-3)
        assert st_a2["current_top_rl"] == pytest.approx(90.0, abs=1e-2)

        # Clipped CDT EOP surface MUST depress the 6x6 block interior (RL90) while keeping outside terrain at RL100!
        eop = Playback4DService(db).build_eop_surface(sv.version_id, pa2.period_id)
        eop_verts = eop["vertices"]
        eop_tin = TINSurface(
            name="EOP",
            vertices=[Point3D(x=v[0], y=v[1], z=v[2]) for v in eop_verts],
            triangles=[Triangle(i=t[0], j=t[1], k=t[2]) for t in eop["triangles"]],
        )
        assert eop["min_rl"] == pytest.approx(90.0, abs=1e-2)
        assert eop["max_rl"] == pytest.approx(100.0, abs=1e-2)
        assert svc.query_elevation(eop_tin, 55.0, 55.0) == pytest.approx(90.0, abs=1e-2)
        assert svc.query_elevation(eop_tin, 10.0, 10.0) == pytest.approx(100.0, abs=1e-2)


def test_pit_design_watertight_concave_cdt_upward_dump_and_clipped_cut_fill():
    with SessionLocal() as db:
        sfx = uuid.uuid4().hex[:6]
        site = Site(site_id=f"w35-geo-{sfx}", name="W35 Geo")
        db.add(site)
        db.commit()
        svc = SurfaceService(db)
        topo_id = _flat_terrain(svc, site.site_id, size=200.0, z=100.0, step=20.0)

        pds = PitDesignService(db)

        # GEO-7-01: Concave U-shaped pit floor cap has ZERO missing area (no bridge/gap!)
        u_ring = [(40, 40, 100), (140, 40, 100), (140, 140, 100), (110, 140, 100), (110, 70, 100), (70, 70, 100), (70, 140, 100), (40, 140, 100)]
        pit = pds.project_pit_benches(
            site_id=site.site_id,
            base_vertices=[list(p) for p in u_ring],
            bench_height_m=10.0,
            batter_angle_deg=60.0,
            berm_width_m=5.0,
            num_benches=2,
            direction="down",
            clip_to_surface_id=topo_id,
            name_prefix="U_Pit",
        )
        ga = pit["geometry_audit"]
        assert ga["floor_cap_upward_normals_ok"] is True, ga
        assert ga["consistent_wall_winding"] is True, ga
        assert ga["cap_missing_area_m2"] == pytest.approx(0.0, abs=1e-2), ga

        # GEO-7-02: Upward-dump clipped pit has consistent_wall_winding=True & downward outward base cap
        dump = pds.project_pit_benches(
            site_id=site.site_id,
            base_vertices=[[60, 60, 100], [120, 60, 100], [120, 120, 100], [60, 120, 100]],
            bench_height_m=10.0,
            batter_angle_deg=45.0,
            berm_width_m=5.0,
            num_benches=2,
            direction="up",
            clip_to_surface_id=topo_id,
            name_prefix="Dump",
        )
        dga = dump["geometry_audit"]
        assert dga["consistent_wall_winding"] is True, dga
        assert dga["floor_cap_upward_normals_ok"] is True, dga
        assert dga["cap_missing_area_m2"] == pytest.approx(0.0, abs=1e-2), dga

        # GEO-7-03: Clipped-cell cut/fill on triangle boundary (true area = 2812.5, cut = 28,125 bcm)
        low_tin = svc.create_tin_from_grid(np.full((6, 6), 90.0), x_origin=0.0, y_origin=0.0, cell_size=40.0, name="Low90", surface_type="pit_design")
        low_id = svc.save_surface(low_tin, site.site_id, source_type="design")
        tri_bound = [[0, 0], [75, 0], [0, 75]]  # area = 0.5 * 75 * 75 = 2812.5 m²
        cf_pds = pds.compute_cut_fill_volume(site.site_id, topo_id, low_id, boundary_vertices=tri_bound, grid_spacing_m=60.0)
        assert cf_pds["plan_area_m2"] == pytest.approx(2812.5, abs=1.0), cf_pds
        assert cf_pds["cut_volume_bcm"] == pytest.approx(28125.0, abs=10.0), cf_pds

        topo_tin = svc.load_surface(topo_id)
        cf_svc = svc.calculate_volume_between_surfaces(topo_tin, low_tin, grid_spacing=60.0, boundary=[(p[0], p[1]) for p in tri_bound])
        assert cf_svc.area_m2 == pytest.approx(2812.5, abs=1.0)
        assert cf_svc.cut_volume == pytest.approx(28125.0, abs=10.0)


def test_cad_net_area_boolean_group_surface_provenance_and_kriging_cv():
    with SessionLocal() as db:
        sfx = uuid.uuid4().hex[:6]
        site = Site(site_id=f"w35-cad-{sfx}", name="W35 CAD")
        db.add(site)
        db.commit()

        cs = CADStringService(db)
        outer = cs.create_string(site.site_id, "Outer", [(0, 0, 100), (100, 0, 100), (100, 100, 100), (0, 100, 100)], string_type="boundary", is_closed=True)
        cs.create_string(site.site_id, "Hole", [(25, 25, 100), (75, 25, 100), (75, 75, 100), (25, 75, 100)], string_type="hole", is_closed=True, parent_string_id=outer.string_id)
        m = cs.compute_string_metrics(outer.string_id)
        # GEO-7-04: 100x100 - 50x50 = 7500 m² net area
        assert m["gross_area_m2"] == pytest.approx(10000.0)
        assert m["hole_area_m2"] == pytest.approx(2500.0)
        assert m["area_m2"] == pytest.approx(7500.0)

        # Disjoint union of two 10x10 squares returns total 200 via /area endpoint
        sq1 = cs.create_string(site.site_id, "Sq1", [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)], string_type="boundary", is_closed=True)
        sq2 = cs.create_string(site.site_id, "Sq2", [(50, 0, 0), (60, 0, 0), (60, 10, 0), (50, 10, 0)], string_type="boundary", is_closed=True)
        b_res = cs.boolean_strings(site.site_id, sq1.string_id, sq2.string_id, operation="union", output_name="DisjointU")
        assert b_res["component_count"] == 2
        prim_id = b_res["string"].string_id
        site_id = site.site_id
        h = _auth_headers(db, site_id, "planner")

    client = TestClient(app)
    ra = client.get(f"/strings/{prim_id}/area", headers=h)
    assert ra.status_code == 200, ra.text
    assert ra.json()["total_area_m2"] == pytest.approx(200.0, abs=1.0), ra.json()

    # GEO-7-05: Surface import response includes persisted source_type & source_reference
    xyz = b"0 0 100\n10 0 100\n0 10 100\n10 10 101\n"
    ri = client.post(
        "/surfaces/import/file",
        data={"site_id": site_id, "name": "ImportedXYZ", "surface_type": "terrain"},
        files={"file": ("survey_demo.xyz", xyz, "text/plain")},
        headers=h,
    )
    assert ri.status_code == 200, ri.text
    rb = ri.json()
    assert rb["source_type"] == "xyz"
    assert rb["source_reference"] == "survey_demo.xyz"

    # GEO-7-06: Kriging cross_validate ignores NaN sample values & accepts allow_idw_fallback
    ks = KrigingService()
    samples = [
        SamplePoint(x=0, y=0, z=0, value=10.0),
        SamplePoint(x=10, y=0, z=0, value=12.0),
        SamplePoint(x=0, y=10, z=0, value=11.0),
        SamplePoint(x=10, y=10, z=0, value=13.0),
        SamplePoint(x=5, y=5, z=0, value=11.5),
        SamplePoint(x=2, y=2, z=0, value=float("nan")),
    ]
    rmse = ks.cross_validate(samples, method="idw", allow_idw_fallback=True)
    assert np.isfinite(rmse) and rmse >= 0.0


def test_wave35_round1_regressions_delete_part1_holes_wall_winding_and_empty_bounds():
    with SessionLocal() as db:
        sfx = uuid.uuid4().hex[:6]
        site = Site(site_id=f"w35-r1-{sfx}", name="W35 R1")
        db.add(site)
        db.commit()
        site_id = site.site_id

        # 1. Deleting part 1 of a disjoint boolean union MUST preserve part 2!
        cs = CADStringService(db)
        s1 = cs.create_string(site_id, "P1", [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)], string_type="boundary", is_closed=True)
        s2 = cs.create_string(site_id, "P2", [(50, 0, 0), (60, 0, 0), (60, 10, 0), (50, 10, 0)], string_type="boundary", is_closed=True)
        b_res = cs.boolean_strings(site_id, s1.string_id, s2.string_id, operation="union", output_name="KeepPart2")
        parts = b_res["strings"]
        assert len(parts) == 2
        part1_id, part2_id = parts[0].string_id, parts[1].string_id
        assert cs.delete_string(part1_id) is True
        part2 = cs.get_string(part2_id)
        assert part2 is not None and part2.parent_string_id is None
        assert cs.calculate_area(part2_id) == pytest.approx(100.0)

        # 2. Overlapping holes are NOT double-subtracted (two identical 50x50 holes inside 100x100 => 7500!)
        box_big = cs.create_string(site_id, "Big", [(0, 0, 0), (100, 0, 0), (100, 100, 0), (0, 100, 0)], string_type="boundary", is_closed=True)
        h1 = cs.create_string(site_id, "H1", [(10, 10, 0), (60, 10, 0), (60, 60, 0), (10, 60, 0)], string_type="hole", is_closed=True, parent_string_id=box_big.string_id)
        cs.create_string(site_id, "H2", [(10, 10, 0), (60, 10, 0), (60, 60, 0), (10, 60, 0)], string_type="hole", is_closed=True, parent_string_id=box_big.string_id)
        assert cs.calculate_area(box_big.string_id) == pytest.approx(7500.0)
        h1_id = h1.string_id
        hdrs = _auth_headers(db, site_id, "planner")

        # 3. create_tin_from_grid rejects cell_size_y <= 0
        svc = SurfaceService(db)
        with pytest.raises(ValueError):
            svc.create_tin_from_grid(np.full((3, 3), 100.0), 0.0, 0.0, 10.0, cell_size_y=0.0)

        # 4. Self-intersecting empty boundary in compute_cut_fill_volume returns zeroed result (no unpack crash)
        topo_id = _flat_terrain(svc, site_id, size=100.0, z=100.0, step=25.0)
        cf_empty = PitDesignService(db).compute_cut_fill_volume(
            site_id, topo_id, topo_id, boundary_vertices=[[0, 0], [10, 0], [0, 0], [0, 0]]
        )
        assert cf_empty["plan_area_m2"] == 0.0

        # 5. Staggered adjacent excavated blocks in EOP surface:
        # Deep [20..50] x [20..70] @ RL80 partially borders Shal [50..80] x [40..70] @ RL90 and uncut RL100 on y=[20..40]
        cal = Calendar(site_id=site_id, name="C", is_default=True)
        db.add(cal)
        db.flush()
        p1 = Period(calendar_id=cal.calendar_id, name="P1", start_datetime=datetime(2026, 1, 1), end_datetime=datetime(2026, 2, 1), duration_hours=744.0, working_hours=600.0, is_working_period=True)
        a_deep = ActivityArea(site_id=site_id, name="Deep", bench_level="B80", geometry={"polygon": [[20, 20], [50, 20], [50, 70], [20, 70]], "top_rl": 100.0, "bottom_rl": 80.0}, slice_states=[{"tonnes": 100.0, "is_coal": False}])
        a_shal = ActivityArea(site_id=site_id, name="Shal", bench_level="B90", geometry={"polygon": [[50, 40], [80, 40], [80, 70], [50, 70]], "top_rl": 100.0, "bottom_rl": 90.0}, slice_states=[{"tonnes": 100.0, "is_coal": False}])
        sv = ScheduleVersion(site_id=site_id, name="Adj", status="Draft")
        res = Resource(site_id=site_id, name="EX", resource_type="Excavator", base_rate=500.0)
        db.add_all([p1, a_deep, a_shal, sv, res])
        db.flush()
        db.add_all([
            Task(schedule_version_id=sv.version_id, activity_area_id=a_deep.area_id, period_id=p1.period_id, resource_id=res.resource_id, planned_quantity=100.0),
            Task(schedule_version_id=sv.version_id, activity_area_id=a_shal.area_id, period_id=p1.period_id, resource_id=res.resource_id, planned_quantity=100.0),
        ])
        db.commit()
        eop = Playback4DService(db).build_eop_surface(sv.version_id, p1.period_id)
        verts = eop["vertices"]
        has_outer_wall_100 = False
        has_shared_wall_90 = False
        for t in eop["triangles"]:
            a, b, c = verts[t[0]], verts[t[1]], verts[t[2]]
            if abs(a[0] - 50.0) < 1e-3 and abs(b[0] - 50.0) < 1e-3 and abs(c[0] - 50.0) < 1e-3:
                ymid = (a[1] + b[1] + c[1]) / 3.0
                zmax = max(a[2], b[2], c[2])
                if ymid > 40.5:
                    # Shared seam with Shal (y in [40, 70]): MUST cap at 90.0 (no spike to 100!)
                    assert zmax <= 90.01, (a, b, c)
                    has_shared_wall_90 = True
                elif ymid < 39.5:
                    # Uncut outer terrain seam (y in [20, 40]): MUST rise all the way to 100.0 (no gap!)
                    if zmax >= 99.99:
                        has_outer_wall_100 = True
        assert has_shared_wall_90 and has_outer_wall_100

    # /strings/{hole_id}/area returns hole's own area (not parent's net area)
    client = TestClient(app)
    rh = client.get(f"/strings/{h1_id}/area", headers=hdrs)
    assert rh.status_code == 200, rh.text
    assert rh.json()["total_area_m2"] == pytest.approx(2500.0)
    assert rh.json()["hole_count"] == 0
