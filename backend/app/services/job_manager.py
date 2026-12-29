"""
Durable DB-Backed Async Optimization Job Manager (Wave 33 / SOL-7-01/06, Wave 41 / JOB-8-01 Option A).

Runs long OR-Tools MILP solves in background worker threads using isolated
SQLAlchemy sessions while persisting job state in the `optimization_jobs` table
with:
- DB-level partial unique indexes enforcing multi-worker safe per-version active locking
- Idempotency-key deduplication
- PostgreSQL `FOR UPDATE SKIP LOCKED` job claiming (atomic conditional UPDATE fallback on SQLite)
- Monotonic `fencing_token` preventing stale/split-brain workers from overwriting newer state
- Background heartbeat thread renewing `lease_expires_at` and interrupting OR-Tools mid-solve
  via `solver.InterruptSolve()` when cancelled or fenced out
- Automatic stale-lease reaping on startup, `submit_production_job`, `cancel_job`, and sync locks
- Admin `force_fail_job` operational recovery incrementing `fencing_token`
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import logging
import os
import socket
import threading
from typing import Any, Callable, Dict, Optional
import uuid

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import SessionLocal
from ..domain.models_schedule_results import OptimizationJob

_logger = logging.getLogger("mineopt.jobs")

ACTIVE_JOB_STATUSES = ("queued", "running")
DEFAULT_LEASE_SECONDS = max(30, int(os.environ.get("JOB_LEASE_SECONDS", "120")))
HEARTBEAT_INTERVAL_SECONDS = max(1.0, float(os.environ.get("JOB_HEARTBEAT_INTERVAL_SECONDS", "15")))


class JobConflictError(RuntimeError):
    """Raised when an active optimization job already exists for a schedule version."""


class OptimizationJobManager:
    """Thread-pool background job runner backed by the `optimization_jobs` DB table."""

    def __init__(self, max_workers: int = 2):
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="mineopt-solver")
        self._lock = threading.Lock()
        self._worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"

    @property
    def worker_id(self) -> str:
        return self._worker_id

    def reap_stale_jobs(
        self,
        db: Session,
        now: Optional[datetime] = None,
    ) -> int:
        """Reap running jobs whose lease expired so dead workers never stall cancel or submit."""
        ts = now or datetime.utcnow()
        from .tenant_guard import tenant_bypass

        with tenant_bypass(db):
            # Jobs where cancel was already requested resolve directly to cancelled.
            c_res = db.execute(
                update(OptimizationJob)
                .where(
                    OptimizationJob.status == "running",
                    OptimizationJob.lease_expires_at.isnot(None),
                    OptimizationJob.lease_expires_at < ts,
                    OptimizationJob.cancel_requested.is_(True),
                )
                .values(
                    status="cancelled",
                    fencing_token=OptimizationJob.fencing_token + 1,
                    message="Cancelled (worker lease expired)",
                    completed_at=ts,
                    updated_at=ts,
                )
            )
            f_res = db.execute(
                update(OptimizationJob)
                .where(
                    OptimizationJob.status == "running",
                    OptimizationJob.lease_expires_at.isnot(None),
                    OptimizationJob.lease_expires_at < ts,
                    OptimizationJob.cancel_requested.is_(False),
                )
                .values(
                    status="failed",
                    fencing_token=OptimizationJob.fencing_token + 1,
                    error="Worker lease expired (process died or timed out)",
                    message="Worker lease expired (process died or timed out)",
                    completed_at=ts,
                    updated_at=ts,
                )
            )
            reaped = int(c_res.rowcount or 0) + int(f_res.rowcount or 0)
            if reaped > 0:
                db.commit()
                _logger.warning("Reaped %d stale optimization job(s) with expired leases.", reaped)
            else:
                db.rollback()
            return reaped

    def claim_job(
        self,
        db: Session,
        job_id: str,
        worker_id: Optional[str] = None,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        now: Optional[datetime] = None,
    ) -> Optional[int]:
        """Atomically claim a queued job, returning its new monotonic fencing_token or None."""
        ts = now or datetime.utcnow()
        lease_exp = ts + timedelta(seconds=max(1, int(lease_seconds)))
        wid = worker_id or self._worker_id
        dialect = db.get_bind().dialect.name if db.get_bind() is not None else "sqlite"
        from .tenant_guard import tenant_bypass

        with tenant_bypass(db):
            if dialect == "postgresql":
                row = db.execute(
                    select(OptimizationJob)
                    .where(
                        OptimizationJob.job_id == job_id,
                        OptimizationJob.status == "queued",
                        OptimizationJob.cancel_requested.is_(False),
                    )
                    .with_for_update(skip_locked=True)
                ).scalar_one_or_none()
                if row is None:
                    return None
                new_token = int(row.fencing_token or 0) + 1
                row.status = "running"
                row.worker_id = wid
                row.fencing_token = new_token
                row.started_at = ts
                row.heartbeat_at = ts
                row.lease_expires_at = lease_exp
                row.updated_at = ts
                row.progress_pct = 15.0
                row.message = "Running..."
                db.commit()
                return new_token

            # SQLite / generic portable atomic conditional UPDATE
            res = db.execute(
                update(OptimizationJob)
                .where(
                    OptimizationJob.job_id == job_id,
                    OptimizationJob.status == "queued",
                    OptimizationJob.cancel_requested.is_(False),
                )
                .values(
                    status="running",
                    worker_id=wid,
                    fencing_token=OptimizationJob.fencing_token + 1,
                    started_at=ts,
                    heartbeat_at=ts,
                    lease_expires_at=lease_exp,
                    updated_at=ts,
                    progress_pct=15.0,
                    message="Running...",
                )
            )
            if not (res.rowcount and res.rowcount > 0):
                db.rollback()
                return None
            db.commit()
            token = (
                db.query(OptimizationJob.fencing_token)
                .filter(OptimizationJob.job_id == job_id)
                .scalar()
            )
            return int(token) if token is not None else None

    def renew_lease(
        self,
        db: Session,
        job_id: str,
        fencing_token: int,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        now: Optional[datetime] = None,
    ) -> tuple[bool, bool]:
        """Renew lease iff fencing_token matches. Returns (still_owned, cancel_requested)."""
        ts = now or datetime.utcnow()
        lease_exp = ts + timedelta(seconds=max(1, int(lease_seconds)))
        from .tenant_guard import tenant_bypass

        with tenant_bypass(db):
            res = db.execute(
                update(OptimizationJob)
                .where(
                    OptimizationJob.job_id == job_id,
                    OptimizationJob.status == "running",
                    OptimizationJob.fencing_token == fencing_token,
                )
                .values(
                    heartbeat_at=ts,
                    lease_expires_at=lease_exp,
                    updated_at=ts,
                )
            )
            db.commit()
            if not (res.rowcount and res.rowcount > 0):
                return False, True
            cancel_flag = (
                db.query(OptimizationJob.cancel_requested)
                .filter(OptimizationJob.job_id == job_id)
                .scalar()
            )
            return True, bool(cancel_flag)

    def force_fail_job(
        self,
        db: Session,
        job_id: str,
        reason: str = "Force-failed by administrator",
        actor: str = "admin",
    ) -> Optional[Dict[str, Any]]:
        """Admin operational recovery: force-fail active job, bump fencing_token, clear lease."""
        ts = datetime.utcnow()
        msg = f"{reason} (by {actor})"
        from .tenant_guard import tenant_bypass

        with tenant_bypass(db):
            res = db.execute(
                update(OptimizationJob)
                .where(
                    OptimizationJob.job_id == job_id,
                    OptimizationJob.status.in_(ACTIVE_JOB_STATUSES),
                )
                .values(
                    status="failed",
                    cancel_requested=True,
                    fencing_token=OptimizationJob.fencing_token + 1,
                    worker_id=None,
                    lease_expires_at=None,
                    error=msg,
                    message=msg,
                    completed_at=ts,
                    updated_at=ts,
                )
            )
            db.commit()
            if not (res.rowcount and res.rowcount > 0):
                row = self.get_job_row(db, job_id)
                return row.to_dict() if row else None
            db.expire_all()
            refreshed = self.get_job_row(db, job_id)
            return refreshed.to_dict() if refreshed else None

    def acquire_sync_lock(
        self,
        db: Session,
        site_id: str,
        schedule_version_id: str,
        job_type: str = "sync_run",
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
    ) -> tuple[str, int]:
        """Atomically insert a durable running lock row in optimization_jobs for sync /run* endpoints (H-1)."""
        self.reap_stale_jobs(db)
        now = datetime.utcnow()
        job_id = str(uuid.uuid4())
        from .tenant_guard import tenant_bypass

        row = OptimizationJob(
            job_id=job_id,
            site_id=site_id,
            schedule_version_id=schedule_version_id,
            job_type=job_type,
            status="running",
            progress_pct=10.0,
            message=f"Running {job_type}...",
            cancel_requested=False,
            worker_id=self._worker_id,
            fencing_token=1,
            started_at=now,
            heartbeat_at=now,
            lease_expires_at=now + timedelta(seconds=max(30, lease_seconds)),
            created_at=now,
            updated_at=now,
        )
        with tenant_bypass(db):
            db.add(row)
            try:
                db.commit()
            except IntegrityError as exc:
                db.rollback()
                raise JobConflictError(
                    f"An optimization job is already active for schedule version '{schedule_version_id}'."
                ) from exc
        return job_id, 1

    def release_sync_lock(
        self,
        db: Session,
        job_id: str,
        fencing_token: int,
        success: bool,
        message: str = "",
        error: Optional[str] = None,
    ) -> None:
        """Release a durable sync lock row iff our fencing_token still owns it."""
        now = datetime.utcnow()
        from .tenant_guard import tenant_bypass

        try:
            with tenant_bypass(db):
                db.execute(
                    update(OptimizationJob)
                    .where(
                        OptimizationJob.job_id == job_id,
                        OptimizationJob.status == "running",
                        OptimizationJob.fencing_token == fencing_token,
                    )
                    .values(
                        status="completed" if success else "failed",
                        progress_pct=100.0,
                        message=message or ("Completed" if success else (error or "Failed")),
                        error=error,
                        lease_expires_at=None,
                        completed_at=now,
                        updated_at=now,
                    )
                )
                db.commit()
        except Exception:
            db.rollback()

    def sync_lock_heartbeat(
        self,
        job_id: str,
        fencing_token: int,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        heartbeat_interval_seconds: float = HEARTBEAT_INTERVAL_SECONDS,
        session_factory: Optional[Callable[[], Session]] = None,
    ):
        """Context manager renewing a durable sync lock lease on a background thread."""
        from contextlib import contextmanager

        sf = session_factory or SessionLocal

        @contextmanager
        def _cm():
            stop_ev = threading.Event()
            from sqlalchemy.exc import OperationalError as _OpErr

            def _safe_rollback(sess: Session) -> None:
                try:
                    sess.rollback()
                except Exception:
                    pass

            def _loop() -> None:
                while not stop_ev.wait(heartbeat_interval_seconds):
                    hb_db = sf()
                    try:
                        still_owned, _ = self.renew_lease(
                            hb_db, job_id, fencing_token, lease_seconds=lease_seconds
                        )
                        if not still_owned:
                            return
                    except _OpErr:
                        _safe_rollback(hb_db)
                        _logger.debug("Sync lock heartbeat deferred for job %s due to DB lock.", job_id)
                    except Exception:
                        _safe_rollback(hb_db)
                        _logger.exception("Sync lock heartbeat failed for job %s", job_id)
                    finally:
                        hb_db.close()

            t = threading.Thread(target=_loop, daemon=True, name=f"sync-hb-{job_id[:8]}")
            t.start()
            try:
                yield
            finally:
                stop_ev.set()
                t.join(timeout=2.0)

        return _cm()

    def ensure_no_active_job(self, db: Session, schedule_version_id: str) -> None:
        """Reap stale jobs and raise JobConflictError if an active job owns this version."""
        self.reap_stale_jobs(db)
        active = (
            db.query(OptimizationJob)
            .filter(
                OptimizationJob.schedule_version_id == schedule_version_id,
                OptimizationJob.status.in_(ACTIVE_JOB_STATUSES),
            )
            .first()
        )
        if active is not None:
            raise JobConflictError(
                f"An optimization job ({active.job_id}, status={active.status}) "
                f"is already active for schedule version '{schedule_version_id}'."
            )

    def submit_production_job(
        self,
        db: Session,
        site_id: str,
        schedule_version_id: str,
        mode: str = "full",
        session_factory: Callable = SessionLocal,
        calendar_id: Optional[str] = None,
        horizon_start_period_id: Optional[str] = None,
        horizon_end_period_id: Optional[str] = None,
        planning_horizon_id: Optional[str] = None,
        objective_profile_id: Optional[str] = None,
        time_limit_seconds: int = 30,
        coal_value_per_tonne: Optional[float] = None,
        waste_value_per_tonne: Optional[float] = None,
        discount_rate_per_period: Optional[float] = None,
        enforce_full_extraction: bool = False,
        idempotency_key: Optional[str] = None,
        user_ctx: Any = None,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        heartbeat_interval_seconds: float = HEARTBEAT_INTERVAL_SECONDS,
    ) -> Dict[str, Any]:
        clean_idem = (idempotency_key or "").strip() or None
        with self._lock:
            # Inline stale-lease reaping before conflict check so dead workers never permanently lock a version.
            self.reap_stale_jobs(db)

            if clean_idem:
                existing_idem = (
                    db.query(OptimizationJob)
                    .filter(
                        OptimizationJob.site_id == site_id,
                        OptimizationJob.schedule_version_id == schedule_version_id,
                        OptimizationJob.idempotency_key == clean_idem,
                    )
                    .order_by(OptimizationJob.created_at.desc())
                    .first()
                )
                if existing_idem is not None:
                    return existing_idem.to_dict()

            active = (
                db.query(OptimizationJob)
                .filter(
                    OptimizationJob.schedule_version_id == schedule_version_id,
                    OptimizationJob.status.in_(ACTIVE_JOB_STATUSES),
                )
                .first()
            )
            if active is not None:
                raise JobConflictError(
                    f"An optimization job ({active.job_id}, status={active.status}) "
                    f"is already active for schedule version '{schedule_version_id}'."
                )

            job_id = str(uuid.uuid4())
            now = datetime.utcnow()
            eff_params: Dict[str, Any] = {
                "mode": mode,
                "calendar_id": calendar_id,
                "horizon_start_period_id": horizon_start_period_id,
                "horizon_end_period_id": horizon_end_period_id,
                "planning_horizon_id": planning_horizon_id,
                "objective_profile_id": objective_profile_id,
                "time_limit_seconds": time_limit_seconds,
                "coal_value_per_tonne": coal_value_per_tonne,
                "waste_value_per_tonne": waste_value_per_tonne,
                "discount_rate_per_period": discount_rate_per_period,
                "enforce_full_extraction": enforce_full_extraction,
            }
            job_row = OptimizationJob(
                job_id=job_id,
                site_id=site_id,
                schedule_version_id=schedule_version_id,
                job_type=f"production_{mode}",
                status="queued",
                progress_pct=0.0,
                message="Queued",
                cancel_requested=False,
                idempotency_key=clean_idem,
                effective_params=eff_params,
                fencing_token=0,
                created_at=now,
                updated_at=now,
            )
            db.add(job_row)
            try:
                db.commit()
            except IntegrityError as exc:
                db.rollback()
                if clean_idem:
                    existing_idem = (
                        db.query(OptimizationJob)
                        .filter(
                            OptimizationJob.site_id == site_id,
                            OptimizationJob.schedule_version_id == schedule_version_id,
                            OptimizationJob.idempotency_key == clean_idem,
                        )
                        .order_by(OptimizationJob.created_at.desc())
                        .first()
                    )
                    if existing_idem is not None:
                        return existing_idem.to_dict()
                existing_active = (
                    db.query(OptimizationJob)
                    .filter(
                        OptimizationJob.schedule_version_id == schedule_version_id,
                        OptimizationJob.status.in_(ACTIVE_JOB_STATUSES),
                    )
                    .first()
                )
                if existing_active is not None:
                    raise JobConflictError(
                        f"An optimization job is already active for schedule version '{schedule_version_id}'."
                    ) from exc
                raise
            except Exception:
                db.rollback()
                raise
            db.refresh(job_row)
            snapshot = job_row.to_dict()

        def _is_cancel_requested(expected_token: Optional[int]) -> bool:
            check_db = session_factory()
            try:
                from .tenant_guard import tenant_bypass

                with tenant_bypass(check_db):
                    row_s = (
                        check_db.query(
                            OptimizationJob.cancel_requested,
                            OptimizationJob.fencing_token,
                            OptimizationJob.status,
                        )
                        .filter(OptimizationJob.job_id == job_id)
                        .first()
                    )
                if row_s is None:
                    return True
                c_flag, cur_tok, cur_status = row_s
                if bool(c_flag) or cur_status != "running":
                    return True
                if expected_token is not None and int(cur_tok or 0) != int(expected_token):
                    return True
                return False
            finally:
                check_db.close()

        def _update_job_fenced(
            expected_token: Optional[int],
            require_not_cancelled: bool = False,
            require_active: bool = False,
            **fields: Any,
        ) -> bool:
            upd_db = session_factory()
            try:
                from .tenant_guard import tenant_bypass

                fields.setdefault("updated_at", datetime.utcnow())
                with tenant_bypass(upd_db):
                    stmt = update(OptimizationJob).where(OptimizationJob.job_id == job_id)
                    if expected_token is not None:
                        stmt = stmt.where(OptimizationJob.fencing_token == expected_token)
                    if require_not_cancelled:
                        stmt = stmt.where(
                            OptimizationJob.status.in_(ACTIVE_JOB_STATUSES),
                            OptimizationJob.cancel_requested.is_(False),
                        )
                    elif require_active:
                        stmt = stmt.where(OptimizationJob.status.in_(ACTIVE_JOB_STATUSES))
                    res = upd_db.execute(stmt.values(**fields))
                    upd_db.commit()
                    return bool(res.rowcount and res.rowcount > 0)
            finally:
                upd_db.close()

        def _worker() -> None:
            claim_db = session_factory()
            try:
                my_token = self.claim_job(
                    claim_db,
                    job_id,
                    worker_id=self._worker_id,
                    lease_seconds=lease_seconds,
                )
            finally:
                claim_db.close()

            if my_token is None:
                # Only transition a queued+cancelled row; NEVER clobber another worker's running job (M-1)!
                upd_db = session_factory()
                try:
                    from .tenant_guard import tenant_bypass
                    now_c = datetime.utcnow()
                    with tenant_bypass(upd_db):
                        upd_db.execute(
                            update(OptimizationJob)
                            .where(
                                OptimizationJob.job_id == job_id,
                                OptimizationJob.status == "queued",
                                OptimizationJob.cancel_requested.is_(True),
                            )
                            .values(
                                status="cancelled",
                                message="Cancelled before start",
                                completed_at=now_c,
                                updated_at=now_c,
                            )
                        )
                        upd_db.commit()
                finally:
                    upd_db.close()
                return

            # Live OR-Tools solver handle for immediate mid-solve InterruptSolve()
            solver_lock = threading.Lock()
            solver_holder: Dict[str, Any] = {"solver": None}
            hb_stop = threading.Event()

            def _register_solver(solver_obj: Any) -> None:
                with solver_lock:
                    solver_holder["solver"] = solver_obj

            def _interrupt_active_solver() -> None:
                # Hold solver_lock across InterruptSolve() so unregister blocks until complete (M-2)
                with solver_lock:
                    s_obj = solver_holder.get("solver")
                    if s_obj is not None and hasattr(s_obj, "InterruptSolve"):
                        try:
                            s_obj.InterruptSolve()
                        except Exception:
                            pass

            def _heartbeat_loop() -> None:
                from sqlalchemy.exc import OperationalError as _OpErr

                while not hb_stop.wait(heartbeat_interval_seconds):
                    hb_db = session_factory()
                    try:
                        still_owned, should_cancel = self.renew_lease(
                            hb_db, job_id, my_token, lease_seconds=lease_seconds
                        )
                        if not still_owned or should_cancel:
                            _interrupt_active_solver()
                            if not still_owned:
                                return
                    except _OpErr:
                        # SQLite single-writer lock contention during active solve transaction (M-3)
                        hb_db.rollback()
                        _logger.debug("Heartbeat deferred for job %s due to transient DB lock.", job_id)
                    except Exception:
                        hb_db.rollback()
                        _logger.exception("Heartbeat renewal failed for job %s", job_id)
                    finally:
                        hb_db.close()

            hb_thread = threading.Thread(target=_heartbeat_loop, daemon=True, name=f"hb-{job_id[:8]}")
            hb_thread.start()

            work_db = session_factory()
            try:
                from .tenant_guard import bind_tenant_session

                if user_ctx is not None:
                    bind_tenant_session(work_db, user_ctx)
                from .production_optimizer import ProductionScheduleConfig, production_optimizer

                res = production_optimizer.optimize(
                    work_db,
                    ProductionScheduleConfig(
                        site_id=site_id,
                        schedule_version_id=schedule_version_id,
                        mode=mode,
                        calendar_id=calendar_id,
                        horizon_start_period_id=horizon_start_period_id,
                        horizon_end_period_id=horizon_end_period_id,
                        planning_horizon_id=planning_horizon_id,
                        objective_profile_id=objective_profile_id,
                        time_limit_seconds=time_limit_seconds,
                        coal_value_per_tonne=coal_value_per_tonne,
                        waste_value_per_tonne=waste_value_per_tonne,
                        discount_rate_per_period=discount_rate_per_period,
                        enforce_full_extraction=enforce_full_extraction,
                    ),
                    commit=False,
                    cancel_check=lambda: _is_cancel_requested(my_token),
                    solver_register_hook=_register_solver,
                )

                resolved_params = dict(eff_params)
                if res.resolved_calendar_id:
                    resolved_params["resolved_calendar_id"] = res.resolved_calendar_id
                if res.resolved_horizon_start_period_id:
                    resolved_params["resolved_horizon_start_period_id"] = res.resolved_horizon_start_period_id
                if res.resolved_horizon_end_period_id:
                    resolved_params["resolved_horizon_end_period_id"] = res.resolved_horizon_end_period_id

                if _is_cancel_requested(my_token) or res.solver_status == "CANCELLED":
                    work_db.rollback()
                    _update_job_fenced(
                        expected_token=my_token,
                        require_active=True,
                        status="cancelled",
                        message="Cancelled by user (changes rolled back)",
                        effective_params=resolved_params,
                        completed_at=datetime.utcnow(),
                    )
                elif res.success:
                    # Fenced atomic commit in work_db so tasks/flows & job status commit together
                    # and a reaped/split-brain worker CANNOT overwrite newer state.
                    from .tenant_guard import tenant_bypass

                    now_done = datetime.utcnow()
                    with tenant_bypass(work_db):
                        claim_stmt = (
                            update(OptimizationJob)
                            .where(
                                OptimizationJob.job_id == job_id,
                                OptimizationJob.status == "running",
                                OptimizationJob.fencing_token == my_token,
                                OptimizationJob.cancel_requested.is_(False),
                            )
                            .values(
                                status="completed",
                                progress_pct=100.0,
                                message=f"Completed: {res.total_tonnes:,.1f} t",
                                effective_params=resolved_params,
                                result={
                                    "success": True,
                                    "solver_status": res.solver_status,
                                    "tasks_created": res.tasks_created,
                                    "total_tonnes": res.total_tonnes,
                                    "coal_tonnes": res.coal_tonnes,
                                    "waste_tonnes": res.waste_tonnes,
                                    "total_penalty": res.total_penalty,
                                    "opening_tonnes": res.opening_tonnes,
                                    "unmined_closing_tonnes": res.unmined_closing_tonnes,
                                    "mass_conservation_verified": res.mass_conservation_verified,
                                    "valuation_source": res.valuation_source,
                                    "effective_params": resolved_params,
                                },
                                completed_at=now_done,
                                updated_at=now_done,
                            )
                        )
                        claimed_res = work_db.execute(claim_stmt)
                        claimed = bool(claimed_res.rowcount and claimed_res.rowcount > 0)
                    if not claimed:
                        work_db.rollback()
                        _update_job_fenced(
                            expected_token=my_token,
                            require_active=True,
                            status="cancelled",
                            message="Cancelled by user (changes rolled back)",
                            effective_params=resolved_params,
                            completed_at=now_done,
                        )
                    else:
                        work_db.commit()
                else:
                    work_db.rollback()
                    err_msg = "; ".join(res.diagnostics)
                    updated = _update_job_fenced(
                        expected_token=my_token,
                        require_not_cancelled=True,
                        status="failed",
                        error=err_msg,
                        message=err_msg or "Solver failed",
                        effective_params=resolved_params,
                        completed_at=datetime.utcnow(),
                    )
                    if not updated:
                        _update_job_fenced(
                            expected_token=my_token,
                            require_active=True,
                            status="cancelled",
                            message="Cancelled by user (changes rolled back)",
                            effective_params=resolved_params,
                            completed_at=datetime.utcnow(),
                        )
            except Exception as exc:
                try:
                    work_db.rollback()
                except Exception:
                    pass
                if _is_cancel_requested(my_token):
                    _update_job_fenced(
                        expected_token=my_token,
                        require_active=True,
                        status="cancelled",
                        message="Cancelled by user (changes rolled back)",
                        completed_at=datetime.utcnow(),
                    )
                else:
                    _update_job_fenced(
                        expected_token=my_token,
                        require_active=True,
                        status="failed",
                        error=str(exc),
                        message=str(exc),
                        completed_at=datetime.utcnow(),
                    )
            finally:
                hb_stop.set()
                hb_thread.join(timeout=2.0)
                try:
                    from .tenant_guard import unbind_tenant_session

                    unbind_tenant_session(work_db)
                except Exception:
                    pass
                work_db.close()

        try:
            self._executor.submit(_worker)
        except Exception as exc:
            _update_job_fenced(
                expected_token=None,
                status="failed",
                error=f"Failed to enqueue optimization job: {exc}",
                message=f"Failed to enqueue optimization job: {exc}",
                completed_at=datetime.utcnow(),
            )
            raise
        return snapshot

    def get_job_row(self, db: Session, job_id: str) -> Optional[OptimizationJob]:
        return (
            db.query(OptimizationJob)
            .filter(OptimizationJob.job_id == job_id)
            .first()
        )

    def get_job(self, db: Session, job_id: str) -> Optional[Dict[str, Any]]:
        row = self.get_job_row(db, job_id)
        return row.to_dict() if row else None

    def cancel_job(self, db: Session, job_id: str) -> Optional[Dict[str, Any]]:
        # Inline stale-lease reaping so cancelling a dead-worker job resolves immediately.
        self.reap_stale_jobs(db)
        row = self.get_job_row(db, job_id)
        if not row:
            return None
        if row.status not in ACTIVE_JOB_STATUSES:
            return row.to_dict()
        now = datetime.utcnow()
        q_res = db.execute(
            update(OptimizationJob)
            .where(OptimizationJob.job_id == job_id, OptimizationJob.status == "queued")
            .values(
                cancel_requested=True,
                status="cancelled",
                message="Cancelled",
                completed_at=now,
                updated_at=now,
            )
        )
        if not (q_res.rowcount and q_res.rowcount > 0):
            db.execute(
                update(OptimizationJob)
                .where(OptimizationJob.job_id == job_id, OptimizationJob.status == "running")
                .values(cancel_requested=True, updated_at=now)
            )
        db.commit()
        db.expire_all()
        refreshed = self.get_job_row(db, job_id)
        return refreshed.to_dict() if refreshed else None


job_manager = OptimizationJobManager()
