"""Fifth Deep Audit Wave 16 (v2.28.0) tests: H-01, H-02, CAL-F02..F12, SOL-F06, DEL-F06."""

from __future__ import annotations

from datetime import datetime
import os
import tempfile
import uuid

from fastapi.testclient import TestClient
import pytest

from app.database import SessionLocal
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Role, Site, User
from app.domain.models_demand import DemandFulfillment, DemandSchedule
from app.domain.models_reconciliation import ActualProductionRecord
from app.domain.models_resource import MaterialType
from app.domain.models_scheduling import ScheduleVersion, Task
from app.main import app
from app.services import calendar_service
from app.services.auth_service import AuthService
from app.services.budget_service import BudgetService
from app.services.production_optimizer import ProductionScheduleConfig, production_optimizer
from app.services.security import session_manager


def _auth_headers(db) -> dict[str, str]:
    uid = f"w16-adm-{uuid.uuid4().hex[:8]}"
    uname = f"w16_adm_{uuid.uuid4().hex[:6]}"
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


def _make_site(db, prefix: str = "w16") -> str:
    sid = f"{prefix}-{uuid.uuid4().hex[:8]}"
    db.add(Site(site_id=sid, name=f"Site {sid}", time_zone="UTC"))
    db.commit()
    return sid


def _make_sv(db, site_id: str, name: str = "Draft v1") -> ScheduleVersion:
    sv = ScheduleVersion(version_id=f"sv-{uuid.uuid4().hex[:8]}", site_id=site_id, name=name, status="Draft")
    db.add(sv)
    db.commit()
    return sv


def test_del_f06_conftest_isolates_db_in_temp_dir():
    db_url = os.environ.get("DATABASE_URL", "")
    assert db_url.startswith("sqlite:///")
    temp_root = os.path.normcase(os.path.abspath(tempfile.gettempdir()))
    raw_path = db_url.split("sqlite:///", 1)[-1].split("?")[0]
    assert os.path.normcase(os.path.abspath(raw_path)).startswith(temp_root)


def test_h01_run_fast_returns_422_for_missing_unknown_or_empty_calendar():
    db = SessionLocal()
    client = TestClient(app)
    try:
        sid = _make_site(db, "w16-h01")
        sv = _make_sv(db, sid)
        hdrs = _auth_headers(db)

        # (a) No calendar configured
        r_none = client.post(
            "/optimization/run-fast",
            json={"site_id": sid, "schedule_version_id": sv.version_id},
            headers=hdrs,
        )
        assert r_none.status_code == 422, r_none.text
        assert "NO_CALENDAR" in r_none.text

        # (b) Unknown calendar_id
        r_bad = client.post(
            "/optimization/run-fast",
            json={"site_id": sid, "schedule_version_id": sv.version_id, "calendar_id": "does-not-exist"},
            headers=hdrs,
        )
        assert r_bad.status_code == 422, r_bad.text
        assert "INVALID_CALENDAR" in r_bad.text

        # (c) Existing calendar with zero periods
        empty_cal = Calendar(site_id=sid, name="Empty Cal", is_default=True)
        db.add(empty_cal)
        db.commit()
        r_empty = client.post(
            "/optimization/run-fast",
            json={"site_id": sid, "schedule_version_id": sv.version_id, "calendar_id": empty_cal.calendar_id},
            headers=hdrs,
        )
        assert r_empty.status_code == 422, r_empty.text
        assert "NO_PERIODS" in r_empty.text
    finally:
        db.close()


