"""Sixth Deep Audit — Wave 28 (v2.39.0): Reconciliation, Budgeting & Compliance tests."""

from datetime import datetime, timezone
import uuid

from fastapi.testclient import TestClient
import pytest

from app.database import SessionLocal
from app.domain.models_budget import MineBudgetScenario
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Role, Site, User
from app.domain.models_flow import FlowNetwork, FlowNode
from app.domain.models_reconciliation import ActualProductionRecord
from app.domain.models_resource import ActivityArea, Resource
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_shift_scheduling import EquipmentUnit, ShiftAssignment
from app.main import app
from app.services.auth_service import AuthService
from app.services.budget_service import BudgetService, _compute_irr_detailed
from app.services.compliance_report_service import ComplianceReportService
from app.services.reconciliation_service import (
    ReconciliationService,
    _area_centroid_footprint,
    is_comparable_mine_survey_record,
)
from app.services.security import session_manager


def _admin_headers(db):
    uid = f"w28-adm-{uuid.uuid4().hex[:8]}"
    uname = f"w28_adm_{uuid.uuid4().hex[:6]}"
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


def test_six13_14_15_reconciliation_yz_and_csv_tz():
    db = SessionLocal()
    client = TestClient(app)
    try:
        sid = f"w28-rec-{uuid.uuid4().hex[:6]}"
        db.add(Site(site_id=sid, name=sid))
        db.flush()
        hdrs = _admin_headers(db)

        cal = Calendar(site_id=sid, name="Cal", is_default=True)
        db.add(cal)
        db.flush()
        p_feb = Period(
            calendar_id=cal.calendar_id, name="Feb",
            start_datetime=datetime(2027, 2, 1), end_datetime=datetime(2027, 3, 1),
            duration_hours=672.0, is_working_period=True, sequence=1,
        )
        p_mar = Period(
            calendar_id=cal.calendar_id, name="Mar",
            start_datetime=datetime(2027, 3, 1), end_datetime=datetime(2027, 4, 1),
            duration_hours=744.0, is_working_period=True, sequence=2,
        )
        sv = ScheduleVersion(site_id=sid, name="Plan", status="Draft")
        area = ActivityArea(
            site_id=sid, name="PitA",
            geometry={"position": [100.0, 50.0, 200.0], "size": [20.0, 10.0, 30.0]},
        )
        net = FlowNetwork(site_id=sid, name="N")
        db.add_all([p_feb, p_mar, sv, area, net])
        db.flush()
        node = FlowNode(network_id=net.network_id, name="SP1", node_type="Stockpile")
        db.add(node)
        db.flush()
        db.add_all([
            Task(schedule_version_id=sv.version_id, period_id=p_feb.period_id, activity_area_id=area.area_id, planned_quantity=400.0, kpi_tags={"is_coal": True}),
            Task(schedule_version_id=sv.version_id, period_id=p_mar.period_id, activity_area_id=area.area_id, planned_quantity=600.0, kpi_tags={"is_coal": True}),
        ])
        db.commit()

        # Y/Z swap fixed in _area_centroid_footprint
        fp = _area_centroid_footprint(area)
        assert fp["cx"] == pytest.approx(100.0)
        assert fp["cy"] == pytest.approx(200.0)
        assert fp["top_z"] == pytest.approx(50.0)
        assert fp["footprint_m2"] == pytest.approx(600.0)

        # SIX-15: dual-tagged record is NOT comparable survey & CSV rejects it with 422
        rec_dual = ActualProductionRecord(
            site_id=sid, source_type="survey", record_date=datetime(2027, 2, 10),
            area_id=area.area_id, node_id=node.node_id, actual_tonnes=50.0,
        )
        assert is_comparable_mine_survey_record(rec_dual) is False
        bad_csv = f"source_type,record_date,tonnes,area_id,node_id\nsurvey,2027-02-10,50,{area.area_id},{node.node_id}\n".encode()
        r_dual = client.post(
            f"/reconciliation/actuals-import?site_id={sid}",
            files={"file": ("dual.csv", bad_csv, "text/csv")},
            headers=hdrs,
        )
        assert r_dual.status_code == 422, r_dual.text

        # CSV TZ conversion: 2026-12-31T23:00:00-02:00 -> 2027-01-01T01:00:00 UTC
        tz_csv = b"source_type,record_date,tonnes,area_id\nsurvey,2026-12-31T23:00:00-02:00,120," + area.area_id.encode() + b"\n"
        r_tz = client.post(
            f"/reconciliation/actuals-import?site_id={sid}",
            files={"file": ("tz.csv", tz_csv, "text/csv")},
            headers=hdrs,
        )
        assert r_tz.status_code == 200, r_tz.text
        saved_tz = db.query(ActualProductionRecord).filter_by(site_id=sid, actual_tonnes=120.0).one()
        assert saved_tz.record_date == datetime(2027, 1, 1, 1, 0, 0)

        # SIX-13: reversed horizon rejected with 422
        r_rev = client.get(
            f"/reconciliation/site/{sid}/kpis?schedule_version_id={sv.version_id}&start_date=2027-05-01T00:00:00&end_date=2027-04-01T00:00:00",
            headers=hdrs,
        )
        assert r_rev.status_code == 422, r_rev.text

        # SIX-13: Feb-only window sums ONLY Feb planned tonnes (400t), NOT full 1000t!
        svc = ReconciliationService(db)
        k_feb = svc.compute_kpis(
            sid, schedule_version_id=sv.version_id,
            start_date=datetime(2027, 2, 1), end_date=datetime(2027, 3, 1),
        )
        assert k_feb["planned_tonnes"] == pytest.approx(400.0)

        # SIX-14: stale survey (Jan 10) vs fresh weighbridge/plant_feed (Dec 15) emits STALE_SURVEY_COVERAGE
        db.add_all([
            ActualProductionRecord(site_id=sid, source_type="survey", record_date=datetime(2027, 1, 10), area_id=area.area_id, actual_tonnes=100.0),
            ActualProductionRecord(site_id=sid, source_type="weighbridge", record_date=datetime(2027, 12, 15), node_id=node.node_id, actual_tonnes=1000.0),
            ActualProductionRecord(site_id=sid, source_type="plant_feed", record_date=datetime(2027, 12, 15), node_id=node.node_id, actual_tonnes=900.0),
        ])
        db.commit()
        k_stale = svc.compute_kpis(
            sid, schedule_version_id=sv.version_id,
            start_date=datetime(2027, 1, 1), end_date=datetime(2027, 12, 31),
        )
        assert any("STALE_SURVEY_COVERAGE" in w for w in k_stale["warnings"]), k_stale["warnings"]
        assert k_stale["source_coverage_dates"]["survey"] is not None
    finally:
        db.close()


