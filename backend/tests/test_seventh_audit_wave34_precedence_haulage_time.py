"""Wave 34 (v2.45.0) — Precedence Overhaul, Haulage Parity & Canonical Time/TZ Contract."""

from datetime import datetime, timedelta, timezone
import uuid

from fastapi.testclient import TestClient
import pytest

from app.database import SessionLocal
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Role, Site, User, UserSiteAccess
from app.domain.models_reconciliation import ActualProductionRecord
from app.domain.models_resource import Activity, ActivityArea, MaterialType, Resource
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_shift_scheduling import LeaveAndMaintenanceWindow
from app.main import app
from app.services.auth_service import AuthService
from app.services.budget_service import BudgetService
from app.services.haulage_service import HaulageService
from app.services.reconciliation_service import ReconciliationService
from app.services.security import session_manager
from app.services.shift_scheduling_service import ShiftSchedulingService
from app.services.time_contract import (
    elapsed_hours_between,
    resolve_site_timezone,
    to_site_local_naive,
)


def _auth_headers(db, site_id: str, role_name: str = "planner"):
    uid = f"w34-{uuid.uuid4().hex[:6]}"
    uname = f"w34_{uuid.uuid4().hex[:6]}"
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


def _seed_site(db, tz: str = "UTC"):
    sfx = uuid.uuid4().hex[:6]
    s1 = Site(site_id=f"w34-s1-{sfx}", name="W34 Mine 1", time_zone=tz)
    s2 = Site(site_id=f"w34-s2-{sfx}", name="W34 Mine 2", time_zone="UTC")
    db.add_all([s1, s2])
    db.flush()

    cal = Calendar(site_id=s1.site_id, name="W34 Qtrs", timezone=tz, is_default=True)
    db.add(cal)
    db.flush()
    p1 = Period(
        calendar_id=cal.calendar_id,
        name="2026-Q1",
        start_datetime=datetime(2026, 1, 1, 0, 0),
        end_datetime=datetime(2026, 4, 1, 0, 0),
        duration_hours=2160.0,
        working_hours=1800.0,
        is_working_period=True,
    )
    p2 = Period(
        calendar_id=cal.calendar_id,
        name="2026-Q2",
        start_datetime=datetime(2026, 4, 1, 0, 0),
        end_datetime=datetime(2026, 7, 1, 0, 0),
        duration_hours=2184.0,
        working_hours=1800.0,
        is_working_period=True,
    )
    p3 = Period(
        calendar_id=cal.calendar_id,
        name="2026-Q3",
        start_datetime=datetime(2026, 7, 1, 0, 0),
        end_datetime=datetime(2026, 10, 1, 0, 0),
        duration_hours=2208.0,
        working_hours=1800.0,
        is_working_period=True,
    )
    cal2 = Calendar(site_id=s2.site_id, name="S2 Cal", timezone="UTC", is_default=True)
    db.add_all([p1, p2, p3, cal2])
    db.flush()

    a1 = ActivityArea(site_id=s1.site_id, name="Blk-A", bench_level="B100", elevation_rl=100.0)
    a2 = ActivityArea(site_id=s1.site_id, name="Blk-B", bench_level="B90", elevation_rl=90.0)
    a3 = ActivityArea(site_id=s1.site_id, name="Blk-C", bench_level="B80", elevation_rl=80.0)
    act_drill = Activity(site_id=s1.site_id, name="Drill")
    act_mine = Activity(site_id=s1.site_id, name="Mine")
    mt = MaterialType(site_id=s1.site_id, name="Thermal Coal", category="Coal")
    res = Resource(site_id=s1.site_id, name="EX-1", resource_type="Excavator", base_rate=500.0)
    sv1 = ScheduleVersion(site_id=s1.site_id, name="V1", status="Draft")
    sv2 = ScheduleVersion(site_id=s2.site_id, name="S2V", status="Draft")
    db.add_all([a1, a2, a3, act_drill, act_mine, mt, res, sv1, sv2])
    db.commit()
    return {
        "s1": s1.site_id,
        "s2": s2.site_id,
        "cal": cal.calendar_id,
        "cal2": cal2.calendar_id,
        "p1": p1.period_id,
        "p2": p2.period_id,
        "p3": p3.period_id,
        "a1": a1.area_id,
        "a2": a2.area_id,
        "a3": a3.area_id,
        "drill": act_drill.activity_id,
        "mine": act_mine.activity_id,
        "mt": mt.material_type_id,
        "res": res.resource_id,
        "sv1": sv1.version_id,
        "sv2": sv2.version_id,
    }


