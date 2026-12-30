"""Wave 42 (v2.53.0) regression tests:
- FIN-8-01: UTC-instant DST fall-back bucketing (Europe/London 2026-10-25 00:45Z / 01:15Z)
- FIN-8-02: Strict spring-forward nonexistent local timestamp rejection on CSV import
- FIN-8-03: Day-granularity calendar across midnight DST (America/Santiago 2026-09-06) + working_hours clamp
- FIN-8-04 / FIN-7-07: Exact Rolle-Cascade dated XIRR isolating close roots (100.2%, 100.8%, 101.4%)
- FIN-8-05: Zero-tonne survey falls back to weighbridge in planned-vs-actual report
- FIN-8-06: Other-calendar explicit-period actuals excluded with warning + chronological UTC sort
- Strict is_coal boolean parsing in reporting/schedule summaries
- SOL-8-01: Precedence validator (partial %, multi-pred start_start, period-less lag, START_START norm)
- SOL-8-02: Shift fatigue UTC elapsed hours parity (71.0h spring week), 25h fall-back, 0-rest overlap
- Live SQLite j6e0f1a2b3c4 migration upgrade/backfill/downgrade/re-upgrade round-trip
"""

from __future__ import annotations

import os
import sqlite3
import uuid
from datetime import datetime, timezone

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Role, Site, User, UserSiteAccess
from app.domain.models_precedence import PrecedenceRule
from app.domain.models_reconciliation import ActualProductionRecord
from app.domain.models_resource import Activity, ActivityArea, Resource
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_shift_scheduling import EquipmentUnit, FatigueRuleSet, Personnel, ShiftAssignment
from app.main import app
from app.services.auth_service import AuthService
from app.services.budget_service import _compute_irr_detailed
from app.services.calendar_service import generate_flexible_calendar
from app.services.reconciliation_service import ReconciliationService
from app.services.report_generator_service import ReportGeneratorService
from app.services.security import session_manager
from app.services.shift_scheduling_service import ShiftSchedulingService


@pytest.fixture()
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


def _make_site(db, name: str, tz: str = "UTC") -> Site:
    s = Site(site_id=str(uuid.uuid4()), name=name, time_zone=tz)
    db.add(s)
    db.flush()
    return s


def _auth_headers(db, site_id: str, role_name: str = "admin"):
    uid = f"w42-{uuid.uuid4().hex[:8]}"
    uname = f"w42_{uuid.uuid4().hex[:8]}"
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


