"""Ninth Audit Wave 46 Oracle Tests — Durable Jobs, Fenced Sync Runner & Version Immutability.

Covers:
- JOB-9-01: Queued job TTL/cancelled reaping, claim_job rollback safety, lifespan shutdown hook,
  opportunistic GET /optimization/jobs/{id} reaping, reap_stale_jobs non-rollback of caller session
- JOB-9-02: Legacy NULL-lease running row reaping & Alembic migration l8a2b3c4d5e6 backfill round-trip
- JOB-9-03: run_fenced_sync rolls back late/fenced-out commits (409) & detects Published/Archived mid-run
- FLOW-9-01: Shared per-version lock across /flow/optimize, /schedule/run/*, /schedule/tasks, /schedule/publish,
  and shift roster solves/reassigns; Published + Archived immutability; DecisionExplanation(decision_type="Blend") dedup
"""

from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Site
from app.domain.models_resource import Activity, ActivityArea, MaterialType
from app.domain.models_schedule_results import DecisionExplanation, OptimizationJob
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_shift_scheduling import EquipmentUnit, Personnel, ShiftAssignment
from app.main import app
from app.services.job_manager import JobConflictError, OptimizationJobManager, job_manager
from app.services.material_flow_optimizer import MaterialFlowConfig, MaterialFlowOptimizer
from app.services.security import UserContext, get_current_user
from app.services.shift_scheduling_service import ShiftSchedulingService


@pytest.fixture()
def w46_db(tmp_path):
    db_file = tmp_path / "w46.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    site = Site(site_id="w46-site", name="Wave 46 Site")
    cal = Calendar(calendar_id="w46-cal", site_id="w46-site", name="Cal")
    p1 = Period(
        period_id="w46-p1",
        calendar_id="w46-cal",
        name="P1",
        sequence=1,
        start_datetime=dt.datetime(2026, 1, 1, 6, 0),
        end_datetime=dt.datetime(2026, 1, 1, 18, 0),
        duration_hours=12.0,
    )
    sv = ScheduleVersion(
        version_id="w46-draft",
        site_id="w46-site",
        name="Draft V1",
        status="Draft",
    )
    sv_arch = ScheduleVersion(
        version_id="w46-arch",
        site_id="w46-site",
        name="Archived V1",
        status="Archived",
    )
    sv_pub = ScheduleVersion(
        version_id="w46-pub",
        site_id="w46-site",
        name="Published V1",
        status="Published",
    )
    act = Activity(activity_id="w46-act", site_id="w46-site", name="Mining")
    mat = MaterialType(
        material_type_id="w46-coal",
        site_id="w46-site",
        name="Coal",
        category="ROM",
        reporting_group="Coal",
    )
    area = ActivityArea(
        area_id="w46-area",
        site_id="w46-site",
        activity_id="w46-act",
        name="Pit-A",
        slice_count=1,
        slice_states=[{"slice_index": 0, "status": "Available", "tonnes": 1000.0, "material_type_id": "w46-coal"}],
    )
    db.add_all([site, cal, p1, sv, sv_arch, sv_pub, act, mat, area])
    db.commit()
    try:
        yield db, engine
    finally:
        db.close()
        engine.dispose()


@pytest.fixture()
def w46_client(w46_db):
    db, _engine = w46_db

    def _override_db():
        yield db

    def _override_user():
        return UserContext(
            user_id="w46-admin",
            username="w46admin",
            email="w46@example.com",
            roles=["admin"],
            site_access=["w46-site"],
            session_id="w46-sess",
            token_exp=dt.datetime.utcnow() + dt.timedelta(hours=1),
            is_admin=True,
        )

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_user] = _override_user
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# JOB-9-01 & JOB-9-02: Queued TTL, NULL-lease reaping, non-rollback & migration
# ---------------------------------------------------------------------------


