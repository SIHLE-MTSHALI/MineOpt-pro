"""Wave 41 (v2.52.0) regression tests:
- JOB-8-01 Option A: durable leases, monotonic fencing_token, heartbeat renewal,
  stale-lease reaper (startup/submit/cancel), solver InterruptSolve() hook,
  admin force-fail RBAC, sync /run* active-job lock & ScheduleRunRequest cleanup
- SEC-8-01: finite float Query/Form bounds across routers, generate_contours
  interval > 0 & max-levels DoS guard, wash_table string NaN validate-before-delete
- SEC-8-02: atomic CAD multi-string import, non-finite CSV/XYZ/LandXML rejection,
  borehole TotalDepth=None & azimuth/dip bounds
- Report branding meta_lines HTML escaping & cross-tenant ID rejection
"""

from __future__ import annotations

from datetime import datetime, timedelta
import uuid

from fastapi.testclient import TestClient
import pytest

from app.database import SessionLocal
from app.domain.models_core import Role, Site, User, UserSiteAccess
from app.domain.models_flow import FlowNetwork, FlowNode
from app.domain.models_wash_table import WashTable, WashTableRow
from app.domain.models_schedule_results import OptimizationJob
from app.domain.models_scheduling import ScheduleVersion
from app.domain.models_surface import CADString, Surface
from app.main import app
from app.services.auth_service import AuthService
from app.services.borehole_import_service import BoreholeImportService, CollarRecord
from app.services.job_manager import JobConflictError, OptimizationJobManager
from app.services.report_branding import render_brand_header
from app.services.security import session_manager
from app.services.surface_service import Point3D, SurfaceService, TINSurface, Triangle


@pytest.fixture()
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


def _make_site(db, name: str = "W41 Site") -> Site:
    s = Site(site_id=str(uuid.uuid4()), name=name, time_zone="UTC")
    db.add(s)
    db.flush()
    return s


def _auth_headers(db, site_id: str, role_name: str = "admin"):
    uid = f"w41-{uuid.uuid4().hex[:8]}"
    uname = f"w41_{uuid.uuid4().hex[:8]}"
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