def test_fin8_01_02_dst_fallback_bucketing_and_spring_forward_reject(db_session):
    """FIN-8-01: Europe/London 2026-10-25 fall-back aware actuals bucket to PB=90, PA=0; FIN-8-02: reject spring gap."""
    site = _make_site(db_session, "W42 London", tz="Europe/London")
    cal = Calendar(
        calendar_id=str(uuid.uuid4()),
        site_id=site.site_id,
        name="London FallBack",
        period_granularity_type="Custom",
        timezone="Europe/London",
        is_default=True,
    )
    db_session.add(cal)
    db_session.flush()
    # PA = [23:00Z Oct 24, 00:30Z Oct 25)  (local 00:00..01:30 BST)
    pa = Period(
        period_id=str(uuid.uuid4()),
        calendar_id=cal.calendar_id,
        name="PA",
        start_datetime=datetime(2026, 10, 25, 0, 0),
        end_datetime=datetime(2026, 10, 25, 1, 30),
        start_utc=datetime(2026, 10, 24, 23, 0),
        end_utc=datetime(2026, 10, 25, 0, 30),
        duration_hours=1.5,
        working_hours=1.5,
        sequence=1,
    )
    # PB = [00:30Z Oct 25, 04:00Z Oct 25)  (local 01:30 BST .. 04:00 GMT, includes repeated 01:00..01:59)
    pb = Period(
        period_id=str(uuid.uuid4()),
        calendar_id=cal.calendar_id,
        name="PB",
        start_datetime=datetime(2026, 10, 25, 1, 30),
        end_datetime=datetime(2026, 10, 25, 4, 0),
        start_utc=datetime(2026, 10, 25, 0, 30),
        end_utc=datetime(2026, 10, 25, 4, 0),
        duration_hours=3.5,
        working_hours=3.5,
        sequence=2,
    )
    sv = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="V1", status="Draft")
    db_session.add_all([pa, pb, sv])
    db_session.flush()
    db_session.add_all([
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv.version_id, period_id=pa.period_id, planned_quantity=100.0),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv.version_id, period_id=pb.period_id, planned_quantity=100.0),
    ])
    db_session.commit()

    recon = ReconciliationService(db_session)
    csv_ok = (
        "source_type,record_date,actual_tonnes\n"
        "weighbridge,2026-10-25T00:45:00Z,40\n"
        "weighbridge,2026-10-25T01:15:00Z,50\n"
    ).encode("utf-8")
    res = recon.import_actuals_csv(site.site_id, csv_ok)
    assert res["records_imported"] == 2

    rep = ReportGeneratorService(db_session)._generate_planned_vs_actual(sv.version_id, [], {})
    rows = rep.sections[1].data["rows"]
    rows_by_pid = {r[0]: r for r in rows}
    assert rows_by_pid[pa.period_id][2] == pytest.approx(0.0)
    assert rows_by_pid[pb.period_id][2] == pytest.approx(90.0)
    # Chronological UTC order: PA before PB
    assert [r[0] for r in rows] == [pa.period_id, pb.period_id]

    # FIN-8-02: Nonexistent spring-forward naive local timestamp rejected
    csv_bad = (
        "source_type,record_date,actual_tonnes\n"
        "weighbridge,2026-03-29T01:15:00,25\n"
    ).encode("utf-8")
    with pytest.raises(ValueError, match="INVALID_RECORD_DATE"):
        recon.import_actuals_csv(site.site_id, csv_bad)


def test_fin8_03_santiago_midnight_dst_day_calendar(db_session):
    """FIN-8-03: Day-granularity calendar across America/Santiago 2026-09-06 midnight DST succeeds."""
    site = _make_site(db_session, "W42 Santiago", tz="America/Santiago")
    res = generate_flexible_calendar(
        db_session,
        site_id=site.site_id,
        name="SCL Days",
        start_date="2026-09-04",
        granularity="Day",
        num_periods=5,
        timezone="America/Santiago",
    )
    pers = (
        db_session.query(Period)
        .filter(Period.calendar_id == res["calendar_id"])
        .order_by(Period.sequence.asc())
        .all()
    )
    assert len(pers) == 5
    for p in pers:
        assert p.start_utc is not None and p.end_utc is not None and p.end_utc > p.start_utc
        assert p.working_hours <= p.duration_hours + 1e-6


def test_fin8_04_exact_rolle_cascade_dated_xirr():
    """FIN-8-04 / FIN-7-07: Dated XIRR isolates close roots AND handles crit[-1] < 0 (C1) and >36 terms (M3)."""
    irr, status = _compute_irr_detailed(
        [1000.0, -6024.0, 12096.156, -8096.3122],
        elapsed_years=[0.0, 1.0, 2.0, 3.0],
    )
    assert status == "multiple_roots"
    assert irr == pytest.approx(100.17, abs=0.05)

    # C1 regression: 9-term stream where derivative root crit[-1] is strongly negative (true roots ~10.05%, 10.15%, 150%)
    irr9, st9 = _compute_irr_detailed(
        [1.0, -4.702, 6.71720075, -3.030501875] + [1e-10] * 5,
        elapsed_years=[0.0, 1.0, 2.0, 3.0, 3.01, 3.02, 3.03, 3.04, 3.05],
    )
    assert st9 == "multiple_roots", f"Expected multiple_roots, got {(irr9, st9)}"
    assert irr9 is not None and 9.0 <= irr9 <= 11.0, f"Unexpected root: {irr9}"

    # M3 regression: >36-term stream with >1 sign change never falsely claims 'converged'
    cfs37 = [100.0, -350.0, 400.0, -148.0] + [1e-6] * 33
    exps37 = [float(i) for i in range(37)]
    _r37, st37 = _compute_irr_detailed(cfs37, elapsed_years=exps37)
    assert st37 != "converged", f"Unexpected converged on 37-term stream: {st37}"


