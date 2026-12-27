"""Wave 30 (v2.41.0) — Existing Export Bugfixes, RBAC & Multi-Format Stakeholder Schedule Export Suite."""

from datetime import datetime, timedelta
import io
import json
import uuid
import xml.etree.ElementTree as ET
import zipfile

import ezdxf
from fastapi.testclient import TestClient
import openpyxl
import pytest

from app.database import SessionLocal
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Role, Site, User, UserSiteAccess
from app.domain.models_flow import FlowNetwork, FlowNode
from app.domain.models_reconciliation import ActualProductionRecord
from app.domain.models_resource import ActivityArea, Resource
from app.domain.models_schedule_results import DecisionExplanation, FlowResult
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_surface import Surface
from app.main import app
from app.services.auth_service import AuthService
from app.services.report_generator_service import ReportGeneratorService
from app.services.security import session_manager


def _make_headers(db, site_id=None, role_name="admin"):
    uid = f"w30-{role_name}-{uuid.uuid4().hex[:6]}"
    uname = f"w30_{role_name}_{uuid.uuid4().hex[:6]}"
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
    if site_id and role_name != "admin":
        db.add(UserSiteAccess(user_id=uid, site_id=site_id, access_level=role_name))
    db.commit()
    sess = session_manager.create_session(db, user_id=uid, ip_address="127.0.0.1", user_agent="pytest")
    tok = AuthService.create_access_token(
        {"sub": uname, "user_id": uid, "roles": [role_name], "session_id": sess.session_id}
    )
    return {"Authorization": f"Bearer {tok}"}


def _seed_export_site(db):
    sid = f"w30-site-{uuid.uuid4().hex[:6]}"
    other_sid = f"w30-other-{uuid.uuid4().hex[:6]}"
    db.add_all([Site(site_id=sid, name="Wave 30 Export Mine"), Site(site_id=other_sid, name="Other Mine")])
    db.flush()

    cal = Calendar(site_id=sid, name="W30 Cal", is_default=True)
    db.add(cal)
    db.flush()
    t0 = datetime(2026, 1, 1)
    p1 = Period(calendar_id=cal.calendar_id, name="2026-Q1", start_datetime=t0, end_datetime=t0 + timedelta(days=90), duration_hours=2160.0, working_hours=1800.0, is_working_period=True)
    p2 = Period(calendar_id=cal.calendar_id, name="2026-Q2", start_datetime=t0 + timedelta(days=90), end_datetime=t0 + timedelta(days=180), duration_hours=2160.0, working_hours=1800.0, is_working_period=True)
    db.add_all([p1, p2])
    db.flush()

    res = Resource(site_id=sid, name="EX-301", resource_type="Excavator", base_rate=800.0)
    a1 = ActivityArea(
        site_id=sid, name="OB_Cut1", bench_level="B1100", elevation_rl=1100.0,
        geometry={"polygon": [[0, 0], [100, 0], [100, 100], [0, 100]], "top_rl": 1100.0, "bottom_rl": 1085.0},
        slice_count=1, slice_states=[{"slice_index": 0, "tonnes": 1200.0, "is_coal": False}],
    )
    a2 = ActivityArea(
        site_id=sid, name="Seam1_BlkA", bench_level="B1085", elevation_rl=1085.0,
        geometry={"polygon": [[100, 0], [200, 0], [200, 100], [100, 100]], "top_rl": 1085.0, "bottom_rl": 1075.0},
        slice_count=1, slice_states=[{"slice_index": 0, "tonnes": 600.0, "is_coal": True}],
    )
    net = FlowNetwork(site_id=sid, name="W30 Net")
    db.add_all([res, a1, a2, net])
    db.flush()

    n_src = FlowNode(network_id=net.network_id, name="Pit A", node_type="Source")
    n_dst = FlowNode(network_id=net.network_id, name="ROM Pad", node_type="Stockpile")
    db.add_all([n_src, n_dst])
    db.flush()

    sv = ScheduleVersion(site_id=sid, name="W30 Plan", status="Draft")
    db.add(sv)
    db.flush()

    db.add_all([
        Task(
            schedule_version_id=sv.version_id, period_id=p1.period_id, activity_area_id=a1.area_id,
            resource_id=res.resource_id, planned_quantity=1200.0,
            start_datetime=t0, end_datetime=t0 + timedelta(hours=18),
            kpi_tags={"is_coal": False},
        ),
        Task(
            schedule_version_id=sv.version_id, period_id=p2.period_id, activity_area_id=a2.area_id,
            resource_id=res.resource_id, planned_quantity=600.0,
            start_datetime=t0 + timedelta(days=90), end_datetime=t0 + timedelta(days=90, hours=12),
            kpi_tags={"is_coal": True}, expected_quality_vector={"Ash": 14.0, "CV": 24.5},
        ),
        FlowResult(
            schedule_version_id=sv.version_id, period_id=p2.period_id,
            from_node_id=n_src.node_id, to_node_id=n_dst.node_id, tonnes=600.0, cost=1200.0, benefit=3000.0,
        ),
        DecisionExplanation(
            schedule_version_id=sv.version_id, period_id=p2.period_id,
            decision_type="Routing", summary_text="Routed Seam1 to ROM Pad",
            binding_constraints=[{"constraint": "cap", "status": "binding"}], total_penalty=0.0,
        ),
        ActualProductionRecord(
            site_id=sid, source_type="survey", record_date=t0 + timedelta(days=100),
            period_id=p2.period_id, actual_tonnes=580.0,
        ),
    ])

    # Malicious surface name to verify ZIP Slip & filename sanitization
    surf = Surface(site_id=sid, name="../../evil\"name\r\n.csv", surface_type="terrain")
    surf.set_geometry(vertices=[(0, 0, 100), (10, 0, 100), (0, 10, 100)], triangles=[(0, 1, 2)])
    db.add(surf)
    db.commit()
    return sid, other_sid, sv.version_id, p1.period_id, p2.period_id, surf.surface_id


