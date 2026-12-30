"""P0 Security, Authorization, Non-Destructive Safety & Honest Reporting tests (v2.1.0)."""

from datetime import datetime, timedelta
import hashlib
import json
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import AuditLog, Role, Site, User, UserSiteAccess
from app.domain.models_resource import Activity, ActivityArea, MaterialType, Resource, ResourcePeriodParameters
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_shift_scheduling import EquipmentUnit, Personnel, ShiftAssignment
from app.main import app
from app.services.auth_service import AuthService, get_jwt_secret_key
from app.services.compliance_report_service import ComplianceReportService
from app.services.csv_safety import sanitize_csv_cell
from app.services.material_flow_optimizer import MaterialFlowConfig, MaterialFlowOptimizer
from app.services.shift_scheduling_service import shift_scheduling_service
from app.version import APP_VERSION


@pytest.fixture
def p0_env():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def _override_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db

    def _mk_user(username: str, password: str, role_name: str, site_ids=()):
        db = TestingSession()
        try:
            role = db.query(Role).filter_by(name=role_name).first()
            if not role:
                perms = ["ALL"] if role_name == "admin" else ["SITE_READ"]
                role = Role(name=role_name, permissions=perms)
                db.add(role)
                db.flush()
            u = User(
                user_id=str(uuid.uuid4()),
                username=username,
                password_hash=AuthService.get_password_hash(password),
                is_active=True,
            )
            u.roles.append(role)
            db.add(u)
            db.flush()
            for sid in site_ids:
                db.add(UserSiteAccess(user_id=u.user_id, site_id=sid, access_level=role_name))
            db.commit()
            return u.user_id
        finally:
            db.close()

    def _login(client: TestClient, username: str, password: str):
        r = client.post("/auth/token", data={"username": username, "password": password})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    with TestClient(app) as client:
        yield client, TestingSession, _mk_user, _login

    app.dependency_overrides.clear()
    engine.dispose()


def test_version_endpoint_matches_version_file(p0_env):
    import re

    client, _, _, _ = p0_env
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["version"] == APP_VERSION
    assert re.fullmatch(r"\d+\.\d+\.\d+", APP_VERSION), APP_VERSION
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    assert "Content-Security-Policy" in r.headers


def test_c01_two_tenant_isolation_and_admin_rbac(p0_env):
    client, TestingSession, mk_user, login = p0_env

    # Seed Alice's site and Bob's site directly
    with TestingSession() as db:
        s_alice = Site(site_id="site-alice", name="Alice Colliery")
        s_bob = Site(site_id="site-bob", name="Bob Colliery")
        db.add_all([s_alice, s_bob])
        db.commit()

    mk_user("admin_u", "AdminPass!2026", "admin")
    mk_user("alice", "AlicePass!2026", "planner", site_ids=["site-alice"])
    mk_user("bob", "BobPass!2026", "planner", site_ids=["site-bob"])
    mk_user("viewer_u", "ViewerPass!2026", "viewer", site_ids=["site-alice"])

    h_admin = login(client, "admin_u", "AdminPass!2026")
    h_alice = login(client, "alice", "AlicePass!2026")
    h_bob = login(client, "bob", "BobPass!2026")
    h_viewer = login(client, "viewer_u", "ViewerPass!2026")

    # Site list isolation
    alice_sites = [s["site_id"] for s in client.get("/config/sites", headers=h_alice).json()]
    bob_sites = [s["site_id"] for s in client.get("/config/sites", headers=h_bob).json()]
    assert alice_sites == ["site-alice"]
    assert bob_sites == ["site-bob"]

    # Cross-site mutation blocked (403)
    r_mut = client.put("/config/sites/site-alice", json={"name": "Hacked"}, headers=h_bob)
    assert r_mut.status_code == 403
    r_del = client.delete("/config/sites/site-alice", headers=h_bob)
    assert r_del.status_code == 403

    # Viewer blocked from mutations (403)
    assert client.post("/config/sites", json={"name": "Nope"}, headers=h_viewer).status_code == 403
    assert client.put("/config/sites/site-alice", json={"name": "Nope"}, headers=h_viewer).status_code == 403

    # Planners blocked from EVERY /admin endpoint (403)
    for ep in ("/admin/users", "/admin/audit-logs", "/admin/system-health"):
        assert client.get(ep, headers=h_bob).status_code == 403
    assert client.post(
        "/admin/users",
        json={"username": "evil", "password": "EvilPassword!99", "role": "admin"},
        headers=h_bob,
    ).status_code == 403
    assert client.put(
        "/admin/users/fake-id/role",
        json={"role": "admin"},
        headers=h_bob,
    ).status_code == 403

    # Admin succeeds
    assert client.get("/admin/users", headers=h_admin).status_code == 200
    assert client.get("/admin/audit-logs", headers=h_admin).status_code == 200