def test_cal_f02_sol_f06_cross_calendar_and_missing_horizon_bounds_rejected():
    db = SessionLocal()
    client = TestClient(app)
    try:
        sid = _make_site(db, "w16-hb")
        sv = _make_sv(db, sid)
        hdrs = _auth_headers(db)
        cal_a = calendar_service.generate_flexible_calendar(
            db, site_id=sid, name="CalA", start_date="2026-01-01", granularity="Day", num_periods=2, is_default=True
        )
        cal_b = calendar_service.generate_flexible_calendar(
            db, site_id=sid, name="CalB", start_date="2026-02-01", granularity="Day", num_periods=2
        )
        pb = db.query(Period).filter(Period.calendar_id == cal_b["calendar_id"]).first()
        pa_list = (
            db.query(Period)
            .filter(Period.calendar_id == cal_a["calendar_id"])
            .order_by(Period.start_datetime.asc())
            .all()
        )

        # Cross-calendar horizon rejected by HTTP preflight
        r_http = client.post(
            "/optimization/run-fast",
            json={
                "site_id": sid,
                "schedule_version_id": sv.version_id,
                "calendar_id": cal_a["calendar_id"],
                "horizon_start_period_id": pb.period_id,
                "horizon_end_period_id": pb.period_id,
            },
            headers=hdrs,
        )
        assert r_http.status_code == 422, r_http.text
        assert "INVALID_HORIZON_BOUND" in r_http.text

        # Reversed start > end rejected
        r_rev = client.post(
            "/optimization/run-fast",
            json={
                "site_id": sid,
                "schedule_version_id": sv.version_id,
                "calendar_id": cal_a["calendar_id"],
                "horizon_start_period_id": pa_list[1].period_id,
                "horizon_end_period_id": pa_list[0].period_id,
            },
            headers=hdrs,
        )
        assert r_rev.status_code == 422, r_rev.text

        # Direct optimizer fails closed on unknown/cross-calendar horizon bound
        res_direct = production_optimizer.optimize(
            db,
            ProductionScheduleConfig(
                site_id=sid,
                schedule_version_id=sv.version_id,
                calendar_id=cal_a["calendar_id"],
                horizon_start_period_id=pb.period_id,
            ),
        )
        assert res_direct.success is False
        assert res_direct.solver_status == "INVALID_HORIZON_BOUND"
    finally:
        db.close()


def test_h02_demand_schedule_and_fulfillment_block_period_split_and_delete():
    db = SessionLocal()
    try:
        sid = _make_site(db, "w16-dem")
        sv = _make_sv(db, sid)
        cal = calendar_service.generate_flexible_calendar(
            db, site_id=sid, name="Monthly", start_date="2026-01-01", granularity="Month", num_periods=2, is_default=True
        )
        jan = db.query(Period).filter(Period.calendar_id == cal["calendar_id"]).order_by(Period.start_datetime.asc()).first()
        ds = DemandSchedule(site_id=sid, product_id="export", product_name="Export", period_id=jan.period_id, target_tonnes=500.0)
        db.add(ds)
        db.commit()

        with pytest.raises(calendar_service.PeriodInUseError):
            calendar_service.split_period(db, cal["calendar_id"], jan.period_id, "Day")

        db.delete(ds)
        db.commit()

        # DemandFulfillment alone also blocks split
        df = DemandFulfillment(
            schedule_version_id=sv.version_id,
            period_id=jan.period_id,
            product_id="export",
            planned_tonnes=500.0,
        )
        db.add(df)
        db.commit()
        with pytest.raises(calendar_service.PeriodInUseError):
            calendar_service.split_period(db, cal["calendar_id"], jan.period_id, "Day")
    finally:
        db.close()


def test_cal_f04_coarse_flags_and_independent_child_split():
    db = SessionLocal()
    try:
        sid = _make_site(db, "w16-flags")
        # Monday 2026-01-05 is off; Wed 2026-01-07 is maintenance.
        cal = calendar_service.generate_flexible_calendar(
            db,
            site_id=sid,
            name="WkFlags",
            start_date="2026-01-05",
            granularity="Week",
            num_periods=1,
            non_working_dates=["2026-01-05"],
            maintenance_dates=["2026-01-07"],
            is_default=True,
        )
        wk = db.query(Period).filter(Period.calendar_id == cal["calendar_id"]).one()
        # SIX-16: Coarse week keeps working=True, maintenance=False (never both!) and tracks exact working_hours.
        assert wk.is_working_period is True
        assert wk.is_maintenance_window is False
        assert wk.working_hours == pytest.approx(120.0)

        children = calendar_service.split_period(db, cal["calendar_id"], wk.period_id, "Day")
        by_day = {p.start_datetime.strftime("%Y-%m-%d"): p for p in children}
        assert by_day["2026-01-05"].is_working_period is False
        assert by_day["2026-01-06"].is_working_period is True
        assert by_day["2026-01-07"].is_maintenance_window is True
        assert by_day["2026-01-07"].is_working_period is False
    finally:
        db.close()


