"""Wave 31 (v2.42.0) — Artifact Security (XSS/CSV/XLSX/DXF/HTTP), Viewer Purity & Per-Site RBAC."""

from datetime import datetime, timedelta
import io
import re
import uuid

import ezdxf
from fastapi.testclient import TestClient
import openpyxl

from app.database import SessionLocal
from app.domain.models_budget import MineBudgetScenario
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Role, Site, User, UserSiteAccess
from app.domain.models_flow import FlowNetwork, FlowNode
from app.domain.models_reconciliation import ReconciliationSnapshot
from app.domain.models_resource import ActivityArea, Resource
from app.domain.models_schedule_results import DecisionExplanation, FlowResult
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_surface import Surface
from app.main import app
from app.services.auth_service import AuthService
from app.services.budget_service import BudgetService
from app.services.compliance_report_service import ComplianceReportService
from app.services.report_generator_service import (
    GeneratedReport,
    ReportGeneratorService,
    ReportMetadata,
)
from app.services.schedule_export_service import ScheduleExportService
from app.services.security import session_manager
from app.services.tabular_parser import TabularParser


def _make_user_headers(db, site_id=None, global_role="viewer", site_access_level=None):
    uid = f"w31-{global_role}-{uuid.uuid4().hex[:6]}"
    uname = f"w31_{global_role}_{uuid.uuid4().hex[:6]}"
    u = User(
        user_id=uid,
        username=uname,
        email=f"{uname}@example.com",
        password_hash=AuthService.get_password_hash("StrongPass!123"),
        is_active=True,
    )
    db.add(u)
    db.flush()
    role = db.query(Role).filter(Role.name == global_role).first()
    if not role:
        role = Role(name=global_role)
        db.add(role)
        db.flush()
    u.roles.append(role)
    if site_id and global_role != "admin":
        lvl = site_access_level if site_access_level is not None else global_role
        db.add(UserSiteAccess(user_id=uid, site_id=site_id, access_level=lvl))
    db.commit()
    sess = session_manager.create_session(db, user_id=uid, ip_address="127.0.0.1", user_agent="pytest")
    tok = AuthService.create_access_token(
        {"sub": uname, "user_id": uid, "roles": [global_role], "session_id": sess.session_id}
    )
    return {"Authorization": f"Bearer {tok}"}


def _seed_hostile_site(db):
    sid = f"w31-site-{uuid.uuid4().hex[:6]}"
    site = Site(site_id=sid, name='=SUM(1,1) Hostile & "Mine"\r\nX')
    db.add(site)
    db.flush()

    cal = Calendar(site_id=sid, name="+cal_inj", is_default=True)
    db.add(cal)
    db.flush()
    t0 = datetime(2026, 1, 1)
    p1 = Period(
        calendar_id=cal.calendar_id,
        name="@2026-Q1",
        start_datetime=t0,
        end_datetime=t0 + timedelta(days=90),
        duration_hours=2160.0,
        working_hours=1800.0,
        is_working_period=True,
    )
    db.add(p1)
    db.flush()

    res = Resource(site_id=sid, name="-EX301", resource_type="Excavator", base_rate=800.0)
    a1 = ActivityArea(
        site_id=sid,
        name='=1+1 </script><img src=x onerror=alert(1)>',
        bench_level='+B1100\r\n"bad"',
        elevation_rl=1100.0,
        geometry={"polygon": [[0, 0], [100, 0], [100, 100], [0, 100]], "top_rl": 1100.0, "bottom_rl": 1085.0},
        slice_count=1,
        slice_states=[{"slice_index": 0, "tonnes": 1200.0, "is_coal": True}],
    )
    net = FlowNetwork(site_id=sid, name="=Net")
    db.add_all([res, a1, net])
    db.flush()

    n_src = FlowNode(network_id=net.network_id, name="=Src", node_type="Source")
    n_dst = FlowNode(network_id=net.network_id, name="@Dst", node_type="Stockpile")
    db.add_all([n_src, n_dst])
    db.flush()

    sv = ScheduleVersion(
        site_id=sid,
        name='=HYPERLINK("http://x") </script><!--boom-->',
        status="Draft",
    )
    db.add(sv)
    db.flush()

    t1 = Task(
        schedule_version_id=sv.version_id,
        activity_area_id=a1.area_id,
        resource_id=res.resource_id,
        period_id=p1.period_id,
        planned_quantity=1000.0,
        task_type="=Coal",
        start_datetime=t0,
        end_datetime=t0 + timedelta(days=30),
        kpi_tags={"is_coal": True},
    )
    fr = FlowResult(
        schedule_version_id=sv.version_id,
        period_id=p1.period_id,
        from_node_id=n_src.node_id,
        to_node_id=n_dst.node_id,
        tonnes=500.0,
        cost=100.0,
        benefit=500.0,
    )
    de = DecisionExplanation(
        schedule_version_id=sv.version_id,
        period_id=p1.period_id,
        decision_type="=constraint",
        summary_text="+msg\r\nline2",
        binding_constraints=[{"constraint": "-max_cap"}],
        total_penalty=0.0,
    )
    db.add_all([t1, fr, de])

    sc = MineBudgetScenario(
        site_id=sid,
        name="=Budget & Test",
        currency="R&D",
        schedule_version_id=sv.version_id,
        last_eval_summary=None,
    )
    db.add(sc)
    db.commit()
    return sid, sv.version_id, sc.scenario_id, p1.period_id