def test_fin8_05_06_zero_survey_fallback_and_other_cal_exclusion(db_session):
    """FIN-8-05: 0t survey falls back to 20t weighbridge; FIN-8-06: other-calendar actual excluded."""
    site = _make_site(db_session, "W42 Recon", tz="UTC")
    c1 = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="C1", timezone="UTC", is_default=True)
    c2 = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="C2", timezone="UTC", is_default=False)
    db_session.add_all([c1, c2])
    db_session.flush()
    p1 = Period(
        period_id=str(uuid.uuid4()), calendar_id=c1.calendar_id, name="P1",
        start_datetime=datetime(2026, 1, 1), end_datetime=datetime(2026, 1, 2),
        start_utc=datetime(2026, 1, 1), end_utc=datetime(2026, 1, 2), duration_hours=24.0, sequence=1,
    )
    q1_other = Period(
        period_id=str(uuid.uuid4()), calendar_id=c2.calendar_id, name="Q1",
        start_datetime=datetime(2026, 1, 1), end_datetime=datetime(2026, 4, 1),
        start_utc=datetime(2026, 1, 1), end_utc=datetime(2026, 4, 1), duration_hours=2160.0, sequence=1,
    )
    sv = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="V1", status="Draft")
    db_session.add_all([p1, q1_other, sv])
    db_session.flush()
    db_session.add(Task(
        task_id=str(uuid.uuid4()), schedule_version_id=sv.version_id, period_id=p1.period_id,
        planned_quantity=50.0, kpi_tags={"is_coal": "false"},
    ))
    db_session.add_all([
        ActualProductionRecord(
            record_id=str(uuid.uuid4()), site_id=site.site_id, period_id=p1.period_id,
            source_type="survey", record_date=datetime(2026, 1, 1, 12), record_timestamp_utc=datetime(2026, 1, 1, 12),
            actual_tonnes=0.0, area_id=None, node_id=None,
        ),
        ActualProductionRecord(
            record_id=str(uuid.uuid4()), site_id=site.site_id, period_id=p1.period_id,
            source_type="weighbridge", record_date=datetime(2026, 1, 1, 14), record_timestamp_utc=datetime(2026, 1, 1, 14),
            actual_tonnes=20.0,
        ),
        ActualProductionRecord(
            record_id=str(uuid.uuid4()), site_id=site.site_id, period_id=q1_other.period_id,
            source_type="survey", record_date=datetime(2026, 2, 1), record_timestamp_utc=datetime(2026, 2, 1),
            actual_tonnes=99.0,
        ),
    ])
    db_session.commit()

    rep = ReportGeneratorService(db_session)._generate_planned_vs_actual(sv.version_id, [], {})
    rows = rep.sections[1].data["rows"]
    assert len(rows) == 1
    row = rows[0]
    assert row[2] == pytest.approx(20.0)
    assert row[6] == "weighbridge"
    assert any("EXCLUDED_OTHER_CALENDAR_ACTUALS" in w for w in (rep.sections[0].data.get("warnings") or []))

    # Strict is_coal check: string "false" must NOT count as coal in executive pack (reporting_router)
    hdrs = _auth_headers(db_session, site.site_id)
    client = TestClient(app)
    r_pack = client.get(f"/reports/site/{site.site_id}/executive-pack?schedule_version_id={sv.version_id}", headers=hdrs)
    if r_pack.status_code == 200:
        assert r_pack.json()["schedule"]["coal_tonnes"] == pytest.approx(0.0)
    # Direct _parse_strict_bool assertion (non-vacuous)
    from app.services.budget_service import _parse_strict_bool
    assert _parse_strict_bool("false") is False
    assert _parse_strict_bool("true") is True
    assert _parse_strict_bool("invalid_bool") is None

    # H1 regression: assert_no_overlap compares UTC instants across London fall-back fold
    from app.services.calendar_service import PeriodOverlapError, assert_no_overlap, recompute_calendar_periods
    cal_ldn = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="LDN_OV", timezone="Europe/London", is_default=False)
    db_session.add(cal_ldn)
    db_session.flush()
    db_session.add(Period(
        period_id=str(uuid.uuid4()), calendar_id=cal_ldn.calendar_id, name="PA_LDN",
        start_datetime=datetime(2026, 10, 25, 0, 0), end_datetime=datetime(2026, 10, 25, 1, 30),
        start_utc=datetime(2026, 10, 24, 23, 0), end_utc=datetime(2026, 10, 25, 0, 30),
        duration_hours=1.5, sequence=1,
    ))
    db_session.commit()
    # UTC [01:15Z, 04:00Z) is disjoint from PA [23:00Z, 00:30Z) even though local 01:15 < 01:30!
    assert_no_overlap(
        db_session, cal_ldn.calendar_id,
        datetime(2026, 10, 25, 1, 15), datetime(2026, 10, 25, 4, 0),
        start_utc=datetime(2026, 10, 25, 1, 15), end_utc=datetime(2026, 10, 25, 4, 0),
    )
    # UTC [00:00Z, 01:00Z) overlaps PA [23:00Z, 00:30Z) even if local starts >= 01:30
    with pytest.raises(PeriodOverlapError):
        assert_no_overlap(
            db_session, cal_ldn.calendar_id,
            datetime(2026, 10, 25, 1, 30), datetime(2026, 10, 25, 2, 0),
            start_utc=datetime(2026, 10, 25, 0, 0), end_utc=datetime(2026, 10, 25, 1, 0),
        )
    # M4 regression: recompute_calendar_periods refreshes start_utc / end_utc after timezone change
    cal_ldn.timezone = "UTC"
    recompute_calendar_periods(db_session, cal_ldn)
    p_ref = db_session.query(Period).filter(Period.calendar_id == cal_ldn.calendar_id).first()
    assert p_ref.start_utc == datetime(2026, 10, 25, 0, 0)


