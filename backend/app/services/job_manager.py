"""
Async Optimization Job Manager (Phase 5).

Runs long OR-Tools MILP / CP-SAT solves in background worker threads using isolated
SQLAlchemy sessions (compatible with single-machine Windows and Docker/PostgreSQL),
reporting live progress %, status, cancellation flag, and final result summary.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
import threading
from typing import Any, Callable, Dict, Optional
import uuid

from ..database import SessionLocal


@dataclass
class JobState:
    job_id: str
    job_type: str
    site_id: str
    schedule_version_id: str
    status: str = "queued"  # queued | running | completed | failed | cancelled
    progress_pct: float = 0.0
    message: str = "Queued"
    cancelled: bool = False
    effective_params: Optional[Dict[str, Any]] = None
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    completed_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "job_id": self.job_id,
            "job_type": self.job_type,
            "site_id": self.site_id,
            "schedule_version_id": self.schedule_version_id,
            "status": self.status,
            "progress_pct": self.progress_pct,
            "message": self.message,
            "effective_params": self.effective_params,
            "result": self.result,
            "error": self.error,
            "created_at": self.created_at,
            "completed_at": self.completed_at,
        }


class OptimizationJobManager:
    """Thread-pool background job runner for long optimization solves."""

    def __init__(self, max_workers: int = 2):
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="mineopt-solver")
        self._lock = threading.Lock()
        self._jobs: Dict[str, JobState] = {}

    def submit_production_job(
        self,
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
        user_ctx: Any = None,
    ) -> JobState:
        job_id = str(uuid.uuid4())
        eff_params = {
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
        state = JobState(
            job_id=job_id,
            job_type=f"production_{mode}",
            site_id=site_id,
            schedule_version_id=schedule_version_id,
            effective_params=eff_params,
        )
        with self._lock:
            self._jobs[job_id] = state

        def _worker():
            with self._lock:
                if state.cancelled:
                    state.status = "cancelled"
                    state.message = "Cancelled before start"
                    return
                state.status = "running"
                state.progress_pct = 15.0
                state.message = f"Running OR-Tools MILP ({mode})..."

            db = session_factory()
            try:
                from .tenant_guard import bind_tenant_session, unbind_tenant_session

                if user_ctx is not None:
                    bind_tenant_session(db, user_ctx)
                from .production_optimizer import ProductionScheduleConfig, production_optimizer

                res = production_optimizer.optimize(
                    db,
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
                )
                with self._lock:
                    if state.cancelled:
                        try:
                            db.rollback()
                        except Exception:
                            pass
                        state.status = "cancelled"
                        state.message = "Cancelled by user"
                    elif res.success:
                        state.status = "completed"
                        state.progress_pct = 100.0
                        state.message = f"Completed: {res.total_tonnes:,.1f} t"
                        state.result = {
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
                            "effective_params": eff_params,
                        }
                    else:
                        state.status = "failed"
                        state.error = "; ".join(res.diagnostics)
                        state.message = state.error or "Solver failed"
                    state.completed_at = datetime.now(timezone.utc).isoformat()
            except Exception as exc:
                with self._lock:
                    state.status = "failed"
                    state.error = str(exc)
                    state.message = str(exc)
                    state.completed_at = datetime.now(timezone.utc).isoformat()
            finally:
                try:
                    from .tenant_guard import unbind_tenant_session

                    unbind_tenant_session(db)
                except Exception:
                    pass
                db.close()

        self._executor.submit(_worker)
        return state

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.to_dict() if job else None

    def cancel_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            job.cancelled = True
            if job.status == "queued":
                job.status = "cancelled"
                job.message = "Cancelled"
            return job.to_dict()


job_manager = OptimizationJobManager()