def test_html_deck_xss_and_csp_hardening():
    with SessionLocal() as db:
        _, vid, _, _ = _seed_hostile_site(db)
        data, _, _ = ScheduleExportService(db).export(vid, "html_deck")
    html_text = data.decode("utf-8")

    # Strict CSP meta header without external loads
    assert "Content-Security-Policy" in html_text
    assert "default-src 'none'" in html_text

    # Embedded JSON script must not contain raw </script> or <!-- sequences
    m = re.search(r"<script>(.*?)</script>", html_text, re.S)
    assert m is not None
    script_body = m.group(1)
    assert "</script" not in script_body.lower()
    assert "<!--" not in script_body
    # No unsafe SVG innerHTML sink
    assert "svg.innerHTML" not in script_body
    assert "createElementNS" in script_body
    assert "replaceChildren" in script_body


def test_xlsx_all_sheets_neutralize_formulas():
    with SessionLocal() as db:
        _, vid, _, _ = _seed_hostile_site(db)
        data, _, _ = ScheduleExportService(db).export(vid, "xlsx")

    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=False)
    assert len(wb.sheetnames) == 7
    found_formula_strings = 0
    for sname in wb.sheetnames:
        ws = wb[sname]
        for row in ws.iter_rows():
            for cell in row:
                # Never allow openpyxl to parse hostile user text as a live Excel formula
                assert cell.data_type != "f", f"Live formula leaked in {sname}!{cell.coordinate}: {cell.value!r}"
                if isinstance(cell.value, str) and cell.value.startswith("'="):
                    found_formula_strings += 1
                    assert cell.quotePrefix is True
    assert found_formula_strings >= 3


def test_dxf_strips_control_chars_and_tabular_csv_sanitizes():
    with SessionLocal() as db:
        _, vid, _, _ = _seed_hostile_site(db)
        dxf_bytes, _, _ = ScheduleExportService(db).export(vid, "dxf")
    doc = ezdxf.read(io.StringIO(dxf_bytes.decode("utf-8")))
    for ent in doc.modelspace():
        if ent.dxftype() == "TEXT":
            txt = ent.dxf.text
            assert "\r" not in txt and "\n" not in txt and "\x00" not in txt

    csv_out = TabularParser().export_to_csv(
        [{"=bad_col": "+1+1", "safe": "ok", "at_col": "@SUM(A1)"}]
    )
    assert "'=bad_col" in csv_out
    assert "'+1+1" in csv_out
    assert "'@SUM(A1)" in csv_out


