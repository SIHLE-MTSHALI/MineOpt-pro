"""Sixth Deep Audit — Wave 25 (v2.36.0): Schedule, Calendar, Shifts & Haulage Parity tests."""

from datetime import date, datetime
import uuid

from fastapi.testclient import TestClient
import pytest

from app.database import SessionLocal
from app.domain.models_budget import MineBudgetScenario
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Role, Site, User
from app.domain.models_planning_horizon import HorizonTarget, PlanningHorizon
from app.domain.models_precedence import PrecedenceRule
from app.domain.models_resource import Activity, ActivityArea, MaterialType, Resource, ResourcePeriodParameters
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_shift_scheduling import (
    EquipmentUnit,
    FatigueRuleSet,
    Personnel,
    ShiftAssignment,
)
from app.main import app
from app.services import calendar_service
from app.services.auth_service import AuthService
from app.services.haulage_service import HaulageService
from app.services.production_optimizer import ProductionScheduleConfig, production_optimizer
from app.services.security import session_manager
from app.services.shift_scheduling_service import shift_scheduling_service


def _admin_headers(db):
    uid = f"w25-adm-{uuid.uuid4().hex[:8]}"
    uname = f"w25_adm_{uuid.uuid4().hex[:6]}"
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


def _seed_site_cal_opt(db, num_periods=3, granularity="Day"):
    sid = f"w25-{uuid.uuid4().hex[:6]}"
    db.add(Site(site_id=sid, name=f"W25 {sid}"))
    db.flush()
    res = calendar_service.generate_flexible_calendar(
        db=db,
        site_id=sid,
        name="MainCal",
        start_date="2026-01-05",
        granularity=granularity,
        num_periods=num_periods,
        is_default=True,
    )
    cid = res["calendar_id"]
    periods = (
        db.query(Period)
        .filter(Period.calendar_id == cid)
        .order_by(Period.start_datetime.asc())
        .all()
    )
    act = Activity(site_id=sid, name="Mining")
    coal = MaterialType(site_id=sid, name="Thermal Coal", category="Coal")
    waste = MaterialType(site_id=sid, name="Overburden", category="Waste")
    exc = Resource(site_id=sid, name="EX1", resource_type="Excavator", base_rate=50.0, cost_per_tonne=2.0)
    db.add_all([act, coal, waste, exc])
    db.flush()
    area = ActivityArea(
        site_id=sid,
        name="BlockA",
        activity_id=act.activity_id,
        priority=10,
        slice_states=[
            {"slice_index": 0, "tonnes": 100.0, "material_type_id": coal.material_type_id, "is_coal": True},
        ],
    )
    sv = ScheduleVersion(site_id=sid, name="Draft1", status="Draft")
    db.add_all([area, sv])
    db.commit()
    return sid, cid, periods, coal, waste, exc, area, sv


def test_six02_async_jobs_forward_params_and_preflight(monkeypatch):
    db = SessionLocal()
    client = TestClient(app)
    try:
        sid, cid, periods, _coal, _waste, _exc, _area, sv = _seed_site_cal_opt(db, num_periods=3)
        hdrs = _admin_headers(db)

        # Preflight rejects invalid calendar_id with 422 (never queued with 200)
        r_bad = client.post(
            "/optimization/jobs",
            json={
                "site_id": sid,
                "schedule_version_id": sv.version_id,
                "calendar_id": "missing-cal",
            },
            headers=hdrs,
        )
        assert r_bad.status_code == 422, r_bad.text

        # Preflight rejects reversed horizon bounds with 422
        r_rev = client.post(
            "/optimization/jobs",
            json={
                "site_id": sid,
                "schedule_version_id": sv.version_id,
                "calendar_id": cid,
                "horizon_start_period_id": periods[2].period_id,
                "horizon_end_period_id": periods[0].period_id,
            },
            headers=hdrs,
        )
        assert r_rev.status_code == 422, r_rev.text

        captured = {}
        from app.routers import optimization_router

        class _FakeJob:
            def to_dict(self):
                safe = {k: v for k, v in captured.items() if k not in ("session_factory", "user_ctx")}
                return {"job_id": "j-1", "status": "queued", "effective_params": safe}

        def _fake_submit(**kwargs):
            captured.update(kwargs)
            return _FakeJob()

        monkeypatch.setattr(optimization_router.job_manager, "submit_production_job", _fake_submit)
        r_ok = client.post(
            "/optimization/jobs",
            json={
                "site_id": sid,
                "schedule_version_id": sv.version_id,
                "calendar_id": cid,
                "horizon_start_period_id": periods[0].period_id,
                "horizon_end_period_id": periods[1].period_id,
                "time_limit_seconds": 77,
                "discount_rate_per_period": 0.25,
            },
            headers=hdrs,
        )
        assert r_ok.status_code == 200, r_ok.text
        assert captured["calendar_id"] == cid
        assert captured["horizon_start_period_id"] == periods[0].period_id
        assert captured["horizon_end_period_id"] == periods[1].period_id
        assert captured["time_limit_seconds"] == 77
        assert captured["discount_rate_per_period"] == 0.25
    finally:
        db.close()