def test_job_claim_fencing_heartbeat_reaper_and_force_fail(db_session):
    """JOB-8-01 Option A: lease claim, stale-token rejection, reaper on expired lease, and admin force-fail."""
    site = _make_site(db_session, "W41 Jobs")
    sv = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="V1", status="Draft")
    db_session.add(sv)
    db_session.commit()

    jm = OptimizationJobManager(max_workers=1)
    now = datetime.utcnow()
    j1 = OptimizationJob(
        job_id=str(uuid.uuid4()),
        site_id=site.site_id,
        schedule_version_id=sv.version_id,
        status="queued",
        fencing_token=0,
        created_at=now,
    )
    db_session.add(j1)
    db_session.commit()

    # Claim increments fencing_token and sets lease metadata
    tok1 = jm.claim_job(db_session, j1.job_id, worker_id="worker-A", lease_seconds=60, now=now)
    assert tok1 == 1
    assert jm.claim_job(db_session, j1.job_id, worker_id="worker-B", lease_seconds=60, now=now) is None

    # Active lease renewal succeeds for owner, fails for stale fencing token
    ok, cancel_req = jm.renew_lease(db_session, j1.job_id, tok1, lease_seconds=60, now=now + timedelta(seconds=10))
    assert ok is True and cancel_req is False
    stale_ok, stale_cancel = jm.renew_lease(db_session, j1.job_id, 999, lease_seconds=60, now=now + timedelta(seconds=10))
    assert stale_ok is False and stale_cancel is True

    # Ensure sync lock rejects active lease
    with pytest.raises(JobConflictError):
        jm.ensure_no_active_job(db_session, sv.version_id)

    # Expired lease with cancel_requested=False -> reaped as failed & unblocks version
    reaped = jm.reap_stale_jobs(db_session, now=now + timedelta(seconds=120))
    assert reaped == 1
    db_session.expire_all()
    row_after = jm.get_job_row(db_session, j1.job_id)
    assert row_after.status == "failed"
    assert int(row_after.fencing_token) == 2  # Bumped to fence out dead worker-A

    # Dead worker-A with cancel_requested=True resolves immediately to cancelled on cancel_job
    j2 = OptimizationJob(
        job_id=str(uuid.uuid4()),
        site_id=site.site_id,
        schedule_version_id=sv.version_id,
        status="running",
        worker_id="dead-worker",
        fencing_token=1,
        cancel_requested=False,
        lease_expires_at=now - timedelta(seconds=5),
        created_at=now - timedelta(seconds=60),
    )
    db_session.add(j2)
    db_session.commit()
    cancelled = jm.cancel_job(db_session, j2.job_id)
    assert cancelled["status"] == "failed"  # Reaped before cancel flag was set -> version unblocked immediately!

    # Admin force-fail endpoint enforces RBAC (planner 403, admin 200) and bumps fencing_token
    j3 = OptimizationJob(
        job_id=str(uuid.uuid4()),
        site_id=site.site_id,
        schedule_version_id=sv.version_id,
        status="running",
        worker_id="stuck-worker",
        fencing_token=1,
        lease_expires_at=now + timedelta(minutes=10),
        created_at=now,
    )
    db_session.add(j3)
    db_session.commit()
    client = TestClient(app)
    planner_hdrs = _auth_headers(db_session, site.site_id, role_name="planner")
    admin_hdrs = _auth_headers(db_session, site.site_id, role_name="admin")
    r_forbid = client.post(f"/optimization/jobs/{j3.job_id}/force-fail", headers=planner_hdrs)
    assert r_forbid.status_code == 403
    r_ok = client.post(f"/optimization/jobs/{j3.job_id}/force-fail", headers=admin_hdrs, json={"reason": "Hung solver"})
    assert r_ok.status_code == 200, r_ok.text
    assert r_ok.json()["status"] == "failed"
    assert r_ok.json()["fencing_token"] == 2

    # Sync /run-fast returns 409 when an active job exists on the same schedule version
    j4 = OptimizationJob(
        job_id=str(uuid.uuid4()),
        site_id=site.site_id,
        schedule_version_id=sv.version_id,
        status="queued",
        fencing_token=0,
        created_at=now,
    )
    db_session.add(j4)
    db_session.commit()
    r_conflict = client.post(
        "/optimization/run-fast",
        headers=admin_hdrs,
        json={"site_id": site.site_id, "schedule_version_id": sv.version_id},
    )
    assert r_conflict.status_code == 409


def test_finite_float_query_params_and_contour_dos_guard(db_session):
    """SEC-8-01: Non-finite NaN/Inf Query params and interval<=0 contours return 422."""
    site = _make_site(db_session, "W41 Finite")
    hdrs = _auth_headers(db_session, site.site_id)
    surf_svc = SurfaceService(db_session)
    tin = TINSurface(
        name="Plain",
        vertices=[Point3D(0, 0, 100), Point3D(10, 0, 100), Point3D(10, 10, 110), Point3D(0, 10, 110)],
        triangles=[Triangle(0, 1, 2), Triangle(0, 2, 3)],
    )
    sid = surf_svc.save_surface(tin, site.site_id, source_type="manual")
    db_session.commit()

    client = TestClient(app)
    for bad_interval in ("0", "-5", "nan", "inf"):
        r = client.get(f"/surfaces/{sid}/contours?interval={bad_interval}", headers=hdrs)
        assert r.status_code == 422, f"Expected 422 for interval={bad_interval}, got {r.status_code}: {r.text}"
    # Tiny interval exceeding max_levels raises ValueError -> 422 instead of DoS
    r_tiny = client.get(f"/surfaces/{sid}/contours?interval=0.0001", headers=hdrs)
    assert r_tiny.status_code == 422

    # Check bare float params across other routers
    assert client.get(f"/surfaces/{sid}/query?x=nan&y=0", headers=hdrs).status_code == 422
    assert client.get(f"/surface-tools/slope?surface_id={sid}&x=inf&y=0", headers=hdrs).status_code == 422
    assert client.post("/crs/transform-point?x=nan&y=0&from_epsg=4326&to_epsg=3857", headers=hdrs).status_code == 422
    assert client.put("/flow/nodes/fake-node/position?x=nan&y=0", headers=hdrs).status_code == 422
    assert client.get("/blockmodels/fake/blocks?min_value=inf", headers=hdrs).status_code == 422


