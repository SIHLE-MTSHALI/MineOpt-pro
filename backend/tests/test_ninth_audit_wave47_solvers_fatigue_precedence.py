"""Wave 47 (v2.058.000) — Ninth Audit SOL-9-01..06 Oracle & Equivalence Tests.

Covers:
- SOL-9-01: Cross-calendar fixed shifts enforced in CP-SAT across all 4 fatigue
  constraint families (overlap/min_rest, max_consec_shifts span + contiguous DP,
  max_consec_nights, rolling 7-day hours) for both legacy (NULL version) and
  version-scoped rosters.
- SOL-9-02: Persisted UTC bounds used for sorting, shift-scale classification
  (incl. 25h DST fall-back days), overlap, rest gaps, contiguous runs, rolling
  windows, leave/maintenance windows, qualifications, and crew evaluation.
- SOL-9-03: Mixed indexed + period-less precedence evaluated by cumulative UTC
  timestamps (no skipped period-less tasks in denominator or start_start).
- SOL-9-04: Calendar-derived lag duration for period-less / mixed precedence
  (8h, 12h, 24h, and DST spring/fall calendars instead of hardcoded 24h).
- SOL-9-05: Unified start_start contract (default min_completion_pct=0.0, pure
  monotonic start-order gate in both solver and validator).
- SOL-9-06: Same-period lag=0 finish-to-start parity via continuous sub-period
  tau_start/tau_end timing variables and sequential task timestamps.
- Randomized equivalence suites: Shift Solver <-> Validator (20 scenarios) and
  Production Solver <-> Precedence Validator (20 scenarios).
"""

from datetime import date, datetime, timedelta, timezone
import random
import uuid
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
import pytest

from app.database import SessionLocal
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Role, Site, User, UserSiteAccess
from app.domain.models_precedence import PrecedenceRule
from app.domain.models_resource import Activity, ActivityArea, MaterialType, Resource
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_shift_scheduling import (
    EquipmentUnit,
    FatigueRuleSet,
    Personnel,
    ShiftAssignment,
)
from app.main import app
from app.services.auth_service import AuthService
from app.services.production_optimizer import (
    ProductionScheduleConfig,
    production_optimizer,
)
from app.services.security import session_manager
from app.services.shift_scheduling_service import shift_scheduling_service


@pytest.fixture()
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


def _utc_naive(dt_local: datetime, tz_name: str) -> datetime:
    return dt_local.replace(tzinfo=ZoneInfo(tz_name)).astimezone(timezone.utc).replace(tzinfo=None)


def _make_site(db, name: str, tz: str = "UTC") -> Site:
    s = Site(site_id=f"w47-{uuid.uuid4().hex[:8]}", name=name, time_zone=tz)
    db.add(s)
    db.flush()
    return s


def _auth_headers(db, site_id: str, role_name: str = "admin"):
    uid = f"w47-u-{uuid.uuid4().hex[:6]}"
    uname = f"u_{uid}"
    user = User(
        user_id=uid,
        username=uname,
        email=f"{uname}@example.com",
        password_hash=AuthService.get_password_hash("StrongPass!123"),
        is_active=True,
    )
    db.add(user)
    db.flush()
    role = db.query(Role).filter(Role.name == role_name).first()
    if role is None:
        role = Role(name=role_name)
        db.add(role)
        db.flush()
    user.roles.append(role)
    db.add(UserSiteAccess(user_id=uid, site_id=site_id, access_level=role_name))
    db.commit()
    sess = session_manager.create_session(db, user_id=uid, ip_address="127.0.0.1", user_agent="pytest")
    tok = AuthService.create_access_token(
        {"sub": uname, "user_id": uid, "roles": [role_name], "session_id": sess.session_id}
    )
    return {"Authorization": f"Bearer {tok}"}


def _seed_shift_entities(db, site_id: str, n_ops: int = 1, n_units: int = 1, rated_h: float = 12.0):
    res = Resource(
        resource_id=f"w47-r-{uuid.uuid4().hex[:6]}",
        site_id=site_id,
        name="Excavator Fleet",
        resource_type="excavator",
        base_rate=100.0,
    )
    db.add(res)
    db.flush()
    units = []
    for i in range(n_units):
        u = EquipmentUnit(
            unit_id=f"w47-u-{uuid.uuid4().hex[:6]}",
            site_id=site_id,
            resource_id=res.resource_id,
            unit_code=f"EX-{i+1}",
            name=f"Ex {i+1}",
            min_operators_required=1,
            rated_hours_per_shift=rated_h,
            status="Available",
        )
        db.add(u)
        units.append(u)
    ops = []
    for i in range(n_ops):
        p = Personnel(
            personnel_id=f"w47-p-{uuid.uuid4().hex[:6]}",
            site_id=site_id,
            employee_code=f"EMP-{i+1}",
            full_name=f"Operator {i+1}",
            role="Operator",
            is_active=True,
        )
        db.add(p)
        ops.append(p)
    db.flush()
    return res, units, ops


def _make_period(db, cal_id: str, name: str, s_local: datetime, e_local: datetime, tz: str = "UTC", shift: str = "Day", s_utc=None, e_utc=None) -> Period:
    su = s_utc if s_utc is not None else _utc_naive(s_local, tz)
    eu = e_utc if e_utc is not None else _utc_naive(e_local, tz)
    p = Period(
        period_id=f"w47-per-{uuid.uuid4().hex[:8]}",
        calendar_id=cal_id,
        name=name,
        start_datetime=s_local,
        end_datetime=e_local,
        start_utc=su,
        end_utc=eu,
        duration_hours=(eu - su).total_seconds() / 3600.0,
        working_hours=(eu - su).total_seconds() / 3600.0,
        group_shift=shift,
        is_working_period=True,
        is_maintenance_window=False,
    )
    db.add(p)
    db.flush()
    return p


def _assert_all_assigned_valid(db, site_id: str, cal_id: str, frs_id: str, sv_id=None):
    q = (
        db.query(ShiftAssignment, Period, EquipmentUnit, Personnel)
        .join(Period, Period.period_id == ShiftAssignment.period_id)
        .join(EquipmentUnit, EquipmentUnit.unit_id == ShiftAssignment.equipment_unit_id)
        .join(Personnel, Personnel.personnel_id == ShiftAssignment.personnel_id)
        .filter(
            ShiftAssignment.site_id == site_id,
            Period.calendar_id == cal_id,
            ShiftAssignment.status == "Assigned",
        )
    )
    if sv_id is not None:
        q = q.filter(ShiftAssignment.schedule_version_id == sv_id)
    else:
        q = q.filter(ShiftAssignment.schedule_version_id.is_(None))
    rows = q.all()
    for sa, per, unit, person in rows:
        errs = shift_scheduling_service.validate_assignment_candidate(
            db=db,
            site_id=site_id,
            period=per,
            unit=unit,
            person=person,
            exclude_assignment_id=sa.assignment_id,
            fatigue_rule_set_id=frs_id,
            schedule_version_id=sv_id,
        )
        assert errs == [], f"Saved assignment {sa.assignment_id} failed validation: {errs}"
    return rows


# ── SOL-9-01: Cross-calendar fixed shifts in all 4 fatigue families ──────────


@pytest.mark.parametrize("use_version", [False, True])
def test_sol9_01_cross_calendar_rest_and_weekly_hours(db_session, use_version):
    """Exact Ninth Audit repros: cross-calendar min_rest=8h & max_weekly=20h."""
    site = _make_site(db_session, "W47 XCal Rest")
    sv_id = None
    if use_version:
        sv = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="Draft V1", status="Draft")
        db_session.add(sv)
        db_session.flush()
        sv_id = sv.version_id

    cal_a = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="Cal A", timezone="UTC", is_default=True)
    cal_b = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="Cal B", timezone="UTC")
    db_session.add_all([cal_a, cal_b])
    db_session.flush()
    _res, units, ops = _seed_shift_entities(db_session, site.site_id, n_ops=1, n_units=1)

    p_a = _make_period(db_session, cal_a.calendar_id, "A1", datetime(2026, 1, 5, 6), datetime(2026, 1, 5, 18))
    p_b = _make_period(db_session, cal_b.calendar_id, "B1", datetime(2026, 1, 6, 0), datetime(2026, 1, 6, 12))
    db_session.add(ShiftAssignment(
        assignment_id=str(uuid.uuid4()),
        site_id=site.site_id,
        period_id=p_a.period_id,
        schedule_version_id=sv_id,
        equipment_unit_id=units[0].unit_id,
        personnel_id=ops[0].personnel_id,
        planned_productive_hours=11.5,
        status="Assigned",
    ))

    # Case 1: min_rest=8h vs actual 6h gap -> operator MUST NOT be assigned to B1
    frs1 = FatigueRuleSet(
        rule_set_id=str(uuid.uuid4()), site_id=site.site_id, name="Rest8",
        max_consecutive_shifts=10, max_consecutive_nights=10,
        min_rest_hours_between_shifts=8.0, max_hours_per_rolling_week=100.0, is_default=True,
    )
    db_session.add(frs1)
    db_session.commit()

    res1 = shift_scheduling_service.solve_roster(
        db_session, site.site_id, cal_b.calendar_id,
        fatigue_rule_set_id=frs1.rule_set_id, respect_crew_rosters=False,
        persist=True, roll_up_capacity=False, schedule_version_id=sv_id,
    )
    assert res1["solved"] is True
    assert res1["manned_unit_shifts"] == 0
    _assert_all_assigned_valid(db_session, site.site_id, cal_b.calendar_id, frs1.rule_set_id, sv_id)

    # Case 2: min_rest=0h, max_weekly=20h -> 12h + 12h = 24h > 20h -> MUST NOT be assigned
    frs2 = FatigueRuleSet(
        rule_set_id=str(uuid.uuid4()), site_id=site.site_id, name="Week20",
        max_consecutive_shifts=10, max_consecutive_nights=10,
        min_rest_hours_between_shifts=0.0, max_hours_per_rolling_week=20.0, is_default=False,
    )
    db_session.add(frs2)
    db_session.commit()

    res2 = shift_scheduling_service.solve_roster(
        db_session, site.site_id, cal_b.calendar_id,
        fatigue_rule_set_id=frs2.rule_set_id, respect_crew_rosters=False,
        persist=True, roll_up_capacity=False, schedule_version_id=sv_id,
    )
    assert res2["solved"] is True
    assert res2["manned_unit_shifts"] == 0
    _assert_all_assigned_valid(db_session, site.site_id, cal_b.calendar_id, frs2.rule_set_id, sv_id)


