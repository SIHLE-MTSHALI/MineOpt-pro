"""Wave 33 (v2.44.0) — Material Flow Coverage, CHPP Hardening & DB-Backed Transactional Jobs."""

from datetime import datetime, timedelta
import io
import time
import uuid

from fastapi.testclient import TestClient
import pytest

from app.database import SessionLocal
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Role, Site, User, UserSiteAccess
from app.domain.models_flow import FlowArc, FlowNetwork, FlowNode, StockpileConfig
from app.domain.models_resource import ActivityArea, MaterialType, QualityField, Resource
from app.domain.models_schedule_results import OptimizationJob
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_wash_table import WashTable, WashTableRow
from app.main import app
from app.services.auth_service import AuthService
from app.services.chpp_circuit_service import (
    adjust_wash_for_feed_quality_checked,
    evaluate_default_chpp_fallback,
    simulate_chpp_circuit,
)
from app.services.quality_service import QualityService
from app.services.security import session_manager
from app.services.tenant_guard import verify_all_tables_mapped


def _make_auth_headers(db, site_id: str, role_name: str = "planner"):
    uid = f"w33-{uuid.uuid4().hex[:6]}"
    uname = f"w33_{uuid.uuid4().hex[:6]}"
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


def _seed_w33_site(db):
    sfx = uuid.uuid4().hex[:6]
    s1 = Site(site_id=f"w33-s1-{sfx}", name="W33 Site 1")
    s2 = Site(site_id=f"w33-s2-{sfx}", name="W33 Site 2")
    db.add_all([s1, s2])
    db.flush()

    cal = Calendar(site_id=s1.site_id, name="W33 Cal", is_default=True)
    db.add(cal)
    db.flush()
    t0 = datetime(2026, 1, 1)
    p1 = Period(calendar_id=cal.calendar_id, name="2026-Q1", start_datetime=t0, end_datetime=t0 + timedelta(days=90), duration_hours=2160.0, working_hours=1800.0, is_working_period=True)
    p2 = Period(calendar_id=cal.calendar_id, name="2026-Q2", start_datetime=t0 + timedelta(days=90), end_datetime=t0 + timedelta(days=180), duration_hours=2160.0, working_hours=1800.0, is_working_period=True)
    res = Resource(site_id=s1.site_id, name="EX-1", resource_type="Excavator", base_rate=500.0)
    mt = MaterialType(site_id=s1.site_id, name="Thermal Coal", category="Coal")
    area = ActivityArea(
        site_id=s1.site_id,
        name="Blk-1",
        bench_level="B100",
        elevation_rl=100.0,
        slice_count=1,
        slice_states=[{"slice_index": 0, "tonnes": 1000.0, "is_coal": True, "quality_vector": {"Ash": 14.0, "CV": 24.0}}],
    )
    sv = ScheduleVersion(site_id=s1.site_id, name="W33 Plan", status="Draft")
    wt = WashTable(site_id=s1.site_id, name="W33 Wash")
    db.add_all([p1, p2, res, mt, area, sv, wt])
    db.flush()
    db.add_all([
        WashTableRow(wash_table_id=wt.wash_table_id, rd_cutpoint=1.40, cumulative_yield_fraction=0.60, product_quality_vector={"Ash": 10.0, "CV": 27.0}, reject_quality_vector={"Ash": 55.0, "CV": 10.0}),
        WashTableRow(wash_table_id=wt.wash_table_id, rd_cutpoint=1.60, cumulative_yield_fraction=0.85, product_quality_vector={"Ash": 14.0, "CV": 24.5}, reject_quality_vector={"Ash": 65.0, "CV": 6.0}),
    ])
    db.commit()
    return {"s1": s1.site_id, "s2": s2.site_id, "cal": cal.calendar_id, "p1": p1.period_id, "p2": p2.period_id, "sv": sv.version_id, "wt": wt.wash_table_id}


def test_optimization_jobs_table_mapped_in_tenant_guard():
    assert verify_all_tables_mapped() == []