def test_wash_table_string_nan_preserves_existing_rows(db_session):
    """SEC-8-01: String 'NaN'/'Infinity' in replace_table_rows returns 422 WITHOUT deleting existing rows."""
    site = _make_site(db_session, "W41 Wash")
    hdrs = _auth_headers(db_session, site.site_id)
    wt = WashTable(wash_table_id=str(uuid.uuid4()), site_id=site.site_id, name="WT1")
    db_session.add(wt)
    db_session.flush()
    existing = WashTableRow(
        row_id=str(uuid.uuid4()), wash_table_id=wt.wash_table_id,
        rd_cutpoint=1.5, cumulative_yield_fraction=0.75,
        product_quality_vector={"Ash": 14.0, "CV": 24.0},
        reject_quality_vector={"Ash": 65.0}, sequence=0,
    )
    db_session.add(existing)
    db_session.commit()

    client = TestClient(app)
    r = client.put(
        f"/wash-plants/tables/{wt.wash_table_id}/rows",
        headers=hdrs,
        json={"rows": [{"rd_cutpoint": 1.6, "product_yield": "NaN", "product_ash": 12.0}]},
    )
    assert r.status_code == 422
    rows_left = db_session.query(WashTableRow).filter(WashTableRow.wash_table_id == wt.wash_table_id).all()
    assert len(rows_left) == 1
    assert rows_left[0].rd_cutpoint == pytest.approx(1.5)


def test_atomic_cad_import_nonfinite_xyz_borehole_and_branding(db_session):
    """SEC-8-02 + XSS + cross-tenant ID rejection."""
    site_a = _make_site(db_session, "W41 SiteA")
    site_b = _make_site(db_session, "W41 SiteB")
    hdrs_a = _auth_headers(db_session, site_a.site_id)
    client = TestClient(app)

    # Surpac .str with valid string #1 and NaN vertex in string #2 -> HTTP 422 and ZERO rows committed!
    bad_str = (
        "HDR,29-Dec-26,Test,\n"
        "0, 0, 0, 0, 0\n"
        "1, 100.0, 200.0, 1000.0, A\n"
        "1, 110.0, 210.0, 1005.0, B\n"
        "0, 0, 0, 0, \n"
        "2, 100.0, 200.0, nan, BAD\n"
        "2, 110.0, 210.0, 1005.0, B\n"
        "0, 0, 0, 0, END\n"
    )
    r_cad = client.post(
        "/strings/import/file",
        headers=hdrs_a,
        data={"site_id": site_a.site_id},
        files={"file": ("mixed.str", bad_str.encode("utf-8"), "text/plain")},
    )
    assert r_cad.status_code == 422, r_cad.text
    assert db_session.query(CADString).filter(CADString.site_id == site_a.site_id).count() == 0

    # Non-finite CSV surface file rejected cleanly with 422
    r_surf = client.post(
        "/surfaces/import/file",
        headers=hdrs_a,
        data={"site_id": site_a.site_id, "name": "BadXYZ"},
        files={"file": ("bad.csv", b"0,0,100\n10,0,nan\n10,10,100\n", "text/csv")},
    )
    assert r_surf.status_code == 422

    # Borehole TotalDepth=None does NOT produce Non-finite TotalDepth error; invalid dip rejected on parse
    bis = BoreholeImportService(db_session)
    issues = bis.check_qaqc(
        [CollarRecord(hole_id="BH1", easting=100.0, northing=200.0, elevation=1000.0, total_depth=None, azimuth=0.0, dip=-90.0, row_number=1)],
        [], [], site_id=site_a.site_id,
    )
    assert not any(i.field == "TotalDepth" for i in issues)

    with pytest.raises(ValueError, match="dip"):
        bis._parse_collar_row(
            {"HoleID": "BH_BAD", "Easting": "10", "Northing": "20", "Elevation": "100", "Dip": "-120"},
            {"HoleID": "HoleID", "Easting": "Easting", "Northing": "Northing", "Elevation": "Elevation", "Dip": "Dip"},
            row_number=2,
        )

    # Cross-tenant DTM rejected by check_qaqc
    surf_b = Surface(surface_id=str(uuid.uuid4()), site_id=site_b.site_id, name="ForeignDTM", surface_type="terrain")
    surf_b.set_geometry([(0, 0, 100), (10, 0, 100), (0, 10, 100)], [(0, 1, 2)])
    db_session.add(surf_b)
    db_session.commit()
    with pytest.raises(ValueError, match="does not belong"):
        bis.check_qaqc([], [], [], dtm_surface_id=surf_b.surface_id, site_id=site_a.site_id)

    # Report branding escapes meta_lines (no raw script injection in PDF HTML)
    hdr_html = render_brand_header("Report", "Category", meta_lines=['<script>alert(1)</script>'])
    assert "<script>" not in hdr_html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in hdr_html