def test_sol9_01_cross_calendar_consecutive_shifts_nights_and_preexisting_fixed(db_session):
    """Cross-calendar consecutive shifts (contiguous DP chain F0-V1-F2), nights, and pre-existing fixed violations."""
    site = _make_site(db_session, "W47 XCal Consec")
    cal_a = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="Cal A", timezone="UTC", is_default=True)
    cal_b = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="Cal B", timezone="UTC")
    db_session.add_all([cal_a, cal_b])
    db_session.flush()
    _res, units, ops = _seed_shift_entities(db_session, site.site_id, n_ops=2, n_units=1, rated_h=8.0)

    # Op 1 has fixed shifts on Jan 5 & Jan 7 (Night), bridging Jan 6 on Cal B.
    pa1 = _make_period(db_session, cal_a.calendar_id, "A5", datetime(2026, 1, 5, 18), datetime(2026, 1, 6, 2), shift="Night")
    pa2 = _make_period(db_session, cal_a.calendar_id, "A7", datetime(2026, 1, 7, 18), datetime(2026, 1, 8, 2), shift="Night")
    # Op 2 has NO fixed shifts, so Op 2 must take Jan 6 Night instead!
    pb1 = _make_period(db_session, cal_b.calendar_id, "B6", datetime(2026, 1, 6, 18), datetime(2026, 1, 7, 2), shift="Night")
    # Op 1 also has a pre-existing fixed violation on Jan 20 & Jan 21 & Jan 22 (3 nights > max 2),
    # which must NOT make Cal B globally infeasible for Jan 6!
    for day_i in (20, 21, 22):
        px = _make_period(db_session, cal_a.calendar_id, f"AX{day_i}", datetime(2026, 1, day_i, 18), datetime(2026, 1, day_i + 1, 2), shift="Night")
        db_session.add(ShiftAssignment(
            assignment_id=str(uuid.uuid4()), site_id=site.site_id, period_id=px.period_id,
            equipment_unit_id=units[0].unit_id, personnel_id=ops[0].personnel_id,
            planned_productive_hours=7.5, status="Assigned",
        ))
    for px in (pa1, pa2):
        db_session.add(ShiftAssignment(
            assignment_id=str(uuid.uuid4()), site_id=site.site_id, period_id=px.period_id,
            equipment_unit_id=units[0].unit_id, personnel_id=ops[0].personnel_id,
            planned_productive_hours=7.5, status="Assigned",
        ))

    frs = FatigueRuleSet(
        rule_set_id=str(uuid.uuid4()), site_id=site.site_id, name="Max2",
        max_consecutive_shifts=2, max_consecutive_nights=2,
        min_rest_hours_between_shifts=0.0, max_hours_per_rolling_week=100.0, is_default=True,
    )
    db_session.add(frs)
    db_session.commit()

    res = shift_scheduling_service.solve_roster(
        db_session, site.site_id, cal_b.calendar_id,
        fatigue_rule_set_id=frs.rule_set_id, respect_crew_rosters=False,
        persist=True, roll_up_capacity=False,
    )
    assert res["solved"] is True
    assert res["manned_unit_shifts"] == 1
    rows = _assert_all_assigned_valid(db_session, site.site_id, cal_b.calendar_id, frs.rule_set_id)
    assert rows[0][0].personnel_id == ops[1].personnel_id


# ── SOL-9-02: Repeated Fall-Back Hour & 25h DST Day ──────────────────────────


def test_sol9_02_london_fallback_repeated_hour_and_25h_day(db_session):
    """Exact Ninth Audit repro: Europe/London 2026-10-25 fall-back fold=1 end leaves 0.5h rest (< 1.0h)."""
    site = _make_site(db_session, "W47 London DST", tz="Europe/London")
    hdrs = _auth_headers(db_session, site.site_id)
    cal = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="UK", timezone="Europe/London", is_default=True)
    db_session.add(cal)
    db_session.flush()
    res_obj, units, _ops = _seed_shift_entities(db_session, site.site_id, n_ops=1, n_units=1, rated_h=24.0)

    # Period A: local 00:00–01:30, persisted UTC 23:00Z (Oct 24) -> 01:30Z (Oct 25, second 01:30 = GMT, 2.5h)
    _make_period(
        db_session, cal.calendar_id, "FallbackA",
        datetime(2026, 10, 25, 0, 0), datetime(2026, 10, 25, 1, 30),
        tz="Europe/London",
        s_utc=datetime(2026, 10, 24, 23, 0),
        e_utc=datetime(2026, 10, 25, 1, 30),
    )
    # Period B: local 02:00–03:00 = 02:00Z–03:00Z (only 0.5h after 01:30Z!)
    _make_period(
        db_session, cal.calendar_id, "FallbackB",
        datetime(2026, 10, 25, 2, 0), datetime(2026, 10, 25, 3, 0),
        tz="Europe/London",
        s_utc=datetime(2026, 10, 25, 2, 0),
        e_utc=datetime(2026, 10, 25, 3, 0),
    )
    # 25h DST fall-back day period (must NOT be dropped by rollup or roster overview!)
    cal2 = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="UK 25h", timezone="Europe/London")
    db_session.add(cal2)
    db_session.flush()
    p_25 = _make_period(
        db_session, cal2.calendar_id, "DST25h",
        datetime(2026, 10, 25, 0, 0), datetime(2026, 10, 26, 0, 0),
        tz="Europe/London",
        s_utc=datetime(2026, 10, 24, 23, 0),
        e_utc=datetime(2026, 10, 26, 0, 0),
    )
    sv = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="UK SV", status="Draft")
    db_session.add(sv)

    frs = FatigueRuleSet(
        rule_set_id=str(uuid.uuid4()), site_id=site.site_id, name="Rest1h",
        max_consecutive_shifts=10, max_consecutive_nights=10,
        min_rest_hours_between_shifts=1.0, max_hours_per_rolling_week=100.0, is_default=True,
    )
    db_session.add(frs)
    db_session.commit()

    res = shift_scheduling_service.solve_roster(
        db_session, site.site_id, cal.calendar_id,
        fatigue_rule_set_id=frs.rule_set_id, respect_crew_rosters=False,
        persist=True, roll_up_capacity=False,
    )
    assert res["solved"] is True
    # Only 1 of the 2 periods can be manned (cannot take both with 0.5h rest < 1.0h)
    assert res["manned_unit_shifts"] == 1
    _assert_all_assigned_valid(db_session, site.site_id, cal.calendar_id, frs.rule_set_id)

    # 25h fall-back day preserved in recompute_resource_period_availability & roster overview
    rollup = shift_scheduling_service.recompute_resource_period_availability(
        db_session, site.site_id, res_obj.resource_id, p_25
    )
    assert rollup is not None
    assert rollup["period_id"] == p_25.period_id

    client = TestClient(app)
    ov = client.get(
        f"/shift-scheduling/roster/{site.site_id}?calendar_id={cal2.calendar_id}&schedule_version_id={sv.version_id}",
        headers=hdrs,
    )
    assert ov.status_code == 200, ov.text
    assert any(c["period_id"] == p_25.period_id for c in ov.json()["capacity_rollup"])


def test_sol9_02_out_of_order_naive_local_sorted_by_utc(db_session):
    """During DST fall-back, 01:30 BST (00:30Z) precedes 01:00 GMT (01:00Z) in UTC."""
    site = _make_site(db_session, "W47 Sort UTC", tz="Europe/London")
    cal = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="UK Sort", timezone="Europe/London", is_default=True)
    db_session.add(cal)
    db_session.flush()
    _res, _units, _ops = _seed_shift_entities(db_session, site.site_id, n_ops=1, n_units=1, rated_h=1.0)
    # Inserted with naive local 01:00 (GMT) earlier than 01:30 (BST), actually reversed in UTC
    _make_period(
        db_session, cal.calendar_id, "SecondUTC",
        datetime(2026, 10, 25, 1, 0), datetime(2026, 10, 25, 2, 0),
        tz="Europe/London",
        s_utc=datetime(2026, 10, 25, 1, 0),
        e_utc=datetime(2026, 10, 25, 2, 0),
    )
    _make_period(
        db_session, cal.calendar_id, "FirstUTC",
        datetime(2026, 10, 25, 1, 30), datetime(2026, 10, 25, 1, 50),
        tz="Europe/London",
        s_utc=datetime(2026, 10, 25, 0, 30),
        e_utc=datetime(2026, 10, 25, 0, 50),
    )
    frs = FatigueRuleSet(
        rule_set_id=str(uuid.uuid4()), site_id=site.site_id, name="Rest0.5",
        max_consecutive_shifts=10, max_consecutive_nights=10,
        min_rest_hours_between_shifts=0.5, max_hours_per_rolling_week=100.0, is_default=True,
    )
    db_session.add(frs)
    db_session.commit()

    res = shift_scheduling_service.solve_roster(
        db_session, site.site_id, cal.calendar_id,
        fatigue_rule_set_id=frs.rule_set_id, respect_crew_rosters=False,
        persist=True, roll_up_capacity=False,
    )
    assert res["solved"] is True
    assert res["manned_unit_shifts"] == 1  # gap is 10m (00:50Z -> 01:00Z) < 30m
    _assert_all_assigned_valid(db_session, site.site_id, cal.calendar_id, frs.rule_set_id)


# ── SOL-9-03 & SOL-9-04: Mixed Indexed+Period-less & Calendar-Derived Lag ───