def test_job9_01_02_reap_queued_ttl_cancelled_and_null_lease_without_caller_rollback(w46_db):
    db, _engine = w46_db
    now = dt.datetime.utcnow()
    # 1. Legacy running row with NULL lease_expires_at
    legacy_job = OptimizationJob(
        job_id="j-legacy",
        site_id="w46-site",
        schedule_version_id="w46-draft",
        job_type="production_full",
        status="running",
        fencing_token=1,
        lease_expires_at=None,
        cancel_requested=False,
        created_at=now - dt.timedelta(hours=2),
        updated_at=now - dt.timedelta(hours=2),
    )
    # 2. Queued row past TTL (separate version to satisfy active partial unique index)
    sv2 = ScheduleVersion(version_id="w46-qttl", site_id="w46-site", name="QTTL", status="Draft")
    queued_old = OptimizationJob(
        job_id="j-qold",
        site_id="w46-site",
        schedule_version_id="w46-qttl",
        job_type="production_fast",
        status="queued",
        fencing_token=0,
        cancel_requested=False,
        created_at=now - dt.timedelta(seconds=900),
        updated_at=now - dt.timedelta(seconds=900),
    )
    # 3. Queued row already flagged cancel_requested
    sv3 = ScheduleVersion(version_id="w46-qcan", site_id="w46-site", name="QCAN", status="Draft")
    queued_can = OptimizationJob(
        job_id="j-qcan",
        site_id="w46-site",
        schedule_version_id="w46-qcan",
        job_type="production_fast",
        status="queued",
        fencing_token=0,
        cancel_requested=True,
        created_at=now,
        updated_at=now,
    )
    db.add_all([sv2, sv3, legacy_job, queued_old, queued_can])
    db.commit()

    # Spy on caller db.rollback to prove reap_stale_jobs never rolls back caller's session!
    rb_calls = []
    orig_rb = db.rollback
    db.rollback = lambda: (rb_calls.append(1), orig_rb())[1]

    mgr = OptimizationJobManager()
    reaped = mgr.reap_stale_jobs(db, now=now, queued_ttl_seconds=600)
    db.rollback = orig_rb
    assert reaped == 3
    assert rb_calls == []

    db.expire_all()
    assert db.get(OptimizationJob, "j-legacy").status == "failed"
    assert db.get(OptimizationJob, "j-legacy").fencing_token == 2
    assert db.get(OptimizationJob, "j-qold").status == "failed"
    assert db.get(OptimizationJob, "j-qcan").status == "cancelled"


def test_job9_01_get_job_reaps_opportunistically(w46_client, w46_db):
    db, _engine = w46_db
    old = dt.datetime.utcnow() - dt.timedelta(minutes=30)
    db.add(
        OptimizationJob(
            job_id="j-poll-reap",
            site_id="w46-site",
            schedule_version_id="w46-draft",
            job_type="production_full",
            status="running",
            fencing_token=1,
            lease_expires_at=old,
            cancel_requested=False,
            created_at=old,
            updated_at=old,
        )
    )
    db.commit()
    resp = w46_client.get("/optimization/jobs/j-poll-reap")
    assert resp.status_code == 200
    assert resp.json()["status"] == "failed"


def test_job9_02_alembic_migration_l8a2b3c4d5e6_backfills_null_lease(tmp_path):
    """Live SQLite upgrade->seed NULL lease->upgrade l8a2b3c4d5e6 populates lease_expires_at."""
    backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    db_path = tmp_path / "mig_w46.db"
    env = dict(os.environ)
    env["DATABASE_URL"] = f"sqlite:///{db_path}"

    # Upgrade to k7f1a2b3c4d5 first
    r1 = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "k7f1a2b3c4d5"],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
    )
    assert r1.returncode == 0, r1.stderr

    import sqlite3
    conn = sqlite3.connect(db_path)
    conn.execute("INSERT INTO sites (site_id, name) VALUES ('ms', 'MigSite')")
    conn.execute("INSERT INTO schedule_versions (version_id, site_id, name, status) VALUES ('mv', 'ms', 'V', 'Draft')")
    conn.execute(
        "INSERT INTO optimization_jobs (job_id, site_id, schedule_version_id, job_type, status, progress_pct, cancel_requested, fencing_token, started_at, created_at) "
        "VALUES ('mj', 'ms', 'mv', 'production_full', 'running', 10.0, 0, 1, '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
    )
    conn.commit()
    conn.close()

    r2 = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
    )
    assert r2.returncode == 0, r2.stderr

    conn = sqlite3.connect(db_path)
    lease = conn.execute("SELECT lease_expires_at FROM optimization_jobs WHERE job_id = 'mj'").fetchone()[0]
    conn.close()
    assert lease == "2026-01-01 00:00:00"