def test_precedence_cross_area_and_matching_lag_missing_and_cycles():
    with SessionLocal() as db:
        ids = _seed_site(db)
        h = _auth_headers(db, ids["s1"], "planner")
        # Blk-A Mine in Q2 (1000t), Blk-B Mine in Q1 (500t), Blk-A Drill in Q1 (100t)
        db.add_all([
            Task(
                schedule_version_id=ids["sv1"],
                activity_area_id=ids["a1"],
                activity_id=ids["mine"],
                period_id=ids["p2"],
                resource_id=ids["res"],
                material_type_id=ids["mt"],
                planned_quantity=1000.0,
                start_datetime=datetime(2026, 4, 1),
                end_datetime=datetime(2026, 5, 1),
            ),
            Task(
                schedule_version_id=ids["sv1"],
                activity_area_id=ids["a2"],
                activity_id=ids["mine"],
                period_id=ids["p1"],
                resource_id=ids["res"],
                material_type_id=ids["mt"],
                planned_quantity=500.0,
                start_datetime=datetime(2026, 1, 15),
                end_datetime=datetime(2026, 2, 15),
            ),
            Task(
                schedule_version_id=ids["sv1"],
                activity_area_id=ids["a1"],
                activity_id=ids["drill"],
                period_id=ids["p1"],
                resource_id=ids["res"],
                material_type_id=ids["mt"],
                planned_quantity=100.0,
                start_datetime=datetime(2026, 1, 1),
                end_datetime=datetime(2026, 1, 10),
            ),
        ])
        db.commit()

    client = TestClient(app)

    # 1. Cross-area rule A(Mine) -> B(Mine): B starts in Q1 before A completes in Q2 -> VIOLATION!
    r1 = client.post(
        "/precedence/rules",
        json={
            "site_id": ids["s1"],
            "rule_type": "bench_sequence",
            "predecessor_area_id": ids["a1"],
            "predecessor_activity_id": ids["mine"],
            "successor_area_id": ids["a2"],
            "successor_activity_id": ids["mine"],
        },
        headers=h,
    )
    assert r1.status_code == 200, r1.text
    rv = client.get(f"/precedence/validate/site/{ids['s1']}?schedule_version_id={ids['sv1']}", headers=h)
    assert rv.status_code == 200, rv.text
    body = rv.json()
    assert body["valid"] is False
    assert any(v["violation_type"] == "precedence_violation" for v in body["violations"])

    # Verify AND semantics: Drill in Blk-A (Q1) did NOT satisfy Mine in Blk-A (Q2)!
    # Cross-site explicit schedule_version_id blocked by tenant middleware (403); unknown version -> 404
    assert client.get(f"/precedence/validate/site/{ids['s1']}?schedule_version_id={ids['sv2']}", headers=h).status_code in (403, 404)
    assert client.get(f"/precedence/validate/site/{ids['s1']}?schedule_version_id=nonexistent-sv", headers=h).status_code == 404

    # 2. Multi-hop cycle rejection: A(Mine) -> B(Mine) already exists; add B -> C, then C -> A must 422
    r2 = client.post(
        "/precedence/rules",
        json={
            "site_id": ids["s1"],
            "rule_type": "bench_sequence",
            "predecessor_area_id": ids["a2"],
            "predecessor_activity_id": ids["mine"],
            "successor_area_id": ids["a3"],
            "successor_activity_id": ids["mine"],
        },
        headers=h,
    )
    assert r2.status_code == 200, r2.text
    r3 = client.post(
        "/precedence/rules",
        json={
            "site_id": ids["s1"],
            "rule_type": "bench_sequence",
            "predecessor_area_id": ids["a3"],
            "predecessor_activity_id": ids["mine"],
            "successor_area_id": ids["a1"],
            "successor_activity_id": ids["mine"],
        },
        headers=h,
    )
    assert r3.status_code == 422, r3.text

    # 3. Missing predecessor rule: Blk-C(Drill) -> Blk-B(Mine) (no Blk-C Drill task) -> missing_predecessor
    r4 = client.post(
        "/precedence/rules",
        json={
            "site_id": ids["s1"],
            "rule_type": "start_start",
            "predecessor_area_id": ids["a3"],
            "predecessor_activity_id": ids["drill"],
            "successor_area_id": ids["a2"],
            "successor_activity_id": ids["mine"],
            "lag_periods": 1,
        },
        headers=h,
    )
    assert r4.status_code == 200, r4.text
    rv2 = client.get(f"/precedence/validate/site/{ids['s1']}", headers=h)
    assert any(v["violation_type"] == "missing_predecessor" for v in rv2.json()["violations"])