def test_print_html_and_double_escape_fixes():
    # report_generator_service css_title_esc strips CR/LF
    meta = ReportMetadata(
        report_id="r1",
        report_type="production_by_material",
        title='Line1\r\n}\nbody{background:red}/*',
        generated_at="2026-12-28T00:00:00Z",
        schedule_version_id="v1",
        period_range=None,
        site_name="Test",
    )
    rep = GeneratedReport(metadata=meta, sections=[], summary={"k": 1})
    html_doc = ReportGeneratorService(db=None)._generate_print_html(rep)
    m = re.search(r'@top-center\s*\{\s*content:\s*"([^"]*)";', html_doc)
    assert m is not None
    assert "\n" not in m.group(1) and "\r" not in m.group(1)

    # budget_service export_html does not double-escape currency in footer
    with SessionLocal() as db:
        sid, _, scid, _ = _seed_hostile_site(db)
        b_html = BudgetService(db).export_html(scid)
        assert "R&amp;D" in b_html
        assert "R&amp;amp;D" not in b_html

        # compliance_report_service doc_ref does not double-escape
        c_svc = ComplianceReportService(db)
        c_rep = c_svc.generate_report(
            site_id=sid,
            standard="SAMREC_2016",
            cp_metadata={"effective_date": "2026-01-01 & Q1"},
        )
        c_html = c_svc.render_html(c_rep)
        assert "&amp;amp;" not in c_html


def test_budget_viewer_and_exports_do_not_mutate_db():
    with SessionLocal() as db:
        sid, _, scid, _ = _seed_hostile_site(db)
        viewer_h = _make_user_headers(db, site_id=sid, global_role="viewer")
        ro_planner_h = _make_user_headers(db, site_id=sid, global_role="planner", site_access_level="viewer")
        rw_planner_h = _make_user_headers(db, site_id=sid, global_role="planner", site_access_level="planner")

        # Direct service read exports must not persist last_eval_summary
        svc = BudgetService(db)
        _ = svc.export_csv(scid)
        _ = svc.export_html(scid)
        _ = svc.compare_scenarios(sid)
        db.expire_all()
        assert db.query(MineBudgetScenario).filter(MineBudgetScenario.scenario_id == scid).first().last_eval_summary is None

    client = TestClient(app)

    # Viewer evaluate -> 200 and NO mutation
    r1 = client.post(f"/budget/scenarios/{scid}/evaluate", headers=viewer_h)
    assert r1.status_code == 200, r1.text
    with SessionLocal() as db:
        assert db.query(MineBudgetScenario).filter(MineBudgetScenario.scenario_id == scid).first().last_eval_summary is None

    # Global planner with site_access_level="viewer" -> 200 and NO mutation
    r2 = client.post(f"/budget/scenarios/{scid}/evaluate", headers=ro_planner_h)
    assert r2.status_code == 200, r2.text
    with SessionLocal() as db:
        assert db.query(MineBudgetScenario).filter(MineBudgetScenario.scenario_id == scid).first().last_eval_summary is None

    # Global planner with site_access_level="planner" -> 200 and DOES persist
    r3 = client.post(f"/budget/scenarios/{scid}/evaluate", headers=rw_planner_h)
    assert r3.status_code == 200, r3.text
    with SessionLocal() as db:
        assert db.query(MineBudgetScenario).filter(MineBudgetScenario.scenario_id == scid).first().last_eval_summary is not None