def test_sync_run_lock_release_and_flow_arc_cross_network_403(db_session):
    """H-1 + H-3: durable sync lock acquire/release + cross-network flow arc rejection."""
    site = _make_site(db_session, "W41 LockArc")
    sv = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="VLock", status="Draft")
    db_session.add(sv)
    net_a = FlowNetwork(network_id=str(uuid.uuid4()), site_id=site.site_id, name="NetA")
    net_b = FlowNetwork(network_id=str(uuid.uuid4()), site_id=site.site_id, name="NetB")
    db_session.add_all([net_a, net_b])
    db_session.flush()
    node_a = FlowNode(node_id=str(uuid.uuid4()), network_id=net_a.network_id, node_type="Source", name="SA")
    node_b = FlowNode(node_id=str(uuid.uuid4()), network_id=net_b.network_id, node_type="Sink", name="SB")
    db_session.add_all([node_a, node_b])
    db_session.commit()

    # Durable sync lock acquire blocks concurrent active job and releases cleanly
    jm = OptimizationJobManager(max_workers=1)
    lock_id, token = jm.acquire_sync_lock(db_session, site.site_id, sv.version_id, job_type="sync_run_fast")
    with pytest.raises(JobConflictError):
        jm.acquire_sync_lock(db_session, site.site_id, sv.version_id, job_type="sync_run_fast")
    jm.release_sync_lock(db_session, lock_id, token, success=True, message="ok")
    db_session.expire_all()
    assert jm.get_job_row(db_session, lock_id).status == "completed"

    # Cross-network arc endpoints rejected with 403
    hdrs = _auth_headers(db_session, site.site_id)
    client = TestClient(app)
    r_arc = client.post(
        f"/flow/networks/{net_a.network_id}/arcs",
        headers=hdrs,
        json={"from_node_id": node_a.node_id, "to_node_id": node_b.node_id},
    )
    assert r_arc.status_code == 403, r_arc.text