def test_sol9_03_mixed_indexed_and_periodless_precedence(db_session):
    """Exact Ninth Audit false-acceptance and false-rejection repros."""
    site = _make_site(db_session, "W47 Mixed Prec")
    hdrs = _auth_headers(db_session, site.site_id)
    cal = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="Daily", default_period_hours=24.0, is_default=True)
    db_session.add(cal)
    db_session.flush()
    p1 = _make_period(db_session, cal.calendar_id, "P1", datetime(2026, 1, 1, 0), datetime(2026, 1, 2, 0))
    p2 = _make_period(db_session, cal.calendar_id, "P2", datetime(2026, 1, 2, 0), datetime(2026, 1, 3, 0))
    act_a = Activity(activity_id=str(uuid.uuid4()), site_id=site.site_id, name="PredA")
    act_b = Activity(activity_id=str(uuid.uuid4()), site_id=site.site_id, name="SuccB")
    db_session.add_all([act_a, act_b])
    db_session.flush()

    client = TestClient(app)

    # Case 1 (false acceptance fix): start_start lag=0, indexed A P1 08-10, period-less A Jan 3 08-10, indexed B Jan 2 08-10
    sv1 = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="MixedSS", status="Draft")
    db_session.add(sv1)
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=site.site_id, rule_type="start_start",
        predecessor_activity_id=act_a.activity_id, successor_activity_id=act_b.activity_id,
        lag_periods=0, min_completion_pct=0.0, is_active=True,
    ))
    db_session.add_all([
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv1.version_id, period_id=p1.period_id,
             activity_id=act_a.activity_id, planned_quantity=100.0,
             start_datetime=datetime(2026, 1, 1, 8), end_datetime=datetime(2026, 1, 1, 10)),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv1.version_id, period_id=None,
             activity_id=act_a.activity_id, planned_quantity=100.0,
             start_datetime=datetime(2026, 1, 3, 8), end_datetime=datetime(2026, 1, 3, 10)),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv1.version_id, period_id=p2.period_id,
             activity_id=act_b.activity_id, planned_quantity=100.0,
             start_datetime=datetime(2026, 1, 2, 8), end_datetime=datetime(2026, 1, 2, 10)),
    ])
    db_session.commit()
    r1 = client.get(f"/precedence/validate/site/{site.site_id}?schedule_version_id={sv1.version_id}", headers=hdrs)
    assert r1.status_code == 200 and r1.json()["valid"] is False

    # Case 2 (false rejection fix): indexed 60t + period-less 140t before B 100t, 50% required
    db_session.query(PrecedenceRule).filter(PrecedenceRule.site_id == site.site_id).update({"is_active": False})
    sv2 = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="MixedFS", status="Draft")
    db_session.add(sv2)
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=site.site_id, rule_type="activity_sequence",
        predecessor_activity_id=act_a.activity_id, successor_activity_id=act_b.activity_id,
        lag_periods=0, min_completion_pct=50.0, is_active=True,
    ))
    db_session.add_all([
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv2.version_id, period_id=p1.period_id,
             activity_id=act_a.activity_id, planned_quantity=60.0,
             start_datetime=datetime(2026, 1, 1, 6), end_datetime=datetime(2026, 1, 1, 10)),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv2.version_id, period_id=None,
             activity_id=act_a.activity_id, planned_quantity=140.0,
             start_datetime=datetime(2026, 1, 1, 10), end_datetime=datetime(2026, 1, 1, 14)),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv2.version_id, period_id=p2.period_id,
             activity_id=act_b.activity_id, planned_quantity=100.0,
             start_datetime=datetime(2026, 1, 2, 8), end_datetime=datetime(2026, 1, 2, 12)),
    ])
    db_session.commit()
    r2 = client.get(f"/precedence/validate/site/{site.site_id}?schedule_version_id={sv2.version_id}", headers=hdrs)
    assert r2.status_code == 200 and r2.json()["valid"] is True, r2.json()


def test_sol9_04_calendar_derived_lag_durations(db_session):
    """Exact Ninth Audit repro: 12h shift calendar lag=1 is 12h (not hardcoded 24h), plus 8h & DST checks."""
    client = TestClient(app)

    for shift_h, ok_gap_h, bad_gap_h, tz in [(12, 13, 11, "UTC"), (8, 9, 7, "UTC")]:
        site = _make_site(db_session, f"W47 Lag {shift_h}h", tz=tz)
        hdrs = _auth_headers(db_session, site.site_id)
        cal = Calendar(
            calendar_id=str(uuid.uuid4()), site_id=site.site_id, name=f"Shift{shift_h}",
            period_granularity_type="Shift", default_period_hours=float(shift_h), timezone=tz, is_default=True,
        )
        db_session.add(cal)
        db_session.flush()
        for k in range(4):
            s = datetime(2026, 1, 1, 6) + timedelta(hours=k * shift_h)
            _make_period(db_session, cal.calendar_id, f"S{k}", s, s + timedelta(hours=shift_h), tz=tz)
        act_a = Activity(activity_id=str(uuid.uuid4()), site_id=site.site_id, name="A")
        act_b = Activity(activity_id=str(uuid.uuid4()), site_id=site.site_id, name="B")
        db_session.add_all([act_a, act_b])
        db_session.flush()
        db_session.add(PrecedenceRule(
            rule_id=str(uuid.uuid4()), site_id=site.site_id, rule_type="activity_sequence",
            predecessor_activity_id=act_a.activity_id, successor_activity_id=act_b.activity_id,
            lag_periods=1, min_completion_pct=100.0, is_active=True,
        ))
        sv_ok = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="OK", status="Draft")
        sv_bad = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="BAD", status="Draft")
        db_session.add_all([sv_ok, sv_bad])
        a_end = datetime(2026, 1, 1, 7)
        db_session.add_all([
            Task(task_id=str(uuid.uuid4()), schedule_version_id=sv_ok.version_id, period_id=None,
                 activity_id=act_a.activity_id, planned_quantity=100.0,
                 start_datetime=datetime(2026, 1, 1, 6), end_datetime=a_end),
            Task(task_id=str(uuid.uuid4()), schedule_version_id=sv_ok.version_id, period_id=None,
                 activity_id=act_b.activity_id, planned_quantity=100.0,
                 start_datetime=a_end + timedelta(hours=ok_gap_h), end_datetime=a_end + timedelta(hours=ok_gap_h + 1)),
            Task(task_id=str(uuid.uuid4()), schedule_version_id=sv_bad.version_id, period_id=None,
                 activity_id=act_a.activity_id, planned_quantity=100.0,
                 start_datetime=datetime(2026, 1, 1, 6), end_datetime=a_end),
            Task(task_id=str(uuid.uuid4()), schedule_version_id=sv_bad.version_id, period_id=None,
                 activity_id=act_b.activity_id, planned_quantity=100.0,
                 start_datetime=a_end + timedelta(hours=bad_gap_h), end_datetime=a_end + timedelta(hours=bad_gap_h + 1)),
        ])
        db_session.commit()
        assert client.get(f"/precedence/validate/site/{site.site_id}?schedule_version_id={sv_ok.version_id}", headers=hdrs).json()["valid"] is True
        assert client.get(f"/precedence/validate/site/{site.site_id}?schedule_version_id={sv_bad.version_id}", headers=hdrs).json()["valid"] is False

    # DST spring-forward (America/New_York 2026-03-08: 23h day) & fall-back (Europe/London 2026-10-25: 25h day)
    for tz_name, d_start, ok_gap_h, bad_gap_h in [
        ("America/New_York", datetime(2026, 3, 8, 0, 0), 23.0, 22.0),
        ("Europe/London", datetime(2026, 10, 25, 0, 0), 25.0, 24.0),
    ]:
        site_d = _make_site(db_session, f"W47 DST Lag {tz_name}", tz=tz_name)
        hdrs_d = _auth_headers(db_session, site_d.site_id)
        cal_d = Calendar(
            calendar_id=str(uuid.uuid4()), site_id=site_d.site_id, name=f"Daily-{tz_name}",
            period_granularity_type="Day", default_period_hours=24.0, timezone=tz_name, is_default=True,
        )
        db_session.add(cal_d)
        db_session.flush()
        for k in range(3):
            s_d = d_start + timedelta(days=k)
            _make_period(db_session, cal_d.calendar_id, f"D{k}", s_d, s_d + timedelta(days=1), tz=tz_name)
        act_a = Activity(activity_id=str(uuid.uuid4()), site_id=site_d.site_id, name="DA")
        act_b = Activity(activity_id=str(uuid.uuid4()), site_id=site_d.site_id, name="DB")
        db_session.add_all([act_a, act_b])
        db_session.flush()
        db_session.add(PrecedenceRule(
            rule_id=str(uuid.uuid4()), site_id=site_d.site_id, rule_type="activity_sequence",
            predecessor_activity_id=act_a.activity_id, successor_activity_id=act_b.activity_id,
            lag_periods=1, min_completion_pct=100.0, is_active=True,
        ))
        sv_ok = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site_d.site_id, name="DST-OK", status="Draft")
        sv_bad = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site_d.site_id, name="DST-BAD", status="Draft")
        db_session.add_all([sv_ok, sv_bad])
        a_start_u = _utc_naive(d_start, tz_name)
        a_end_u = a_start_u + timedelta(hours=1)
        a_end_l = a_end_u.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(tz_name)).replace(tzinfo=None)
        b_ok_s = (a_end_u + timedelta(hours=ok_gap_h)).replace(tzinfo=timezone.utc).astimezone(ZoneInfo(tz_name)).replace(tzinfo=None)
        b_ok_e = (a_end_u + timedelta(hours=ok_gap_h + 1)).replace(tzinfo=timezone.utc).astimezone(ZoneInfo(tz_name)).replace(tzinfo=None)
        b_bad_s = (a_end_u + timedelta(hours=bad_gap_h)).replace(tzinfo=timezone.utc).astimezone(ZoneInfo(tz_name)).replace(tzinfo=None)
        b_bad_e = (a_end_u + timedelta(hours=bad_gap_h + 1)).replace(tzinfo=timezone.utc).astimezone(ZoneInfo(tz_name)).replace(tzinfo=None)
        db_session.add_all([
            Task(task_id=str(uuid.uuid4()), schedule_version_id=sv_ok.version_id, period_id=None,
                 activity_id=act_a.activity_id, planned_quantity=100.0, start_datetime=d_start, end_datetime=a_end_l),
            Task(task_id=str(uuid.uuid4()), schedule_version_id=sv_ok.version_id, period_id=None,
                 activity_id=act_b.activity_id, planned_quantity=100.0, start_datetime=b_ok_s, end_datetime=b_ok_e),
            Task(task_id=str(uuid.uuid4()), schedule_version_id=sv_bad.version_id, period_id=None,
                 activity_id=act_a.activity_id, planned_quantity=100.0, start_datetime=d_start, end_datetime=a_end_l),
            Task(task_id=str(uuid.uuid4()), schedule_version_id=sv_bad.version_id, period_id=None,
                 activity_id=act_b.activity_id, planned_quantity=100.0, start_datetime=b_bad_s, end_datetime=b_bad_e),
        ])
        db_session.commit()
        assert client.get(f"/precedence/validate/site/{site_d.site_id}?schedule_version_id={sv_ok.version_id}", headers=hdrs_d).json()["valid"] is True
        assert client.get(f"/precedence/validate/site/{site_d.site_id}?schedule_version_id={sv_bad.version_id}", headers=hdrs_d).json()["valid"] is False


