"""Fifth Deep Audit Wave 17 (v2.29.0) tests: H-08, SOL-F02..F05, SOL-MINOR."""

from __future__ import annotations

from datetime import datetime, timezone
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.exc import IntegrityError

from app.database import SessionLocal
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Role, Site, User
from app.domain.models_planning_horizon import HorizonTarget, PlanningHorizon
from app.domain.models_resource import ActivityArea, MaterialType, Resource, ResourcePeriodParameters
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_shift_scheduling import (
    EquipmentUnit,
    FatigueRuleSet,
    LeaveAndMaintenanceWindow,
    Personnel,
    RosterTemplate,
    ShiftAssignment,
)
from app.main import app
from app.services import calendar_service
from app.services.auth_service import AuthService
from app.services.production_optimizer import ProductionScheduleConfig, production_optimizer
from app.services.security import session_manager
from app.services.shift_scheduling_service import ShiftSchedulingService


def _admin_headers(db) -> dict[str, str]:
    uid = f"w17-adm-{uuid.uuid4().hex[:8]}"
    uname = f"w17_adm_{uuid.uuid4().hex[:6]}"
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


def _setup_prod_site(db, num_slices: int = 2, num_periods: int = 4):
    sid = f"w17-prod-{uuid.uuid4().hex[:6]}"
    db.add(Site(site_id=sid, name=f"Site {sid}"))
    db.flush()
    coal = MaterialType(site_id=sid, name="Coal", category="Coal", default_density=1.4)
    db.add(coal)
    db.flush()
    cal = calendar_service.generate_flexible_calendar(
        db, site_id=sid, name="C4", start_date="2026-01-01", granularity="Day", num_periods=num_periods, is_default=True
    )
    periods = (
        db.query(Period)
        .filter(Period.calendar_id == cal["calendar_id"])
        .order_by(Period.start_datetime.asc())
        .all()
    )
    res = Resource(site_id=sid, name="Shovel1", resource_type="Excavator", base_rate=100.0, base_rate_units="t/h")
    db.add(res)
    db.flush()
    slices = [
        {"slice_index": i, "material_type_id": coal.material_type_id, "tonnes": 100.0, "is_coal": True}
        for i in range(num_slices)
    ]
    area = ActivityArea(site_id=sid, name="StripA", slice_states=slices)
    db.add(area)
    sv = ScheduleVersion(version_id=f"sv-{uuid.uuid4().hex[:6]}", site_id=sid, name="Draft", status="Draft")
    db.add(sv)
    db.commit()
    return sid, cal["calendar_id"], periods, coal, res, area, sv


def test_h08_fully_pinned_top_slice_blocks_lower_slice_before_completion():
    db = SessionLocal()
    try:
        sid, cid, periods, coal, res, area, sv = _setup_prod_site(db, num_slices=2, num_periods=4)
        # Fully pin slice 0 (100t) at period index 2 (P2)
        db.add(
            Task(
                task_id=f"pin0-{uuid.uuid4().hex[:6]}",
                schedule_version_id=sv.version_id,
                period_id=periods[2].period_id,
                activity_area_id=area.area_id,
                resource_id=res.resource_id,
                material_type_id=coal.material_type_id,
                planned_quantity=100.0,
                status="Pinned",
                kpi_tags={"is_coal": True, "slice_index": 0},
            )
        )
        db.commit()

        result = production_optimizer.optimize(
            db,
            ProductionScheduleConfig(
                site_id=sid,
                schedule_version_id=sv.version_id,
                calendar_id=cid,
                enforce_full_extraction=True,
            ),
        )
        assert result.success is True, result.diagnostics
        p_idx_map = {p.period_id: idx for idx, p in enumerate(periods)}
        tasks = db.query(Task).filter(Task.schedule_version_id == sv.version_id).all()
        s1_tasks = [t for t in tasks if (t.kpi_tags or {}).get("slice_index") == 1]
        assert s1_tasks, "Expected slice 1 to be scheduled"
        for t in s1_tasks:
            assert p_idx_map[t.period_id] > 2, f"Slice 1 mined at P{p_idx_map[t.period_id]} before pinned Slice 0@P2!"
    finally:
        db.close()


