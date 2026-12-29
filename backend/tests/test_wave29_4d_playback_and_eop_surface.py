"""Wave 29 (v2.40.0) — 4D Excavation Playback & EOP Dynamic Pit Surface Tests."""

from datetime import datetime, timedelta
import uuid

from fastapi.testclient import TestClient
import pytest

from app.database import SessionLocal
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Role, Site, User, UserSiteAccess
from app.domain.models_flow import FlowNetwork, FlowNode
from app.domain.models_resource import ActivityArea, Resource
from app.domain.models_schedule_results import InventoryBalance
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_surface import Surface
from app.main import app
from app.services.auth_service import AuthService
from app.services.security import session_manager


def _user_headers(db, site_id=None, is_admin=False):
    uid = f"w29-{uuid.uuid4().hex[:8]}"
    uname = f"w29_{uuid.uuid4().hex[:6]}"
    u = User(
        user_id=uid,
        username=uname,
        email=f"{uname}@example.com",
        password_hash=AuthService.get_password_hash("StrongPass!123"),
        is_active=True,
    )
    db.add(u)
    db.flush()
    rname = "admin" if is_admin else "viewer"
    role = db.query(Role).filter(Role.name == rname).first()
    if not role:
        role = Role(name=rname)
        db.add(role)
        db.flush()
    u.roles.append(role)
    if site_id and not is_admin:
        db.add(UserSiteAccess(user_id=uid, site_id=site_id, access_level="viewer"))
    db.commit()
    sess = session_manager.create_session(db, user_id=u.user_id, ip_address="127.0.0.1", user_agent="pytest")
    tok = AuthService.create_access_token(
        {"sub": u.username, "user_id": u.user_id, "roles": [rname], "session_id": sess.session_id}
    )
    return {"Authorization": f"Bearer {tok}"}