def test_quality_incremental_blend_never_fabricates_full_coverage():
    # existing_coverage=None or missing field with existing_tonnes > 0 -> 0.0 coverage (NOT 1.0!)
    q, cov = QualityService.calculate_incremental_blend_with_coverage(
        existing_quality={"Ash": 50.0},
        existing_tonnes=100.0,
        additional_quality={"Ash": 10.0},
        additional_tonnes=100.0,
        existing_coverage=None,
    )
    assert q["Ash"] == pytest.approx(10.0)
    assert cov["Ash"] == pytest.approx(0.5)

    q2, cov2 = QualityService.calculate_incremental_blend_with_coverage(
        existing_quality={"Ash": 50.0},
        existing_tonnes=100.0,
        additional_quality={"Ash": 10.0},
        additional_tonnes=100.0,
        existing_coverage={},
    )
    assert q2["Ash"] == pytest.approx(10.0)
    assert cov2["Ash"] == pytest.approx(0.5)

    # Non-finite input rejected
    with pytest.raises(ValueError):
        QualityService.calculate_incremental_blend_with_coverage({"Ash": float("nan")}, 10.0, {"Ash": 12.0}, 10.0)
    with pytest.raises(ValueError):
        QualityService.calculate_incremental_blend_with_coverage({"Ash": 12.0}, float("inf"), {"Ash": 12.0}, 10.0)


def test_chpp_circuit_and_wash_table_hardening():
    # NaN yield_adjustment must NOT turn into 1.0 (min(1.0, nan) == 1.0)
    with pytest.raises(ValueError):
        evaluate_default_chpp_fallback(24.0, 21.5, yield_adjustment=float("nan"))
    with pytest.raises(ValueError):
        evaluate_default_chpp_fallback(24.0, 21.5, yield_adjustment=-0.5)

    # ref_feed_ash=NaN rejected
    _, _, _, ok, viols = adjust_wash_for_feed_quality_checked(0.8, {"Ash": 12.0, "CV": 25.0}, {"Ash": 60.0, "CV": 8.0}, {"Ash": 24.0, "CV": 21.5}, float("nan"))
    assert not ok and viols

    # Single missing Ash OR CV must fail completeness check (and -> or fix)
    _, _, _, ok2, _ = adjust_wash_for_feed_quality_checked(0.8, {"Ash": 12.0, "CV": 25.0}, {"Ash": 60.0, "CV": 8.0}, {"Ash": 24.0}, 24.0)
    assert not ok2
    _, _, _, ok3, _ = adjust_wash_for_feed_quality_checked(0.8, {"Ash": 12.0, "CV": 25.0}, {"Ash": 60.0, "CV": 8.0}, {"CV": 21.5}, 24.0)
    assert not ok3

    # simulate_chpp_circuit rejects NaN feed_tonnes / ep / frac
    with pytest.raises(ValueError):
        simulate_chpp_circuit(feed_tonnes=float("nan"))
    with pytest.raises(ValueError):
        simulate_chpp_circuit(feed_tonnes=100.0, stages=[{"feed_fraction": 1.0, "tromp_ep": float("nan")}])
    with pytest.raises(ValueError):
        simulate_chpp_circuit(feed_tonnes=100.0, stages=[{"feed_fraction": float("inf")}])

    with SessionLocal() as db:
        ids = _seed_w33_site(db)
        h = _make_auth_headers(db, ids["s1"], "planner")
    client = TestClient(app)

    # find-cutpoint-target returns feasible & violations
    r_cut = client.post(
        f"/wash-plants/tables/{ids['wt']}/find-cutpoint-target",
        json={"target_field": "Ash", "target_value": 2.0, "target_type": "Max", "feed_tonnes": 1000.0},
        headers=h,
    )
    assert r_cut.status_code == 200, r_cut.text
    body = r_cut.json()
    assert "feasible" in body and "violations" in body
    assert body["feasible"] is False and len(body["violations"]) >= 1

    # CSV import rejects NaN and negative values with 422
    bad_csv = "rd_cutpoint,cumulative_yield,product_ash,product_cv\nNaN,0.8,12,25\n"
    r_csv = client.post(
        f"/wash-plants/tables/{ids['wt']}/import-csv",
        files={"file": ("bad.csv", bad_csv.encode("utf-8"), "text/csv")},
        headers=h,
    )
    assert r_csv.status_code == 422, r_csv.text