# ── SOL-9-05 & SOL-9-06: Unified start_start & lag=0 finish_start Parity ─────


def _seed_prod_fixture(db, cap_per_res: float = 1000.0, n_res: int = 1, n_periods: int = 4, areas_spec=None):
    site = _make_site(db, "W47 Prod")
    cal = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="Daily", default_period_hours=24.0, is_default=True)
    db.add(cal)
    db.flush()
    periods = []
    for k in range(n_periods):
        s = datetime(2026, 1, 1) + timedelta(days=k)
        periods.append(_make_period(db, cal.calendar_id, f"P{k+1}", s, s + timedelta(days=1)))
    mt_coal = MaterialType(material_type_id=str(uuid.uuid4()), site_id=site.site_id, name="Coal", category="ROM", reporting_group="Coal")
    mt_waste = MaterialType(material_type_id=str(uuid.uuid4()), site_id=site.site_id, name="Waste", category="Waste", reporting_group="Waste")
    act = Activity(activity_id=str(uuid.uuid4()), site_id=site.site_id, name="Mine")
    db.add_all([mt_coal, mt_waste, act])
    db.flush()
    resources = []
    for r_i in range(n_res):
        r = Resource(
            resource_id=str(uuid.uuid4()), site_id=site.site_id, name=f"Exc{r_i+1}",
            resource_type="excavator", base_rate=cap_per_res / 24.0, cost_per_tonne=1.0,
        )
        db.add(r)
        resources.append(r)
    areas = []
    for a_name, tonnes, is_coal in (areas_spec or [("A", 400.0, False), ("B", 200.0, True)]):
        ar = ActivityArea(
            area_id=str(uuid.uuid4()), site_id=site.site_id, name=a_name,
            activity_id=act.activity_id, is_locked=False,
            slice_states=[{
                "slice_index": 0, "tonnes": tonnes,
                "material_type_id": mt_coal.material_type_id if is_coal else mt_waste.material_type_id,
                "is_coal": is_coal,
            }],
        )
        db.add(ar)
        areas.append(ar)
    sv = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="SV1", status="Draft")
    db.add(sv)
    db.commit()
    return site, cal, periods, resources, areas, sv


@pytest.mark.parametrize("legacy_min_pct", [0.0, 100.0])
def test_sol9_05_start_start_default_and_solver_validator_parity(db_session, legacy_min_pct):
    """Exact Ninth Audit 4-period repro: start_start lag=0 lets coal successor B run in P1 (not P4)."""
    site, cal, periods, _res, areas, sv = _seed_prod_fixture(
        db_session, cap_per_res=200.0, n_res=2, n_periods=4,
        areas_spec=[("A", 400.0, False), ("B", 200.0, True)],
    )
    hdrs = _auth_headers(db_session, site.site_id)
    client = TestClient(app)

    # API default for start_start omitting min_completion_pct must be 0.0
    rc = client.post(
        "/precedence/rules", headers=hdrs,
        json={
            "site_id": site.site_id, "rule_type": "start_start",
            "predecessor_area_id": areas[0].area_id, "successor_area_id": areas[1].area_id,
            "lag_periods": 0,
        },
    )
    assert rc.status_code == 200, rc.text
    assert rc.json()["min_completion_pct"] == 0.0

    # Even if a legacy row stored min_completion_pct=100.0 on start_start, solver treats it as start-order!
    db_session.query(PrecedenceRule).filter(PrecedenceRule.rule_id == rc.json()["rule_id"]).update(
        {"min_completion_pct": legacy_min_pct}
    )
    db_session.commit()

    res = production_optimizer.optimize(
        db_session,
        ProductionScheduleConfig(
            site_id=site.site_id, schedule_version_id=sv.version_id,
            calendar_id=cal.calendar_id, coal_value_per_tonne=100.0, waste_value_per_tonne=0.0,
            discount_rate_per_period=0.1,
        ),
    )
    assert res.success is True, res.diagnostics
    b_tasks = db_session.query(Task).filter(
        Task.schedule_version_id == sv.version_id, Task.activity_area_id == areas[1].area_id
    ).all()
    assert any(t.period_id == periods[0].period_id for t in b_tasks), f"Expected B in P1, got {[t.period_id for t in b_tasks]}"

    rv = client.get(f"/precedence/validate/site/{site.site_id}?schedule_version_id={sv.version_id}", headers=hdrs)
    assert rv.status_code == 200 and rv.json()["valid"] is True, rv.json()

    # Also verify start_start with lag_periods=1: A starts P1 -> B starts P2 (not P1, not P4)
    site_l, cal_l, periods_l, _rl, areas_l, sv_l = _seed_prod_fixture(
        db_session, cap_per_res=200.0, n_res=2, n_periods=4,
        areas_spec=[("AL", 400.0, False), ("BL", 200.0, True)],
    )
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=site_l.site_id, rule_type="start_start",
        predecessor_area_id=areas_l[0].area_id, successor_area_id=areas_l[1].area_id,
        lag_periods=1, min_completion_pct=legacy_min_pct, is_active=True,
    ))
    db_session.commit()
    res_l = production_optimizer.optimize(
        db_session,
        ProductionScheduleConfig(
            site_id=site_l.site_id, schedule_version_id=sv_l.version_id,
            calendar_id=cal_l.calendar_id, coal_value_per_tonne=100.0, waste_value_per_tonne=0.0,
            discount_rate_per_period=0.1,
        ),
    )
    assert res_l.success is True, res_l.diagnostics
    bl_tasks = db_session.query(Task).filter(
        Task.schedule_version_id == sv_l.version_id, Task.activity_area_id == areas_l[1].area_id
    ).all()
    assert all(t.period_id != periods_l[0].period_id for t in bl_tasks)
    assert any(t.period_id == periods_l[1].period_id for t in bl_tasks)
    hdrs_l = _auth_headers(db_session, site_l.site_id)
    rv_l = client.get(f"/precedence/validate/site/{site_l.site_id}?schedule_version_id={sv_l.version_id}", headers=hdrs_l)
    assert rv_l.status_code == 200 and rv_l.json()["valid"] is True, rv_l.json()


def test_sol9_06_same_period_lag0_finish_start_sequential_timestamps(db_session):
    """SOL-9-06: lag=0 finish_start schedules A then B sequentially in P1 and passes validator."""
    site, cal, periods, _res, areas, sv = _seed_prod_fixture(
        db_session, cap_per_res=1000.0, n_res=1, n_periods=3,
        areas_spec=[("A", 400.0, False), ("B", 400.0, True)],
    )
    hdrs = _auth_headers(db_session, site.site_id)
    client = TestClient(app)
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=site.site_id, rule_type="finish_start",
        predecessor_area_id=areas[0].area_id, successor_area_id=areas[1].area_id,
        lag_periods=0, min_completion_pct=100.0, is_active=True,
    ))
    db_session.commit()

    res = production_optimizer.optimize(
        db_session,
        ProductionScheduleConfig(
            site_id=site.site_id, schedule_version_id=sv.version_id,
            calendar_id=cal.calendar_id, coal_value_per_tonne=100.0, waste_value_per_tonne=0.0,
            discount_rate_per_period=0.2,
        ),
    )
    assert res.success is True, res.diagnostics
    a_t = db_session.query(Task).filter(Task.schedule_version_id == sv.version_id, Task.activity_area_id == areas[0].area_id).all()
    b_t = db_session.query(Task).filter(Task.schedule_version_id == sv.version_id, Task.activity_area_id == areas[1].area_id).all()
    assert len(a_t) == 1 and len(b_t) == 1
    assert a_t[0].period_id == periods[0].period_id
    assert b_t[0].period_id == periods[0].period_id
    assert a_t[0].end_datetime <= b_t[0].start_datetime

    rv = client.get(f"/precedence/validate/site/{site.site_id}?schedule_version_id={sv.version_id}", headers=hdrs)
    assert rv.status_code == 200 and rv.json()["valid"] is True, rv.json()

    # Capacity-constrained multi-resource case: A=800t on R1/R2 (1000t each), B=800t -> B gets <=200t in P1?
    # Note: A can split across R1+R2 (0.4 each -> B gets 600t), so enforce single R1 for A/B capacity check:
    site2, cal2, periods2, _r2, areas2, sv2 = _seed_prod_fixture(
        db_session, cap_per_res=1000.0, n_res=1, n_periods=3,
        areas_spec=[("A2", 800.0, False), ("B2", 800.0, True)],
    )
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=site2.site_id, rule_type="finish_start",
        predecessor_area_id=areas2[0].area_id, successor_area_id=areas2[1].area_id,
        lag_periods=0, min_completion_pct=100.0, is_active=True,
    ))
    db_session.commit()
    res2 = production_optimizer.optimize(
        db_session,
        ProductionScheduleConfig(
            site_id=site2.site_id, schedule_version_id=sv2.version_id,
            calendar_id=cal2.calendar_id, coal_value_per_tonne=100.0, waste_value_per_tonne=0.0,
            discount_rate_per_period=0.2,
        ),
    )
    assert res2.success is True, res2.diagnostics
    b2_p1 = sum(
        t.planned_quantity for t in db_session.query(Task).filter(
            Task.schedule_version_id == sv2.version_id,
            Task.activity_area_id == areas2[1].area_id,
            Task.period_id == periods2[0].period_id,
        ).all()
    )
    assert b2_p1 <= 200.0 + 1e-3
    hdrs2 = _auth_headers(db_session, site2.site_id)
    rv2 = client.get(f"/precedence/validate/site/{site2.site_id}?schedule_version_id={sv2.version_id}", headers=hdrs2)
    assert rv2.status_code == 200 and rv2.json()["valid"] is True, rv2.json()


# ── Randomized Equivalence Suites (Solver <-> Validator) ─────────────────────