# ---------------------------------------------------------------------------
# JOB-9-03: Fenced sync runner prevents late commits & checks immutability
# ---------------------------------------------------------------------------


def test_job9_03_fenced_sync_rolls_back_when_force_failed_mid_run(w46_db):
    db, engine = w46_db
    mgr = OptimizationJobManager()
    SessionOther = sessionmaker(bind=engine)

    def _runner(_cc, _hook):
        # Simulate another worker/admin force-failing the active lock mid-solve (before solver flushes writes)
        other = SessionOther()
        try:
            active_id = other.query(OptimizationJob.job_id).filter(
                OptimizationJob.schedule_version_id == "w46-draft",
                OptimizationJob.status == "running",
            ).scalar()
            mgr.force_fail_job(other, active_id, reason="Admin killed", actor="tester")
        finally:
            other.close()
        # Now solver finishes computing and attempts to flush/commit its stale result
        db.add(
            Task(
                task_id="t-fenced-out",
                schedule_version_id="w46-draft",
                activity_id="w46-act",
                activity_area_id="w46-area",
                period_id="w46-p1",
                planned_quantity=500.0,
            )
        )
        db.flush()
        return {"success": True}

    with pytest.raises(JobConflictError, match="fenced out|revoked|cancelled"):
        mgr.run_fenced_sync(db, "w46-site", "w46-draft", "test_sync", _runner)

    # Late write MUST have been rolled back!
    assert db.query(Task).filter(Task.task_id == "t-fenced-out").first() is None


def test_job9_03_fenced_sync_rolls_back_when_version_published_mid_run(w46_db):
    db, engine = w46_db
    mgr = OptimizationJobManager()
    SessionOther = sessionmaker(bind=engine)

    def _runner(_cc, _hook):
        other = SessionOther()
        try:
            sv = other.get(ScheduleVersion, "w46-draft")
            sv.status = "Published"
            other.commit()
        finally:
            other.close()
        db.add(
            Task(
                task_id="t-pub-mid",
                schedule_version_id="w46-draft",
                activity_id="w46-act",
                activity_area_id="w46-area",
                period_id="w46-p1",
                planned_quantity=250.0,
            )
        )
        db.flush()
        return {"success": True}

    with pytest.raises(JobConflictError, match="immutable"):
        mgr.run_fenced_sync(db, "w46-site", "w46-draft", "test_sync", _runner)

    assert db.query(Task).filter(Task.task_id == "t-pub-mid").first() is None


# ---------------------------------------------------------------------------
# FLOW-9-01: Unified locks & Published/Archived immutability across ALL routes
# ---------------------------------------------------------------------------


def test_flow9_01_active_job_blocks_schedule_flow_publish_tasks_and_shifts(w46_client, w46_db):
    db, _engine = w46_db
    now = dt.datetime.utcnow()
    # Add a live task so /publish would otherwise pass the non-empty check
    t = Task(
        task_id="w46-t1",
        schedule_version_id="w46-draft",
        activity_id="w46-act",
        activity_area_id="w46-area",
        period_id="w46-p1",
        planned_quantity=100.0,
    )
    from app.domain.models_resource import Resource
    res_obj = Resource(resource_id="w46-res", site_id="w46-site", name="EX Fleet", resource_type="Excavator")
    p = Personnel(personnel_id="w46-p1-op", site_id="w46-site", employee_code="E1", full_name="Op One")
    u = EquipmentUnit(unit_id="w46-u1", site_id="w46-site", resource_id="w46-res", unit_code="EX01", name="Excavator 1")
    sa = ShiftAssignment(
        assignment_id="w46-sa1",
        site_id="w46-site",
        period_id="w46-p1",
        personnel_id="w46-p1-op",
        equipment_unit_id="w46-u1",
        schedule_version_id="w46-draft",
        status="Assigned",
    )
    active_job = OptimizationJob(
        job_id="w46-active-lock",
        site_id="w46-site",
        schedule_version_id="w46-draft",
        job_type="production_full",
        status="running",
        fencing_token=1,
        lease_expires_at=now + dt.timedelta(minutes=5),
        cancel_requested=False,
        created_at=now,
        updated_at=now,
    )
    db.add_all([t, res_obj, p, u, sa, active_job])
    db.commit()

    # All writers targeting w46-draft MUST return 409 Conflict!
    assert w46_client.post("/schedule/run/full-pass", json={"schedule_version_id": "w46-draft"}).status_code == 409
    assert w46_client.post("/schedule/run/fast-pass", json={"schedule_version_id": "w46-draft"}).status_code == 409
    assert w46_client.post("/schedule/optimize", json={"schedule_version_id": "w46-draft"}).status_code == 409
    assert w46_client.post(
        "/schedule/versions/w46-draft/tasks",
        json={"planned_quantity": 50.0, "period_id": "w46-p1"},
    ).status_code == 409
    assert w46_client.put("/schedule/tasks/w46-t1", json={"planned_quantity": 200.0}).status_code == 409
    assert w46_client.delete("/schedule/tasks/w46-t1").status_code == 409
    assert w46_client.post("/schedule/versions/w46-draft/publish").status_code == 409
    assert w46_client.post(
        "/flow/optimize",
        json={"site_id": "w46-site", "schedule_version_id": "w46-draft"},
    ).status_code == 409
    assert w46_client.post(
        "/shift-scheduling/solve",
        json={"site_id": "w46-site", "calendar_id": "w46-cal", "schedule_version_id": "w46-draft"},
    ).status_code == 409
    assert w46_client.put(
        "/shift-scheduling/assignments/w46-sa1/reassign",
        json={"personnel_id": "w46-p1-op"},
    ).status_code == 409