def test_db_backed_optimization_jobs_auth_idempotency_conflict_and_resolved_params():
    with SessionLocal() as db:
        ids = _seed_w33_site(db)
        h1 = _make_auth_headers(db, ids["s1"], "planner")
        h2 = _make_auth_headers(db, ids["s2"], "planner")

    client = TestClient(app)
    idem = f"idem-{uuid.uuid4().hex[:8]}"
    r1 = client.post(
        "/optimization/jobs",
        json={
            "site_id": ids["s1"],
            "schedule_version_id": ids["sv"],
            "mode": "fast",
            "idempotency_key": idem,
        },
        headers=h1,
    )
    assert r1.status_code == 200, r1.text
    j1 = r1.json()
    job_id = j1["job_id"]

    # Same idempotency_key returns same job_id (no duplicate job row)
    r_dup = client.post(
        "/optimization/jobs",
        json={
            "site_id": ids["s1"],
            "schedule_version_id": ids["sv"],
            "mode": "fast",
            "idempotency_key": idem,
        },
        headers=h1,
    )
    assert r_dup.status_code == 200 and r_dup.json()["job_id"] == job_id

    # Cross-site GET and CANCEL must return 403
    assert client.get(f"/optimization/jobs/{job_id}", headers=h2).status_code == 403
    assert client.post(f"/optimization/jobs/{job_id}/cancel", headers=h2).status_code == 403

    # Wait briefly for background solve to persist completion & resolved calendar/horizon
    final = None
    for _ in range(40):
        gr = client.get(f"/optimization/jobs/{job_id}", headers=h1)
        assert gr.status_code == 200, gr.text
        final = gr.json()
        if final["status"] in ("completed", "failed", "cancelled"):
            break
        time.sleep(0.15)
    assert final is not None and final["status"] == "completed", final
    assert final["effective_params"]["resolved_calendar_id"] == ids["cal"]

    # Verify DB-backed row persists and per-version active-job conflict returns 409
    with SessionLocal() as db:
        assert db.query(OptimizationJob).filter(OptimizationJob.job_id == job_id).first() is not None
        now_utc = datetime.utcnow()
        active = OptimizationJob(
            job_id=str(uuid.uuid4()),
            site_id=ids["s1"],
            schedule_version_id=ids["sv"],
            job_type="production_full",
            status="running",
            progress_pct=20.0,
            message="Busy",
            worker_id="w33-live-worker",
            fencing_token=1,
            started_at=now_utc,
            heartbeat_at=now_utc,
            lease_expires_at=now_utc + timedelta(minutes=5),
        )
        db.add(active)
        db.commit()
        active_id = active.job_id

    r_conflict = client.post(
        "/optimization/jobs",
        json={"site_id": ids["s1"], "schedule_version_id": ids["sv"], "mode": "fast"},
        headers=h1,
    )
    assert r_conflict.status_code == 409, r_conflict.text

    # Cancel active job cleanly
    r_can = client.post(f"/optimization/jobs/{active_id}/cancel", headers=h1)
    assert r_can.status_code == 200
    with SessionLocal() as db:
        assert db.query(OptimizationJob).filter(OptimizationJob.job_id == active_id).first().cancel_requested is True