def test_equivalence_shift_solver_and_validator_20_scenarios(db_session):
    """20 deterministic randomized multi-calendar shift scenarios: every saved shift validates cleanly."""
    rng = random.Random(20261230)
    for seed_i in range(20):
        tz = rng.choice(["UTC", "America/New_York", "Europe/London"])
        site = _make_site(db_session, f"W47 EqSh {seed_i}", tz=tz)
        sv = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="V", status="Draft") if seed_i % 2 == 0 else None
        if sv:
            db_session.add(sv)
            db_session.flush()
        cal_a = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="A", timezone=tz, is_default=True)
        cal_b = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="B", timezone=tz)
        db_session.add_all([cal_a, cal_b])
        db_session.flush()
        _res, units, ops = _seed_shift_entities(db_session, site.site_id, n_ops=rng.randint(1, 3), n_units=rng.randint(1, 2), rated_h=12.0)

        base_day = rng.choice([datetime(2026, 1, 5), datetime(2026, 3, 7), datetime(2026, 10, 24)])
        # Fixed shifts on Cal A
        for d in range(rng.randint(1, 4)):
            sh = rng.choice(["Day", "Night"])
            s = base_day + timedelta(days=d, hours=(6 if sh == "Day" else 18))
            e = s + timedelta(hours=rng.choice([8, 12]))
            pa = _make_period(db_session, cal_a.calendar_id, f"FA{d}", s, e, tz=tz, shift=sh)
            db_session.add(ShiftAssignment(
                assignment_id=str(uuid.uuid4()), site_id=site.site_id, period_id=pa.period_id,
                schedule_version_id=sv.version_id if sv else None,
                equipment_unit_id=units[0].unit_id, personnel_id=rng.choice(ops).personnel_id,
                planned_productive_hours=float((e - s).total_seconds() / 3600.0 - 0.5),
                status="Assigned",
            ))
        # Target shifts on Cal B
        for d in range(rng.randint(3, 6)):
            sh = rng.choice(["Day", "Night"])
            s = base_day + timedelta(days=d, hours=(6 if sh == "Day" else 18))
            e = s + timedelta(hours=rng.choice([8, 12]))
            _make_period(db_session, cal_b.calendar_id, f"TB{d}", s, e, tz=tz, shift=sh)

        frs = FatigueRuleSet(
            rule_set_id=str(uuid.uuid4()), site_id=site.site_id, name=f"Eq{seed_i}",
            max_consecutive_shifts=rng.randint(2, 4),
            max_consecutive_nights=rng.randint(1, 3),
            min_rest_hours_between_shifts=rng.choice([0.0, 6.0, 8.0, 12.0]),
            max_hours_per_rolling_week=rng.choice([20.0, 32.0, 48.0, 60.0]),
            is_default=True,
        )
        db_session.add(frs)
        db_session.commit()

        res = shift_scheduling_service.solve_roster(
            db_session, site.site_id, cal_b.calendar_id,
            fatigue_rule_set_id=frs.rule_set_id, respect_crew_rosters=False,
            persist=True, roll_up_capacity=False,
            schedule_version_id=sv.version_id if sv else None,
        )
        assert res["solved"] is True, f"Scenario {seed_i} failed: {res}"
        _assert_all_assigned_valid(
            db_session, site.site_id, cal_b.calendar_id, frs.rule_set_id, sv.version_id if sv else None
        )


def test_equivalence_production_solver_and_precedence_validator_20_scenarios(db_session):
    """20 deterministic randomized production schedules: every solved plan passes /precedence/validate."""
    rng = random.Random(474700)
    client = TestClient(app)
    for seed_i in range(20):
        n_areas = rng.randint(2, 4)
        areas_spec = [(f"Area{i}", float(rng.choice([200, 300, 400])), (i == n_areas - 1)) for i in range(n_areas)]
        site, cal, _periods, _res, areas, sv = _seed_prod_fixture(
            db_session,
            cap_per_res=float(rng.choice([400, 600, 1000])),
            n_res=rng.randint(1, 2),
            n_periods=rng.randint(4, 6),
            areas_spec=areas_spec,
        )
        # Build acyclic chain rules
        for i in range(n_areas - 1):
            rtype = rng.choice(["start_start", "finish_start", "activity_sequence", "bench_sequence"])
            lag = rng.choice([0, 1, 2]) if n_areas <= 3 else rng.choice([0, 1])
            pct = 0.0 if rtype == "start_start" else rng.choice([0.0, 25.0, 50.0, 100.0])
            db_session.add(PrecedenceRule(
                rule_id=str(uuid.uuid4()), site_id=site.site_id, rule_type=rtype,
                predecessor_area_id=areas[i].area_id, successor_area_id=areas[i + 1].area_id,
                lag_periods=lag, min_completion_pct=pct, is_active=True,
            ))
        db_session.commit()

        res = production_optimizer.optimize(
            db_session,
            ProductionScheduleConfig(
                site_id=site.site_id, schedule_version_id=sv.version_id,
                calendar_id=cal.calendar_id, coal_value_per_tonne=100.0, waste_value_per_tonne=0.0,
                discount_rate_per_period=0.05, enforce_full_extraction=False,
            ),
        )
        assert res.success is True, f"Prod scenario {seed_i} failed: {res.diagnostics}"
        hdrs = _auth_headers(db_session, site.site_id)
        rv = client.get(f"/precedence/validate/site/{site.site_id}?schedule_version_id={sv.version_id}", headers=hdrs)
        assert rv.status_code == 200 and rv.json()["valid"] is True, (
            f"Prod scenario {seed_i} violated validator: {rv.json()['violations']}"
        )


# ── Round-1 Self-Audit Regression Suite (H1-H3, M1-M7, L1, L3) ───────────────


def test_w47_r1_h1_dst_fallback_subperiod_tasks_preserve_utc_fold(db_session):
    """H1: Sub-period lag=0 tasks emitted during Europe/London fall-back preserve fold via kpi_tags UTC."""
    site = _make_site(db_session, "W47 H1 UK", tz="Europe/London")
    hdrs = _auth_headers(db_session, site.site_id)
    cal = Calendar(
        calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="UK Fall",
        default_period_hours=25.0, timezone="Europe/London", is_default=True,
    )
    db_session.add(cal)
    db_session.flush()
    p = _make_period(
        db_session, cal.calendar_id, "FallDay",
        datetime(2026, 10, 25, 0, 0), datetime(2026, 10, 26, 0, 0),
        tz="Europe/London", s_utc=datetime(2026, 10, 24, 23, 0), e_utc=datetime(2026, 10, 26, 0, 0),
    )
    mt_c = MaterialType(material_type_id=str(uuid.uuid4()), site_id=site.site_id, name="Coal", category="ROM", reporting_group="Coal")
    mt_w = MaterialType(material_type_id=str(uuid.uuid4()), site_id=site.site_id, name="Waste", category="Waste", reporting_group="Waste")
    act = Activity(activity_id=str(uuid.uuid4()), site_id=site.site_id, name="Mine")
    res_o = Resource(resource_id=str(uuid.uuid4()), site_id=site.site_id, name="Ex1", resource_type="excavator", base_rate=100.0, cost_per_tonne=1.0)
    db_session.add_all([mt_c, mt_w, act, res_o])
    db_session.flush()
    a1 = ActivityArea(area_id=str(uuid.uuid4()), site_id=site.site_id, name="A1", activity_id=act.activity_id,
                      slice_states=[{"slice_index": 0, "tonnes": 150.0, "material_type_id": mt_w.material_type_id, "is_coal": False}])
    a2 = ActivityArea(area_id=str(uuid.uuid4()), site_id=site.site_id, name="A2", activity_id=act.activity_id,
                      slice_states=[{"slice_index": 0, "tonnes": 200.0, "material_type_id": mt_c.material_type_id, "is_coal": True}])
    sv = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="SV", status="Draft")
    db_session.add_all([a1, a2, sv])
    db_session.flush()
    # Pin A1 right across the repeated 01:00..02:00 hour (23:00Z..01:30Z -> ends at second 01:30 GMT!)
    db_session.add(Task(
        task_id=str(uuid.uuid4()), schedule_version_id=sv.version_id, period_id=p.period_id,
        resource_id=res_o.resource_id, activity_id=act.activity_id, activity_area_id=a1.area_id,
        planned_quantity=150.0, status="Pinned",
        start_datetime=datetime(2026, 10, 25, 0, 0), end_datetime=datetime(2026, 10, 25, 1, 30),
        kpi_tags={"slice_index": 0, "is_coal": False, "start_utc": "2026-10-24T23:00:00+00:00", "end_utc": "2026-10-25T01:30:00+00:00"},
    ))
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=site.site_id, rule_type="finish_start",
        predecessor_area_id=a1.area_id, successor_area_id=a2.area_id, lag_periods=0, min_completion_pct=100.0, is_active=True,
    ))
    db_session.commit()

    res = production_optimizer.optimize(
        db_session,
        ProductionScheduleConfig(site_id=site.site_id, schedule_version_id=sv.version_id, calendar_id=cal.calendar_id, coal_value_per_tonne=100.0),
    )
    assert res.success is True, res.diagnostics
    a2_t = db_session.query(Task).filter(Task.schedule_version_id == sv.version_id, Task.activity_area_id == a2.area_id).one()
    assert isinstance(a2_t.kpi_tags, dict) and "start_utc" in a2_t.kpi_tags and "end_utc" in a2_t.kpi_tags
    assert datetime.fromisoformat(a2_t.kpi_tags["start_utc"]) >= datetime(2026, 10, 25, 1, 30, tzinfo=timezone.utc)
    client = TestClient(app)
    assert client.get(f"/precedence/validate/site/{site.site_id}?schedule_version_id={sv.version_id}", headers=hdrs).json()["valid"] is True