def test_reconciliation_snapshot_rbac_and_post_endpoint():
    with SessionLocal() as db:
        sid, vid, _, _ = _seed_hostile_site(db)
        viewer_h = _make_user_headers(db, site_id=sid, global_role="viewer")
        ro_planner_h = _make_user_headers(db, site_id=sid, global_role="planner", site_access_level="viewer")
        rw_planner_h = _make_user_headers(db, site_id=sid, global_role="planner", site_access_level="planner")

    client = TestClient(app)

    # Read-only GET without save_snapshot succeeds
    assert client.get(f"/reconciliation/site/{sid}/kpis?schedule_version_id={vid}&save_snapshot=false", headers=viewer_h).status_code == 200
    # save_snapshot=true denied for viewer and read-only site planner
    assert client.get(f"/reconciliation/site/{sid}/kpis?schedule_version_id={vid}&save_snapshot=true", headers=viewer_h).status_code == 403
    assert client.get(f"/reconciliation/site/{sid}/kpis?schedule_version_id={vid}&save_snapshot=true", headers=ro_planner_h).status_code == 403
    assert client.post(f"/reconciliation/site/{sid}/snapshots?schedule_version_id={vid}", headers=viewer_h).status_code == 403
    assert client.post(f"/reconciliation/site/{sid}/snapshots?schedule_version_id={vid}", headers=ro_planner_h).status_code == 403

    with SessionLocal() as db:
        assert db.query(ReconciliationSnapshot).filter(ReconciliationSnapshot.site_id == sid).count() == 0

    # Writer POST creates snapshot
    r_ok = client.post(f"/reconciliation/site/{sid}/snapshots?schedule_version_id={vid}", headers=rw_planner_h)
    assert r_ok.status_code == 200, r_ok.text
    with SessionLocal() as db:
        assert db.query(ReconciliationSnapshot).filter(ReconciliationSnapshot.site_id == sid).count() == 1


def test_rbac_readonly_post_allowlist_and_site_access_intersection():
    with SessionLocal() as db:
        sid, vid, scid, _ = _seed_hostile_site(db)
        viewer_h = _make_user_headers(db, site_id=sid, global_role="viewer")
        ro_planner_h = _make_user_headers(db, site_id=sid, global_role="planner", site_access_level="viewer")
        rw_planner_h = _make_user_headers(db, site_id=sid, global_role="planner", site_access_level="planner")

    client = TestClient(app)

    # Viewer allowed on verified read-only POST routes
    r_mc = client.post(f"/budget/scenarios/{scid}/monte-carlo", json={"iterations": 50}, headers=viewer_h)
    assert r_mc.status_code == 200, r_mc.text
    r_rep = client.post(
        "/reporting/generate/production_by_material",
        json={"site_id": sid, "schedule_version_id": vid},
        headers=viewer_h,
    )
    assert r_rep.status_code != 403, r_rep.text
    r_exp = client.post(
        "/reporting/export/json/production_by_material",
        json={"site_id": sid, "schedule_version_id": vid},
        headers=viewer_h,
    )
    assert r_exp.status_code != 403, r_exp.text
    r_chk = client.post(
        "/quality/check-constraints",
        json={"quality": {"ash": 14.0}, "constraints": []},
        headers=viewer_h,
    )
    assert r_chk.status_code != 403, r_chk.text

    # Viewer blocked on mutating POST routes that must NOT be allowlisted
    assert client.post("/calendar/generate", json={"site_id": sid}, headers=viewer_h).status_code == 403
    assert client.post("/surfaces/compare", json={"site_id": sid}, headers=viewer_h).status_code == 403
    assert client.post("/geology/contours", json={"site_id": sid}, headers=viewer_h).status_code == 403

    # Global planner with site access_level="viewer" MUST be blocked from writing to that site
    r_deny = client.post(f"/budget/site/{sid}/scenarios", json={"name": "Blocked"}, headers=ro_planner_h)
    assert r_deny.status_code == 403, r_deny.text

    # Global planner with site access_level="planner" succeeds
    r_allow = client.post(f"/budget/site/{sid}/scenarios", json={"name": "Allowed"}, headers=rw_planner_h)
    assert r_allow.status_code == 200, r_allow.text