def test_wave33_round1_regressions_coverage_indexes_cancel_and_validation():
    from sqlalchemy.exc import IntegrityError
    from app.services.material_flow_optimizer import _clamp_cov, _resolve_stream_cov
    from app.services.job_manager import job_manager

    # NaN / Inf / bool coverage values clamp strictly to 0.0 (never 1.0)
    assert _clamp_cov(float("nan")) == 0.0
    assert _clamp_cov(float("inf")) == 0.0
    assert _clamp_cov(float("-inf")) == 0.0
    assert _clamp_cov(-0.5) == 0.0
    assert _clamp_cov(1.5) == 1.0
    assert _clamp_cov(0.4) == pytest.approx(0.4)
    assert _clamp_cov(True) == 0.0

    # Canonical alias Ash_ADB with 0.0 coverage must NOT fabricate 1.0 for Ash
    cov_map = {"Ash_ADB": 0.0, "CV_ARB": 0.25}
    assert _resolve_stream_cov(cov_map, "Ash") == 0.0
    assert _resolve_stream_cov(cov_map, "CV") == pytest.approx(0.25)
    assert _resolve_stream_cov(cov_map, "Sulfur") == 0.0

    # Boolean and huge overflow values rejected in CHPP
    _, _, _, ok_b, _ = adjust_wash_for_feed_quality_checked(True, {"Ash": 12.0, "CV": 25.0}, {"Ash": 60.0, "CV": 8.0}, {"Ash": 24.0, "CV": 21.5}, 24.0)
    assert not ok_b
    _, _, _, ok_r, _ = adjust_wash_for_feed_quality_checked(0.8, {"Ash": 12.0, "CV": 25.0}, {"Ash": 60.0, "CV": 8.0}, {"Ash": 24.0, "CV": 21.5}, True)
    assert not ok_r
    with pytest.raises(ValueError):
        simulate_chpp_circuit(feed_tonnes=100.0, stages=[{"feed_fraction": True}])
    with pytest.raises(ValueError):
        simulate_chpp_circuit(feed_tonnes=100.0, stages=[{"feed_fraction": 1.0, "bypass_ash_pct": True}])

    # DB partial unique indexes enforce single active job per version & unique idempotency_key
    with SessionLocal() as db:
        ids = _seed_w33_site(db)
        h1 = _make_auth_headers(db, ids["s1"], "planner")
        idem = f"uniq-{uuid.uuid4().hex[:8]}"
        j_a = OptimizationJob(
            job_id=str(uuid.uuid4()),
            site_id=ids["s1"],
            schedule_version_id=ids["sv"],
            job_type="production_full",
            status="running",
            progress_pct=10.0,
            idempotency_key=idem,
        )
        db.add(j_a)
        db.commit()

        # Duplicate active job for same schedule_version_id blocked by uq_opt_jobs_active_version
        with pytest.raises(IntegrityError):
            db.add(OptimizationJob(
                job_id=str(uuid.uuid4()),
                site_id=ids["s1"],
                schedule_version_id=ids["sv"],
                job_type="production_fast",
                status="queued",
                progress_pct=0.0,
            ))
            db.commit()
        db.rollback()

        # Duplicate idempotency_key blocked by uq_opt_jobs_idempotency
        with pytest.raises(IntegrityError):
            db.add(OptimizationJob(
                job_id=str(uuid.uuid4()),
                site_id=ids["s1"],
                schedule_version_id=ids["sv"],
                job_type="production_fast",
                status="completed",
                progress_pct=100.0,
                idempotency_key=idem,
            ))
            db.commit()
        db.rollback()

        # Terminal job cancel is a no-op (status & cancel_requested stay unchanged)
        term_id = str(uuid.uuid4())
        db.add(OptimizationJob(
            job_id=term_id,
            site_id=ids["s1"],
            schedule_version_id=ids["sv"],
            job_type="production_fast",
            status="completed",
            progress_pct=100.0,
            cancel_requested=False,
        ))
        db.commit()
        res_term = job_manager.cancel_job(db, term_id)
        assert res_term is not None
        db.expire_all()
        term_row = db.query(OptimizationJob).filter(OptimizationJob.job_id == term_id).first()
        assert term_row.status == "completed"
        assert term_row.cancel_requested is False

    # Invalid mode and out-of-range time_limit_seconds return 422
    client = TestClient(app)
    r_bad_mode = client.post(
        "/optimization/jobs",
        json={"site_id": ids["s1"], "schedule_version_id": ids["sv"], "mode": "turbo"},
        headers=h1,
    )
    assert r_bad_mode.status_code == 422, r_bad_mode.text
    r_bad_tl = client.post(
        "/optimization/jobs",
        json={"site_id": ids["s1"], "schedule_version_id": ids["sv"], "mode": "fast", "time_limit_seconds": 0},
        headers=h1,
    )
    assert r_bad_tl.status_code == 422, r_bad_tl.text
    r_bad_tl2 = client.post(
        "/optimization/jobs",
        json={"site_id": ids["s1"], "schedule_version_id": ids["sv"], "mode": "fast", "time_limit_seconds": 9999},
        headers=h1,
    )
    assert r_bad_tl2.status_code == 422, r_bad_tl2.text