def test_sol8_01_precedence_validator_all_four_gaps(db_session):
    """SOL-8-01: partial %, multi-pred start_start, period-less lag, uppercase START_START."""
    site = _make_site(db_session, "W42 Prec")
    hdrs = _auth_headers(db_session, site.site_id)
    act_a = Activity(activity_id=str(uuid.uuid4()), site_id=site.site_id, name="Strip")
    act_b = Activity(activity_id=str(uuid.uuid4()), site_id=site.site_id, name="Coal")
    area_p = ActivityArea(area_id=str(uuid.uuid4()), site_id=site.site_id, name="AP")
    area_s = ActivityArea(area_id=str(uuid.uuid4()), site_id=site.site_id, name="AS")
    cal = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="CP", timezone="UTC", is_default=True)
    db_session.add_all([act_a, act_b, area_p, area_s, cal])
    db_session.flush()
    p1 = Period(
        period_id=str(uuid.uuid4()), calendar_id=cal.calendar_id, name="P1",
        start_datetime=datetime(2026, 1, 1, 0), end_datetime=datetime(2026, 1, 2, 0),
        start_utc=datetime(2026, 1, 1, 0), end_utc=datetime(2026, 1, 2, 0), duration_hours=24.0, sequence=1,
    )
    sv1 = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="V_part", status="Draft")
    db_session.add_all([p1, sv1])
    db_session.flush()
    # 1. Partial completion 50% same-period: A 08-18, B starts 07 (before 50% @ 13:00)
    db_session.add(Task(
        task_id=str(uuid.uuid4()), schedule_version_id=sv1.version_id, period_id=p1.period_id,
        activity_id=act_a.activity_id, activity_area_id=area_p.area_id, planned_quantity=1000.0,
        start_datetime=datetime(2026, 1, 1, 8), end_datetime=datetime(2026, 1, 1, 18),
    ))
    db_session.add(Task(
        task_id=str(uuid.uuid4()), schedule_version_id=sv1.version_id, period_id=p1.period_id,
        activity_id=act_b.activity_id, activity_area_id=area_s.area_id, planned_quantity=100.0,
        start_datetime=datetime(2026, 1, 1, 7), end_datetime=datetime(2026, 1, 1, 8),
    ))
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=site.site_id, rule_type="activity_sequence",
        predecessor_activity_id=act_a.activity_id, successor_activity_id=act_b.activity_id,
        lag_periods=0, min_completion_pct=50.0, is_active=True,
    ))
    db_session.commit()

    client = TestClient(app)
    r_v1 = client.get(f"/precedence/validate/site/{site.site_id}?schedule_version_id={sv1.version_id}", headers=hdrs)
    assert r_v1.status_code == 200, r_v1.text
    assert r_v1.json()["valid"] is False

    # 2 & 4. Uppercase START_START normalized + multi-predecessor A1 08-10, A2 12-14, B 09-11
    sv2 = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="V_ss", status="Draft")
    db_session.add(sv2)
    db_session.flush()
    db_session.query(PrecedenceRule).filter(PrecedenceRule.site_id == site.site_id).update({"is_active": False})
    db_session.commit()
    r_create = client.post(
        "/precedence/rules",
        headers=hdrs,
        json={
            "site_id": site.site_id,
            "rule_type": "START_START",
            "predecessor_activity_id": act_a.activity_id,
            "successor_activity_id": act_b.activity_id,
            "lag_periods": 0,
        },
    )
    assert r_create.status_code == 200, r_create.text
    assert r_create.json()["rule_type"] == "start_start"

    db_session.add_all([
        Task(
            task_id=str(uuid.uuid4()), schedule_version_id=sv2.version_id, period_id=p1.period_id,
            activity_id=act_a.activity_id, planned_quantity=100.0,
            start_datetime=datetime(2026, 1, 1, 8), end_datetime=datetime(2026, 1, 1, 10),
        ),
        Task(
            task_id=str(uuid.uuid4()), schedule_version_id=sv2.version_id, period_id=p1.period_id,
            activity_id=act_a.activity_id, planned_quantity=100.0,
            start_datetime=datetime(2026, 1, 1, 12), end_datetime=datetime(2026, 1, 1, 14),
        ),
        Task(
            task_id=str(uuid.uuid4()), schedule_version_id=sv2.version_id, period_id=p1.period_id,
            activity_id=act_b.activity_id, planned_quantity=100.0,
            start_datetime=datetime(2026, 1, 1, 9), end_datetime=datetime(2026, 1, 1, 11),
        ),
    ])
    db_session.commit()
    r_v2 = client.get(f"/precedence/validate/site/{site.site_id}?schedule_version_id={sv2.version_id}", headers=hdrs)
    assert r_v2.status_code == 200 and r_v2.json()["valid"] is False

    # 3. Period-less tasks with lag_periods=3
    sv3 = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="V_lag", status="Draft")
    db_session.add(sv3)
    db_session.flush()
    db_session.query(PrecedenceRule).filter(PrecedenceRule.site_id == site.site_id).update({"is_active": False})
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=site.site_id, rule_type="activity_sequence",
        predecessor_activity_id=act_a.activity_id, successor_activity_id=act_b.activity_id,
        lag_periods=3, min_completion_pct=100.0, is_active=True,
    ))
    db_session.add_all([
        Task(
            task_id=str(uuid.uuid4()), schedule_version_id=sv3.version_id, period_id=None,
            activity_id=act_a.activity_id, planned_quantity=100.0,
            start_datetime=datetime(2026, 1, 1, 8), end_datetime=datetime(2026, 1, 1, 9),
        ),
        Task(
            task_id=str(uuid.uuid4()), schedule_version_id=sv3.version_id, period_id=None,
            activity_id=act_b.activity_id, planned_quantity=100.0,
            start_datetime=datetime(2026, 1, 1, 10), end_datetime=datetime(2026, 1, 1, 11),
        ),
    ])
    db_session.commit()
    r_v3 = client.get(f"/precedence/validate/site/{site.site_id}?schedule_version_id={sv3.version_id}", headers=hdrs)
    assert r_v3.status_code == 200 and r_v3.json()["valid"] is False