def test_content_disposition_sanitization_and_cad_layer():
    with SessionLocal() as db:
        sid, _, _, _ = _seed_hostile_site(db)
        admin_h = _make_user_headers(db, site_id=sid, global_role="admin")
        s = Surface(
            site_id=sid,
            name='bad"\r\nX-Injected: yes/../file',
            surface_type="terrain",
        )
        s.set_geometry(vertices=[(0, 0, 10), (10, 0, 10), (0, 10, 10)], triangles=[(0, 1, 2)])
        db.add(s)
        db.commit()
        surf_id = s.surface_id

    client = TestClient(app)
    r_dxf = client.get(f"/surfaces/{surf_id}/export?format=dxf", headers=admin_h)
    assert r_dxf.status_code == 200
    cd = r_dxf.headers.get("content-disposition", "")
    assert "\r" not in cd and "\n" not in cd and "X-Injected" not in cd
    assert cd.startswith('attachment; filename="') and cd.endswith('.dxf"')

    r_cs_create = client.post(
        "/strings",
        json={
            "site_id": sid,
            "name": "Hostile Layer String",
            "string_type": "design",
            "layer": 'bad<>/":;?*|=\r\nlayer',
            "vertices": [[0, 0, 10], [10, 0, 10]],
        },
        headers=admin_h,
    )
    assert r_cs_create.status_code in (200, 201), r_cs_create.text
    r_cs = client.get(f"/strings/site/{sid}/export?format=dxf", headers=admin_h)
    assert r_cs.status_code == 200, r_cs.text
    cs_doc = ezdxf.read(io.StringIO(r_cs.text))
    for lyr in cs_doc.layers:
        assert not re.search(r'[<>/\\":;?*|=\r\n\x00-\x1f]', lyr.dxf.name)

    r_ff = client.post(
        "/files/export/dxf",
        json={"format": "dxf", "data": [], "filename": 'evil"\r\nInject: 1'},
        headers=admin_h,
    )
    assert r_ff.status_code == 200
    cd2 = r_ff.headers.get("content-disposition", "")
    assert "\r" not in cd2 and "\n" not in cd2 and "Inject:" not in cd2
    assert re.fullmatch(r'attachment; filename="[A-Za-z0-9._-]+\.dxf"', cd2)

    # DXFService captures sanitized layer and strips text control chars
    from app.services.dxf_service import DXFPoint, DXFService
    from app.services.surpac_parser import SurpacParser, SurpacPoint, SurpacString
    dxf_svc = DXFService()
    area_bytes = dxf_svc.export_activity_areas(
        [{"activity_type": 'bad<>/":;?*|=,`\r\n\x7f', "geometry": {"vertices": [[0, 0, 1], [10, 0, 1], [10, 10, 1]]}}]
    )
    a_doc = ezdxf.read(io.StringIO(area_bytes.decode("utf-8")))
    for lyr in a_doc.layers:
        assert not re.search(r'[<>/\\":;?*|=,`\r\n\x00-\x1f\x7f]', lyr.dxf.name)
    dxf_svc.add_text(a_doc, "Line1\r\nLine2\x7fEnd", DXFPoint(0, 0, 0), layer='bad,layer`1')
    for ent in a_doc.modelspace():
        if ent.dxftype() == "TEXT":
            assert "\r" not in ent.dxf.text and "\n" not in ent.dxf.text and "\x7f" not in ent.dxf.text

    # Surpac .str export strips record/field injection chars
    str_out = SurpacParser().export_to_string(
        [SurpacString(string_number=1, points=[SurpacPoint(1, 10.0, 20.0, 30.0, ["d1\r\nINJ,2"])])],
        header_purpose="p\r\nINJ,x",
        location_code="L,1\n2",
    )
    assert "\r" not in str_out
    assert "INJ,2" not in str_out
    assert "L 1 2" in str_out.splitlines()[0]


def test_budget_empty_site_readonly_compare_and_list_do_not_auto_seed():
    with SessionLocal() as db:
        sid = f"w31-empty-{uuid.uuid4().hex[:6]}"
        db.add(Site(site_id=sid, name="Empty Budget Site"))
        db.commit()
        viewer_h = _make_user_headers(db, site_id=sid, global_role="viewer")
        ro_planner_h = _make_user_headers(db, site_id=sid, global_role="planner", site_access_level="viewer")

    client = TestClient(app)
    r_list = client.get(f"/budget/site/{sid}/scenarios", headers=viewer_h)
    assert r_list.status_code == 200 and r_list.json() == []
    r_cmp = client.post(f"/budget/site/{sid}/compare", headers=ro_planner_h)
    assert r_cmp.status_code == 200 and r_cmp.json()["count"] == 0
    with SessionLocal() as db:
        assert db.query(MineBudgetScenario).filter(MineBudgetScenario.site_id == sid).count() == 0