def test_c02_production_secret_guard_and_no_session_id_in_audit(p0_env, monkeypatch):
    client, TestingSession, mk_user, login = p0_env

    # Default compose secret must fail closed in production
    monkeypatch.setenv("ENVIRONMENT", "production")
    for bad in ("dev-only-change-in-production", "mineopt_secret", "too-short"):
        monkeypatch.setenv("SECRET_KEY", bad)
        with pytest.raises(RuntimeError):
            get_jwt_secret_key()

    # Public registration disabled in production
    monkeypatch.delenv("ALLOW_PUBLIC_REGISTRATION", raising=False)
    r_reg = client.post("/auth/register", json={"username": "pubuser", "password": "StrongPassword!123"})
    assert r_reg.status_code == 403

    # Login audit log must not contain session_id
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("SECRET_KEY", raising=False)
    mk_user("aud_user", "AudPass!2026", "viewer")
    login(client, "aud_user", "AudPass!2026")
    with TestingSession() as db:
        entry = db.query(AuditLog).filter_by(action="login", username="aud_user").first()
        assert entry is not None
        assert "session_id" not in (entry.details or "")


def test_s04_login_rate_limit(p0_env):
    client, _, _, _ = p0_env
    for _ in range(10):
        r = client.post("/auth/token", data={"username": "nobody", "password": "wrong"})
        assert r.status_code == 401
    r_blocked = client.post("/auth/token", data={"username": "nobody", "password": "wrong"})
    assert r_blocked.status_code == 429


def test_c03_infeasible_shift_solve_preserves_existing_roster(p0_env, monkeypatch):
    from ortools.sat.python import cp_model

    client, TestingSession, mk_user, login = p0_env
    with TestingSession() as db:
        site = Site(site_id="s-shift", name="Shift Safety Site")
        res = Resource(resource_id="r-shv", site_id="s-shift", name="EX-1", resource_type="Excavator", base_rate=1000.0)
        cal = Calendar(calendar_id="c-sh", site_id="s-shift", name="Cal")
        p1 = Period(
            period_id="p-sh1",
            calendar_id="c-sh",
            name="S1",
            start_datetime=datetime(2026, 6, 1, 6, 0),
            end_datetime=datetime(2026, 6, 1, 18, 0),
            duration_hours=12.0,
            is_working_period=True,
        )
        u1 = EquipmentUnit(unit_id="u-1", site_id="s-shift", resource_id="r-shv", unit_code="EX-1", name="Shovel 1")
        op = Personnel(personnel_id="op-1", site_id="s-shift", employee_code="E1", full_name="Operator 1", is_active=True)
        existing_assign = ShiftAssignment(
            assignment_id="sa-keep",
            site_id="s-shift",
            period_id="p-sh1",
            equipment_unit_id="u-1",
            personnel_id="op-1",
            role="Operator",
            planned_productive_hours=11.5,
            status="Assigned",
        )
        existing_cap = ResourcePeriodParameters(
            resource_id="r-shv",
            period_id="p-sh1",
            availability_fraction=0.92,
            utilisation_fraction=0.88,
            efficiency_fraction=0.95,
        )
        db.add_all([site, res, cal, p1, u1, op, existing_assign, existing_cap])
        db.commit()

    # Force CP-SAT Solve to return INFEASIBLE
    monkeypatch.setattr(cp_model.CpSolver, "Solve", lambda self, model: cp_model.INFEASIBLE)

    mk_user("mgr", "MgrPass!2026", "admin")
    h = login(client, "mgr", "MgrPass!2026")
    r = client.post(
        "/shift-scheduling/solve",
        json={"site_id": "s-shift", "calendar_id": "c-sh", "persist": True, "roll_up_capacity": True},
        headers=h,
    )
    assert r.status_code == 409
    assert r.json()["detail"]["solved"] is False

    # Existing assignment & capacity MUST remain untouched
    with TestingSession() as db:
        sa = db.query(ShiftAssignment).filter_by(assignment_id="sa-keep").first()
        cap = db.query(ResourcePeriodParameters).filter_by(resource_id="r-shv", period_id="p-sh1").first()
        assert sa is not None and sa.status == "Assigned"
        assert cap is not None and abs(cap.availability_fraction - 0.92) < 1e-6