def test_haulage_off_period_zero_capacity_and_strict_site_checks():
    with SessionLocal() as db:
        ids = _seed_site(db)
        off_p = Period(
            calendar_id=ids["cal"],
            name="Maint-Shutdown",
            start_datetime=datetime(2026, 10, 1, 0, 0),
            end_datetime=datetime(2026, 10, 11, 0, 0),
            duration_hours=240.0,
            working_hours=0.0,
            is_working_period=False,
            is_maintenance_window=True,
        )
        half_p = Period(
            calendar_id=ids["cal"],
            name="Half-Shift",
            start_datetime=datetime(2026, 10, 11, 0, 0),
            end_datetime=datetime(2026, 10, 11, 5, 45),
            duration_hours=5.75,
            working_hours=5.75,
            is_working_period=True,
        )
        db.add_all([off_p, half_p])
        db.flush()
        db.add_all([
            Task(
                schedule_version_id=ids["sv1"],
                activity_area_id=ids["a1"],
                period_id=off_p.period_id,
                resource_id=ids["res"],
                material_type_id=ids["mt"],
                planned_quantity=1000.0,
            ),
            Task(
                schedule_version_id=ids["sv1"],
                activity_area_id=ids["a1"],
                period_id=half_p.period_id,
                resource_id=ids["res"],
                material_type_id=ids["mt"],
                planned_quantity=500.0,
            ),
        ])
        db.commit()

        hs = HaulageService(db)
        res = hs.size_site_truck_fleet(
            site_id=ids["s1"],
            schedule_version_id=ids["sv1"],
            calendar_id=ids["cal"],
            shift_hours=11.5,
        )
        assert res["feasible"] is False
        assert off_p.period_id in res["infeasible_periods"]
        by_pid = {r["period_id"]: r for r in res["periods"]}
        assert by_pid[off_p.period_id]["effective_hours"] == 0.0
        assert by_pid[off_p.period_id]["capacity_tonnes_per_truck"] == 0.0
        assert by_pid[off_p.period_id]["infeasible"] is True
        assert by_pid[off_p.period_id]["exact_trucks"] is None

        # Half-shift (5.75h / 11.5h = 0.5 shifts) must NOT be floored at 1.0 shift
        assert by_pid[half_p.period_id]["capacity_tonnes_per_truck"] == pytest.approx(
            res["tonnes_per_truck_shift"] * 0.5, abs=0.5
        )

        # Cross-site calendar_id and schedule_version_id must raise ValueError (never silently fall back)
        with pytest.raises(ValueError):
            hs.size_site_truck_fleet(site_id=ids["s1"], schedule_version_id=ids["sv1"], calendar_id=ids["cal2"])
        with pytest.raises(ValueError):
            hs.size_site_truck_fleet(site_id=ids["s1"], schedule_version_id=ids["sv2"])
        with pytest.raises(ValueError):
            hs.size_site_truck_fleet(site_id=ids["s1"], shift_hours=float("nan"))

        h = _auth_headers(db, ids["s1"], "planner")

    # FleetSizingRequest accepts calendar_id via API and rejects cross-site calendar_id with 422
    client = TestClient(app)
    r_ok = client.post(
        "/haulage/fleet-sizing",
        json={"site_id": ids["s1"], "schedule_version_id": ids["sv1"], "calendar_id": ids["cal"]},
        headers=h,
    )
    assert r_ok.status_code == 200 and r_ok.json()["feasible"] is False
    r_bad = client.post(
        "/haulage/fleet-sizing",
        json={"site_id": ids["s1"], "schedule_version_id": ids["sv1"], "calendar_id": ids["cal2"]},
        headers=h,
    )
    assert r_bad.status_code in (403, 422)