def test_flow9_01_archived_and_published_versions_immutable_everywhere(w46_client):
    for vid in ("w46-arch", "w46-pub"):
        assert w46_client.post("/schedule/run/full-pass", json={"schedule_version_id": vid}).status_code == 409
        assert w46_client.post("/schedule/optimize", json={"schedule_version_id": vid}).status_code == 409
        assert w46_client.post(
            "/schedule/versions/{}/tasks".format(vid),
            json={"planned_quantity": 10.0},
        ).status_code == 409
        assert w46_client.post(
            "/optimization/run-fast",
            json={"site_id": "w46-site", "schedule_version_id": vid},
        ).status_code == 409
        assert w46_client.post(
            "/flow/optimize",
            json={"site_id": "w46-site", "schedule_version_id": vid},
        ).status_code == 409
        assert w46_client.post(
            "/shift-scheduling/solve",
            json={"site_id": "w46-site", "calendar_id": "w46-cal", "schedule_version_id": vid},
        ).status_code == 409


# ---------------------------------------------------------------------------
# Additional Wave 46 Oracles: not-is-ok rollback, shutdown, claim_job, Blend dedup
# ---------------------------------------------------------------------------


def test_job9_03_fenced_sync_rolls_back_dirty_writes_on_failure(w46_db):
    """Runner returning success=False after flushing a dirty Task must roll back the Task and fail the lock."""
    db, _engine = w46_db
    mgr = OptimizationJobManager()

    def _failing_runner(_cc, _hook):
        db.add(
            Task(
                task_id="t-dirty-fail",
                schedule_version_id="w46-draft",
                activity_id="w46-act",
                activity_area_id="w46-area",
                period_id="w46-p1",
                planned_quantity=999.0,
            )
        )
        db.flush()
        return {"success": False, "diagnostics": ["INFEASIBLE"]}

    out = mgr.run_fenced_sync(db, "w46-site", "w46-draft", "test_fail", _failing_runner)
    assert out["success"] is False
    assert db.query(Task).filter(Task.task_id == "t-dirty-fail").first() is None
    job = db.query(OptimizationJob).filter(OptimizationJob.schedule_version_id == "w46-draft").first()
    assert job is not None and job.status == "failed"


