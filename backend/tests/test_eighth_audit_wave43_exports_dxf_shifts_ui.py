"""Wave 43 (v2.54.0) regression tests:
- EXP-8-01: DST-aware MSP XML <Duration> (23h spring-forward, 25h fall-back)
- EXP-8-02: Always-filtered export bundle + recomputed cumulative KPIs & MaterialType.category in bench_rows
- EXP-8-03: Incremental phased 3D DXF cut slices (distinct Z elevations per period, no repeated full-bench solid)
- EXP-8-04 Option A: Version-scoped shifts.csv + manifest.json legacy fallback disclosure + live SQLite migration round-trip
- EXP-8-05: Blank period_ids=,,, returns HTTP 422
- EXP-8-06: GeoJSON falls through to valid crs_wkt when EPSG transformer init fails
"""

from __future__ import annotations

import io
import json
import os
import sqlite3
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Role, Site, User, UserSiteAccess
from app.domain.models_resource import ActivityArea, MaterialType, Resource
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_shift_scheduling import EquipmentUnit, ShiftAssignment
from app.main import app
from app.services.auth_service import AuthService
from app.services.schedule_export_service import ScheduleExportService
from app.services.security import session_manager


@pytest.fixture()
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


def _make_site(db, name: str, tz: str = "UTC", epsg=None, wkt=None) -> Site:
    s = Site(site_id=str(uuid.uuid4()), name=name, time_zone=tz, crs_epsg=epsg, crs_wkt=wkt)
    db.add(s)
    db.flush()
    return s


def _auth_headers(db, site_id: str, role_name: str = "admin"):
    uid = f"w43-{uuid.uuid4().hex[:8]}"
    uname = f"w43_{uuid.uuid4().hex[:8]}"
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


def _build_two_period_schedule(db, tz="UTC", epsg=None, wkt=None):
    site = _make_site(db, f"W43-{uuid.uuid4().hex[:6]}", tz=tz, epsg=epsg, wkt=wkt)
    cal = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="Cal", timezone=tz, is_default=True)
    db.add(cal)
    db.flush()
    p1 = Period(
        period_id=str(uuid.uuid4()), calendar_id=cal.calendar_id, name="P1",
        start_datetime=datetime(2026, 3, 8, 0, 0), end_datetime=datetime(2026, 3, 9, 0, 0),
        duration_hours=23.0 if tz == "America/New_York" else 24.0, sequence=1,
    )
    p2 = Period(
        period_id=str(uuid.uuid4()), calendar_id=cal.calendar_id, name="P2",
        start_datetime=datetime(2026, 3, 9, 0, 0), end_datetime=datetime(2026, 3, 10, 0, 0),
        duration_hours=24.0, sequence=2,
    )
    mat_coal = MaterialType(
        material_type_id=str(uuid.uuid4()), site_id=site.site_id, name="Thermal Coal", category="Coal",
    )
    area = ActivityArea(
        area_id=str(uuid.uuid4()), site_id=site.site_id, name="Block A",
        bench_level="100mRL",
        geometry={"polygon": [[0, 0], [50, 0], [50, 50], [0, 50]], "top_rl": 110.0, "bottom_rl": 100.0},
    )
    res_obj = Resource(resource_id=str(uuid.uuid4()), site_id=site.site_id, name="EX", resource_type="Excavator")
    sv1 = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="V1", status="Draft")
    sv2 = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="V2", status="Draft")
    db.add_all([p1, p2, mat_coal, area, res_obj, sv1, sv2])
    db.flush()
    eu1 = EquipmentUnit(unit_id=str(uuid.uuid4()), site_id=site.site_id, resource_id=res_obj.resource_id, unit_code="EX01", name="Ex1")
    eu2 = EquipmentUnit(unit_id=str(uuid.uuid4()), site_id=site.site_id, resource_id=res_obj.resource_id, unit_code="EX02", name="Ex2")
    db.add_all([eu1, eu2])
    db.flush()
    db.add_all([
        Task(
            task_id=str(uuid.uuid4()), schedule_version_id=sv1.version_id, period_id=p1.period_id,
            activity_area_id=area.area_id, material_type_id=mat_coal.material_type_id,
            planned_quantity=400.0, start_datetime=datetime(2026, 3, 8, 0, 0), end_datetime=datetime(2026, 3, 9, 0, 0),
        ),
        Task(
            task_id=str(uuid.uuid4()), schedule_version_id=sv1.version_id, period_id=p2.period_id,
            activity_area_id=area.area_id, material_type_id=mat_coal.material_type_id,
            planned_quantity=600.0, start_datetime=datetime(2026, 3, 9, 0, 0), end_datetime=datetime(2026, 3, 10, 0, 0),
        ),
        ShiftAssignment(
            assignment_id=str(uuid.uuid4()), site_id=site.site_id, period_id=p1.period_id,
            schedule_version_id=sv1.version_id, equipment_unit_id=eu1.unit_id, planned_productive_hours=8.0,
        ),
        ShiftAssignment(
            assignment_id=str(uuid.uuid4()), site_id=site.site_id, period_id=p1.period_id,
            schedule_version_id=sv2.version_id, equipment_unit_id=eu2.unit_id, planned_productive_hours=9.0,
        ),
    ])
    db.commit()
    return site, p1, p2, sv1, sv2