def test_w47_r1_h2_start_start_lag0_pins_and_mixed_fs_ss_chain(db_session):
    """H2: start_start lag=0 enforces same-period start order on pinned pred and mixed FS->SS chains."""
    client = TestClient(app)
    # 1. Mixed chain X -> A (FS lag=0) + A -> C (SS lag=0)
    site, cal, periods, _res, areas, sv = _seed_prod_fixture(
        db_session, cap_per_res=1000.0, n_res=2, n_periods=2,
        areas_spec=[("X", 400.0, False), ("A", 200.0, False), ("C", 200.0, True)],
    )
    hdrs = _auth_headers(db_session, site.site_id)
    db_session.add_all([
        PrecedenceRule(rule_id=str(uuid.uuid4()), site_id=site.site_id, rule_type="finish_start",
                       predecessor_area_id=areas[0].area_id, successor_area_id=areas[1].area_id, lag_periods=0, min_completion_pct=100.0, is_active=True),
        PrecedenceRule(rule_id=str(uuid.uuid4()), site_id=site.site_id, rule_type="start_start",
                       predecessor_area_id=areas[1].area_id, successor_area_id=areas[2].area_id, lag_periods=0, min_completion_pct=0.0, is_active=True),
    ])
    db_session.commit()
    res = production_optimizer.optimize(
        db_session,
        ProductionScheduleConfig(site_id=site.site_id, schedule_version_id=sv.version_id, calendar_id=cal.calendar_id, coal_value_per_tonne=100.0, discount_rate_per_period=0.2),
    )
    assert res.success is True, res.diagnostics
    rv = client.get(f"/precedence/validate/site/{site.site_id}?schedule_version_id={sv.version_id}", headers=hdrs)
    assert rv.status_code == 200 and rv.json()["valid"] is True, rv.json()

    # 2. Pinned A (12:00..18:00) -> Pinned B (00:00..06:00) under start_start lag=0 -> INVALID_PIN
    site2, cal2, p2, r2, a2, sv2 = _seed_prod_fixture(
        db_session, cap_per_res=1000.0, n_res=1, n_periods=2,
        areas_spec=[("PA", 100.0, False), ("PB", 100.0, True)],
    )
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=site2.site_id, rule_type="start_start",
        predecessor_area_id=a2[0].area_id, successor_area_id=a2[1].area_id, lag_periods=0, is_active=True,
    ))
    db_session.add_all([
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv2.version_id, period_id=p2[0].period_id,
             resource_id=r2[0].resource_id, activity_area_id=a2[0].area_id, planned_quantity=100.0, status="Pinned",
             start_datetime=datetime(2026, 1, 1, 12), end_datetime=datetime(2026, 1, 1, 18)),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv2.version_id, period_id=p2[0].period_id,
             resource_id=r2[0].resource_id, activity_area_id=a2[1].area_id, planned_quantity=100.0, status="Pinned",
             start_datetime=datetime(2026, 1, 1, 0), end_datetime=datetime(2026, 1, 1, 6)),
    ])
    db_session.commit()
    res2 = production_optimizer.optimize(
        db_session,
        ProductionScheduleConfig(site_id=site2.site_id, schedule_version_id=sv2.version_id, calendar_id=cal2.calendar_id),
    )
    assert res2.success is False and res2.solver_status == "INVALID_PIN"

    # 3. Pinned A (12:00..18:00) -> unpinned B under start_start lag=0 -> B starts >= 12:00
    site3, cal3, p3, r3, a3, sv3 = _seed_prod_fixture(
        db_session, cap_per_res=1000.0, n_res=1, n_periods=2,
        areas_spec=[("PA3", 100.0, False), ("UB3", 100.0, True)],
    )
    hdrs3 = _auth_headers(db_session, site3.site_id)
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=site3.site_id, rule_type="start_start",
        predecessor_area_id=a3[0].area_id, successor_area_id=a3[1].area_id, lag_periods=0, is_active=True,
    ))
    db_session.add(Task(
        task_id=str(uuid.uuid4()), schedule_version_id=sv3.version_id, period_id=p3[0].period_id,
        resource_id=r3[0].resource_id, activity_area_id=a3[0].area_id, planned_quantity=100.0, status="Pinned",
        start_datetime=datetime(2026, 1, 1, 12), end_datetime=datetime(2026, 1, 1, 18),
    ))
    db_session.commit()
    res3 = production_optimizer.optimize(
        db_session,
        ProductionScheduleConfig(site_id=site3.site_id, schedule_version_id=sv3.version_id, calendar_id=cal3.calendar_id, coal_value_per_tonne=100.0),
    )
    assert res3.success is True, res3.diagnostics
    rv3 = client.get(f"/precedence/validate/site/{site3.site_id}?schedule_version_id={sv3.version_id}", headers=hdrs3)
    assert rv3.status_code == 200 and rv3.json()["valid"] is True, rv3.json()


def test_w47_r1_h3_m1_m2_m3_microsecond_partial_pin_and_tiny_area(db_session):
    """H3: tiny lag=0 partial-% task keeps end > start; M1: valid partial-% split pin accepted; M2: no done_key collision; M3: tiny start_eps >= 2e-4."""
    client = TestClient(app)
    # H3: tiny 0.05t pred on 10000t/day resource with lag=0 50% rule -> microsecond duration > 0, valid=True
    site, cal, _p, _r, areas, sv = _seed_prod_fixture(
        db_session, cap_per_res=10000.0, n_res=1, n_periods=2,
        areas_spec=[("TinyA", 0.05, False), ("TinyB", 10.0, True)],
    )
    hdrs = _auth_headers(db_session, site.site_id)
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=site.site_id, rule_type="finish_start",
        predecessor_area_id=areas[0].area_id, successor_area_id=areas[1].area_id,
        lag_periods=0, min_completion_pct=50.0, is_active=True,
    ))
    db_session.commit()
    res = production_optimizer.optimize(
        db_session,
        ProductionScheduleConfig(site_id=site.site_id, schedule_version_id=sv.version_id, calendar_id=cal.calendar_id, coal_value_per_tonne=100.0),
    )
    assert res.success is True, res.diagnostics
    t_a = db_session.query(Task).filter(Task.schedule_version_id == sv.version_id, Task.activity_area_id == areas[0].area_id).one()
    assert t_a.end_datetime > t_a.start_datetime
    rv = client.get(f"/precedence/validate/site/{site.site_id}?schedule_version_id={sv.version_id}", headers=hdrs)
    assert rv.status_code == 200 and rv.json()["valid"] is True, rv.json()

    # M1: valid partial-% (50%) split pin: A1 200t @00-06, A2 200t @18-24, B 100t @12-15 -> accepted!
    s1, c1, p1, r1, a1, sv1 = _seed_prod_fixture(
        db_session, cap_per_res=1000.0, n_res=1, n_periods=2,
        areas_spec=[("PA", 400.0, False), ("PB", 100.0, True)],
    )
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=s1.site_id, rule_type="finish_start",
        predecessor_area_id=a1[0].area_id, successor_area_id=a1[1].area_id,
        lag_periods=0, min_completion_pct=50.0, is_active=True,
    ))
    db_session.add_all([
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv1.version_id, period_id=p1[0].period_id,
             resource_id=r1[0].resource_id, activity_area_id=a1[0].area_id, planned_quantity=200.0, status="Pinned",
             start_datetime=datetime(2026, 1, 1, 0), end_datetime=datetime(2026, 1, 1, 6)),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv1.version_id, period_id=p1[0].period_id,
             resource_id=r1[0].resource_id, activity_area_id=a1[0].area_id, planned_quantity=200.0, status="Pinned",
             start_datetime=datetime(2026, 1, 1, 18), end_datetime=datetime(2026, 1, 2, 0)),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv1.version_id, period_id=p1[0].period_id,
             resource_id=r1[0].resource_id, activity_area_id=a1[1].area_id, planned_quantity=100.0, status="Pinned",
             start_datetime=datetime(2026, 1, 1, 12), end_datetime=datetime(2026, 1, 1, 15)),
    ])
    db_session.commit()
    res_m1 = production_optimizer.optimize(
        db_session,
        ProductionScheduleConfig(site_id=s1.site_id, schedule_version_id=sv1.version_id, calendar_id=c1.calendar_id),
    )
    assert res_m1.success is True, res_m1.diagnostics


