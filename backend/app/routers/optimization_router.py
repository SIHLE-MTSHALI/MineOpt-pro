"""
Optimization Router - Scheduling Engine API Endpoints

Provides endpoints for:
- Fast Pass: Quick scheduling for interactive editing (<5 seconds)
- Full Pass: Complete optimization with all constraints (async)
- Status polling for long-running optimizations
- Decision explanations for transparency
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, sessionmaker
from ..database import get_db
from ..services.optimization_service import optimizer
from ..services.schedule_engine import ScheduleEngine, ScheduleRunConfig
from ..services.job_manager import JobConflictError, job_manager
from ..services.security import (
    UserContext,
    assert_site_access,
    get_current_user,
    require_role,
    user_can_write_site,
)
from ..domain.models_scheduling import ScheduleVersion
from ..domain.models_schedule_results import ScheduleRunRequest, DecisionExplanation
from pydantic import BaseModel, Field
from ..schemas.base import FiniteBaseModel
from typing import Literal, Optional, List

router = APIRouter(prefix="/optimization", tags=["Optimization"])


class OptimizationRequest(FiniteBaseModel):
    """Request body for optimization runs."""
    site_id: str
    schedule_version_id: str
    horizon_start_period_id: Optional[str] = None
    horizon_end_period_id: Optional[str] = None
    calendar_id: Optional[str] = None
    planning_horizon_id: Optional[str] = None
    objective_profile_id: Optional[str] = None
    time_limit_seconds: Optional[float] = Field(default=None, gt=0.0, le=600.0)
    coal_value_per_tonne: Optional[float] = None
    waste_value_per_tonne: Optional[float] = None
    discount_rate_per_period: Optional[float] = None
    enforce_full_extraction: bool = False
    idempotency_key: Optional[str] = None


class OptimizationResponse(FiniteBaseModel):
    """Response from optimization run."""
    success: bool
    schedule_version_id: str
    tasks_created: int
    flows_created: int
    total_tonnes: float
    total_cost: float
    total_benefit: float
    total_penalty: float
    diagnostics: List[str]
    explanation_count: int
    solver_status: Optional[str] = None
    mass_conservation_verified: bool = False
    valuation_source: str = "default_fallback"
    opening_tonnes: float = 0.0
    unmined_closing_tonnes: float = 0.0
    solver_objective_value: float = 0.0


class RunStatusResponse(FiniteBaseModel):
    """Status of an async optimization run."""
    request_id: str
    status: str
    progress_percent: float
    schedule_type: str


class AsyncJobRequest(FiniteBaseModel):
    """Request to launch an asynchronous OR-Tools optimization job."""
    site_id: str
    schedule_version_id: str
    mode: Literal["fast", "full"] = "full"
    calendar_id: Optional[str] = None
    horizon_start_period_id: Optional[str] = None
    horizon_end_period_id: Optional[str] = None
    planning_horizon_id: Optional[str] = None
    objective_profile_id: Optional[str] = None
    time_limit_seconds: int = Field(30, ge=1, le=600)
    coal_value_per_tonne: Optional[float] = None
    waste_value_per_tonne: Optional[float] = None
    discount_rate_per_period: Optional[float] = None
    enforce_full_extraction: bool = False
    idempotency_key: Optional[str] = None


def _validate_version_for_site(db: Session, version_id: str, site_id: str) -> ScheduleVersion:
    version = (
        db.query(ScheduleVersion)
        .filter(ScheduleVersion.version_id == version_id)
        .first()
    )
    if not version:
        raise HTTPException(status_code=404, detail="Schedule version not found")
    if version.site_id != site_id:
        raise HTTPException(status_code=422, detail="Schedule version does not belong to site_id")
    if (version.status or "").strip().lower() == "published":
        raise HTTPException(
            status_code=409,
            detail="Published schedule versions are immutable. Fork a Draft version instead.",
        )
    return version


# Legacy endpoint for backwards compatibility
@router.post("/run")
def run_optimization_legacy(request: OptimizationRequest, db: Session = Depends(get_db)):
    """
    [LEGACY] Run basic greedy optimization.
    Use /run-fast or /run-full for new implementations.
    """
    _validate_version_for_site(db, request.schedule_version_id, request.site_id)
    try:
        lock_id, lock_tok = job_manager.acquire_sync_lock(
            db, request.site_id, request.schedule_version_id, job_type="sync_greedy"
        )
    except JobConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    lock_released = False
    try:
        with job_manager.sync_lock_heartbeat(lock_id, lock_tok):
            res = optimizer.run_greedy(db, request.site_id, request.schedule_version_id)
        greedy_ok = not (isinstance(res, dict) and str(res.get("status", "")).lower() in {"error", "failed"})
        job_manager.release_sync_lock(
            db, lock_id, lock_tok,
            success=greedy_ok,
            message="Completed greedy run" if greedy_ok else "Greedy run failed",
            error=None if greedy_ok else str(res.get("message") or res.get("error") or "Greedy run failed"),
        )
        lock_released = True
        return res
    except ValueError as exc:
        db.rollback()
        job_manager.release_sync_lock(db, lock_id, lock_tok, success=False, error=str(exc))
        lock_released = True
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        db.rollback()
        job_manager.release_sync_lock(db, lock_id, lock_tok, success=False, error=str(exc))
        lock_released = True
        raise
    finally:
        if not lock_released:
            job_manager.release_sync_lock(db, lock_id, lock_tok, success=False, error="Aborted")


@router.post("/run-fast", response_model=OptimizationResponse)
def run_fast_pass(request: OptimizationRequest, db: Session = Depends(get_db)):
    """
    Quick schedule generation for interactive editing (<5s time limit).
    """
    _validate_version_for_site(db, request.schedule_version_id, request.site_id)
    config = ScheduleRunConfig(
        site_id=request.site_id,
        schedule_version_id=request.schedule_version_id,
        horizon_start_period_id=request.horizon_start_period_id,
        horizon_end_period_id=request.horizon_end_period_id,
        calendar_id=request.calendar_id,
        planning_horizon_id=request.planning_horizon_id,
        objective_profile_id=request.objective_profile_id,
        time_limit_seconds=request.time_limit_seconds,
        coal_value_per_tonne=request.coal_value_per_tonne,
        waste_value_per_tonne=request.waste_value_per_tonne,
        discount_rate_per_period=request.discount_rate_per_period,
        enforce_full_extraction=request.enforce_full_extraction,
    )
    engine = ScheduleEngine(db)
    try:
        lock_id, lock_tok = job_manager.acquire_sync_lock(
            db, request.site_id, request.schedule_version_id, job_type="sync_fast_pass"
        )
    except JobConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    run_id = None
    lock_released = False
    try:
        try:
            run_request = engine.create_run_request(config, "FastPass")
            run_id = run_request.request_id
        except ValueError as exc:
            db.rollback()
            job_manager.release_sync_lock(db, lock_id, lock_tok, success=False, error=str(exc))
            lock_released = True
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        with job_manager.sync_lock_heartbeat(lock_id, lock_tok):
            result = engine.run_fast_pass(config)
        engine.update_run_status(
            run_id,
            "Complete" if result.success else "Failed",
            100.0,
            stage="Done",
            summary_stats={
                "tasks_created": result.tasks_created,
                "flows_created": result.flows_created,
                "total_tonnes": result.total_tonnes,
                "diagnostics": result.diagnostics,
            },
        )
        job_manager.release_sync_lock(
            db, lock_id, lock_tok, success=bool(result.success),
            message=f"Completed FastPass ({result.total_tonnes:,.1f} t)" if result.success else "FastPass failed",
            error=None if result.success else "; ".join(result.diagnostics or []),
        )
        lock_released = True
    except HTTPException as exc:
        if not lock_released:
            job_manager.release_sync_lock(db, lock_id, lock_tok, success=False, error=str(exc.detail))
            lock_released = True
        raise
    except Exception as exc:
        db.rollback()
        if run_id is not None:
            try:
                engine.update_run_status(run_id, "Failed", 100.0, stage="Failed", error_message=str(exc))
            except Exception:
                db.rollback()
        job_manager.release_sync_lock(db, lock_id, lock_tok, success=False, error=str(exc))
        lock_released = True
        raise
    finally:
        if not lock_released:
            job_manager.release_sync_lock(db, lock_id, lock_tok, success=False, error="Aborted")
    
    return OptimizationResponse(
        success=result.success,
        schedule_version_id=result.schedule_version_id,
        tasks_created=result.tasks_created,
        flows_created=result.flows_created,
        total_tonnes=result.total_tonnes,
        total_cost=result.total_cost,
        total_benefit=result.total_benefit,
        total_penalty=result.total_penalty,
        diagnostics=result.diagnostics,
        explanation_count=result.explanation_count,
        solver_status=result.solver_status,
        mass_conservation_verified=result.mass_conservation_verified,
        valuation_source=result.valuation_source,
        opening_tonnes=result.opening_tonnes,
        unmined_closing_tonnes=result.unmined_closing_tonnes,
        solver_objective_value=result.solver_objective_value,
    )


# Dead execute_full_pass_background removed (Wave 33: replaced by DB-backed job_manager).


@router.post("/run-full")
def run_full_pass(
    request: OptimizationRequest, 
    db: Session = Depends(get_db)
):
    """Full OR-Tools MILP optimization run with all constraints."""
    _validate_version_for_site(db, request.schedule_version_id, request.site_id)
    config = ScheduleRunConfig(
        site_id=request.site_id,
        schedule_version_id=request.schedule_version_id,
        horizon_start_period_id=request.horizon_start_period_id,
        horizon_end_period_id=request.horizon_end_period_id,
        calendar_id=request.calendar_id,
        planning_horizon_id=request.planning_horizon_id,
        objective_profile_id=request.objective_profile_id,
        time_limit_seconds=request.time_limit_seconds,
        coal_value_per_tonne=request.coal_value_per_tonne,
        waste_value_per_tonne=request.waste_value_per_tonne,
        discount_rate_per_period=request.discount_rate_per_period,
        enforce_full_extraction=request.enforce_full_extraction,
    )
    engine = ScheduleEngine(db)
    try:
        lock_id, lock_tok = job_manager.acquire_sync_lock(
            db, request.site_id, request.schedule_version_id, job_type="sync_full_pass"
        )
    except JobConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    run_id = None
    lock_released = False
    try:
        try:
            run_request = engine.create_run_request(config, "FullPass")
            run_id = run_request.request_id
        except ValueError as exc:
            db.rollback()
            job_manager.release_sync_lock(db, lock_id, lock_tok, success=False, error=str(exc))
            lock_released = True
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        with job_manager.sync_lock_heartbeat(lock_id, lock_tok):
            result = engine.run_full_pass(config)
        engine.update_run_status(
            run_id,
            "Complete" if result.success else "Failed",
            100.0,
            stage="Done",
            summary_stats={
                "tasks_created": result.tasks_created,
                "flows_created": result.flows_created,
                "total_tonnes": result.total_tonnes,
                "total_penalty": result.total_penalty,
                "valuation_source": result.valuation_source,
                "mass_conservation_verified": result.mass_conservation_verified,
                "opening_tonnes": result.opening_tonnes,
                "unmined_closing_tonnes": result.unmined_closing_tonnes,
                "solver_status": result.solver_status,
                "diagnostics": result.diagnostics,
            },
        )
        job_manager.release_sync_lock(
            db, lock_id, lock_tok, success=bool(result.success),
            message=f"Completed FullPass ({result.total_tonnes:,.1f} t)" if result.success else "FullPass failed",
            error=None if result.success else "; ".join(result.diagnostics or []),
        )
        lock_released = True
    except HTTPException as exc:
        if not lock_released:
            job_manager.release_sync_lock(db, lock_id, lock_tok, success=False, error=str(exc.detail))
            lock_released = True
        raise
    except Exception as exc:
        db.rollback()
        if run_id is not None:
            try:
                engine.update_run_status(run_id, "Failed", 100.0, stage="Failed", error_message=str(exc))
            except Exception:
                db.rollback()
        job_manager.release_sync_lock(db, lock_id, lock_tok, success=False, error=str(exc))
        lock_released = True
        raise
    finally:
        if not lock_released:
            job_manager.release_sync_lock(db, lock_id, lock_tok, success=False, error="Aborted")

    return {
        "run_id": run_request.request_id,
        "status": "Complete" if result.success else "Failed",
        "success": result.success,
        "solver_status": result.solver_status,
        "tasks_created": result.tasks_created,
        "flows_created": result.flows_created,
        "total_tonnes": result.total_tonnes,
        "total_cost": result.total_cost,
        "total_benefit": result.total_benefit,
        "total_penalty": result.total_penalty,
        "opening_tonnes": result.opening_tonnes,
        "unmined_closing_tonnes": result.unmined_closing_tonnes,
        "mass_conservation_verified": result.mass_conservation_verified,
        "valuation_source": result.valuation_source,
        "solver_objective_value": result.solver_objective_value,
        "explanation_count": result.explanation_count,
        "diagnostics": result.diagnostics,
        "result": {
            "tasks_created": result.tasks_created,
            "flows_created": result.flows_created,
            "total_tonnes": result.total_tonnes,
            "total_penalty": result.total_penalty,
            "opening_tonnes": result.opening_tonnes,
            "unmined_closing_tonnes": result.unmined_closing_tonnes,
            "mass_conservation_verified": result.mass_conservation_verified,
            "valuation_source": result.valuation_source,
            "solver_status": result.solver_status,
            "diagnostics": result.diagnostics,
        }
    }


@router.get("/status/{run_id}", response_model=RunStatusResponse)
def get_run_status(run_id: str, db: Session = Depends(get_db)):
    """
    Poll for optimization run progress.
    
    Returns current status and progress percentage.
    """
    run_request = db.query(ScheduleRunRequest)\
        .filter(ScheduleRunRequest.request_id == run_id)\
        .first()
    
    if not run_request:
        raise HTTPException(status_code=404, detail="Run request not found")
    
    return RunStatusResponse(
        request_id=run_request.request_id,
        status=run_request.status,
        progress_percent=run_request.progress_percent or 0,
        schedule_type=run_request.schedule_type
    )


@router.get("/explanations/{schedule_version_id}")
@router.get("/explain/{schedule_version_id}")
def get_explanations(
    schedule_version_id: str, 
    period_id: Optional[str] = None,
    decision_type: Optional[str] = None,
    db: Session = Depends(get_db)
):
    """
    Get decision explanations for a schedule.
    
    Explanations document why the optimizer made specific decisions,
    including quality constraint violations and alternative routes considered.
    
    Args:
        schedule_version_id: The schedule to get explanations for
        period_id: Optional filter by period
        decision_type: Optional filter by type (Routing, Blend, Cutpoint, RateReduction)
    """
    query = db.query(DecisionExplanation)\
        .filter(DecisionExplanation.schedule_version_id == schedule_version_id)
    
    if period_id:
        query = query.filter(DecisionExplanation.period_id == period_id)
    
    if decision_type:
        query = query.filter(DecisionExplanation.decision_type == decision_type)
    
    explanations = query.all()
    
    return {
        "schedule_version_id": schedule_version_id,
        "explanation_count": len(explanations),
        "explanations": [
            {
                "explanation_id": e.explanation_id,
                "period_id": e.period_id,
                "decision_type": e.decision_type,
                "summary": e.summary_text,
                "total_penalty": e.total_penalty,
                "binding_constraints": e.binding_constraints
            }
            for e in explanations
        ]
    }


@router.post("/jobs")
def submit_optimization_job(request: AsyncJobRequest, db: Session = Depends(get_db)):
    """Submit a non-blocking OR-Tools optimization job with full preflight and parameter forwarding (SIX-02)."""
    _validate_version_for_site(db, request.schedule_version_id, request.site_id)

    config = ScheduleRunConfig(
        site_id=request.site_id,
        schedule_version_id=request.schedule_version_id,
        horizon_start_period_id=request.horizon_start_period_id,
        horizon_end_period_id=request.horizon_end_period_id,
        calendar_id=request.calendar_id,
        planning_horizon_id=request.planning_horizon_id,
        objective_profile_id=request.objective_profile_id,
        time_limit_seconds=request.time_limit_seconds,
        coal_value_per_tonne=request.coal_value_per_tonne,
        waste_value_per_tonne=request.waste_value_per_tonne,
        discount_rate_per_period=request.discount_rate_per_period,
        enforce_full_extraction=request.enforce_full_extraction,
    )
    engine = ScheduleEngine(db)
    try:
        # Preflight validate calendar & horizon BEFORE queueing so invalid requests return 422 immediately.
        engine.validate_calendar_and_horizon(config)
    except AttributeError:
        try:
            engine.create_run_request(config, "FastPass" if request.mode == "fast" else "FullPass")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    user_ctx = db.info.get("tenant_user")
    bound_factory = sessionmaker(autocommit=False, autoflush=False, bind=db.get_bind())
    from ..services.job_manager import JobConflictError

    try:
        job_dict = job_manager.submit_production_job(
            db=db,
            site_id=request.site_id,
            schedule_version_id=request.schedule_version_id,
            mode=request.mode,
            session_factory=bound_factory,
            calendar_id=request.calendar_id,
            horizon_start_period_id=request.horizon_start_period_id,
            horizon_end_period_id=request.horizon_end_period_id,
            planning_horizon_id=request.planning_horizon_id,
            objective_profile_id=request.objective_profile_id,
            time_limit_seconds=request.time_limit_seconds,
            coal_value_per_tonne=request.coal_value_per_tonne,
            waste_value_per_tonne=request.waste_value_per_tonne,
            discount_rate_per_period=request.discount_rate_per_period,
            enforce_full_extraction=request.enforce_full_extraction,
            idempotency_key=request.idempotency_key,
            user_ctx=user_ctx,
        )
    except JobConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return job_dict


@router.get("/jobs/{job_id}")
def get_optimization_job(
    job_id: str,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Get progress, status, and result of a DB-backed async optimization job (tenant-scoped)."""
    row = job_manager.get_job_row(db, job_id)
    if not row:
        raise HTTPException(status_code=404, detail="Optimization job not found")
    assert_site_access(db, current_user, row.site_id, resource_type="optimization_job", resource_id=job_id)
    return row.to_dict()