def test_exp8_01_msp_xml_dst_duration(db_session):
    """EXP-8-01: NY spring-forward 2026-03-08 00:00 -> 2026-03-09 00:00 exports PT23H0M0S."""
    _site, p1, _p2, sv1, _sv2 = _build_two_period_schedule(db_session, tz="America/New_York")
    xml_bytes, _mt, _fn = ScheduleExportService(db_session).export(sv1.version_id, "msp_xml")
    root = ET.fromstring(xml_bytes)
    ns = {"m": "http://schemas.microsoft.com/project"}
    durs = [el.text for el in root.findall(".//m:Task[m:OutlineLevel='2']/m:Duration", ns)]
    assert "PT23H0M0S" in durs, durs
    assert "PT24H0M0S" in durs, durs


def test_exp8_02_04_filtered_kpis_material_cat_and_version_scoped_shifts(db_session):
    """EXP-8-02: P2-only export recomputes cum_total=600 (100%) & includes material_categories; EXP-8-04: version-scoped shifts."""
    _site, _p1, p2, sv1, _sv2 = _build_two_period_schedule(db_session)
    svc = ScheduleExportService(db_session)
    bundle_p2 = svc._collect_bundle(sv1.version_id, period_ids=[p2.period_id])
    assert bundle_p2["kpis"]["total_t"] == pytest.approx(600.0)
    assert bundle_p2["playback"]["period_frames"][0]["kpis"]["cum_total_t"] == pytest.approx(600.0)
    assert bundle_p2["playback"]["period_frames"][0]["kpis"]["pct_complete"] == pytest.approx(100.0)
    assert bundle_p2["bench_rows"][0]["material_categories"] == ["Coal"]

    # EXP-9-01 (supersedes Wave 43 subset recomputation): per-area cumulative progress stays canonical
    # across filtered period subsets so P2-only exports preserve P1 (400t) + P2 (600t) = 1000t (100% mined).
    p2_frame = bundle_p2["playback"]["period_frames"][0]
    assert p2_frame["kpis"]["cum_strip_ratio"] == pytest.approx(0.0)
    a_state_p2 = next(iter(p2_frame["area_states"].values()))
    assert a_state_p2["cum_mined_tonnes"] == pytest.approx(1000.0)
    assert a_state_p2["mined_fraction"] == pytest.approx(1.0)

    zip_bytes, _mt, _fn = svc.export(sv1.version_id, "csv_zip")
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        shifts_txt = zf.read("shifts.csv").decode("utf-8")
    assert manifest["shifts_scope"] == "version_scoped"
    assert "shifts_scope" in shifts_txt.splitlines()[0]
    assert "EX01" in shifts_txt
    assert "EX02" not in shifts_txt