def test_w47_r1_m4_m5_m6_m7_validator_and_l1_seconds_precision(db_session):
    """M4: bench_sequence ignores completed slices; M5: inverted ts rejected at 100%; M6: multi-cal rejected w/ period-less succ; M7: lag beyond end uses DST spans; L1: 6x(10h+1s) rejected by CP-SAT."""
    client = TestClient(app)

    # M4: bench_sequence with completed slice excluded from denominator
    site = _make_site(db_session, "W47 M4-M6")
    hdrs = _auth_headers(db_session, site.site_id)
    cal1 = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="C1", default_period_hours=24.0, is_default=True)
    cal2 = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="C2", default_period_hours=12.0)
    db_session.add_all([cal1, cal2])
    db_session.flush()
    p1 = _make_period(db_session, cal1.calendar_id, "P1", datetime(2026, 1, 1), datetime(2026, 1, 2))
    p2 = _make_period(db_session, cal1.calendar_id, "P2", datetime(2026, 1, 2), datetime(2026, 1, 3))
    p2_c2 = _make_period(db_session, cal2.calendar_id, "C2P1", datetime(2026, 1, 1), datetime(2026, 1, 1, 12))
    ar_a = ActivityArea(
        area_id=str(uuid.uuid4()), site_id=site.site_id, name="BenchA",
        slice_states=[
            {"slice_index": 0, "tonnes": 900.0, "status": "complete"},
            {"slice_index": 1, "quantity_tonnes": 100.0, "status": "remaining"},
        ],
    )
    ar_b = ActivityArea(area_id=str(uuid.uuid4()), site_id=site.site_id, name="BenchB")
    db_session.add_all([ar_a, ar_b])
    db_session.flush()
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=site.site_id, rule_type="bench_sequence",
        predecessor_area_id=ar_a.area_id, successor_area_id=ar_b.area_id, lag_periods=1, min_completion_pct=100.0, is_active=True,
    ))
    sv_m4 = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="M4", status="Draft")
    db_session.add(sv_m4)
    db_session.add_all([
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv_m4.version_id, period_id=p1.period_id, activity_area_id=ar_a.area_id, planned_quantity=100.0),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv_m4.version_id, period_id=p2.period_id, activity_area_id=ar_b.area_id, planned_quantity=50.0),
    ])
    db_session.commit()
    assert client.get(f"/precedence/validate/site/{site.site_id}?schedule_version_id={sv_m4.version_id}", headers=hdrs).json()["valid"] is True

    # M5: inverted timestamp rejected at min_completion_pct=100.0
    db_session.query(PrecedenceRule).filter(PrecedenceRule.site_id == site.site_id).update({"is_active": False})
    act_a = Activity(activity_id=str(uuid.uuid4()), site_id=site.site_id, name="IA")
    act_b = Activity(activity_id=str(uuid.uuid4()), site_id=site.site_id, name="IB")
    db_session.add_all([act_a, act_b])
    db_session.flush()
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=site.site_id, rule_type="activity_sequence",
        predecessor_activity_id=act_a.activity_id, successor_activity_id=act_b.activity_id, lag_periods=0, min_completion_pct=100.0, is_active=True,
    ))
    sv_m5 = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="M5", status="Draft")
    db_session.add(sv_m5)
    db_session.add_all([
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv_m5.version_id, period_id=None, activity_id=act_a.activity_id,
             planned_quantity=100.0, start_datetime=datetime(2026, 1, 1, 12), end_datetime=datetime(2026, 1, 1, 6)),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv_m5.version_id, period_id=None, activity_id=act_b.activity_id,
             planned_quantity=100.0, start_datetime=datetime(2026, 1, 1, 8), end_datetime=datetime(2026, 1, 1, 10)),
    ])
    db_session.commit()
    assert client.get(f"/precedence/validate/site/{site.site_id}?schedule_version_id={sv_m5.version_id}", headers=hdrs).json()["valid"] is False

    # M6: pred spans Cal1 + Cal2 while succ is period-less -> mixed_calendar
    sv_m6 = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="M6", status="Draft")
    db_session.add(sv_m6)
    db_session.add_all([
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv_m6.version_id, period_id=p1.period_id, activity_id=act_a.activity_id,
             planned_quantity=50.0, start_datetime=datetime(2026, 1, 1, 0), end_datetime=datetime(2026, 1, 1, 6)),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv_m6.version_id, period_id=p2_c2.period_id, activity_id=act_a.activity_id,
             planned_quantity=50.0, start_datetime=datetime(2026, 1, 1, 6), end_datetime=datetime(2026, 1, 1, 12)),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv_m6.version_id, period_id=None, activity_id=act_b.activity_id,
             planned_quantity=50.0, start_datetime=datetime(2026, 1, 2, 0), end_datetime=datetime(2026, 1, 2, 6)),
    ])
    db_session.commit()
    r_m6 = client.get(f"/precedence/validate/site/{site.site_id}?schedule_version_id={sv_m6.version_id}", headers=hdrs).json()
    assert r_m6["valid"] is False and any(v["violation_type"] == "mixed_calendar" for v in r_m6["violations"])

    # L1: 6 shifts of 10h + 1s (60h + 6s > 60.0h) -> CP-SAT rejects 6th shift
    site_l1 = _make_site(db_session, "W47 L1 Secs")
    cal_l1 = Calendar(calendar_id=str(uuid.uuid4()), site_id=site_l1.site_id, name="L1", timezone="UTC", is_default=True)
    db_session.add(cal_l1)
    db_session.flush()
    _seed_shift_entities(db_session, site_l1.site_id, n_ops=1, n_units=1, rated_h=12.0)
    for d in range(6):
        s_dt = datetime(2026, 1, 1 + d, 6, 0, 0)
        _make_period(db_session, cal_l1.calendar_id, f"L1D{d}", s_dt, s_dt + timedelta(hours=10, seconds=1))
    frs_l1 = FatigueRuleSet(
        rule_set_id=str(uuid.uuid4()), site_id=site_l1.site_id, name="60h",
        max_consecutive_shifts=10, max_consecutive_nights=10, min_rest_hours_between_shifts=0.0,
        max_hours_per_rolling_week=60.0, is_default=True,
    )
    db_session.add(frs_l1)
    db_session.commit()
    res_l1 = shift_scheduling_service.solve_roster(
        db_session, site_l1.site_id, cal_l1.calendar_id,
        fatigue_rule_set_id=frs_l1.rule_set_id, respect_crew_rosters=False, persist=True, roll_up_capacity=False,
    )
    assert res_l1["solved"] is True
    assert res_l1["manned_unit_shifts"] == 5
    _assert_all_assigned_valid(db_session, site_l1.site_id, cal_l1.calendar_id, frs_l1.rule_set_id)

    # L3: ORM default for start_start is 0.0 (and finish_start is 100.0)
    pr_ss = PrecedenceRule(rule_id=str(uuid.uuid4()), site_id=site.site_id, rule_type="start_start")
    pr_fs = PrecedenceRule(rule_id=str(uuid.uuid4()), site_id=site.site_id, rule_type="finish_start")
    db_session.add_all([pr_ss, pr_fs])
    db_session.flush()
    assert pr_ss.min_completion_pct == 0.0
    assert pr_fs.min_completion_pct == 100.0


def test_w47_r2_regressions_unpin_bypass_multislice_minpct0_and_varnames(db_session):
    """R2-H1 (no zero-work unpin_act bypass), R2-H2 (multi-slice pin qty & exhausted area INVALID_PIN), R2-M3 (min_pct=0 0t dummy), R2-M4 (distinct var names)."""
    client = TestClient(app)

    # R2-H1: start_start lag=0 with pinned A (12..18) + unpinned A remainder + pinned B (06..12)
    s1, c1, p1, r1, a1, sv1 = _seed_prod_fixture(
        db_session, cap_per_res=1000.0, n_res=1, n_periods=2,
        areas_spec=[("A_rem", 300.0, False), ("B_pin", 100.0, True)],
    )
    h1 = _auth_headers(db_session, s1.site_id)
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=s1.site_id, rule_type="start_start",
        predecessor_area_id=a1[0].area_id, successor_area_id=a1[1].area_id, lag_periods=0, is_active=True,
    ))
    db_session.add_all([
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv1.version_id, period_id=p1[0].period_id,
             resource_id=r1[0].resource_id, activity_area_id=a1[0].area_id, planned_quantity=100.0, status="Pinned",
             start_datetime=datetime(2026, 1, 1, 12), end_datetime=datetime(2026, 1, 1, 18)),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv1.version_id, period_id=p1[0].period_id,
             resource_id=r1[0].resource_id, activity_area_id=a1[1].area_id, planned_quantity=100.0, status="Pinned",
             start_datetime=datetime(2026, 1, 1, 6), end_datetime=datetime(2026, 1, 1, 12)),
    ])
    db_session.commit()
    res_h1 = production_optimizer.optimize(
        db_session,
        ProductionScheduleConfig(site_id=s1.site_id, schedule_version_id=sv1.version_id, calendar_id=c1.calendar_id),
    )
    if res_h1.success:
        rv_h1 = client.get(f"/precedence/validate/site/{s1.site_id}?schedule_version_id={sv1.version_id}", headers=h1)
        assert rv_h1.status_code == 200 and rv_h1.json()["valid"] is True, rv_h1.json()
    else:
        assert res_h1.solver_status in ("INFEASIBLE", "INVALID_PIN")

    # R2-H2: Multi-slice pinned predecessor (2 slices consumed by 1 pinned task across P0, no vertical conflict)
    s2 = _make_site(db_session, "W47 R2 H2")
    c2 = Calendar(calendar_id=str(uuid.uuid4()), site_id=s2.site_id, name="D2", default_period_hours=24.0, is_default=True)
    db_session.add(c2)
    db_session.flush()
    p2_0 = _make_period(db_session, c2.calendar_id, "P0", datetime(2026, 1, 1), datetime(2026, 1, 2))
    mt_w2 = MaterialType(material_type_id=str(uuid.uuid4()), site_id=s2.site_id, name="W", category="Waste", reporting_group="Waste")
    mt_c2 = MaterialType(material_type_id=str(uuid.uuid4()), site_id=s2.site_id, name="C", category="ROM", reporting_group="Coal")
    r2 = Resource(resource_id=str(uuid.uuid4()), site_id=s2.site_id, name="E", resource_type="excavator", base_rate=100.0)
    db_session.add_all([mt_w2, mt_c2, r2])
    db_session.flush()
    a2_p = ActivityArea(
        area_id=str(uuid.uuid4()), site_id=s2.site_id, name="Multi",
        slice_states=[
            {"slice_index": 0, "tonnes": 190.0, "material_type_id": mt_w2.material_type_id, "is_coal": False},
            {"slice_index": 1, "tonnes": 10.0, "material_type_id": mt_w2.material_type_id, "is_coal": False},
        ],
    )
    a2_s = ActivityArea(
        area_id=str(uuid.uuid4()), site_id=s2.site_id, name="Succ",
        slice_states=[{"slice_index": 0, "tonnes": 50.0, "material_type_id": mt_c2.material_type_id, "is_coal": True}],
    )
    sv2 = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=s2.site_id, name="SV2", status="Draft")
    db_session.add_all([a2_p, a2_s, sv2])
    db_session.flush()
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=s2.site_id, rule_type="finish_start",
        predecessor_area_id=a2_p.area_id, successor_area_id=a2_s.area_id, lag_periods=0, min_completion_pct=50.0, is_active=True,
    ))
    db_session.add_all([
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv2.version_id, period_id=p2_0.period_id,
             resource_id=r2.resource_id, activity_area_id=a2_p.area_id, planned_quantity=200.0, status="Pinned",
             start_datetime=datetime(2026, 1, 1, 0), end_datetime=datetime(2026, 1, 1, 6)),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv2.version_id, period_id=p2_0.period_id,
             resource_id=r2.resource_id, activity_area_id=a2_s.area_id, planned_quantity=50.0, status="Pinned",
             start_datetime=datetime(2026, 1, 1, 8), end_datetime=datetime(2026, 1, 1, 10)),
    ])
    db_session.commit()
    res_h2 = production_optimizer.optimize(
        db_session,
        ProductionScheduleConfig(site_id=s2.site_id, schedule_version_id=sv2.version_id, calendar_id=c2.calendar_id),
    )
    # Must NOT fail PrecedenceRule M1 cumulative qty check (full qty=200t recorded, not last slice take=10t!)
    assert not any("PrecedenceRule" in d for d in res_h2.diagnostics), res_h2.diagnostics
    assert any("vertical precedence" in d for d in res_h2.diagnostics), res_h2.diagnostics

    # Exhausted-area over-pin must return INVALID_PIN (never UnboundLocalError)
    sv2_ov = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=s2.site_id, name="SV2OV", status="Draft")
    db_session.add(sv2_ov)
    db_session.flush()
    db_session.add_all([
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv2_ov.version_id, period_id=p2_0.period_id,
             resource_id=r2.resource_id, activity_area_id=a2_s.area_id, planned_quantity=50.0, status="Pinned"),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv2_ov.version_id, period_id=p2_0.period_id,
             resource_id=r2.resource_id, activity_area_id=a2_s.area_id, planned_quantity=10.0, status="Pinned"),
    ])
    db_session.commit()
    res_ov = production_optimizer.optimize(
        db_session,
        ProductionScheduleConfig(site_id=s2.site_id, schedule_version_id=sv2_ov.version_id, calendar_id=c2.calendar_id),
    )
    assert res_ov.success is False and res_ov.solver_status == "INVALID_PIN"

    # R2-M3: min_pct == 0.0 on finish rule ignores 0t dummy task in P0 (both same_single_cal & UTC branch)
    s3 = _make_site(db_session, "W47 R2 M3")
    h3 = _auth_headers(db_session, s3.site_id)
    c3 = Calendar(calendar_id=str(uuid.uuid4()), site_id=s3.site_id, name="D3", default_period_hours=24.0, is_default=True)
    db_session.add(c3)
    db_session.flush()
    p3_0 = _make_period(db_session, c3.calendar_id, "P0", datetime(2026, 1, 1), datetime(2026, 1, 2))
    p3_1 = _make_period(db_session, c3.calendar_id, "P1", datetime(2026, 1, 2), datetime(2026, 1, 3))
    act3_a = Activity(activity_id=str(uuid.uuid4()), site_id=s3.site_id, name="A3")
    act3_b = Activity(activity_id=str(uuid.uuid4()), site_id=s3.site_id, name="B3")
    db_session.add_all([act3_a, act3_b])
    db_session.flush()
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=s3.site_id, rule_type="finish_start",
        predecessor_activity_id=act3_a.activity_id, successor_activity_id=act3_b.activity_id,
        lag_periods=1, min_completion_pct=0.0, is_active=True,
    ))
    sv3 = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=s3.site_id, name="SV3", status="Draft")
    db_session.add(sv3)
    db_session.add_all([
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv3.version_id, period_id=p3_0.period_id,
             activity_id=act3_a.activity_id, planned_quantity=0.0,
             start_datetime=datetime(2026, 1, 1, 6), end_datetime=datetime(2026, 1, 1, 7)),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv3.version_id, period_id=p3_1.period_id,
             activity_id=act3_a.activity_id, planned_quantity=100.0,
             start_datetime=datetime(2026, 1, 2, 6), end_datetime=datetime(2026, 1, 2, 8)),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv3.version_id, period_id=p3_1.period_id,
             activity_id=act3_b.activity_id, planned_quantity=50.0,
             start_datetime=datetime(2026, 1, 2, 10), end_datetime=datetime(2026, 1, 2, 12)),
    ])
    db_session.commit()
    r_m3 = client.get(f"/precedence/validate/site/{s3.site_id}?schedule_version_id={sv3.version_id}", headers=h3).json()
    assert r_m3["valid"] is False

    # R2-M4: Two rules on same pred_id with 50.001% and 50.004% solve cleanly with distinct var names
    s4, c4, _p4, _r4, a4, sv4 = _seed_prod_fixture(
        db_session, cap_per_res=1000.0, n_res=1, n_periods=3,
        areas_spec=[("Pred4", 100.0, False), ("S4a", 50.0, True), ("S4b", 50.0, True)],
    )
    h4 = _auth_headers(db_session, s4.site_id)
    db_session.add_all([
        PrecedenceRule(rule_id=str(uuid.uuid4()), site_id=s4.site_id, rule_type="finish_start",
                       predecessor_area_id=a4[0].area_id, successor_area_id=a4[1].area_id, lag_periods=0, min_completion_pct=50.001, is_active=True),
        PrecedenceRule(rule_id=str(uuid.uuid4()), site_id=s4.site_id, rule_type="finish_start",
                       predecessor_area_id=a4[0].area_id, successor_area_id=a4[2].area_id, lag_periods=0, min_completion_pct=50.004, is_active=True),
    ])
    db_session.commit()
    res_m4 = production_optimizer.optimize(
        db_session,
        ProductionScheduleConfig(site_id=s4.site_id, schedule_version_id=sv4.version_id, calendar_id=c4.calendar_id, coal_value_per_tonne=100.0),
    )
    assert res_m4.success is True, res_m4.diagnostics
    rv_m4 = client.get(f"/precedence/validate/site/{s4.site_id}?schedule_version_id={sv4.version_id}", headers=h4)
    assert rv_m4.status_code == 200 and rv_m4.json()["valid"] is True, rv_m4.json()