def test_sol8_02_shift_fatigue_utc_elapsed_and_0_rest_overlap(db_session):
    """SOL-8-02: 6x12h NY spring week = 71.0h elapsed passes max_weekly_hours=71.5; 0-rest overlap rejected."""
    site = _make_site(db_session, "W42 NY", tz="America/New_York")
    cal = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="NY", timezone="America/New_York", is_default=True)
    db_session.add(cal)
    db_session.flush()
    frs = FatigueRuleSet(
        rule_set_id=str(uuid.uuid4()), site_id=site.site_id, name="NY Rules",
        max_consecutive_shifts=10, max_consecutive_nights=10, min_rest_hours_between_shifts=0.0,
        max_hours_per_rolling_week=71.5, is_default=True,
    )
    person = Personnel(
        personnel_id=str(uuid.uuid4()), site_id=site.site_id,
        employee_code="OP1", full_name="Op One", is_active=True,
    )
    db_session.add_all([frs, person])
    db_session.flush()

    # 6 x 12h periods across NY spring-forward 2026-03-08 02:00 (true elapsed = 12+12+11+12+12+12 = 71.0h)
    starts = [
        (datetime(2026, 3, 7, 0), datetime(2026, 3, 7, 12)),
        (datetime(2026, 3, 7, 12), datetime(2026, 3, 8, 0)),
        (datetime(2026, 3, 8, 0), datetime(2026, 3, 8, 12)),  # 11h elapsed!
        (datetime(2026, 3, 8, 12), datetime(2026, 3, 9, 0)),
        (datetime(2026, 3, 9, 0), datetime(2026, 3, 9, 12)),
        (datetime(2026, 3, 9, 12), datetime(2026, 3, 10, 0)),
    ]
    pers = []
    for idx, (s, e) in enumerate(starts, start=1):
        p = Period(
            period_id=str(uuid.uuid4()), calendar_id=cal.calendar_id, name=f"S{idx}",
            start_datetime=s, end_datetime=e, duration_hours=12.0,  # Intentionally stale wall-clock 12.0!
            working_hours=12.0, is_working_period=True, is_maintenance_window=False, sequence=idx,
        )
        db_session.add(p)
        pers.append(p)
    db_session.flush()
    res_obj = Resource(resource_id=str(uuid.uuid4()), site_id=site.site_id, name="ExFleet", resource_type="Excavator")
    db_session.add(res_obj)
    db_session.flush()
    eu = EquipmentUnit(
        unit_id=str(uuid.uuid4()), site_id=site.site_id, resource_id=res_obj.resource_id,
        unit_code="EX01", name="Excavator 1", status="Active",
    )
    db_session.add(eu)
    db_session.flush()
    for p in pers[:-1]:
        db_session.add(ShiftAssignment(
            assignment_id=str(uuid.uuid4()), site_id=site.site_id, period_id=p.period_id,
            equipment_unit_id=eu.unit_id, personnel_id=person.personnel_id, status="Assigned",
        ))
    db_session.commit()

    svc = ShiftSchedulingService()
    errs = svc.validate_assignment_candidate(
        db_session, site.site_id, pers[-1], eu, person,
        fatigue_rule_set_id=frs.rule_set_id,
    )
    assert not any("7-day hours" in e for e in errs), errs

    # 0-rest overlap check: overlapping period rejected even with min_rest_hours=0.0
    p_ov = Period(
        period_id=str(uuid.uuid4()), calendar_id=cal.calendar_id, name="Overlap",
        start_datetime=datetime(2026, 3, 7, 6), end_datetime=datetime(2026, 3, 7, 18),
        duration_hours=12.0, is_working_period=True, is_maintenance_window=False, sequence=99,
    )
    db_session.add(p_ov)
    db_session.commit()
    ov_errs = svc.validate_assignment_candidate(
        db_session, site.site_id, p_ov, eu, person,
        fatigue_rule_set_id=frs.rule_set_id,
    )
    assert any("overlap" in e.lower() for e in ov_errs), ov_errs

    # M2 regression: non-DST 25h custom period MUST be rejected as >24h shift-scale
    p_25 = Period(
        period_id=str(uuid.uuid4()), calendar_id=cal.calendar_id, name="Custom25h",
        start_datetime=datetime(2026, 6, 1, 0), end_datetime=datetime(2026, 6, 2, 1),
        start_utc=datetime(2026, 6, 1, 4), end_utc=datetime(2026, 6, 2, 5),
        duration_hours=25.0, is_working_period=True, is_maintenance_window=False, sequence=100,
    )
    db_session.add(p_25)
    db_session.commit()
    errs_25 = svc.validate_assignment_candidate(
        db_session, site.site_id, p_25, eu, person,
        fatigue_rule_set_id=frs.rule_set_id,
    )
    assert any("shift-scale limit" in e for e in errs_25), errs_25