def test_job9_01_shutdown_interrupts_registered_solver_and_claim_rollback(w46_db, monkeypatch):
    """shutdown() interrupts all registered solvers; claim_job rolls back cleanly on DB error."""
    db, _engine = w46_db
    mgr = OptimizationJobManager()
    called = []
    mgr._register_interrupter("fake-job", lambda: called.append("interrupted"))
    mgr.shutdown(wait=False)
    assert called == ["interrupted"]

    mgr2 = OptimizationJobManager()
    now = dt.datetime.utcnow()
    db.add(
        OptimizationJob(
            job_id="j-claim-err",
            site_id="w46-site",
            schedule_version_id="w46-draft",
            job_type="production_full",
            status="queued",
            fencing_token=0,
            cancel_requested=False,
            created_at=now,
            updated_at=now,
        )
    )
    db.commit()

    def _boom(*args, **kwargs):
        raise RuntimeError("simulated DB failure during claim")

    monkeypatch.setattr(db, "execute", _boom)
    with pytest.raises(RuntimeError, match="simulated DB failure"):
        mgr2.claim_job(db, "j-claim-err")


def test_flow9_01_decision_explanation_blend_dedup_on_rerun(w46_db):
    """MaterialFlowOptimizer deletes prior DecisionExplanation(decision_type='Blend') rows instead of leaking duplicates."""
    from app.domain.models_flow import FlowArc, FlowNetwork, FlowNode

    db, _engine = w46_db
    net = FlowNetwork(network_id="w46-net", site_id="w46-site", name="Net", is_active=True)
    n_src = FlowNode(node_id="w46-src", network_id="w46-net", name="Pit", node_type="Source")
    n_dst = FlowNode(node_id="w46-dst", network_id="w46-net", name="Market", node_type="Destination")
    arc = FlowArc(
        arc_id="w46-arc",
        network_id="w46-net",
        from_node_id="w46-src",
        to_node_id="w46-dst",
        is_enabled=True,
        capacity_tonnes_per_period=5000.0,
        cost_per_tonne=1.0,
    )
    t = Task(
        task_id="w46-flow-t1",
        schedule_version_id="w46-draft",
        activity_id="w46-act",
        activity_area_id="w46-area",
        period_id="w46-p1",
        planned_quantity=1000.0,
        material_type_id="w46-coal",
        kpi_tags={"is_coal": True},
    )
    stale_exp = DecisionExplanation(
        explanation_id="exp-stale-blend",
        schedule_version_id="w46-draft",
        period_id="w46-p1",
        decision_type="Blend",
        summary_text="Old stale blend explanation",
    )
    db.add_all([net, n_src, n_dst, arc, t, stale_exp])
    db.commit()

    opt = MaterialFlowOptimizer()
    cfg = MaterialFlowConfig(site_id="w46-site", schedule_version_id="w46-draft", network_id="w46-net", calendar_id="w46-cal")
    r1 = opt.optimize(db, cfg)
    assert r1["success"] is True
    r2 = opt.optimize(db, cfg)
    assert r2["success"] is True

    exps = (
        db.query(DecisionExplanation)
        .filter(
            DecisionExplanation.schedule_version_id == "w46-draft",
            DecisionExplanation.decision_type == "Blend",
        )
        .all()
    )
    assert len(exps) == 1
    assert exps[0].explanation_id != "exp-stale-blend"


# ---------------------------------------------------------------------------
# Wave 46 Round-1 Self-Audit Regression Oracles
# ---------------------------------------------------------------------------


def test_r1_high1_executor_recreated_after_shutdown():
    """Singleton OptimizationJobManager recovers cleanly after shutdown() on lifespan restart."""
    mgr = OptimizationJobManager(max_workers=1)
    mgr.shutdown(wait=True)
    mgr.start()
    fut = mgr._ensure_executor().submit(lambda: 42)
    assert fut.result(timeout=5.0) == 42
    mgr.shutdown(wait=True)


def test_r1_high2_permission_error_mapped_to_job_conflict_409(w46_db):
    """PermissionError raised inside runner_fn (e.g. PINNED_ONLY / mid-run publish) converts to JobConflictError (409)."""
    db, _engine = w46_db
    mgr = OptimizationJobManager()

    def _perm_runner(_cc, _hook):
        db.add(
            Task(
                task_id="t-perm-rb",
                schedule_version_id="w46-draft",
                activity_id="w46-act",
                activity_area_id="w46-area",
                period_id="w46-p1",
                planned_quantity=123.0,
            )
        )
        db.flush()
        raise PermissionError("Cannot commit optimization results into Published schedule version.")

    with pytest.raises(JobConflictError, match="Published"):
        mgr.run_fenced_sync(db, "w46-site", "w46-draft", "test_perm", _perm_runner)
    assert db.query(Task).filter(Task.task_id == "t-perm-rb").first() is None