def test_exp8_03_phased_3d_dxf_distinct_z_slices(db_session):
    """EXP-8-03: P1 (400t) and P2 (600t) emit distinct non-overlapping Z slices (110->106, 106->100)."""
    import ezdxf

    _site, _p1, _p2, sv1, _sv2 = _build_two_period_schedule(db_session)
    dxf_bytes, _mt, _fn = ScheduleExportService(db_session).export(sv1.version_id, "dxf")
    doc = ezdxf.read(io.StringIO(dxf_bytes.decode("utf-8")))
    msp = doc.modelspace()
    z_by_layer = {}
    for ent in msp.query("3DFACE"):
        ly = ent.dxf.layer
        zs = [round(float(ent.dxf.get(f"vtx{i}").z), 2) for i in range(4)]
        z_by_layer.setdefault(ly, set()).update(zs)
    assert "SCHED_P01_COAL" in z_by_layer and "SCHED_P02_COAL" in z_by_layer
    assert z_by_layer["SCHED_P01_COAL"] != z_by_layer["SCHED_P02_COAL"], z_by_layer
    assert max(z_by_layer["SCHED_P01_COAL"]) == pytest.approx(110.0)
    assert min(z_by_layer["SCHED_P01_COAL"]) == pytest.approx(106.0)
    assert max(z_by_layer["SCHED_P02_COAL"]) == pytest.approx(106.0)
    assert min(z_by_layer["SCHED_P02_COAL"]) == pytest.approx(100.0)


def test_exp8_05_blank_period_ids_422_and_exp8_06_wkt_fallback(db_session):
    """EXP-8-05: blank period_ids=,,, -> 422; EXP-8-06: valid crs_wkt rescues failed EPSG init."""
    wgs84_wkt = (
        'GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],'
        'PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]]'
    )
    site, _p1, _p2, sv1, _sv2 = _build_two_period_schedule(db_session, epsg=999999, wkt=wgs84_wkt)
    hdrs = _auth_headers(db_session, site.site_id)
    client = TestClient(app)

    r_blank = client.get(f"/schedule/versions/{sv1.version_id}/export?format=csv_zip&period_ids=,,,", headers=hdrs)
    assert r_blank.status_code == 422, r_blank.text

    gj_bytes, _mt, _fn = ScheduleExportService(db_session).export(sv1.version_id, "geojson")
    gj = json.loads(gj_bytes.decode("utf-8"))
    meta = gj.get("crs_metadata") or gj.get("metadata", {}).get("crs") or gj.get("crs") or {}
    # If pyproj is installed, WKT fallback succeeds and sets rfc7946_wgs84=True
    from app.services.crs_service import PYPROJ_AVAILABLE
    if PYPROJ_AVAILABLE:
        assert meta.get("rfc7946_wgs84") is True, gj


