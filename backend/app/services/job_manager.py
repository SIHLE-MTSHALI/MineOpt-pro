"""
Durable DB-Backed Async Optimization Job Manager (Wave 33 / SOL-7-01/06).

Runs long OR-Tools MILP solves in background worker threads using isolated
SQLAlchemy sessions while persisting job state in the `optimization_jobs` table
with DB-level partial unique indexes enforcing multi-worker safe per-version
active-job locking, idempotency-key deduplication, atomic cancel transitions,
and full transaction rollback on cancellation.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import threading
from typing import Any, Callable, Dict, Optional
import uuid

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import SessionLocal
from ..domain.models_schedule_results import OptimizationJob

ACTIVE_JOB_STATUSES = ("queued", "running")


class JobConflictError(RuntimeError):
    """Raised when an active optimization job already exists for a schedule version."""


class OptimizationJobManager:
    """Thread-pool background job runner backed by the `optimization_jobs` DB table."""

    def __init__(self, max_workers: int = 2):
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="mineopt-solver")
        self._lock = threading.Lock()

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
    ) -> Dict[str, Any]:
        clean_idem = (idempotency_key or "").strip() or None
        with self._lock:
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
                created_at=datetime.utcnow(),
            )
            db.add(job_row)
            try:
                db.commit()
            except IntegrityError as exc:
                db.rollback()
                # Multi-worker race: resolve either idempotent replay or active-version conflict.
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

        def _is_cancel_requested() -> bool:
            check_db = session_factory()
            try:
                from .tenant_guard import tenant_bypass

                with tenant_bypass(check_db):
                    flag = (
                        check_db.query(OptimizationJob.cancel_requested)
                        .filter(OptimizationJob.job_id == job_id)
                        .scalar()
                    )
                return bool(flag)
            finally:
                check_db.close()

        def _update_job_atomic(
            require_not_cancelled: bool = False,
            require_active: bool = False,
            **fields: Any,
        ) -> bool:
            upd_db = session_factory()
            try:
                from .tenant_guard import tenant_bypass

                with tenant_bypass(upd_db):
                    stmt = update(OptimizationJob).where(OptimizationJob.job_id == job_id)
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
            if not _update_job_atomic(
                require_not_cancelled=True,
                status="running",
                progress_pct=15.0,
                message=f"Running OR-Tools MILP ({mode})...",
            ):
                _update_job_atomic(
                    require_active=True,
                    status="cancelled",
                    message="Cancelled before start",
                    completed_at=datetime.utcnow(),
                )
                return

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
                    cancel_check=_is_cancel_requested,
                )

                resolved_params = dict(eff_params)
                if res.resolved_calendar_id:
                    resolved_params["resolved_calendar_id"] = res.resolved_calendar_id
                if res.resolved_horizon_start_period_id:
                    resolved_params["resolved_horizon_start_period_id"] = res.resolved_horizon_start_period_id
                if res.resolved_horizon_end_period_id:
                    resolved_params["resolved_horizon_end_period_id"] = res.resolved_horizon_end_period_id

                if _is_cancel_requested() or res.solver_status == "CANCELLED":
                    work_db.rollback()
                    _update_job_atomic(
                        status="cancelled",
                        message="Cancelled by user (changes rolled back)",
                        effective_params=resolved_params,
                        completed_at=datetime.utcnow(),
                    )
                elif res.success:
                    # Atomically claim completion IN work_db so tasks/flows and job status commit together
                    # (single ACID transaction on PostgreSQL and zero self-deadlock on SQLite).
                    from .tenant_guard import tenant_bypass

                    with tenant_bypass(work_db):
                        claim_stmt = (
                            update(OptimizationJob)
                            .where(
                                OptimizationJob.job_id == job_id,
                                OptimizationJob.status.in_(ACTIVE_JOB_STATUSES),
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
                                completed_at=datetime.utcnow(),
                            )
                        )
                        claimed_res = work_db.execute(claim_stmt)
                        claimed = bool(claimed_res.rowcount and claimed_res.rowcount > 0)
                    if not claimed:
                        work_db.rollback()
                        _update_job_atomic(
                            require_active=True,
                            status="cancelled",
                            message="Cancelled by user (changes rolled back)",
                            effective_params=resolved_params,
                            completed_at=datetime.utcnow(),
                        )
                    else:
                        work_db.commit()
                else:
                    work_db.rollback()
                    err_msg = "; ".join(res.diagnostics)
                    updated = _update_job_atomic(
                        require_not_cancelled=True,
                        status="failed",
                        error=err_msg,
                        message=err_msg or "Solver failed",
                        effective_params=resolved_params,
                        completed_at=datetime.utcnow(),
                    )
                    if not updated:
                        _update_job_atomic(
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
                if _is_cancel_requested():
                    _update_job_atomic(
                        require_active=True,
                        status="cancelled",
                        message="Cancelled by user (changes rolled back)",
                        completed_at=datetime.utcnow(),
                    )
                else:
                    _update_job_atomic(
                        require_active=True,
                        status="failed",
                        error=str(exc),
                        message=str(exc),
                        completed_at=datetime.utcnow(),
                    )
            finally:
                try:
                    from .tenant_guard import unbind_tenant_session

                    unbind_tenant_session(work_db)
                except Exception:
                    pass
                work_db.close()

        try:
            self._executor.submit(_worker)
        except Exception as exc:
            _update_job_atomic(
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
        row = self.get_job_row(db, job_id)
        if not row:
            return None
        if row.status not in ACTIVE_JOB_STATUSES:
            return row.to_dict()
        # Atomic conditional UPDATEs prevent racing with worker queued->running or running->completed transitions.
        q_res = db.execute(
            update(OptimizationJob)
            .where(OptimizationJob.job_id == job_id, OptimizationJob.status == "queued")
            .values(
                cancel_requested=True,
                status="cancelled",
                message="Cancelled",
                completed_at=datetime.utcnow(),
            )
        )
        if not (q_res.rowcount and q_res.rowcount > 0):
            db.execute(
                update(OptimizationJob)
                .where(OptimizationJob.job_id == job_id, OptimizationJob.status == "running")
                .values(cancel_requested=True)
            )
        db.commit()
        db.expire_all()
        refreshed = self.get_job_row(db, job_id)
        return refreshed.to_dict() if refreshed else None


job_manager = OptimizationJobManager()