def test_fin_7_01_site_local_timezone_contract_and_dst_shift_alignment():
    # Africa/Johannesburg (UTC+2): 2026-04-01T00:00+02:00 is Q2 (NOT Q1 2026-03-31T22:00 UTC)
    assert to_site_local_naive("2026-04-01T00:00:00+02:00", "Africa/Johannesburg") == datetime(2026, 4, 1, 0, 0)
    assert to_site_local_naive("2026-03-31T22:00:00Z", "Africa/Johannesburg") == datetime(2026, 4, 1, 0, 0)

    # DST spring-forward in America/New_York (2026-03-08 02:00 jumps to 03:00): 01:00 -> 04:00 is 2.0h, NOT 3.0h!
    assert elapsed_hours_between(
        datetime(2026, 3, 8, 1, 0),
        datetime(2026, 3, 8, 4, 0),
        "America/New_York",
    ) == pytest.approx(2.0)

    # _align_dt converts aware UTC offset to target local timezone (never strips offset blindly!)
    aligned = ShiftSchedulingService._align_dt(
        datetime(2026, 3, 31, 22, 0, tzinfo=timezone.utc),
        datetime(2026, 4, 1, 0, 0),
        tz_name="Africa/Johannesburg",
    )
    assert aligned == datetime(2026, 4, 1, 0, 0) and aligned.tzinfo is None

    # Overlap check with aware UTC window against local SAST shift
    win = LeaveAndMaintenanceWindow(
        start_datetime=datetime(2026, 3, 31, 22, 0, tzinfo=timezone.utc),  # 2026-04-01 00:00 SAST
        end_datetime=datetime(2026, 4, 1, 2, 0, tzinfo=timezone.utc),     # 2026-04-01 04:00 SAST
    )
    per_q1 = Period(start_datetime=datetime(2026, 1, 1, 0, 0), end_datetime=datetime(2026, 4, 1, 0, 0))
    per_q2 = Period(start_datetime=datetime(2026, 4, 1, 0, 0), end_datetime=datetime(2026, 7, 1, 0, 0))
    assert ShiftSchedulingService.is_window_overlapping(win, per_q1, tz_name="Africa/Johannesburg") is False
    assert ShiftSchedulingService.is_window_overlapping(win, per_q2, tz_name="Africa/Johannesburg") is True

    with SessionLocal() as db:
        ids = _seed_site(db, tz="Africa/Johannesburg")
        assert resolve_site_timezone(db, ids["s1"]) == "Africa/Johannesburg"

        # Add minimal Q1 & Q2 tasks so BudgetService buckets period_id=None actuals against Q1/Q2
        db.add_all([
            Task(
                schedule_version_id=ids["sv1"],
                activity_area_id=ids["a1"],
                period_id=ids["p1"],
                resource_id=ids["res"],
                material_type_id=ids["mt"],
                planned_quantity=1000.0,
            ),
            Task(
                schedule_version_id=ids["sv1"],
                activity_area_id=ids["a1"],
                period_id=ids["p2"],
                resource_id=ids["res"],
                material_type_id=ids["mt"],
                planned_quantity=1000.0,
            ),
        ])
        db.commit()

        # Import CSV actuals in Africa/Johannesburg: 77t at 2026-04-01T00:00+02:00 (Q2) + 703t on 2026-04-15 (Q2)
        csv_data = (
            "source_type,record_date,tonnes\n"
            "weighbridge,2026-04-01T00:00:00+02:00,77\n"
            "weighbridge,2026-04-15T10:00:00+02:00,703\n"
        )
        ReconciliationService(db).import_actuals_csv(ids["s1"], csv_data.encode("utf-8"))

        # Stored record_date must be site-local naive 2026-04-01 00:00 (NOT 2026-03-31 22:00!)
        recs = db.query(ActualProductionRecord).filter(ActualProductionRecord.site_id == ids["s1"]).all()
        assert any(r.actual_tonnes == 77.0 and r.record_date == datetime(2026, 4, 1, 0, 0) for r in recs)

        # Reconciliation Q1 window MUST have 0 actuals; Q2 window MUST have 780t!
        kpi_q1 = ReconciliationService(db).compute_kpis(
            ids["s1"],
            schedule_version_id=ids["sv1"],
            start_date=datetime(2026, 1, 1, 0, 0),
            end_date=datetime(2026, 4, 1, 0, 0),
        )
        kpi_q2 = ReconciliationService(db).compute_kpis(
            ids["s1"],
            schedule_version_id=ids["sv1"],
            start_date=datetime(2026, 4, 1, 0, 0),
            end_date=datetime(2026, 7, 1, 0, 0),
        )
        assert kpi_q1["weighbridge_tonnes"] == 0.0, kpi_q1
        assert kpi_q2["weighbridge_tonnes"] == pytest.approx(780.0), kpi_q2

        # BudgetService period bucketing must match: Q1=0, Q2=780
        _src, _ver, bud_periods, _meta = BudgetService(db)._gather_period_volumes(
            site_id=ids["s1"],
            schedule_version_id=ids["sv1"],
            actuals_source_type="weighbridge",
            calendar_id=ids["cal"],
        )
        p_actuals = {p["period_name"]: p["actual_tonnes"] for p in bud_periods}
        assert p_actuals.get("2026-Q1", 0.0) == 0.0, p_actuals
        assert p_actuals.get("2026-Q2", 0.0) == pytest.approx(780.0), p_actuals

        # Calendar router defaults omitted timezone to Site.time_zone (NOT "UTC")
        h = _auth_headers(db, ids["s1"], "planner")

    client = TestClient(app)
    rc = client.post(
        "/calendar/calendars",
        json={"site_id": ids["s1"], "name": "Defaulted TZ Cal"},
        headers=h,
    )
    assert rc.status_code == 200, rc.text
    assert rc.json()["timezone"] == "Africa/Johannesburg"