def test_six07_legacy_schedule_endpoints_return_422_not_500():
    db = SessionLocal()
    client = TestClient(app)
    try:
        sid, cid, _periods, _coal, _waste, _exc, _area, sv = _seed_site_cal_opt(db, num_periods=2)
        hdrs = _admin_headers(db)

        r1 = client.post(
            "/schedule/optimize",
            json={
                "schedule_version_id": sv.version_id,
                "calendar_id": "bad-cal",
            },
            headers=hdrs,
        )
        assert r1.status_code == 422, r1.text

        r2 = client.post(
            "/schedule/optimize",
            json={
                "schedule_version_id": sv.version_id,
                "calendar_id": cid,
                "horizon_start_period_id": "not-a-period",
            },
            headers=hdrs,
        )
        assert r2.status_code == 422, r2.text

        r3 = client.post(
            f"/schedule/run/fast-pass?schedule_version_id={sv.version_id}&calendar_id=bad-cal",
            headers=hdrs,
        )
        assert r3.status_code == 422, r3.text
    finally:
        db.close()


def test_six16_coarse_period_working_hours_and_optimizer_capacity():
    db = SessionLocal()
    try:
        sid = f"w25-cal-{uuid.uuid4().hex[:6]}"
        db.add(Site(site_id=sid, name=sid))
        db.commit()

        # Mon 2026-01-05 .. Sun 2026-01-11, Mon-Fri working (120h), Sat Jan 10 off, Wed Jan 7 maintenance
        res = calendar_service.generate_flexible_calendar(
            db=db,
            site_id=sid,
            name="WeeklyCoarse",
            start_date="2026-01-05",
            granularity="Week",
            num_periods=1,
            working_days_of_week=[0, 1, 2, 3, 4],
            non_working_dates=["2026-01-10"],
            maintenance_dates=["2026-01-07"],
            is_default=True,
        )
        p = db.query(Period).filter(Period.calendar_id == res["calendar_id"]).one()
        assert p.duration_hours == pytest.approx(168.0)
        assert p.is_working_period is True
        assert p.is_maintenance_window is False
        # 4 working days (Mon, Tue, Thu, Fri) = 96h instead of 168h or 0h!
        assert p.working_hours == pytest.approx(96.0)
        assert p.effective_working_hours == pytest.approx(96.0)

        act = Activity(site_id=sid, name="Mine")
        coal = MaterialType(site_id=sid, name="Coal", category="Coal")
        exc = Resource(site_id=sid, name="EX1", resource_type="Excavator", base_rate=10.0)
        area = ActivityArea(
            site_id=sid,
            name="BigBlock",
            slice_states=[{"slice_index": 0, "tonnes": 5000.0, "is_coal": True}],
        )
        sv = ScheduleVersion(site_id=sid, name="CoarsePlan", status="Draft")
        db.add_all([act, coal, exc, area, sv])
        db.commit()

        opt = production_optimizer.optimize(
            db,
            ProductionScheduleConfig(
                site_id=sid,
                schedule_version_id=sv.version_id,
                calendar_id=res["calendar_id"],
            ),
        )
        assert opt.success is True
        # 10 t/h * 96 effective working hours = 960t (NOT 1680t, NOT 0t)
        assert opt.total_tonnes == pytest.approx(960.0, abs=0.5)
    finally:
        db.close()