def test_h08_fully_pinned_middle_slice_blocks_bottom_slice():
    db = SessionLocal()
    try:
        sid, cid, periods, coal, res, area, sv = _setup_prod_site(db, num_slices=3, num_periods=5)
        # Pin slice 1 (middle) completely at P2; slice 0 must finish <= P1, slice 2 must start >= P3!
        db.add(
            Task(
                task_id=f"pin1-{uuid.uuid4().hex[:6]}",
                schedule_version_id=sv.version_id,
                period_id=periods[2].period_id,
                activity_area_id=area.area_id,
                resource_id=res.resource_id,
                material_type_id=coal.material_type_id,
                planned_quantity=100.0,
                status="Pinned",
                kpi_tags={"is_coal": True, "slice_index": 1},
            )
        )
        db.commit()

        result = production_optimizer.optimize(
            db,
            ProductionScheduleConfig(
                site_id=sid,
                schedule_version_id=sv.version_id,
                calendar_id=cid,
                enforce_full_extraction=True,
            ),
        )
        assert result.success is True, result.diagnostics
        p_idx_map = {p.period_id: idx for idx, p in enumerate(periods)}
        tasks = db.query(Task).filter(Task.schedule_version_id == sv.version_id).all()
        s0_tasks = [t for t in tasks if (t.kpi_tags or {}).get("slice_index") == 0]
        s2_tasks = [t for t in tasks if (t.kpi_tags or {}).get("slice_index") == 2]
        assert s0_tasks, "Expected slice 0 to be scheduled"
        assert s2_tasks, "Expected slice 2 to be scheduled"
        assert all(p_idx_map[t.period_id] < 2 for t in s0_tasks)
        assert all(p_idx_map[t.period_id] > 2 for t in s2_tasks)
    finally:
        db.close()


def test_sol_f04_duplicate_same_horizon_target_blocked_by_db_and_api():
    db = SessionLocal()
    client = TestClient(app)
    try:
        sid, cid, periods, _coal, _res, _area, _sv = _setup_prod_site(db, num_slices=1, num_periods=2)
        hdrs = _admin_headers(db)
        hz = PlanningHorizon(
            site_id=sid,
            calendar_id=cid,
            name="HZ1",
            granularity="Day",
            start_date=datetime(2026, 1, 1),
            end_date=datetime(2026, 1, 3),
        )
        db.add(hz)
        db.flush()
        t1 = HorizonTarget(horizon_id=hz.horizon_id, period_id=periods[0].period_id, target_total_tonnes=100.0, sequence=1)
        t2 = HorizonTarget(horizon_id=hz.horizon_id, period_id=periods[1].period_id, target_total_tonnes=200.0, sequence=2)
        db.add_all([t1, t2])
        db.commit()

        # API rejects moving t2 onto t1's period_id with 409
        r_dup = client.put(
            f"/planning-horizons/targets/{t2.target_id}",
            json={"period_id": periods[0].period_id},
            headers=hdrs,
        )
        assert r_dup.status_code == 409, r_dup.text
        assert "DUPLICATE_HORIZON_TARGET" in r_dup.text

        # DB UniqueConstraint also rejects direct duplicate insert
        db.add(HorizonTarget(horizon_id=hz.horizon_id, period_id=periods[0].period_id, target_total_tonnes=999.0))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
    finally:
        db.close()