def test_wave43_sqlite_migration_preserves_partial_unique_index(tmp_path):
    """Verify k7f1a2b3c4d5 splits partial unique indexes on upgrade and restores on downgrade."""
    db_file = tmp_path / "w43_mig.db"
    backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    cfg = Config(os.path.join(backend_dir, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(backend_dir, "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")

    prev_db_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = f"sqlite:///{db_file.as_posix()}"
    try:
        command.upgrade(cfg, "head")
        conn = sqlite3.connect(str(db_file))
        try:
            head_idxs = dict(
                conn.execute(
                    "SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name='shift_assignments'"
                ).fetchall()
            )
            fks = conn.execute("PRAGMA foreign_key_list(shift_assignments)").fetchall()
        finally:
            conn.close()
        assert "uq_shift_assign_ver_person_period" in head_idxs
        assert "uq_shift_assign_legacy_person_period" in head_idxs
        assert "ix_shift_assignments_schedule_version_id" in head_idxs
        # Verify FK ON DELETE CASCADE to schedule_versions(version_id) (W43-R3-M4)
        sv_fks = [fk for fk in fks if fk[2] == "schedule_versions" and fk[3] == "schedule_version_id"]
        assert sv_fks and str(sv_fks[0][6]).upper() == "CASCADE", fks

        command.downgrade(cfg, "j6e0f1a2b3c4")
        conn = sqlite3.connect(str(db_file))
        try:
            idx_sql = dict(
                conn.execute(
                    "SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name='shift_assignments'"
                ).fetchall()
            )
        finally:
            conn.close()
        assert "ix_shift_assignments_unique_person_period" in idx_sql
        assert "WHERE" in (idx_sql["ix_shift_assignments_unique_person_period"] or "").upper()
        command.upgrade(cfg, "head")
    finally:
        if prev_db_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = prev_db_url


def test_exp8_l5_fallback_25h_thin_bench_dxf_multi_version_person_and_legacy_disclosures(db_session):
    """L5 assertions:
    - 25h fall-back MSP XML Duration (America/New_York 2026-11-01 -> 2026-11-02)
    - thin-bench 100.05..100.00 3-period DXF slices stay strictly inside [100.00, 100.05]
    - non-null personnel_id permitted across two schedule versions on the same period
    - legacy_site_level_untagged fallback and mixed excluded_untagged_shift_count disclosures
    - solve_roster honors schedule_version_id scoping and rejects cross-site versions
    """
    import ezdxf
    from app.domain.models_shift_scheduling import Personnel
    from app.services.shift_scheduling_service import shift_scheduling_service

    # 1. Fall-back 25h DST duration in MSP XML
    site_fb = _make_site(db_session, f"W43-FB-{uuid.uuid4().hex[:6]}", tz="America/New_York")
    cal_fb = Calendar(calendar_id=str(uuid.uuid4()), site_id=site_fb.site_id, name="FBCal", timezone="America/New_York", is_default=True)
    db_session.add(cal_fb)
    db_session.flush()
    p_fb = Period(
        period_id=str(uuid.uuid4()), calendar_id=cal_fb.calendar_id, name="FallBackDay",
        start_datetime=datetime(2026, 11, 1, 0, 0), end_datetime=datetime(2026, 11, 2, 0, 0),
        duration_hours=24.0, sequence=1, is_working_period=True,
    )
    sv_fb = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site_fb.site_id, name="VFB", status="Draft")
    mat_fb = MaterialType(material_type_id=str(uuid.uuid4()), site_id=site_fb.site_id, name="Coal", category="Coal")
    area_thin = ActivityArea(
        area_id=str(uuid.uuid4()), site_id=site_fb.site_id, name="ThinBench",
        bench_level="100mRL",
        geometry={"polygon": [[0, 0], [20, 0], [20, 20], [0, 20]], "top_rl": 100.05, "bottom_rl": 100.00},
    )
    db_session.add_all([p_fb, sv_fb, mat_fb, area_thin])
    db_session.flush()
    p_fb2 = Period(
        period_id=str(uuid.uuid4()), calendar_id=cal_fb.calendar_id, name="P2",
        start_datetime=datetime(2026, 11, 2, 0, 0), end_datetime=datetime(2026, 11, 3, 0, 0),
        duration_hours=24.0, sequence=2, is_working_period=True,
    )
    p_fb3 = Period(
        period_id=str(uuid.uuid4()), calendar_id=cal_fb.calendar_id, name="P3",
        start_datetime=datetime(2026, 11, 3, 0, 0), end_datetime=datetime(2026, 11, 4, 0, 0),
        duration_hours=24.0, sequence=3, is_working_period=True,
    )
    db_session.add_all([p_fb2, p_fb3])
    db_session.flush()
    db_session.add_all([
        Task(
            task_id=str(uuid.uuid4()), schedule_version_id=sv_fb.version_id, period_id=p_fb.period_id,
            activity_area_id=area_thin.area_id, material_type_id=mat_fb.material_type_id,
            planned_quantity=100.0, start_datetime=datetime(2026, 11, 1, 0, 0), end_datetime=datetime(2026, 11, 2, 0, 0),
        ),
        Task(
            task_id=str(uuid.uuid4()), schedule_version_id=sv_fb.version_id, period_id=p_fb2.period_id,
            activity_area_id=area_thin.area_id, material_type_id=mat_fb.material_type_id,
            planned_quantity=100.0, start_datetime=datetime(2026, 11, 2, 0, 0), end_datetime=datetime(2026, 11, 3, 0, 0),
        ),
        Task(
            task_id=str(uuid.uuid4()), schedule_version_id=sv_fb.version_id, period_id=p_fb3.period_id,
            activity_area_id=area_thin.area_id, material_type_id=mat_fb.material_type_id,
            planned_quantity=100.0, start_datetime=datetime(2026, 11, 3, 0, 0), end_datetime=datetime(2026, 11, 4, 0, 0),
        ),
    ])
    db_session.commit()

    svc = ScheduleExportService(db_session)
    xml_bytes, _mt, _fn = svc.export(sv_fb.version_id, "msp_xml")
    root = ET.fromstring(xml_bytes)
    ns = {"m": "http://schemas.microsoft.com/project"}
    durs = [el.text for el in root.findall(".//m:Task[m:OutlineLevel='2']/m:Duration", ns)]
    assert "PT25H0M0S" in durs, durs

    # 2. Thin-bench 100.05..100.00 3-period DXF slices strictly inside [100.00, 100.05]
    dxf_bytes, _mt, _fn = svc.export(sv_fb.version_id, "dxf")
    doc = ezdxf.read(io.StringIO(dxf_bytes.decode("utf-8")))
    all_zs = []
    for ent in doc.modelspace().query("3DFACE"):
        all_zs.extend(float(ent.dxf.get(f"vtx{i}").z) for i in range(4))
    assert all_zs, "Expected 3DFACE entities for thin bench"
    assert min(all_zs) >= 100.00 - 1e-6, min(all_zs)
    assert max(all_zs) <= 100.05 + 1e-6, max(all_zs)

    # 3. Non-null personnel_id across two schedule versions on the same period + mixed excluded_untagged_shift_count
    site_mv, p1_mv, _p2_mv, sv1_mv, sv2_mv = _build_two_period_schedule(db_session)
    res_mv = db_session.query(Resource).filter(Resource.site_id == site_mv.site_id).first()
    eu_mv = EquipmentUnit(unit_id=str(uuid.uuid4()), site_id=site_mv.site_id, resource_id=res_mv.resource_id, unit_code="EX03", name="Ex3")
    op_mv = Personnel(personnel_id=str(uuid.uuid4()), site_id=site_mv.site_id, employee_code="OP-MV", full_name="Op MultiVer", is_active=True)
    db_session.add_all([eu_mv, op_mv])
    db_session.flush()
    db_session.add_all([
        ShiftAssignment(
            assignment_id=str(uuid.uuid4()), site_id=site_mv.site_id, period_id=p1_mv.period_id,
            schedule_version_id=sv1_mv.version_id, equipment_unit_id=eu_mv.unit_id,
            personnel_id=op_mv.personnel_id, planned_productive_hours=8.0, status="Assigned",
        ),
        ShiftAssignment(
            assignment_id=str(uuid.uuid4()), site_id=site_mv.site_id, period_id=p1_mv.period_id,
            schedule_version_id=sv2_mv.version_id, equipment_unit_id=eu_mv.unit_id,
            personnel_id=op_mv.personnel_id, planned_productive_hours=8.0, status="Assigned",
        ),
        ShiftAssignment(
            assignment_id=str(uuid.uuid4()), site_id=site_mv.site_id, period_id=p1_mv.period_id,
            schedule_version_id=None, equipment_unit_id=eu_mv.unit_id,
            personnel_id=None, planned_productive_hours=6.0, status="Unmanned",
        ),
    ])
    db_session.commit()

    z_mixed, _mt, _fn = svc.export(sv1_mv.version_id, "csv_zip")
    with zipfile.ZipFile(io.BytesIO(z_mixed)) as zf:
        man_mixed = json.loads(zf.read("manifest.json").decode("utf-8"))
    assert man_mixed["shifts_scope"] == "version_scoped"
    assert man_mixed["excluded_untagged_shift_count"] == 1

    # 4. Pure legacy_site_level_untagged fallback
    sv_legacy = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site_mv.site_id, name="VLegacy", status="Draft")
    db_session.add(sv_legacy)
    db_session.commit()
    z_leg, _mt, _fn = svc.export(sv_legacy.version_id, "csv_zip")
    with zipfile.ZipFile(io.BytesIO(z_leg)) as zf:
        man_leg = json.loads(zf.read("manifest.json").decode("utf-8"))
    assert man_leg["shifts_scope"] == "legacy_site_level_untagged"
    assert man_leg["excluded_untagged_shift_count"] == 0

    # 5. solve_roster honors schedule_version_id scoping and rejects cross-site versions
    other_site = _make_site(db_session, f"W43-OTH-{uuid.uuid4().hex[:6]}")
    other_sv = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=other_site.site_id, name="OtherSV", status="Draft")
    db_session.add(other_sv)
    db_session.commit()
    with pytest.raises(ValueError, match="INVALID_SCHEDULE_VERSION"):
        shift_scheduling_service.solve_roster(
            db_session, site_id=site_mv.site_id, calendar_id=p1_mv.calendar_id,
            schedule_version_id=other_sv.version_id, persist=False,
        )
    res_sv1 = shift_scheduling_service.solve_roster(
        db_session, site_id=site_mv.site_id, calendar_id=p1_mv.calendar_id,
        schedule_version_id=sv1_mv.version_id, persist=True, roll_up_capacity=False,
    )
    assert res_sv1["schedule_version_id"] == sv1_mv.version_id
    # V2 rows MUST remain untouched after version-scoped solve for V1
    v2_count = db_session.query(ShiftAssignment).filter(ShiftAssignment.schedule_version_id == sv2_mv.version_id).count()
    assert v2_count >= 2, v2_count