def test_wave30_existing_export_reporting_and_rbac_bugfixes():
    db = SessionLocal()
    try:
        sid, other_sid, vid, p1_id, p2_id, surf_id = _seed_export_site(db)
        adm = _make_headers(db, site_id=sid, role_name="admin")
        viewer = _make_headers(db, site_id=sid, role_name="viewer")
        client = TestClient(app)

        # 1. Decisions CSV & Tasks CSV work (no 500 AttributeError)
        r_dec = client.get(f"/csv/export/decisions/{vid}", headers=adm)
        assert r_dec.status_code == 200
        assert "summary_text" in r_dec.text
        assert "Routed Seam1 to ROM Pad" in r_dec.text

        r_tasks = client.get(f"/csv/export/tasks/{vid}", headers=adm)
        assert r_tasks.status_code == 200
        assert "duration_hours" in r_tasks.text

        # 2. ZIP member names & Content-Disposition filename strictly sanitized (no ../ or CRLF)
        r_batch = client.post(
            "/csv/export/batch",
            json={"schedule_version_id": vid, "surface_ids": [surf_id], "include_decisions": True},
            headers=viewer,  # viewer MUST be allowed on read-only POST /csv/export/batch!
        )
        assert r_batch.status_code == 200
        zf = zipfile.ZipFile(io.BytesIO(r_batch.content))
        for name in zf.namelist():
            assert ".." not in name and "/" not in name and "\\" not in name
        assert "decisions.csv" in zf.namelist()

        r_surf = client.get(f"/csv/export/surface/{surf_id}", headers=adm)
        assert r_surf.status_code == 200
        cd = r_surf.headers.get("content-disposition", "")
        assert "\r" not in cd and "\n" not in cd and ".." not in cd

        # 3. planned_vs_actual CSV & HTML exports succeed (no KeyError: 0) and use REAL ActualProductionRecord
        rgs = ReportGeneratorService(db)
        rep = rgs.generate_report("planned_vs_actual", vid, period_ids=[p2_id])
        assert rep.summary["total_planned"] == pytest.approx(600.0)
        assert rep.summary["total_actual"] == pytest.approx(580.0)
        csv_out = rgs.export_to_csv(rep)
        assert "580.0" in csv_out
        html_out = rgs.export_to_html(rep)
        assert "580.0" in html_out

        # 4. /reporting/tables & /reporting/query 1:1 parity (including flow_nodes)
        tbls = client.get("/reporting/tables", headers=viewer).json()
        for t in tbls:
            q_resp = client.post(
                "/reporting/query",
                json={"from_table": t["tableName"], "select_columns": [c["columnName"] for c in t["columns"]], "limit": 5},
                headers=viewer,
            )
            assert q_resp.status_code == 200, f"Query failed for {t['tableName']}: {q_resp.text}"

        # 5. Executive pack rejects mismatched schedule_version_id across sites
        assert client.get(f"/reporting/site/{other_sid}/executive-pack?schedule_version_id={vid}", headers=adm).status_code == 404

        # 6. Viewer allowed on read-only POST compliance-report, blocked on mutating POST
        r_comp = client.post(f"/reporting/site/{sid}/compliance-report", json={"standard": "SAMREC_2016"}, headers=viewer)
        assert r_comp.status_code == 200
        r_mut = client.post("/schedule/versions", json={"site_id": sid, "name": "Nope"}, headers=viewer)
        assert r_mut.status_code == 403
    finally:
        db.close()