def test_o10_published_schedule_immutability_and_empty_publish_guard(p0_env):
    client, TestingSession, mk_user, login = p0_env
    with TestingSession() as db:
        site = Site(site_id="s-pub", name="Pub Site")
        sv_empty = ScheduleVersion(version_id="v-empty", site_id="s-pub", name="Empty Draft", status="Draft")
        sv_pub = ScheduleVersion(version_id="v-pub", site_id="s-pub", name="Official Plan", status="Published")
        db.add_all([site, sv_empty, sv_pub])
        db.commit()

    mk_user("pl_pub", "PubPass!2026", "admin")
    h = login(client, "pl_pub", "PubPass!2026")

    # Cannot publish empty version (422)
    assert client.post("/schedule/versions/v-empty/publish", headers=h).status_code == 422
    # Cannot re-publish Published version (409)
    assert client.post("/schedule/versions/v-pub/publish", headers=h).status_code == 409

    # MaterialFlowOptimizer rejects Published version before touching DB
    with TestingSession() as db:
        with pytest.raises(PermissionError):
            MaterialFlowOptimizer().optimize(
                db, MaterialFlowConfig(site_id="s-pub", schedule_version_id="v-pub")
            )


def test_c04_s07_compliance_memo_fail_closed_and_full_hash(p0_env):
    client, TestingSession, mk_user, login = p0_env
    with TestingSession() as db:
        db.add(Site(site_id="s-comp", name="=EvilSite"))
        db.commit()

    mk_user("cp_u", "CpPass!2026", "admin")
    h = login(client, "cp_u", "CpPass!2026")

    # Unknown standard -> 422
    r_bad = client.post(
        "/reporting/site/s-comp/compliance-report",
        json={"standard": "MADE_UP_STANDARD"},
        headers=h,
    )
    assert r_bad.status_code == 422

    # Missing CHPP yield + CP details -> INCOMPLETE_DRAFT, zero invented 0.86 / TBD-REVIEW
    r = client.post(
        "/reporting/site/s-comp/compliance-report",
        json={
            "standard": "DUAL_JORC_SAMREC",
            "modifying_overrides": {"moisture_basis": "<script>alert(1)</script>"},
        },
        headers=h,
    )
    assert r.status_code == 200
    rep = r.json()
    assert rep["is_statutory_compliant"] is False
    assert rep["readiness_status"] == "INCOMPLETE_DRAFT"
    assert rep["totals"]["chpp_yield_pct"] is None
    assert rep["totals"]["saleable_product_tonnes"] is None
    assert rep["competent_person"]["cp_name"] is None
    assert rep["competent_person"]["cp_registration_number"] is None
    assert len(rep["missing_inputs"]) >= 2

    # Full-payload SHA-256 verification
    payload_copy = {k: v for k, v in rep.items() if k not in {"payload_integrity_sha256", "sha256_digest"}}
    expected = hashlib.sha256(json.dumps(payload_copy, sort_keys=True, default=str).encode("utf-8")).hexdigest()
    assert rep["payload_integrity_sha256"] == expected

    # HTML escapes moisture_basis
    html_out = ComplianceReportService.render_html(rep)
    assert "<script>alert(1)</script>" not in html_out
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_out

    # CSV sanitizes formula injection in site name
    csv_out = ComplianceReportService.render_csv(rep)
    assert "'=EvilSite" in csv_out


def test_s01_s05_s08_query_bounds_csv_and_xml_safety(p0_env):
    client, TestingSession, mk_user, login = p0_env
    with TestingSession() as db:
        db.add_all([Site(site_id="s-q1", name="Q1"), Site(site_id="s-q2", name="Q2")])
        db.commit()

    mk_user("q_u", "QPass!2026", "viewer", site_ids=["s-q1"])
    h = login(client, "q_u", "QPass!2026")

    # Viewer can run read-only reporting query, scoped strictly to s-q1
    r_q = client.post(
        "/reporting/query",
        json={"from_table": "schedule_versions", "select_columns": ["version_id", "site_id"], "limit": 999999},
        headers=h,
    )
    assert r_q.status_code == 200
    assert all(row["site_id"] == "s-q1" for row in r_q.json()["rows"])

    # Disallowed column -> 400
    r_col = client.post(
        "/reporting/query",
        json={"from_table": "schedule_versions", "select_columns": ["__dict__"]},
        headers=h,
    )
    assert r_col.status_code == 400

    # CSV sanitizer
    assert sanitize_csv_cell("=CMD|' /C calc'!A0") == "'=CMD|' /C calc'!A0"
    assert sanitize_csv_cell("  +SUM(A1)") == "'  +SUM(A1)"
    assert sanitize_csv_cell(-42.5) == -42.5

    # LandXML DOCTYPE/ENTITY rejected
    mk_user("geo_x", "GeoPass!2026", "planner", site_ids=["s-q1"])
    h_geo = login(client, "geo_x", "GeoPass!2026")
    evil_xml = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY x "boom">]><LandXML>&x;</LandXML>'
    r_xml = client.post(
        "/surfaces/import/file",
        data={"site_id": "s-q1", "surface_type": "terrain"},
        files={"file": ("evil.xml", evil_xml, "application/xml")},
        headers=h_geo,
    )
    assert r_xml.status_code == 400