def test_wave43_round2_version_isolation_cascade_and_bench_parity(db_session):
    """Round-2 regression tests:
    - H1: recompute_resource_period_availability & validate_assignment_candidate isolate versions
    - M1: deleting a ScheduleVersion cascades its version-scoped ShiftAssignments (never promotes to legacy NULL)
    - M2: bench_rows matches Playback4DService strictly when MaterialType.category is blank or 'Topsoil'
    - M3: GET /shift-scheduling/roster/{site_id}?schedule_version_id=... filters assignments cleanly
    """
    from app.domain.models_shift_scheduling import Personnel
    from app.services.shift_scheduling_service import shift_scheduling_service

    site, p1, _p2, sv1, sv2 = _build_two_period_schedule(db_session)
    res_obj = db_session.query(Resource).filter(Resource.site_id == site.site_id).first()
    eu = db_session.query(EquipmentUnit).filter(EquipmentUnit.site_id == site.site_id).first()
    op = Personnel(personnel_id=str(uuid.uuid4()), site_id=site.site_id, employee_code="OP-R2", full_name="Op R2", is_active=True)
    db_session.add(op)
    db_session.flush()

    # Clear fixture shifts to test exact version isolation
    db_session.query(ShiftAssignment).filter(ShiftAssignment.site_id == site.site_id).delete()
    sa_v1 = ShiftAssignment(
        assignment_id=str(uuid.uuid4()), site_id=site.site_id, period_id=p1.period_id,
        schedule_version_id=sv1.version_id, equipment_unit_id=eu.unit_id,
        personnel_id=op.personnel_id, planned_productive_hours=6.0, status="Assigned",
    )
    sa_v2 = ShiftAssignment(
        assignment_id=str(uuid.uuid4()), site_id=site.site_id, period_id=p1.period_id,
        schedule_version_id=sv2.version_id, equipment_unit_id=eu.unit_id,
        personnel_id=op.personnel_id, planned_productive_hours=11.0, status="Assigned",
    )
    db_session.add_all([sa_v1, sa_v2])
    db_session.commit()

    # H1a: capacity roll-up scoped to V1 sees 6h, NOT V2's 11h
    info_v1 = shift_scheduling_service.recompute_resource_period_availability(
        db_session, site.site_id, res_obj.resource_id, p1, schedule_version_id=sv1.version_id,
    )
    assert info_v1["manned_hours"] == pytest.approx(6.0)

    # H1b: validate_assignment_candidate scoped to V1 ignores V2's assignment on same period/operator
    p1.is_working_period = True
    p1.is_maintenance_window = False
    db_session.commit()
    errs = shift_scheduling_service.validate_assignment_candidate(
        db_session, site.site_id, p1, eu, op,
        exclude_assignment_id=sa_v1.assignment_id,
        schedule_version_id=sv1.version_id,
    )
    assert not any("already assigned" in e.lower() for e in errs), errs

    # M3: /roster/{site_id}?schedule_version_id=sv1 returns only V1 rows, and omitted returns only NULL legacy rows
    hdrs = _auth_headers(db_session, site.site_id)
    client = TestClient(app)
    r = client.get(
        f"/shift-scheduling/roster/{site.site_id}?calendar_id={p1.calendar_id}&schedule_version_id={sv1.version_id}",
        headers=hdrs,
    )
    assert r.status_code == 200, r.text
    rows = r.json()["assignments"]
    assert len(rows) == 1 and rows[0]["schedule_version_id"] == sv1.version_id
    r_leg = client.get(
        f"/shift-scheduling/roster/{site.site_id}?calendar_id={p1.calendar_id}",
        headers=hdrs,
    )
    assert r_leg.status_code == 200, r_leg.text
    assert r_leg.json()["assignments"] == []

    # W43-R3-H1: version-scoped solve_roster preserves shared ResourcePeriodParameters
    from app.domain.models_resource import ResourcePeriodParameters
    rpp = ResourcePeriodParameters(
        resource_id=res_obj.resource_id, period_id=p1.period_id,
        availability_fraction=0.77, utilisation_fraction=1.0, efficiency_fraction=1.0, rate_factor=1.0,
    )
    db_session.add(rpp)
    db_session.commit()
    p1.is_working_period = True
    db_session.commit()
    res_vs = shift_scheduling_service.solve_roster(
        db_session, site_id=site.site_id, calendar_id=p1.calendar_id,
        schedule_version_id=sv1.version_id, persist=True, roll_up_capacity=True,
    )
    assert any("preserved unchanged" in w for w in res_vs.get("warnings", [])), res_vs.get("warnings")
    db_session.refresh(rpp)
    assert rpp.availability_fraction == pytest.approx(0.77)

    # M2: bench_rows parity for MaterialType(name="Coal", category=None) -> waste (matching Playback4DService)
    mat_blank = MaterialType(
        material_type_id=str(uuid.uuid4()), site_id=site.site_id, name="Coal", category=None,
    )
    area_w = ActivityArea(
        area_id=str(uuid.uuid4()), site_id=site.site_id, name="Block B", bench_level="90mRL",
        geometry={"polygon": [[0, 0], [10, 0], [10, 10], [0, 10]], "top_rl": 95.0, "bottom_rl": 90.0},
    )
    db_session.add_all([mat_blank, area_w])
    db_session.flush()
    db_session.add(Task(
        task_id=str(uuid.uuid4()), schedule_version_id=sv1.version_id, period_id=p1.period_id,
        activity_area_id=area_w.area_id, material_type_id=mat_blank.material_type_id,
        planned_quantity=250.0, start_datetime=datetime(2026, 3, 8, 0, 0), end_datetime=datetime(2026, 3, 9, 0, 0),
    ))
    db_session.commit()
    b_p = ScheduleExportService(db_session)._collect_bundle(sv1.version_id)
    row_90 = next(x for x in b_p["bench_rows"] if x["bench_level"] == "90mRL")
    assert row_90["coal_t"] == pytest.approx(0.0)
    assert row_90["waste_t"] == pytest.approx(250.0)
    assert sum(x["coal_t"] for x in b_p["bench_rows"]) == pytest.approx(b_p["kpis"]["coal_total_t"])

    # M1 / W43-R3-M4: deleting sv2 MUST genuinely CASCADE-delete sa_v2 (not orphan or nullify) while keeping sv1's row
    sv2_id = sv2.version_id
    sa_v2_id = sa_v2.assignment_id
    sa_v1_id = db_session.query(ShiftAssignment.assignment_id).filter(ShiftAssignment.schedule_version_id == sv1.version_id).first()[0]
    db_session.delete(sv2)
    db_session.commit()
    db_session.expire_all()
    assert db_session.get(ShiftAssignment, sa_v2_id) is None, f"Orphaned ShiftAssignment after deleting {sv2_id}"
    assert db_session.get(ShiftAssignment, sa_v1_id) is not None
    null_cnt = (
        db_session.query(ShiftAssignment)
        .filter(ShiftAssignment.site_id == site.site_id, ShiftAssignment.schedule_version_id.is_(None))
        .count()
    )
    assert null_cnt == 0