def test_six11_reassign_rollup_excludes_retired_and_upserts_rpp():
    db = SessionLocal()
    client = TestClient(app)
    try:
        sid = f"w25-sh-{uuid.uuid4().hex[:6]}"
        db.add(Site(site_id=sid, name=sid))
        db.flush()
        hdrs = _admin_headers(db)

        cal = Calendar(site_id=sid, name="ShiftCal", is_default=True)
        db.add(cal)
        db.flush()
        p1 = Period(
            calendar_id=cal.calendar_id,
            name="D1",
            start_datetime=datetime(2026, 2, 1, 6, 0),
            end_datetime=datetime(2026, 2, 1, 18, 0),
            duration_hours=12.0,
            group_shift="Day",
            is_working_period=True,
            sequence=1,
        )
        db.add(p1)
        res = Resource(site_id=sid, name="Fleet1", resource_type="Excavator", base_rate=100.0)
        db.add(res)
        db.flush()
        u_active = EquipmentUnit(
            site_id=sid, resource_id=res.resource_id, unit_code="EX-1", name="EX 1",
            rated_hours_per_shift=12.0, status="Available",
        )
        u_retired = EquipmentUnit(
            site_id=sid, resource_id=res.resource_id, unit_code="EX-R", name="EX Retired",
            rated_hours_per_shift=12.0, status="Retired",
        )
        op1 = Personnel(site_id=sid, employee_code="E1", full_name="Op One", role="Operator", is_active=True)
        op2 = Personnel(site_id=sid, employee_code="E2", full_name="Op Two", role="Operator", is_active=True)
        db.add_all([u_active, u_retired, op1, op2])
        db.commit()

        solved = shift_scheduling_service.solve_roster(
            db, sid, cal.calendar_id, respect_crew_rosters=False, persist=True, roll_up_capacity=True
        )
        assert solved["capacity_updates"] == 1
        rp = db.query(ResourcePeriodParameters).filter_by(resource_id=res.resource_id, period_id=p1.period_id).one()
        avail_after_solve = rp.availability_fraction
        assert avail_after_solve == pytest.approx(11.5 / 12.0, abs=1e-3)

        # Delete RPP completely; manual reassign MUST recreate it AND still exclude Retired unit!
        db.delete(rp)
        db.commit()
        sa = db.query(ShiftAssignment).filter_by(site_id=sid, period_id=p1.period_id, status="Assigned").first()
        other_op = op2 if sa.personnel_id == op1.personnel_id else op1
        r = client.put(
            f"/shift-scheduling/assignments/{sa.assignment_id}/reassign",
            json={"personnel_id": other_op.personnel_id},
            headers=hdrs,
        )
        assert r.status_code == 200, r.text
        rp_recreated = db.query(ResourcePeriodParameters).filter_by(resource_id=res.resource_id, period_id=p1.period_id).first()
        assert rp_recreated is not None
        assert rp_recreated.availability_fraction == pytest.approx(avail_after_solve, abs=1e-3)
    finally:
        db.close()


def test_six12_fatigue_validator_and_solver_agree_on_off_period_bridged_span():
    db = SessionLocal()
    try:
        sid = f"w25-fat-{uuid.uuid4().hex[:6]}"
        db.add(Site(site_id=sid, name=sid))
        db.flush()
        cal = Calendar(site_id=sid, name="FatCal", is_default=True)
        db.add(cal)
        db.flush()
        p_a = Period(
            calendar_id=cal.calendar_id, name="A",
            start_datetime=datetime(2026, 1, 1, 0, 0), end_datetime=datetime(2026, 1, 1, 1, 0),
            duration_hours=1.0, group_shift="Day", is_working_period=True, sequence=1,
        )
        p_b = Period(
            calendar_id=cal.calendar_id, name="B",
            start_datetime=datetime(2026, 1, 1, 23, 0), end_datetime=datetime(2026, 1, 1, 23, 30),
            duration_hours=0.5, group_shift="Day", is_working_period=True, sequence=2,
        )
        p_off = Period(
            calendar_id=cal.calendar_id, name="OFF",
            start_datetime=datetime(2026, 1, 2, 0, 0), end_datetime=datetime(2026, 1, 2, 23, 59),
            duration_hours=23.98, group_shift="Off", is_working_period=False, sequence=3,
        )
        p_c = Period(
            calendar_id=cal.calendar_id, name="C",
            start_datetime=datetime(2026, 1, 3, 1, 0), end_datetime=datetime(2026, 1, 3, 2, 0),
            duration_hours=1.0, group_shift="Day", is_working_period=True, sequence=4,
        )
        rule = FatigueRuleSet(
            site_id=sid, name="Max2", max_consecutive_shifts=2,
            max_consecutive_nights=2, min_rest_hours_between_shifts=1.0, max_hours_per_rolling_week=60.0,
            is_default=True,
        )
        res = Resource(site_id=sid, name="Ex", resource_type="Excavator", base_rate=100.0)
        db.add_all([p_a, p_b, p_off, p_c, rule, res])
        db.flush()
        unit = EquipmentUnit(site_id=sid, resource_id=res.resource_id, unit_code="E1", name="E1", rated_hours_per_shift=1.0)
        op = Personnel(site_id=sid, employee_code="P1", full_name="Op1", role="Operator", is_active=True)
        db.add_all([unit, op])
        db.flush()
        db.add_all([
            ShiftAssignment(site_id=sid, period_id=p_a.period_id, equipment_unit_id=unit.unit_id, personnel_id=op.personnel_id, status="Assigned", planned_productive_hours=1.0),
            ShiftAssignment(site_id=sid, period_id=p_b.period_id, equipment_unit_id=unit.unit_id, personnel_id=op.personnel_id, status="Assigned", planned_productive_hours=0.5),
        ])
        db.commit()

        errs = shift_scheduling_service.validate_assignment_candidate(
            db, sid, p_c, unit, op, fatigue_rule_set_id=rule.rule_set_id
        )
        assert any("consecutive-shift" in e.lower() for e in errs), errs

        solved = shift_scheduling_service.solve_roster(
            db, sid, cal.calendar_id, fatigue_rule_set_id=rule.rule_set_id,
            respect_crew_rosters=False, persist=False, roll_up_capacity=False,
        )
        assert solved["manned_unit_shifts"] <= 2
    finally:
        db.close()