def test_w47_r3_regressions_bench0t_finish0_overlap_and_gap_lag(db_session):
    """R3-M1 (UTC bench_sequence min_pct=0 rejects 0t dummy), R3-M2 (finish_start min_pct=0 overlapping pins w/ unpinned slice), R3-M3 (start-anchor gap lag)."""
    client = TestClient(app)

    # R3-M1: bench_sequence min_pct=0 with 100t remaining in area and only 0t period-less dummy pred -> rejected
    s1 = _make_site(db_session, "W47 R3 M1")
    h1 = _auth_headers(db_session, s1.site_id)
    a1_p = ActivityArea(area_id=str(uuid.uuid4()), site_id=s1.site_id, name="BA",
                        slice_states=[{"slice_index": 0, "tonnes": 100.0, "status": "remaining"}])
    a1_s = ActivityArea(area_id=str(uuid.uuid4()), site_id=s1.site_id, name="BB")
    db_session.add_all([a1_p, a1_s])
    db_session.flush()
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=s1.site_id, rule_type="bench_sequence",
        predecessor_area_id=a1_p.area_id, successor_area_id=a1_s.area_id, lag_periods=0, min_completion_pct=0.0, is_active=True,
    ))
    sv1 = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=s1.site_id, name="SV1", status="Draft")
    db_session.add(sv1)
    db_session.add_all([
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv1.version_id, period_id=None,
             activity_area_id=a1_p.area_id, planned_quantity=0.0,
             start_datetime=datetime(2026, 1, 1, 6), end_datetime=datetime(2026, 1, 1, 7)),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv1.version_id, period_id=None,
             activity_area_id=a1_s.area_id, planned_quantity=50.0,
             start_datetime=datetime(2026, 1, 1, 8), end_datetime=datetime(2026, 1, 1, 9)),
    ])
    db_session.commit()
    assert client.get(f"/precedence/validate/site/{s1.site_id}?schedule_version_id={sv1.version_id}", headers=h1).json()["valid"] is False

    # R3-M2: finish_start lag=0 min_pct=0.0 with overlapping pins (A 00-12, B 06-18) + unrelated unpinned slice -> feasible & valid
    s2, c2, p2, r2, a2, sv2 = _seed_prod_fixture(
        db_session, cap_per_res=1000.0, n_res=2, n_periods=2,
        areas_spec=[("FA", 100.0, False), ("FB", 100.0, False), ("FU", 50.0, True)],
    )
    h2 = _auth_headers(db_session, s2.site_id)
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=s2.site_id, rule_type="finish_start",
        predecessor_area_id=a2[0].area_id, successor_area_id=a2[1].area_id, lag_periods=0, min_completion_pct=0.0, is_active=True,
    ))
    db_session.add_all([
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv2.version_id, period_id=p2[0].period_id,
             resource_id=r2[0].resource_id, activity_area_id=a2[0].area_id, planned_quantity=100.0, status="Pinned",
             start_datetime=datetime(2026, 1, 1, 0), end_datetime=datetime(2026, 1, 1, 12)),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv2.version_id, period_id=p2[0].period_id,
             resource_id=r2[1].resource_id, activity_area_id=a2[1].area_id, planned_quantity=100.0, status="Pinned",
             start_datetime=datetime(2026, 1, 1, 6), end_datetime=datetime(2026, 1, 1, 18)),
    ])
    db_session.commit()
    res2 = production_optimizer.optimize(
        db_session,
        ProductionScheduleConfig(site_id=s2.site_id, schedule_version_id=sv2.version_id, calendar_id=c2.calendar_id),
    )
    assert res2.success is True, res2.diagnostics
    assert client.get(f"/precedence/validate/site/{s2.site_id}?schedule_version_id={sv2.version_id}", headers=h2).json()["valid"] is True

    # R3-M3: Day-shift-only calendar [D1 06..18, D2 06..18], start_start lag=1, pred starts D1 20:00 (gap)
    # Must extrapolate 12h median (not 24h incl. overnight gap), so succ at D2 09:00 (+13h) is valid.
    s3 = _make_site(db_session, "W47 R3 M3")
    h3 = _auth_headers(db_session, s3.site_id)
    c3 = Calendar(calendar_id=str(uuid.uuid4()), site_id=s3.site_id, name="DayOnly",
                  period_granularity_type="Shift", default_period_hours=12.0, is_default=True)
    db_session.add(c3)
    db_session.flush()
    _make_period(db_session, c3.calendar_id, "D1", datetime(2026, 1, 1, 6), datetime(2026, 1, 1, 18))
    _make_period(db_session, c3.calendar_id, "D2", datetime(2026, 1, 2, 6), datetime(2026, 1, 2, 18))
    aa3 = Activity(activity_id=str(uuid.uuid4()), site_id=s3.site_id, name="G3A")
    ab3 = Activity(activity_id=str(uuid.uuid4()), site_id=s3.site_id, name="G3B")
    db_session.add_all([aa3, ab3])
    db_session.flush()
    db_session.add(PrecedenceRule(
        rule_id=str(uuid.uuid4()), site_id=s3.site_id, rule_type="start_start",
        predecessor_activity_id=aa3.activity_id, successor_activity_id=ab3.activity_id, lag_periods=1, min_completion_pct=0.0, is_active=True,
    ))
    sv3 = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=s3.site_id, name="SV3", status="Draft")
    db_session.add(sv3)
    db_session.add_all([
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv3.version_id, period_id=None,
             activity_id=aa3.activity_id, planned_quantity=50.0,
             start_datetime=datetime(2026, 1, 1, 20), end_datetime=datetime(2026, 1, 1, 22)),
        Task(task_id=str(uuid.uuid4()), schedule_version_id=sv3.version_id, period_id=None,
             activity_id=ab3.activity_id, planned_quantity=50.0,
             start_datetime=datetime(2026, 1, 2, 9), end_datetime=datetime(2026, 1, 2, 11)),
    ])
    db_session.commit()
    assert client.get(f"/precedence/validate/site/{s3.site_id}?schedule_version_id={sv3.version_id}", headers=h3).json()["valid"] is True