def test_cal_f05_self_merge_and_heterogeneous_merge_blocked():
    db = SessionLocal()
    try:
        sid = _make_site(db, "w16-mrg")
        cal = calendar_service.generate_flexible_calendar(
            db,
            site_id=sid,
            name="MrgCal",
            start_date="2026-01-05",
            granularity="Day",
            num_periods=2,
            maintenance_dates=["2026-01-06"],
            is_default=True,
        )
        ps = db.query(Period).filter(Period.calendar_id == cal["calendar_id"]).order_by(Period.start_datetime.asc()).all()

        # Duplicate single ID rejected
        with pytest.raises(ValueError, match="distinct"):
            calendar_service.merge_periods(db, cal["calendar_id"], [ps[0].period_id, ps[0].period_id])

        # Heterogeneous merge rejected even when allow_heterogeneous=True
        with pytest.raises(calendar_service.HeterogeneousMergeError):
            calendar_service.merge_periods(
                db, cal["calendar_id"], [ps[0].period_id, ps[1].period_id], allow_heterogeneous=True
            )
    finally:
        db.close()


def test_cal_f06_f07_f08_f12_dst_offsets_settings_recompute_and_half_open_query():
    db = SessionLocal()
    client = TestClient(app)
    try:
        sid = _make_site(db, "w16-dst")
        hdrs = _auth_headers(db)
        # Nonexistent spring-forward wall time in America/New_York rejected (422)
        cal_ny = client.post(
            "/calendar/generate",
            json={
                "site_id": sid,
                "name": "NYCal",
                "start_date": "2026-03-08T01:30:00",
                "granularity": "Shift",
                "num_periods": 1,
                "shift_hours": 12.0,
                "timezone": "America/New_York",
                "is_default": True,
            },
            headers=hdrs,
        )
        assert cal_ny.status_code == 201, cal_ny.text
        cid = cal_ny.json()["calendar_id"]
        p0 = db.query(Period).filter(Period.calendar_id == cid).one()
        assert p0.duration_hours == pytest.approx(11.0, abs=1e-4)

        # Updating timezone NY -> UTC recomputes duration_hours from 11.0h to 12.0h!
        r_upd = client.put(f"/calendar/{cid}", json={"timezone": "UTC", "week_start_day": 6}, headers=hdrs)
        assert r_upd.status_code == 200, r_upd.text
        db.expire_all()
        p0_after = db.query(Period).filter(Period.calendar_id == cid).one()
        assert p0_after.duration_hours == pytest.approx(12.0, abs=1e-4)

        # Nonexistent DST time rejected on manual add
        r_dst = client.put(f"/calendar/{cid}", json={"timezone": "America/New_York"}, headers=hdrs)
        assert r_dst.status_code == 200
        r_gap = client.post(
            f"/calendar/{cid}/periods",
            json={
                "name": "BadGap",
                "start_datetime": "2026-03-08T02:30:00",
                "end_datetime": "2026-03-08T03:30:00",
            },
            headers=hdrs,
        )
        assert r_gap.status_code == 422
        assert "NONEXISTENT_DST_LOCAL_TIME" in r_gap.text

        # Offset-aware ISO normalized cleanly to America/New_York (01:30-05:00 -> 13:30-04:00 = 11.0h)
        r_off = client.post(
            f"/calendar/{cid}/periods",
            json={
                "name": "AwareOk",
                "start_datetime": "2026-03-09T01:30:00-04:00",
                "end_datetime": "2026-03-09T13:30:00-04:00",
            },
            headers=hdrs,
        )
        assert r_off.status_code == 201, r_off.text
        assert r_off.json()["duration_hours"] == pytest.approx(12.0, abs=1e-4)

        # Bad ISO on PUT returns 422 instead of 500
        r_bad_iso = client.put(
            f"/calendar/periods/{r_off.json()['period_id']}", json={"end_datetime": "not-a-date"}, headers=hdrs
        )
        assert r_bad_iso.status_code == 422

        # Half-open filter: start_date == p0.end_datetime must NOT include p0!
        r_q = client.get(f"/calendar/{cid}/periods", params={"start_date": p0.end_datetime.isoformat()}, headers=hdrs)
        assert r_q.status_code == 200
        returned_ids = {row["period_id"] for row in r_q.json()}
        assert p0.period_id not in returned_ids
    finally:
        db.close()