def test_r1_med3_expired_lease_blocks_commit_even_without_reap(w46_db):
    """Worker whose lease_expires_at passed BEFORE reaper runs must still fail completion fence and roll back."""
    db, engine = w46_db
    mgr = OptimizationJobManager()
    SessionOther = sessionmaker(bind=engine)

    def _expired_runner(_cc, _hook):
        other = SessionOther()
        try:
            job = other.query(OptimizationJob).filter(
                OptimizationJob.schedule_version_id == "w46-draft",
                OptimizationJob.status == "running",
            ).first()
            job.lease_expires_at = dt.datetime.utcnow() - dt.timedelta(seconds=10)
            other.commit()
        finally:
            other.close()
        db.add(
            Task(
                task_id="t-exp-lease",
                schedule_version_id="w46-draft",
                activity_id="w46-act",
                activity_area_id="w46-area",
                period_id="w46-p1",
                planned_quantity=77.0,
            )
        )
        db.flush()
        return {"success": True}

    with pytest.raises(JobConflictError, match="expired|revoked|fenced out"):
        mgr.run_fenced_sync(db, "w46-site", "w46-draft", "test_exp", _expired_runner)
    assert db.query(Task).filter(Task.task_id == "t-exp-lease").first() is None


def test_r1_low9_cancelled_sync_run_persists_cancelled_status(w46_db):
    """Cancelled sync run records status='cancelled' rather than 'failed'."""
    db, _engine = w46_db
    mgr = OptimizationJobManager()
    out = mgr.run_fenced_sync(
        db,
        "w46-site",
        "w46-draft",
        "test_cancel",
        lambda _cc, _hook: {"success": False, "solver_status": "CANCELLED", "diagnostics": ["Cancelled"]},
    )
    assert out["solver_status"] == "CANCELLED"
    job = db.query(OptimizationJob).filter(OptimizationJob.schedule_version_id == "w46-draft").first()
    assert job is not None and job.status == "cancelled"


def test_r2_med1_unsolved_shift_roster_rolls_back_and_fails_lock(w46_db):
    """Dict result with {'solved': False, 'status': 'INFEASIBLE'} must roll back dirty writes & mark lock failed."""
    db, _engine = w46_db
    mgr = OptimizationJobManager()

    def _infeasible_roster(_cc, _hook):
        db.add(
            Task(
                task_id="t-infeas-roster",
                schedule_version_id="w46-draft",
                activity_id="w46-act",
                activity_area_id="w46-area",
                period_id="w46-p1",
                planned_quantity=10.0,
            )
        )
        db.flush()
        return {"solved": False, "persisted": False, "status": "INFEASIBLE"}

    out = mgr.run_fenced_sync(db, "w46-site", "w46-draft", "shift_roster", _infeasible_roster)
    assert out["solved"] is False
    assert db.query(Task).filter(Task.task_id == "t-infeas-roster").first() is None
    job = db.query(OptimizationJob).filter(OptimizationJob.schedule_version_id == "w46-draft").first()
    assert job is not None and job.status == "failed"


def test_r3_med1_run_greedy_error_with_prefixed_solver_status_rolls_back(w46_db):
    """Dict result with {'status': 'error', 'solver_status': 'CBC:INFEASIBLE'} must roll back & fail lock."""
    db, _engine = w46_db
    mgr = OptimizationJobManager()

    def _err_runner(_cc, _hook):
        db.add(
            Task(
                task_id="t-greedy-err",
                schedule_version_id="w46-draft",
                activity_id="w46-act",
                activity_area_id="w46-area",
                period_id="w46-p1",
                planned_quantity=15.0,
            )
        )
        db.flush()
        return {"status": "error", "solver_status": "CBC:INFEASIBLE", "message": "Infeasible"}

    out = mgr.run_fenced_sync(db, "w46-site", "w46-draft", "sync_greedy", _err_runner)
    assert out["status"] == "error"
    assert db.query(Task).filter(Task.task_id == "t-greedy-err").first() is None
    job = db.query(OptimizationJob).filter(OptimizationJob.schedule_version_id == "w46-draft").first()
    assert job is not None and job.status == "failed" and job.lease_expires_at is None