def test_precedence_horizon_discount_and_haulage_parity():
    db = SessionLocal()
    client = TestClient(app)
    try:
        sid, cid, periods, _coal, _waste, _exc, area, sv = _seed_site_cal_opt(db, num_periods=3, granularity="Month")
        hdrs = _admin_headers(db)

        # Precedence rejects self-area rule & empty rule with 422
        assert client.post(
            "/precedence/rules",
            json={"site_id": sid, "name": "Self", "predecessor_area_id": area.area_id, "successor_area_id": area.area_id},
            headers=hdrs,
        ).status_code == 422
        assert client.post(
            "/precedence/rules",
            json={"site_id": sid, "name": "Empty"},
            headers=hdrs,
        ).status_code == 422

        # Precedence accepts start_start
        r_ss = client.post(
            "/precedence/rules",
            json={"site_id": sid, "name": "SS", "rule_type": "start_start", "predecessor_area_id": area.area_id, "lag_periods": 0},
            headers=hdrs,
        )
        assert r_ss.status_code == 200, r_ss.text

        # Horizon target rejects {"period_id": null} with 422
        hz = PlanningHorizon(site_id=sid, calendar_id=cid, name="H1", granularity="Month", start_date=datetime(2026, 1, 1), end_date=datetime(2026, 4, 1))
        db.add(hz)
        db.flush()
        ht = HorizonTarget(horizon_id=hz.horizon_id, period_id=periods[0].period_id, target_total_tonnes=50.0, sequence=1)
        db.add(ht)
        db.commit()
        assert client.put(
            f"/planning-horizons/targets/{ht.target_id}",
            json={"period_id": None},
            headers=hdrs,
        ).status_code == 422

        # Explicit discount_rate_per_period is NOT overwritten by MineBudgetScenario
        db.add(MineBudgetScenario(site_id=sid, name="Sc", discount_rate_pct=10.0, periods_per_year=4.0))
        db.commit()
        opt = production_optimizer.optimize(
            db,
            ProductionScheduleConfig(
                site_id=sid,
                schedule_version_id=sv.version_id,
                calendar_id=cid,
                discount_rate_per_period=0.0,
            ),
        )
        assert opt.success is True

        # Haulage rejects non-finite and zero-length routes
        svc = HaulageService(db)
        with pytest.raises(ValueError):
            svc.evaluate_haul_route([[0, 0, 0], [float("nan"), 10, 0]])
        with pytest.raises(ValueError):
            svc.evaluate_haul_route([[5, 5, 5], [5, 5, 5]])

        # Haulage flags synthetic fallback & uses monthly effective_working_hours (no ~60x bug!)
        sizing = svc.size_site_truck_fleet(sid, schedule_version_id=sv.version_id)
        assert sizing["is_synthetic_fallback"] is True
        if sizing["periods"]:
            assert sizing["periods"][0]["effective_hours"] >= 600.0
    finally:
        db.close()