def test_wave30_all_seven_schedule_export_formats_and_tenant_isolation():
    db = SessionLocal()
    try:
        sid, other_sid, vid, _p1, _p2, _surf = _seed_export_site(db)
        viewer = _make_headers(db, site_id=sid, role_name="viewer")
        other_user = _make_headers(db, site_id=other_sid, role_name="viewer")
        client = TestClient(app)

        # Formats discovery
        rf = client.get(f"/schedule/versions/{vid}/export/formats", headers=viewer)
        assert rf.status_code == 200
        assert len(rf.json()["formats"]) == 7

        # Tenant isolation
        assert client.get(f"/schedule/versions/{vid}/export?format=xlsx", headers=other_user).status_code == 403

        # 1. Interactive HTML Deck
        r_html = client.get(f"/schedule/versions/{vid}/export?format=html_deck&theme=dark", headers=viewer)
        assert r_html.status_code == 200
        assert "pitSvg" in r_html.text and "periodRange" in r_html.text and "OB_Cut1" in r_html.text

        # 2. Board-Pack PDF (WeasyPrint or pure-Python PDF 1.4 fallback)
        r_pdf = client.get(f"/schedule/versions/{vid}/export?format=pdf", headers=viewer)
        assert r_pdf.status_code == 200
        assert r_pdf.content.startswith(b"%PDF-1.")

        # 3. 7-Sheet Excel .xlsx with native charts
        r_xlsx = client.get(f"/schedule/versions/{vid}/export?format=xlsx", headers=viewer)
        assert r_xlsx.status_code == 200
        wb = openpyxl.load_workbook(io.BytesIO(r_xlsx.content))
        assert len(wb.sheetnames) == 7
        assert len(wb["2. Period Schedule"]._charts) >= 2

        # 4. 3D DXF
        r_dxf = client.get(f"/schedule/versions/{vid}/export?format=dxf", headers=viewer)
        assert r_dxf.status_code == 200
        doc = ezdxf.read(io.StringIO(r_dxf.content.decode("utf-8")))
        assert any(l.dxf.name.startswith("SCHED_P") for l in doc.layers)

        # 5. GeoJSON
        r_geo = client.get(f"/schedule/versions/{vid}/export?format=geojson", headers=viewer)
        assert r_geo.status_code == 200
        fc = json.loads(r_geo.content.decode("utf-8"))
        assert fc["type"] == "FeatureCollection" and len(fc["features"]) == 2

        # 6. MS Project XML
        r_xml = client.get(f"/schedule/versions/{vid}/export?format=msp_xml", headers=viewer)
        assert r_xml.status_code == 200
        root = ET.fromstring(r_xml.content)
        assert root.tag.endswith("Project")

        # 7. CSV/ZIP Bundle
        r_zip = client.get(f"/schedule/versions/{vid}/export?format=csv_zip", headers=viewer)
        assert r_zip.status_code == 200
        zf = zipfile.ZipFile(io.BytesIO(r_zip.content))
        assert set(["periods.csv", "tasks.csv", "bench_summary.csv", "flows.csv", "inventory.csv", "decisions.csv", "manifest.json"]).issubset(set(zf.namelist()))
    finally:
        db.close()