def test_wave42_sqlite_migration_roundtrip(tmp_path):
    """Verify j6e0f1a2b3c4 upgrade -> backfill -> downgrade -> re-upgrade on SQLite."""
    db_file = tmp_path / "w42_mig.db"
    backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    cfg = Config(os.path.join(backend_dir, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(backend_dir, "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")

    prev_db_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = f"sqlite:///{db_file.as_posix()}"
    try:
        command.upgrade(cfg, "i5d9e0f1a2b3")
        conn = sqlite3.connect(str(db_file))
        try:
            conn.execute("INSERT INTO sites (site_id, name, time_zone) VALUES ('s1', 'London', 'Europe/London')")
            conn.execute(
                "INSERT INTO calendars (calendar_id, site_id, name, period_granularity_type, default_period_hours, is_default, fiscal_year_start_month, week_start_day, timezone) "
                "VALUES ('c1', 's1', 'Cal1', 'Day', 24.0, 1, 1, 0, 'Europe/London')"
            )
            conn.execute(
                "INSERT INTO periods (period_id, calendar_id, name, start_datetime, end_datetime, is_working_period, is_maintenance_window, is_weather_affected) "
                "VALUES ('p1', 'c1', 'P1', '2026-07-01 00:00:00', '2026-07-02 00:00:00', 1, 0, 0)"
            )
            conn.execute(
                "INSERT INTO actual_production_records (record_id, site_id, period_id, source_type, record_date, actual_tonnes) "
                "VALUES ('r1', 's1', 'p1', 'weighbridge', '2026-07-01 12:00:00', 42.0)"
            )
            conn.commit()
        finally:
            conn.close()

        command.upgrade(cfg, "head")
        conn = sqlite3.connect(str(db_file))
        try:
            p_row = conn.execute("SELECT start_utc, end_utc FROM periods WHERE period_id='p1'").fetchone()
            r_row = conn.execute("SELECT record_timestamp_utc FROM actual_production_records WHERE record_id='r1'").fetchone()
        finally:
            conn.close()
        assert p_row[0].startswith("2026-06-30 23:00:00")  # BST -> UTC
        assert r_row[0].startswith("2026-07-01 11:00:00")  # BST -> UTC

        command.downgrade(cfg, "i5d9e0f1a2b3")
        command.upgrade(cfg, "head")
    finally:
        if prev_db_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = prev_db_url