def test_sol_f02_f03_f05_persisted_fatigue_cal_day_cap_and_hybrid_rollup():
    db = SessionLocal()
    client = TestClient(app)
    try:
        sid = f"w17-sh-{uuid.uuid4().hex[:6]}"
        db.add(Site(site_id=sid, name=f"Site {sid}"))
        db.flush()
        hdrs = _admin_headers(db)

        cal = Calendar(site_id=sid, name="HybridSh", is_default=True)
        db.add(cal)
        db.flush()
        # Irregular starts: Day d0 06-18, Night d1 20-08 (gap=26h!), Night d2 20-08 (gap=12h!) + 1-month tail (672h)
        p_d0 = Period(
            calendar_id=cal.calendar_id, name="D0",
            start_datetime=datetime(2026, 1, 1, 6, 0), end_datetime=datetime(2026, 1, 1, 18, 0),
            duration_hours=12.0, group_shift="Day", is_working_period=True, sequence=1,
        )
        p_n1 = Period(
            calendar_id=cal.calendar_id, name="N1",
            start_datetime=datetime(2026, 1, 2, 20, 0), end_datetime=datetime(2026, 1, 3, 8, 0),
            duration_hours=12.0, group_shift="Night", is_working_period=True, sequence=2,
        )
        p_n2 = Period(
            calendar_id=cal.calendar_id, name="N2",
            start_datetime=datetime(2026, 1, 3, 20, 0), end_datetime=datetime(2026, 1, 4, 8, 0),
            duration_hours=12.0, group_shift="Night", is_working_period=True, sequence=3,
        )
        p_mon = Period(
            calendar_id=cal.calendar_id, name="MonthTail",
            start_datetime=datetime(2026, 2, 1, 0, 0), end_datetime=datetime(2026, 3, 1, 0, 0),
            duration_hours=672.0, group_shift="Month", is_working_period=True, sequence=4,
        )
        db.add_all([p_d0, p_n1, p_n2, p_mon])
        db.flush()

        res = Resource(site_id=sid, name="Ex1", resource_type="Excavator", base_rate=100.0, base_rate_units="t/h")
        db.add(res)
        db.flush()
        # Existing MonthTail RPP availability MUST NOT be overwritten to 0.0 by shift solve (SOL-F05)!
        db.add(
            ResourcePeriodParameters(
                resource_id=res.resource_id, period_id=p_mon.period_id,
                availability_fraction=0.85, utilisation_fraction=1.0, efficiency_fraction=1.0, rate_factor=1.0,
                notes="Preset month availability",
            )
        )
        unit = EquipmentUnit(
            site_id=sid, resource_id=res.resource_id, unit_code="EX-1", name="EX-1",
            status="Active", rated_hours_per_shift=12.0, min_operators_required=1,
        )
        op1 = Personnel(site_id=sid, employee_code="E1", full_name="Op One", role="Operator", is_active=True)
        op2 = Personnel(site_id=sid, employee_code="E2", full_name="Op Two", role="Operator", is_active=True)
        rs_def = FatigueRuleSet(
            site_id=sid, name="Default4", max_consecutive_shifts=4, max_consecutive_nights=4,
            min_rest_hours_between_shifts=12.0, max_hours_per_rolling_week=60.0, is_default=True,
        )
        rs_strict = FatigueRuleSet(
            site_id=sid, name="Strict2", max_consecutive_shifts=2, max_consecutive_nights=2,
            min_rest_hours_between_shifts=12.0, max_hours_per_rolling_week=60.0, is_default=False,
        )
        db.add_all([unit, op1, op2, rs_def, rs_strict])
        db.commit()

        svc = ShiftSchedulingService()
        solved = svc.solve_roster(
            db, site_id=sid, calendar_id=cal.calendar_id,
            fatigue_rule_set_id=rs_strict.rule_set_id, respect_crew_rosters=False, persist=True, roll_up_capacity=True,
        )
        assert solved["status"] in ("OPTIMAL", "FEASIBLE")

        # SOL-F05: MonthTail RPP preserved at 0.85!
        mon_rp = (
            db.query(ResourcePeriodParameters)
            .filter(ResourcePeriodParameters.resource_id == res.resource_id, ResourcePeriodParameters.period_id == p_mon.period_id)
            .one()
        )
        assert mon_rp.availability_fraction == pytest.approx(0.85, abs=1e-4)

        # SOL-F02: fatigue_rule_set_id persisted on solved assignments!
        assigns = (
            db.query(ShiftAssignment)
            .filter(ShiftAssignment.site_id == sid, ShiftAssignment.status == "Assigned")
            .all()
        )
        assert assigns and all(a.fatigue_rule_set_id == rs_strict.rule_set_id for a in assigns)

        # SOL-F03: Force op1 onto D0 and N1, then verify N2 is rejected by calendar-day cap (3 consecutive days > max 2)!
        db.query(ShiftAssignment).filter(ShiftAssignment.site_id == sid).delete(synchronize_session=False)
        a0 = ShiftAssignment(
            site_id=sid, period_id=p_d0.period_id, equipment_unit_id=unit.unit_id,
            personnel_id=op1.personnel_id, fatigue_rule_set_id=rs_strict.rule_set_id,
            planned_productive_hours=11.5, status="Assigned",
        )
        a1 = ShiftAssignment(
            site_id=sid, period_id=p_n1.period_id, equipment_unit_id=unit.unit_id,
            personnel_id=op1.personnel_id, fatigue_rule_set_id=rs_strict.rule_set_id,
            planned_productive_hours=11.5, status="Assigned",
        )
        a2 = ShiftAssignment(
            site_id=sid, period_id=p_n2.period_id, equipment_unit_id=unit.unit_id,
            personnel_id=op2.personnel_id, fatigue_rule_set_id=rs_strict.rule_set_id,
            planned_productive_hours=11.5, status="Assigned",
        )
        db.add_all([a0, a1, a2])
        db.commit()

        r_bad = client.put(
            f"/shift-scheduling/assignments/{a2.assignment_id}/reassign",
            json={"personnel_id": op1.personnel_id},
            headers=hdrs,
        )
        assert r_bad.status_code == 409, r_bad.text
        assert "consecutive" in r_bad.text.lower()

        # SOL-MINOR: is_window_overlapping handles timezone-aware window vs naive period without TypeError
        aware_win = LeaveAndMaintenanceWindow(
            site_id=sid, target_type="personnel", target_id=op1.personnel_id,
            start_datetime=datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc),
            end_datetime=datetime(2026, 1, 1, 14, 0, tzinfo=timezone.utc),
        )
        assert svc.is_window_overlapping(aware_win, p_d0) is True

        # SOL-MINOR: NO_PERIODS returns solved=False
        empty_cal = Calendar(site_id=sid, name="EmptySh")
        db.add(empty_cal)
        db.commit()
        empty_res = svc.solve_roster(db, site_id=sid, calendar_id=empty_cal.calendar_id)
        assert empty_res["solved"] is False
    finally:
        db.close()