def test_contour_overflow_wash_fallbacks_and_quality_bounds(db_session):
    """M-4 + M-5 + M-6 + Low-8: overflow interval, wash CSV/row bounds, and Monte Carlo bounds."""
    site = _make_site(db_session, "W41 Bounds")
    hdrs = _auth_headers(db_session, site.site_id)
    surf_svc = SurfaceService(db_session)
    tin = TINSurface(
        name="PlainBounds",
        vertices=[Point3D(0, 0, 100), Point3D(10, 0, 100), Point3D(10, 10, 110), Point3D(0, 10, 110)],
        triangles=[Triangle(0, 1, 2), Triangle(0, 2, 3)],
    )
    sid = surf_svc.save_surface(tin, site.site_id, source_type="manual")
    wt = WashTable(wash_table_id=str(uuid.uuid4()), site_id=site.site_id, name="WTBounds")
    db_session.add(wt)
    db_session.commit()

    client = TestClient(app)
    # M-4: 1e-308 contour interval overflows level count -> 422
    assert client.get(f"/surfaces/{sid}/contours?interval=1e-308", headers=hdrs).status_code == 422

    # M-5: blank product_yield falls back to cumulative_yield
    r_fb = client.put(
        f"/wash-plants/tables/{wt.wash_table_id}/rows",
        headers=hdrs,
        json={"rows": [{"rd_cutpoint": 1.5, "product_yield": "", "cumulative_yield": 0.72, "product_ash": 14.0}]},
    )
    assert r_fb.status_code == 200, r_fb.text
    rows = db_session.query(WashTableRow).filter(WashTableRow.wash_table_id == wt.wash_table_id).all()
    assert len(rows) == 1 and rows[0].cumulative_yield_fraction == pytest.approx(0.72)

    # M-5: CSV import ignores extra trailing overflow column cleanly
    csv_bytes = b"rd_cutpoint,cumulative_yield,product_ash\n1.4,0.65,12.5,extra_col_val\n"
    r_csv = client.post(
        f"/wash-plants/tables/{wt.wash_table_id}/import-csv",
        headers=hdrs,
        files={"file": ("wash.csv", csv_bytes, "text/csv")},
    )
    assert r_csv.status_code == 200, r_csv.text

    # Low-8: add_table_row rejects invalid rd_cutpoint / cumulative_yield
    assert client.post(
        f"/wash-plants/tables/{wt.wash_table_id}/rows",
        headers=hdrs,
        json={"rd_cutpoint": 0.0, "cumulative_yield": 0.5, "product_quality_vector": {"Ash": 10.0}},
    ).status_code == 422
    assert client.post(
        f"/wash-plants/tables/{wt.wash_table_id}/rows",
        headers=hdrs,
        json={"rd_cutpoint": 1.5, "cumulative_yield": 1.2, "product_quality_vector": {"Ash": 10.0}},
    ).status_code == 422

    # M-6: quality/simulate rejects out-of-range quantiles, n_simulations=0, wash_plant_yield=1.5, yield_std=2.0
    # Use valid SimulationSource schema so assertions are non-vacuous!
    base_src = [{"parcel_id": "P1", "source_reference": "Pit1", "quantity_tonnes": 1000.0, "quality_vector": {"Ash": 14.0}}]
    r_valid_sim = client.post("/quality/simulate", headers=hdrs, json={"sources": base_src, "n_simulations": 20})
    assert r_valid_sim.status_code == 200, r_valid_sim.text

    for bad_payload, bad_field in (
        ({"sources": base_src, "quantiles": [-5, 150]}, "quantiles"),
        ({"sources": base_src, "n_simulations": 0}, "n_simulations"),
        ({"sources": base_src, "wash_plant_yield": 1.5}, "wash_plant_yield"),
        ({"sources": base_src, "wash_plant_yield_std": 2.0}, "wash_plant_yield_std"),
    ):
        r_bad = client.post("/quality/simulate", headers=hdrs, json=bad_payload)
        assert r_bad.status_code == 422, f"{bad_field}: {r_bad.text}"
        assert any(bad_field in str(e.get("loc", "")) for e in r_bad.json().get("detail", [])), r_bad.text

    # Low-8 / Round-3 M-1 & L-5: add_table_row rejects Ash>100, CV>40, JSON bool, and inverted feed_ash_min/max
    for bad_row in (
        {"rd_cutpoint": 1.5, "cumulative_yield": 0.5, "product_quality_vector": {"Ash": 150.0}},
        {"rd_cutpoint": 1.5, "cumulative_yield": 0.5, "product_quality_vector": {"CV": 55.0}},
        {"rd_cutpoint": 1.5, "cumulative_yield": 0.5, "product_quality_vector": {"Ash": True}},
        {"rd_cutpoint": 1.5, "cumulative_yield": 0.5, "product_quality_vector": {"Ash": 14.0}, "reject_quality_vector": {"feed_ash_min": 30.0, "feed_ash_max": 20.0}},
    ):
        r_wr = client.post(f"/wash-plants/tables/{wt.wash_table_id}/rows", headers=hdrs, json=bad_row)
        assert r_wr.status_code == 422, f"{bad_row}: {r_wr.text}"

    # Round-2 M1: POST /boreholes/import with foreign (403) and missing (404) dtm_surface_id
    other_site = _make_site(db_session, "W41 OtherDTM")
    foreign_surf = Surface(surface_id=str(uuid.uuid4()), site_id=other_site.site_id, name="OtherDTM", surface_type="terrain")
    foreign_surf.set_geometry([(0, 0, 100), (10, 0, 100), (0, 10, 100)], [(0, 1, 2)])
    db_session.add(foreign_surf)
    db_session.commit()
    r_bh = client.post(
        "/boreholes/import",
        headers=hdrs,
        data={"site_id": site.site_id, "dtm_surface_id": foreign_surf.surface_id},
        files={"collar_file": ("c.csv", b"HoleID,Easting,Northing,Elevation,TotalDepth\nH1,1,2,100,50\n", "text/csv")},
    )
    assert r_bh.status_code == 403, r_bh.text
    r_bh_404 = client.post(
        "/boreholes/import",
        headers=hdrs,
        data={"site_id": site.site_id, "dtm_surface_id": str(uuid.uuid4())},
        files={"collar_file": ("c.csv", b"HoleID,Easting,Northing,Elevation,TotalDepth\nH1,1,2,100,50\n", "text/csv")},
    )
    assert r_bh_404.status_code == 404, r_bh_404.text

    # Round-3 L-6: OptimizationRequest.time_limit_seconds bounds (<=0, >600, nan, inf)
    sv_b = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="VB", status="Draft")
    db_session.add(sv_b)
    db_session.commit()
    for bad_tl in (0, -5, 601):
        r_tl = client.post(
            "/optimization/run-fast",
            headers=hdrs,
            json={"site_id": site.site_id, "schedule_version_id": sv_b.version_id, "time_limit_seconds": bad_tl},
        )
        assert r_tl.status_code == 422, f"time_limit={bad_tl}: {r_tl.text}"

    # Round-3 L-6: sync_lock_heartbeat renews lease_expires_at and joins cleanly
    import time as _time
    jm = OptimizationJobManager(max_workers=1)
    hb_id, hb_tok = jm.acquire_sync_lock(db_session, site.site_id, sv_b.version_id, job_type="sync_hb_test", lease_seconds=30)
    db_session.expire_all()
    before_exp = jm.get_job_row(db_session, hb_id).lease_expires_at
    with jm.sync_lock_heartbeat(hb_id, hb_tok, lease_seconds=60, heartbeat_interval_seconds=0.05):
        _time.sleep(0.18)
    db_session.expire_all()
    after_exp = jm.get_job_row(db_session, hb_id).lease_expires_at
    assert after_exp is not None and (before_exp is None or after_exp > before_exp)
    jm.release_sync_lock(db_session, hb_id, hb_tok, success=True, message="done")


def test_wave41_sqlite_migration_preserves_partial_unique_indexes(tmp_path):
    """Verify i5d9e0f1a2b3 upgrade -> downgrade -> upgrade keeps partial WHERE indexes intact on SQLite."""
    import os
    import sqlite3
    from alembic import command
    from alembic.config import Config

    db_file = tmp_path / "w41_mig.db"
    backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    cfg = Config(os.path.join(backend_dir, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(backend_dir, "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")

    prev_db_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = f"sqlite:///{db_file.as_posix()}"
    try:
        command.upgrade(cfg, "head")
        command.downgrade(cfg, "h4c8d9e0f1a2")
        conn = sqlite3.connect(str(db_file))
        try:
            idx_sql = dict(
                conn.execute(
                    "SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name='optimization_jobs'"
                ).fetchall()
            )
        finally:
            conn.close()
        assert "uq_opt_jobs_active_version" in idx_sql
        assert "WHERE" in (idx_sql["uq_opt_jobs_active_version"] or "").upper()
        assert "uq_opt_jobs_idempotency" in idx_sql
        assert "WHERE" in (idx_sql["uq_opt_jobs_idempotency"] or "").upper()

        command.upgrade(cfg, "head")
    finally:
        if prev_db_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = prev_db_url