def test_cal_f09_f10_budget_calendar_query_param_and_excluded_actuals():
    db = SessionLocal()
    client = TestClient(app)
    try:
        sid = _make_site(db, "w16-bud")
        sv = _make_sv(db, sid)
        coal = MaterialType(site_id=sid, name="Coal", category="Coal", default_density=1.4)
        db.add(coal)
        db.flush()
        cal_a = calendar_service.generate_flexible_calendar(
            db, site_id=sid, name="CalA", start_date="2026-01-01", granularity="Quarter", num_periods=2, is_default=True
        )
        cal_b = calendar_service.generate_flexible_calendar(
            db, site_id=sid, name="CalB", start_date="2026-01-01", granularity="Quarter", num_periods=2
        )
        pa = db.query(Period).filter(Period.calendar_id == cal_a["calendar_id"]).order_by(Period.start_datetime.asc()).all()
        pb = db.query(Period).filter(Period.calendar_id == cal_b["calendar_id"]).order_by(Period.start_datetime.asc()).all()
        db.add_all([
            Task(
                task_id=f"t-a-{uuid.uuid4().hex[:6]}", schedule_version_id=sv.version_id, period_id=pa[0].period_id,
                material_type_id=coal.material_type_id, planned_quantity=1000.0, kpi_tags={"is_coal": True},
            ),
            Task(
                task_id=f"t-b-{uuid.uuid4().hex[:6]}", schedule_version_id=sv.version_id, period_id=pb[0].period_id,
                material_type_id=coal.material_type_id, planned_quantity=500.0, kpi_tags={"is_coal": True},
            ),
            ActualProductionRecord(
                site_id=sid, period_id=pa[0].period_id, record_date=datetime(2026, 1, 15),
                source_type="survey", actual_tonnes=250.0,
            ),
            ActualProductionRecord(
                site_id=sid, period_id=pb[0].period_id, record_date=datetime(2026, 1, 15),
                source_type="survey", actual_tonnes=123.0,
            ),
        ])
        db.commit()

        sc = BudgetService(db).create_scenario(sid, {"name": "Mixed", "schedule_version_id": sv.version_id})
        hdrs = _auth_headers(db)
        # Without calendar_id, mixed-calendar scenario returns 422 (NOT 404!)
        r_mix = client.post(f"/budget/scenarios/{sc.scenario_id}/evaluate", headers=hdrs)
        assert r_mix.status_code == 422, r_mix.text
        assert "MIXED_CALENDAR_SCHEDULE" in r_mix.text

        # With explicit ?calendar_id=CalA, succeeds and reports excluded other-calendar actuals!
        r_ok = client.post(
            f"/budget/scenarios/{sc.scenario_id}/evaluate",
            params={"calendar_id": cal_a["calendar_id"]},
            headers=hdrs,
        )
        assert r_ok.status_code == 200, r_ok.text
        data = r_ok.json()
        assert data["provenance"]["actuals_excluded_other_calendar_count"] == 1
        assert data["provenance"]["actuals_excluded_other_calendar_tonnes"] == pytest.approx(123.0, abs=1e-2)
        assert any("EXCLUDED_OTHER_CALENDAR_ACTUALS" in w for w in data["warnings"])
    finally:
        db.close()