def test_wave34_round1_regressions_wildcard_cycles_tz_and_haulage_guards():
    from app.domain.models_precedence import PrecedenceRule
    from app.routers.precedence_router import _detect_precedence_cycles

    # Wildcard-subsumption cycle matrix (C-2r):
    # 1. Orthogonal area-only + activity-only rules MUST be ACYCLIC!
    assert _detect_precedence_cycles([
        PrecedenceRule(rule_id="o1", site_id="s", rule_type="bench_sequence", predecessor_area_id="A", successor_area_id="B"),
        PrecedenceRule(rule_id="o2", site_id="s", rule_type="activity_sequence", predecessor_activity_id="Drill", successor_activity_id="Blast"),
    ]) == []
    # 2. A/* -> B/* and B/Mine -> A/Mine MUST detect cycle
    cyc = _detect_precedence_cycles([
        PrecedenceRule(rule_id="r1", site_id="s", rule_type="bench_sequence", predecessor_area_id="A", successor_area_id="B"),
        PrecedenceRule(rule_id="r2", site_id="s", rule_type="bench_sequence", predecessor_area_id="B", predecessor_activity_id="Mine", successor_area_id="A", successor_activity_id="Mine"),
    ])
    assert cyc and cyc[0]["violation_type"] == "cycle"
    # 3. */Drill -> */Blast and A/Blast -> A/Drill MUST detect cycle
    assert _detect_precedence_cycles([
        PrecedenceRule(rule_id="d1", site_id="s", rule_type="activity_sequence", predecessor_activity_id="Drill", successor_activity_id="Blast"),
        PrecedenceRule(rule_id="d2", site_id="s", rule_type="activity_sequence", predecessor_area_id="A", predecessor_activity_id="Blast", successor_area_id="A", successor_activity_id="Drill"),
    ])
    # 4. A/* -> B/* and B/* -> A/* (no activities) MUST detect cycle
    assert _detect_precedence_cycles([
        PrecedenceRule(rule_id="a1", site_id="s", rule_type="bench_sequence", predecessor_area_id="A", successor_area_id="B"),
        PrecedenceRule(rule_id="a2", site_id="s", rule_type="bench_sequence", predecessor_area_id="B", successor_area_id="A"),
    ])
    # 5. A/Drill -> B/* and B/Blast -> A/Drill MUST detect cycle
    assert _detect_precedence_cycles([
        PrecedenceRule(rule_id="m1", site_id="s", rule_type="custom", predecessor_area_id="A", predecessor_activity_id="Drill", successor_area_id="B"),
        PrecedenceRule(rule_id="m2", site_id="s", rule_type="custom", predecessor_area_id="B", predecessor_activity_id="Blast", successor_area_id="A", successor_activity_id="Drill"),
    ])

    with SessionLocal() as db:
        ids = _seed_site(db, tz="Africa/Johannesburg")
        # Cross-site calendar_id in resolve_site_timezone MUST raise ValueError
        with pytest.raises(ValueError):
            resolve_site_timezone(db, ids["s1"], calendar_id=ids["cal2"])

        # Malformed CSV date rejected (NOT silently replaced with now)
        with pytest.raises(ValueError, match="INVALID_RECORD_DATE"):
            ReconciliationService(db).import_actuals_csv(
                ids["s1"],
                b"source_type,record_date,tonnes\nweighbridge,2026-13-45,100\n",
            )

        # evaluate_haul_route rejects bool & negative fixed times
        hs = HaulageService(db)
        with pytest.raises(ValueError):
            hs.evaluate_haul_route([[0, 0, 0], [100, 0, 0]], fixed_load_min=-1.0)
        with pytest.raises(ValueError):
            hs.evaluate_haul_route([[0, 0, 0], [True, 0, 0]])

        # Zero-hour / infeasible period charges haul_cost=0.0 (unmet_haul_cost separately) & peak_trucks=None
        off_p = Period(
            calendar_id=ids["cal"],
            name="Zero-Hr",
            start_datetime=datetime(2026, 10, 1, 0, 0),
            end_datetime=datetime(2026, 10, 2, 0, 0),
            duration_hours=24.0,
            working_hours=0.0,
            is_working_period=False,
        )
        db.add(off_p)
        db.flush()
        db.add(Task(
            schedule_version_id=ids["sv1"],
            activity_area_id=ids["a1"],
            period_id=off_p.period_id,
            resource_id=ids["res"],
            material_type_id=ids["mt"],
            planned_quantity=1000.0,
        ))
        # Also test unassigned period_id=None task flags feasible=False
        db.add(Task(
            schedule_version_id=ids["sv1"],
            activity_area_id=ids["a1"],
            period_id=None,
            resource_id=ids["res"],
            material_type_id=ids["mt"],
            planned_quantity=250.0,
        ))
        db.commit()
        hr = hs.size_site_truck_fleet(site_id=ids["s1"], schedule_version_id=ids["sv1"], calendar_id=ids["cal"])
        assert hr["feasible"] is False
        assert hr["peak_trucks_required"] is None
        assert hr["total_haulage_cost"] == 0.0
        assert hr["unmet_haul_cost"] > 0.0
        assert hr["unassigned_period_tonnes"] == pytest.approx(250.0)

        h = _auth_headers(db, ids["s1"], "planner")

    # Calendar router whitespace timezone falls back to Site.time_zone on POST, rejects blank on PUT
    client = TestClient(app)
    rc_ws = client.post(
        "/calendar/calendars",
        json={"site_id": ids["s1"], "name": "WS Cal", "timezone": "   "},
        headers=h,
    )
    assert rc_ws.status_code == 200, rc_ws.text
    assert rc_ws.json()["timezone"] == "Africa/Johannesburg"
    cal_ws_id = rc_ws.json()["calendar_id"]
    rp_blank = client.put(f"/calendar/{cal_ws_id}", json={"timezone": "   "}, headers=h)
    assert rp_blank.status_code == 400, rp_blank.text

    # Precedence rule creation rejects cross-site area_id
    r_xs = client.post(
        "/precedence/rules",
        json={"site_id": ids["s1"], "rule_type": "bench_sequence", "predecessor_area_id": "foreign-area", "successor_area_id": ids["a1"]},
        headers=h,
    )
    assert r_xs.status_code in (403, 404), r_xs.text