def test_wave33_round2_regressions_conflicts_tromp_fallback_and_csv_bounds():
    from app.services.material_flow_optimizer import _resolve_stream_cov
    from app.services.wash_plant_service import WashPlantService

    # _resolve_stream_cov MUST fail closed to 0.0 on canonical basis conflict or duplicate/NaN keys
    assert _resolve_stream_cov({"Ash": 1.0, "Ash_ADB": 0.2}, "Ash") == 0.0
    assert _resolve_stream_cov({"Ash": 1.0, "ash": float("nan")}, "Ash") == 0.0
    assert _resolve_stream_cov({"Ash": 1.0, "ash": 0.5}, "Ash") == 0.0

    # evaluate_default_chpp_fallback rejects bool feed inputs & flags pre-clamp yield > 1.0
    with pytest.raises(ValueError):
        evaluate_default_chpp_fallback(True, 21.5)
    with pytest.raises(ValueError):
        evaluate_default_chpp_fallback(24.0, False)
    with pytest.raises(ValueError):
        evaluate_default_chpp_fallback(24.0, 21.5, feed_moisture_pct=True)
    fb_over = evaluate_default_chpp_fallback(24.0, 21.5, yield_adjustment=2.5)
    assert fb_over["is_valid"] is False and fb_over["warnings"]

    # evaluate_tromp_cutpoint rejects bool/NaN/negative yield_adjustment & honors 0.0
    with SessionLocal() as db:
        ids = _seed_w33_site(db)
        wt = db.query(WashTable).filter(WashTable.wash_table_id == ids["wt"]).first()
        wps = WashPlantService(db)
        with pytest.raises(ValueError):
            wps.evaluate_tromp_cutpoint(wt, 1.5, ep=0.04, yield_adjustment=True)
        with pytest.raises(ValueError):
            wps.evaluate_tromp_cutpoint(wt, 1.5, ep=0.04, yield_adjustment=float("nan"))
        with pytest.raises(ValueError):
            wps.evaluate_tromp_cutpoint(wt, 1.5, ep=0.04, yield_adjustment=-0.2)
        y_zero, _, _ = wps.evaluate_tromp_cutpoint(wt, 1.5, ep=0.04, yield_adjustment=0.0)
        assert y_zero == 0.0
        h = _make_auth_headers(db, ids["s1"], "planner")

    # CSV import rejects physically impossible analyte bounds with 422
    client = TestClient(app)
    for bad_csv in (
        "rd_cutpoint,cumulative_yield,product_ash,product_cv\n1.5,0.8,150,25\n",
        "rd_cutpoint,cumulative_yield,product_ash,product_cv\n1.5,0.8,12,90\n",
        "rd_cutpoint,cumulative_yield,product_ash,sulphur\n1.5,0.8,12,-1\n",
        "rd_cutpoint,cumulative_yield,reject_ash\n1.5,0.8,120\n",
        "rd_cutpoint,cumulative_yield,moisture\n1.5,0.8,-5\n",
    ):
        r = client.post(
            f"/wash-plants/tables/{ids['wt']}/import-csv",
            files={"file": ("bad_bounds.csv", bad_csv.encode("utf-8"), "text/csv")},
            headers=h,
        )
        assert r.status_code == 422, f"{bad_csv!r} -> {r.status_code} {r.text}"