def test_six17_date_matched_actuals_irr_and_compliance_html():
    db = SessionLocal()
    try:
        # Multi-root IRR detection
        _irr1, st1 = _compute_irr_detailed([-100.0, 230.0, -132.0], periods_per_year=1.0)
        assert st1 == "multiple_roots"
        _irr2, st2 = _compute_irr_detailed([-100.0, 220.0, -120.0], periods_per_year=1.0)
        assert st2 == "multiple_roots"

        sid = f"w28-bud-{uuid.uuid4().hex[:6]}"
        db.add(Site(site_id=sid, name=sid))
        db.flush()
        cal1 = Calendar(site_id=sid, name="Cal1", is_default=True)
        cal2 = Calendar(site_id=sid, name="Cal2", is_default=False)
        db.add_all([cal1, cal2])
        db.flush()
        p1 = Period(
            calendar_id=cal1.calendar_id, name="P1",
            start_datetime=datetime(2026, 1, 1), end_datetime=datetime(2026, 4, 1),
            duration_hours=2160.0, is_working_period=True, sequence=1,
        )
        p_other = Period(
            calendar_id=cal2.calendar_id, name="Other",
            start_datetime=datetime(2026, 1, 1), end_datetime=datetime(2026, 4, 1),
            duration_hours=2160.0, is_working_period=True, sequence=1,
        )
        sv = ScheduleVersion(site_id=sid, name="V1", status="Draft")
        db.add_all([p1, p_other, sv])
        db.flush()
        res = Resource(site_id=sid, name="EX-1", resource_type="Excavator", base_rate=500.0)
        db.add(res)
        db.flush()
        eq = EquipmentUnit(site_id=sid, resource_id=res.resource_id, unit_code="EX01", name="Excavator 01")
        db.add(eq)
        db.flush()
        db.add(Task(schedule_version_id=sv.version_id, period_id=p1.period_id, planned_quantity=1000.0, kpi_tags={"is_coal": True}))
        db.add(ShiftAssignment(site_id=sid, period_id=p1.period_id, equipment_unit_id=eq.unit_id, planned_productive_hours=100.0, status="Assigned"))
        # Survey actual with period_id=None MUST date-match into p1!
        db.add(ActualProductionRecord(
            site_id=sid, source_type="survey", record_date=datetime(2026, 2, 15),
            period_id=None, actual_tonnes=250.0,
        ))
        sc = MineBudgetScenario(site_id=sid, name="S1", schedule_version_id=sv.version_id)
        db.add(sc)
        db.commit()

        bs = BudgetService(db)
        ev = bs.evaluate_scenario(sc.scenario_id, calendar_id=cal1.calendar_id)
        assert ev["periods"][0]["actual_tonnes"] == pytest.approx(250.0)
        assert ev["is_bankable"] is True

        # Add an excluded other-calendar actual -> SIX-17 requires is_bankable == False!
        db.add(ActualProductionRecord(
            site_id=sid, source_type="survey", record_date=datetime(2026, 2, 15),
            period_id=p_other.period_id, actual_tonnes=123.0,
        ))
        db.commit()
        ev2 = bs.evaluate_scenario(sc.scenario_id, calendar_id=cal1.calendar_id)
        assert any("EXCLUDED_OTHER_CALENDAR_ACTUALS" in w for w in ev2["warnings"])
        assert ev2["is_bankable"] is False

        # irr_pct == 0.0 renders "0.0%", never "N/A%"
        html_out = bs.export_html(sc.scenario_id, calendar_id=cal1.calendar_id)
        assert "N/A%" not in html_out

        # Compliance HTML renders per-factor provenance badges
        cs = ComplianceReportService(db)
        comp_data = cs.generate_report(site_id=sid, standard="SAMREC_2016")
        comp = cs.render_html(comp_data)
        assert isinstance(comp, str)
        assert "Mining Loss (Roof + Floor)" in comp
        assert "Dilution (Roof + Floor)" in comp
    finally:
        db.close()