@router.post("/jobs/{job_id}/cancel")
def cancel_optimization_job(
    job_id: str,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Cancel an in-flight or queued optimization job (write-authorized site access required)."""
    row = job_manager.get_job_row(db, job_id)
    if not row:
        raise HTTPException(status_code=404, detail="Optimization job not found")
    assert_site_access(db, current_user, row.site_id, resource_type="optimization_job", resource_id=job_id)
    if not user_can_write_site(db, current_user, row.site_id):
        raise HTTPException(status_code=403, detail="Cancelling optimization jobs requires write access to this site")
    cancelled = job_manager.cancel_job(db, job_id)
    if cancelled is None:
        raise HTTPException(status_code=404, detail="Optimization job not found")
    return cancelled


class ForceFailJobRequest(FiniteBaseModel):
    reason: str = Field(default="Force-failed by administrator", min_length=1, max_length=500)


@router.post("/jobs/{job_id}/force-fail")
def force_fail_optimization_job(
    job_id: str,
    body: Optional[ForceFailJobRequest] = None,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(require_role("admin")),
):
    """Admin operational recovery: force-fail a stuck job and bump its fencing token."""
    row = job_manager.get_job_row(db, job_id)
    if not row:
        raise HTTPException(status_code=404, detail="Optimization job not found")
    assert_site_access(db, current_user, row.site_id, resource_type="optimization_job", resource_id=job_id)
    reason = body.reason if body is not None else "Force-failed by administrator"
    failed = job_manager.force_fail_job(db, job_id, reason=reason, actor=current_user.username)
    if failed is None:
        raise HTTPException(status_code=404, detail="Optimization job not found")
    return failed


@router.get("/diagnostics/{schedule_version_id}")
def get_schedule_diagnostics(schedule_version_id: str, db: Session = Depends(get_db)):
    """
    Get diagnostic summary for a schedule version.
    
    Returns aggregated metrics and any warnings/issues.
    """
    from ..domain.models_scheduling import Task
    from ..domain.models_schedule_results import FlowResult
    
    # Count tasks
    task_count = db.query(Task)\
        .filter(Task.schedule_version_id == schedule_version_id)\
        .count()
    
    # Sum tonnes
    from sqlalchemy import func
    total_tonnes = db.query(func.sum(Task.planned_quantity))\
        .filter(Task.schedule_version_id == schedule_version_id)\
        .scalar() or 0
    
    # Count flows
    flow_count = db.query(FlowResult)\
        .filter(FlowResult.schedule_version_id == schedule_version_id)\
        .count()
    
    # Sum penalties
    total_penalty = db.query(func.sum(FlowResult.penalty_cost))\
        .filter(FlowResult.schedule_version_id == schedule_version_id)\
        .scalar() or 0
    
    # Get explanation count
    explanation_count = db.query(DecisionExplanation)\
        .filter(DecisionExplanation.schedule_version_id == schedule_version_id)\
        .count()
    
    return {
        "schedule_version_id": schedule_version_id,
        "task_count": task_count,
        "total_tonnes": total_tonnes,
        "flow_count": flow_count,
        "total_penalty": total_penalty,
        "explanation_count": explanation_count,
        "warnings": []  # Future: add quality violations, capacity issues, etc.
    }