def test_playback_4d_transitions_kpis_stockpiles_and_eop_surface():
    db = SessionLocal()
    try:
        sid = f"w29-site-{uuid.uuid4().hex[:6]}"
        other_sid = f"w29-other-{uuid.uuid4().hex[:6]}"
        db.add_all([Site(site_id=sid, name="Wave 29 Test Mine"), Site(site_id=other_sid, name="Other Mine")])
        db.flush()

        cal = Calendar(site_id=sid, name="W29 Cal", is_default=True)
        db.add(cal)
        db.flush()

        t0 = datetime(2026, 1, 1)
        p1 = Period(
            calendar_id=cal.calendar_id, name="2026-Q1",
            start_datetime=t0, end_datetime=t0 + timedelta(days=90),
            duration_hours=2160.0, working_hours=1800.0, is_working_period=True,
        )
        p2 = Period(
            calendar_id=cal.calendar_id, name="2026-Q2",
            start_datetime=t0 + timedelta(days=90), end_datetime=t0 + timedelta(days=180),
            duration_hours=2160.0, working_hours=1800.0, is_working_period=True,
        )
        p3 = Period(
            calendar_id=cal.calendar_id, name="2026-Q3",
            start_datetime=t0 + timedelta(days=180), end_datetime=t0 + timedelta(days=270),
            duration_hours=2160.0, working_hours=1800.0, is_working_period=True,
        )
        db.add_all([p1, p2, p3])
        db.flush()

        res = Resource(site_id=sid, name="EX-401", resource_type="Excavator", base_rate=1000.0)
        area_waste = ActivityArea(
            site_id=sid,
            name="OB_Strip1",
            bench_level="B1100",
            elevation_rl=1100.0,
            geometry={
                "polygon": [[0, 0], [100, 0], [100, 100], [0, 100]],
                "top_rl": 1100.0,
                "bottom_rl": 1080.0,
            },
            slice_count=1,
            slice_states=[{"slice_index": 0, "tonnes": 1000.0, "is_coal": False}],
        )
        area_coal = ActivityArea(
            site_id=sid,
            name="SeamA_Block1",
            bench_level="B1080",
            elevation_rl=1080.0,
            geometry={
                "polygon": [[0, 0], [100, 0], [100, 100], [0, 100]],
                "top_rl": 1080.0,
                "bottom_rl": 1070.0,
            },
            slice_count=1,
            slice_states=[{"slice_index": 0, "tonnes": 500.0, "is_coal": True}],
        )
        db.add_all([res, area_waste, area_coal])
        db.flush()

        net = FlowNetwork(site_id=sid, name="W29 Net")
        db.add(net)
        db.flush()
        sp_node = FlowNode(
            network_id=net.network_id, name="ROM Pad", node_type="Stockpile", capacity_tonnes=1000.0
        )
        db.add(sp_node)
        db.flush()

        # Original non-degenerate terrain TIN covering [0..100, 0..100] + untouched point (250,250) at z=1105m
        topo = Surface(
            site_id=sid,
            name="Original Topo",
            surface_type="terrain",
            source_type="xyz",
        )
        topo.set_geometry(
            vertices=[
                (0.0, 0.0, 1105.0),
                (100.0, 0.0, 1105.0),
                (250.0, 250.0, 1105.0),
                (0.0, 250.0, 1105.0),
            ],
            triangles=[(0, 1, 2), (0, 2, 3)],
        )
        db.add(topo)

        sv = ScheduleVersion(site_id=sid, name="W29 4D Plan", status="Draft")
        db.add(sv)
        db.flush()

        # Multi-period waste block: 400t in P1 (partial 40%), 600t in P2 (mined by P3)
        # Coal block: 500t in P3 (active_coal in P3)
        db.add_all([
            Task(
                schedule_version_id=sv.version_id, period_id=p1.period_id,
                activity_area_id=area_waste.area_id, resource_id=res.resource_id,
                planned_quantity=400.0, kpi_tags={"is_coal": False},
                expected_quality_vector={"Ash": 75.0, "CV": 2.0},
            ),
            Task(
                schedule_version_id=sv.version_id, period_id=p2.period_id,
                activity_area_id=area_waste.area_id, resource_id=res.resource_id,
                planned_quantity=600.0, kpi_tags={"is_coal": False},
            ),
            Task(
                schedule_version_id=sv.version_id, period_id=p3.period_id,
                activity_area_id=area_coal.area_id, resource_id=res.resource_id,
                planned_quantity=500.0, kpi_tags={"is_coal": True},
                expected_quality_vector={"Ash": 14.5, "CV": 24.2},
            ),
            InventoryBalance(
                schedule_version_id=sv.version_id, period_id=p3.period_id,
                node_id=sp_node.node_id, opening_tonnes=100.0, additions_tonnes=500.0,
                reclaim_tonnes=200.0, closing_tonnes=400.0, capacity_tonnes=1000.0,
            ),
        ])
        db.commit()

        hdrs = _user_headers(db, site_id=sid, is_admin=False)
        other_hdrs = _user_headers(db, site_id=other_sid, is_admin=False)
        client = TestClient(app)

        # Tenant isolation check
        assert client.get(f"/schedule/versions/{sv.version_id}/playback-4d", headers=other_hdrs).status_code == 403
        assert client.get(f"/schedule/versions/{sv.version_id}/eop-surface/{p2.period_id}", headers=other_hdrs).status_code == 403

        r = client.get(f"/schedule/versions/{sv.version_id}/playback-4d", headers=hdrs)
        assert r.status_code == 200
        data = r.json()
        assert len(data["periods"]) == 3
        assert len(data["period_frames"]) == 3
        assert data["lom_total_tonnes"] == pytest.approx(1500.0)

        f1, f2, f3 = data["period_frames"]
        # P1: waste partially mined (40%), coal future
        assert f1["area_states"][area_waste.area_id]["state"] == "partial"
        assert f1["area_states"][area_waste.area_id]["mined_fraction"] == pytest.approx(0.4)
        assert f1["area_states"][area_waste.area_id]["current_top_rl"] == pytest.approx(1092.0)
        assert f1["area_states"][area_coal.area_id]["state"] == "future"
        assert f1["kpis"]["pct_complete"] == pytest.approx(400.0 / 1500.0 * 100.0, abs=0.1)

        # P2: waste active (finishes 100% in P2)
        assert f2["area_states"][area_waste.area_id]["state"] == "active_waste"
        assert f2["area_states"][area_waste.area_id]["mined_fraction"] == pytest.approx(1.0)
        assert f2["area_states"][area_coal.area_id]["state"] == "future"

        # P3: waste mined, coal active_coal, stockpile balance populated
        assert f3["area_states"][area_waste.area_id]["state"] == "mined"
        assert f3["area_states"][area_coal.area_id]["state"] == "active_coal"
        assert f3["area_states"][area_coal.area_id]["ash_pct"] == pytest.approx(14.5)
        assert f3["area_states"][area_coal.area_id]["cv_mj_kg"] == pytest.approx(24.2)
        assert f3["kpis"]["pct_complete"] == pytest.approx(100.0)
        assert f3["stockpile_balances"][sp_node.node_id]["closing_tonnes"] == pytest.approx(400.0)
        assert f3["stockpile_balances"][sp_node.node_id]["utilization_pct"] == pytest.approx(40.0)

        # EOP dynamic CDT surface depresses excavated footprint interior to 1080m after P2, leaves (250,250) at 1105m
        es = client.get(f"/schedule/versions/{sv.version_id}/eop-surface/{p2.period_id}", headers=hdrs)
        assert es.status_code == 200
        es_data = es.json()
        assert es_data["depressed_vertex_count"] >= 1
        assert es_data["min_rl"] == pytest.approx(1080.0)
        assert es_data["max_rl"] == pytest.approx(1105.0)
        from app.services.surface_service import Point3D, SurfaceService, TINSurface, Triangle
        eop_tin = TINSurface(
            name="EOP",
            vertices=[Point3D(x=v[0], y=v[1], z=v[2]) for v in es_data["vertices"]],
            triangles=[Triangle(i=t[0], j=t[1], k=t[2]) for t in es_data["triangles"]],
        )
        ss = SurfaceService(db)
        assert ss.query_elevation(eop_tin, 10.0, 10.0) == pytest.approx(1080.0)
        assert ss.query_elevation(eop_tin, 250.0, 250.0) == pytest.approx(1105.0)
    finally:
        db.close()
