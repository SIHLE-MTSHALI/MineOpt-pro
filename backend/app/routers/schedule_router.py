"""
Scheduling Router — Milestone 5 Unified Production Schedule API.

Manages schedule versions (Draft -> Fork -> Immutable Published), manual/optimized
tasks, DB-backed ScheduleRunRequest tracking (multi-worker safe), and real
decision diagnostics.
"""

from datetime import datetime
from typing import List, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from ..schemas.base import FiniteBaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..domain import models_scheduling
from ..domain.models_schedule_results import DecisionExplanation, ScheduleRunRequest
from ..services.job_manager import JobConflictError, job_manager
from ..services.schedule_engine import ScheduleEngine, ScheduleRunConfig
from ..services.security import UserContext, get_current_user, scope_query_to_user_sites

router = APIRouter(prefix="/schedule", tags=["Scheduling"])


class ScheduleVersionCreate(FiniteBaseModel):
    site_id: str
    name: str
    description: Optional[str] = None
    schedule_type: str = "Authoritative"


class TaskCreate(FiniteBaseModel):
    resource_id: Optional[str] = None
    activity_id: Optional[str] = None
    period_id: Optional[str] = None
    activity_area_id: Optional[str] = None
    planned_quantity: float
    task_type: str = "Mining"
    material_type_id: Optional[str] = None


class TaskUpdate(FiniteBaseModel):
    resource_id: Optional[str] = None
    period_id: Optional[str] = None
    activity_area_id: Optional[str] = None
    planned_quantity: Optional[float] = None
    rate_factor_applied: Optional[float] = None
    status: Optional[str] = None


class ScheduleOptimizeRequest(FiniteBaseModel):
    schedule_version_id: str
    mode: str = "full"  # "full" or "fast"
    calendar_id: Optional[str] = None
    horizon_start_period_id: Optional[str] = None
    horizon_end_period_id: Optional[str] = None
    time_limit_seconds: int = 300


def _assert_version_mutable(version: models_scheduling.ScheduleVersion) -> None:
    if (version.status or "").strip().lower() in {"published", "archived"}:
        raise HTTPException(
            status_code=409,
            detail=f"{version.status} schedule versions are immutable. Fork a Draft version to edit or re-optimize.",
        )


@router.post("/versions")
def create_version(version: ScheduleVersionCreate, db: Session = Depends(get_db)):
    db_version = models_scheduling.ScheduleVersion(
        site_id=version.site_id,
        name=version.name,
        description=version.description,
        schedule_type=version.schedule_type,
        status="Draft",
    )
    db.add(db_version)
    db.commit()
    db.refresh(db_version)
    return db_version


@router.get("/versions")
def list_versions(
    site_id: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """List schedule versions scoped to the user's authorized sites."""
    query = scope_query_to_user_sites(
        db.query(models_scheduling.ScheduleVersion),
        models_scheduling.ScheduleVersion.site_id,
        current_user,
        site_id=site_id,
        db=db,
    )
    return query.order_by(models_scheduling.ScheduleVersion.created_at.desc()).all()


@router.post("/versions/{version_id}/fork")
def fork_version(
    version_id: str, new_name: Optional[str] = None, db: Session = Depends(get_db)
):
    source = (
        db.query(models_scheduling.ScheduleVersion)
        .filter(models_scheduling.ScheduleVersion.version_id == version_id)
        .first()
    )
    if not source:
        raise HTTPException(status_code=404, detail="Source version not found")

    target = models_scheduling.ScheduleVersion(
        site_id=source.site_id,
        name=new_name or f"Copy of {source.name}",
        description=source.description,
        schedule_type=source.schedule_type,
        status="Draft",
        parent_schedule_version_id=source.version_id,
        horizon_start_period_id=source.horizon_start_period_id,
        horizon_end_period_id=source.horizon_end_period_id,
    )
    db.add(target)
    db.commit()
    db.refresh(target)

    source_tasks = (
        db.query(models_scheduling.Task)
        .filter(models_scheduling.Task.schedule_version_id == version_id)
        .all()
    )
    new_tasks = [
        models_scheduling.Task(
            schedule_version_id=target.version_id,
            resource_id=t.resource_id,
            activity_id=t.activity_id,
            period_id=t.period_id,
            activity_area_id=t.activity_area_id,
            from_node_id=t.from_node_id,
            to_node_id=t.to_node_id,
            start_datetime=t.start_datetime,
            end_datetime=t.end_datetime,
            planned_quantity=t.planned_quantity,
            material_type_id=t.material_type_id,
            task_type=t.task_type,
            status=t.status,
            rate_factor_applied=t.rate_factor_applied,
            expected_quality_vector=t.expected_quality_vector,
            kpi_tags=t.kpi_tags,
            notes=t.notes,
        )
        for t in source_tasks
    ]
    if new_tasks:
        db.add_all(new_tasks)
        db.commit()
    db.refresh(target)

    return target


@router.get("/site/{site_id}/versions")
def get_versions_by_site(site_id: str, db: Session = Depends(get_db)):
    return (
        db.query(models_scheduling.ScheduleVersion)
        .filter(models_scheduling.ScheduleVersion.site_id == site_id)
        .order_by(models_scheduling.ScheduleVersion.created_at.desc())
        .all()
    )


@router.get("/versions/compare")
def compare_versions(version_ids: str, db: Session = Depends(get_db)):
    """Compare KPI metrics across two or more schedule versions side by side."""
    ids = [vid.strip() for vid in version_ids.split(",") if vid.strip()]
    if not ids:
        raise HTTPException(status_code=400, detail="Provide at least one version_id")

    versions = (
        db.query(models_scheduling.ScheduleVersion)
        .filter(models_scheduling.ScheduleVersion.version_id.in_(ids))
        .all()
    )
    by_id = {v.version_id: v for v in versions}
    missing = [vid for vid in ids if vid not in by_id]
    if missing:
        raise HTTPException(status_code=404, detail=f"Schedule version(s) not found: {', '.join(missing)}")

    summaries: List[dict] = []
    for vid in ids:
        v = by_id[vid]
        tasks = (
            db.query(models_scheduling.Task)
            .filter(models_scheduling.Task.schedule_version_id == vid)
            .all()
        )
        total_t = 0.0
        coal_t = 0.0
        waste_t = 0.0
        pinned_cnt = 0
        ash_num = 0.0
        ash_den = 0.0
        cv_num = 0.0
        cv_den = 0.0
        period_totals: dict = {}

        from ..services.budget_service import _parse_strict_bool

        for t in tasks:
            qty = float(t.planned_quantity or 0.0)
            total_t += qty
            if (t.status or "").strip().lower() == "pinned":
                pinned_cnt += 1
            tags = t.kpi_tags or {}
            is_coal = _parse_strict_bool(tags.get("is_coal")) is True
            if is_coal:
                coal_t += qty
            else:
                waste_t += qty
            qv = t.expected_quality_vector or {}
            if isinstance(qv, dict):
                if qv.get("Ash") is not None:
                    ash_num += qty * float(qv["Ash"])
                    ash_den += qty
                if qv.get("CV") is not None:
                    cv_num += qty * float(qv["CV"])
                    cv_den += qty
            if t.period_id:
                period_totals[t.period_id] = round(period_totals.get(t.period_id, 0.0) + qty, 2)

        sr = round(waste_t / coal_t, 3) if coal_t > 0 else None
        summaries.append(
            {
                "version_id": v.version_id,
                "name": v.name,
                "status": v.status,
                "schedule_type": v.schedule_type,
                "task_count": len(tasks),
                "pinned_count": pinned_cnt,
                "total_tonnes": round(total_t, 2),
                "coal_tonnes": round(coal_t, 2),
                "waste_tonnes": round(waste_t, 2),
                "stripping_ratio": sr,
                "weighted_ash": round(ash_num / ash_den, 2) if ash_den > 0 else None,
                "weighted_cv": round(cv_num / cv_den, 2) if cv_den > 0 else None,
                "period_totals": period_totals,
            }
        )

    baseline = summaries[0]
    for s in summaries:
        s["delta_vs_baseline"] = {
            "total_tonnes": round(s["total_tonnes"] - baseline["total_tonnes"], 2),
            "coal_tonnes": round(s["coal_tonnes"] - baseline["coal_tonnes"], 2),
            "waste_tonnes": round(s["waste_tonnes"] - baseline["waste_tonnes"], 2),
            "stripping_ratio": (
                round(s["stripping_ratio"] - baseline["stripping_ratio"], 3)
                if s["stripping_ratio"] is not None and baseline["stripping_ratio"] is not None
                else None
            ),
        }

    return {"baseline_version_id": baseline["version_id"], "versions": summaries}


@router.get("/versions/{version_id}")
def get_version_by_id(version_id: str, db: Session = Depends(get_db)):
    version = (
        db.query(models_scheduling.ScheduleVersion)
        .filter(models_scheduling.ScheduleVersion.version_id == version_id)
        .first()
    )
    if not version:
        raise HTTPException(status_code=404, detail="Schedule version not found")
    return version


@router.get("/versions/{version_id}/runs")
def get_version_runs(version_id: str, limit: int = 10, db: Session = Depends(get_db)):
    """Get optimization run history for a schedule version."""
    run_requests = (
        db.query(ScheduleRunRequest)
        .filter(ScheduleRunRequest.target_version_id == version_id)
        .order_by(ScheduleRunRequest.timestamp.desc())
        .limit(limit)
        .all()
    )
    runs = [
        {
            "run_id": r.request_id,
            "schedule_type": r.schedule_type,
            "status": r.status,
            "progress_percent": r.progress_percent,
            "created_at": r.timestamp.isoformat() if r.timestamp else None,
            "completed_at": r.completed_at.isoformat() if r.completed_at else None,
            "duration_seconds": r.duration_seconds,
            "summary_stats": r.summary_stats,
        }
        for r in run_requests
    ]
    return {"runs": runs, "count": len(runs)}


def _execute_db_backed_run(
    request: ScheduleOptimizeRequest, mode: str, db: Session
) -> dict:
    version = (
        db.query(models_scheduling.ScheduleVersion)
        .filter(models_scheduling.ScheduleVersion.version_id == request.schedule_version_id)
        .first()
    )
    if not version:
        raise HTTPException(status_code=404, detail="Schedule version not found")
    _assert_version_mutable(version)

    config = ScheduleRunConfig(
        site_id=version.site_id,
        schedule_version_id=request.schedule_version_id,
        calendar_id=request.calendar_id,
        horizon_start_period_id=request.horizon_start_period_id,
        horizon_end_period_id=request.horizon_end_period_id,
        time_limit_seconds=request.time_limit_seconds,
    )
    engine = ScheduleEngine(db)
    schedule_type = "FastPass" if mode == "fast" else "FullPass"
    try:
        job_manager.ensure_no_active_job(db, request.schedule_version_id)
    except JobConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    try:
        run_req = engine.create_run_request(config, schedule_type=schedule_type)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        result = job_manager.run_fenced_sync(
            db,
            version.site_id,
            request.schedule_version_id,
            job_type=f"schedule_{mode}_pass",
            runner_fn=lambda cc, hook: (
                engine.run_fast_pass(config, commit=False, cancel_check=cc, solver_register_hook=hook)
                if mode == "fast"
                else engine.run_full_pass(config, commit=False, cancel_check=cc, solver_register_hook=hook)
            ),
        )
    except JobConflictError as exc:
        try:
            engine.update_run_status(run_req.request_id, "Failed", 100.0, stage="Conflict", error_message=str(exc))
        except Exception:
            db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        try:
            engine.update_run_status(run_req.request_id, "Failed", 100.0, stage="Failed", error_message=str(exc))
        except Exception:
            db.rollback()
        raise
    stats = {
        "tasks_created": result.tasks_created,
        "flows_created": result.flows_created,
        "total_tonnes": result.total_tonnes,
        "diagnostics": result.diagnostics,
        "stage_timings": result.stage_timings,
    }
    engine.update_run_status(
        run_req.request_id,
        "Complete" if result.success else "Failed",
        100.0,
        stage="Done",
        summary_stats=stats,
        error_message=None if result.success else "; ".join(result.diagnostics),
    )

    return {
        "run_id": run_req.request_id,
        "status": "completed" if result.success else "failed",
        "message": f"{schedule_type} OR-Tools MILP optimization completed",
        "schedule_version_id": request.schedule_version_id,
        **stats,
    }


@router.post("/run/full-pass")
def run_full_pass(request: ScheduleOptimizeRequest, db: Session = Depends(get_db)):
    """Execute a FullPass OR-Tools MILP optimization backed by ScheduleRunRequest."""
    return _execute_db_backed_run(request, mode="full", db=db)


@router.post("/run/fast-pass")
def run_fast_pass(request: ScheduleOptimizeRequest, db: Session = Depends(get_db)):
    """Execute a FastPass OR-Tools MILP optimization backed by ScheduleRunRequest."""
    return _execute_db_backed_run(request, mode="fast", db=db)


@router.get("/run/{run_id}/status")
def get_run_status(run_id: str, db: Session = Depends(get_db)):
    """Poll DB-backed status of a schedule optimization run."""
    run_req = (
        db.query(ScheduleRunRequest)
        .filter(ScheduleRunRequest.request_id == run_id)
        .first()
    )
    if not run_req:
        raise HTTPException(status_code=404, detail="Run not found")
    return {
        "run_id": run_req.request_id,
        "status": run_req.status.lower() if run_req.status else "unknown",
        "progress_pct": run_req.progress_percent or 0.0,
        "stage": run_req.current_stage,
        "schedule_version_id": run_req.target_version_id,
        **(run_req.summary_stats or {}),
    }


@router.post("/optimize")
def optimize_schedule(request: ScheduleOptimizeRequest, db: Session = Depends(get_db)):
    mode = "fast" if request.mode == "fast" else "full"
    return _execute_db_backed_run(request, mode=mode, db=db)


@router.get("/versions/{version_id}/tasks")
def get_tasks(version_id: str, db: Session = Depends(get_db)):
    return (
        db.query(models_scheduling.Task)
        .filter(models_scheduling.Task.schedule_version_id == version_id)
        .all()
    )


@router.post("/versions/{version_id}/tasks")
def create_task(version_id: str, task: TaskCreate, db: Session = Depends(get_db)):
    version = (
        db.query(models_scheduling.ScheduleVersion)
        .filter(models_scheduling.ScheduleVersion.version_id == version_id)
        .first()
    )
    if not version:
        raise HTTPException(status_code=404, detail="Schedule version not found")
    _assert_version_mutable(version)
    try:
        job_manager.ensure_no_active_job(db, version_id)
    except JobConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    db_task = models_scheduling.Task(
        task_id=str(uuid.uuid4()),
        schedule_version_id=version_id,
        **task.model_dump(),
    )
    db.add(db_task)
    db.commit()
    db.refresh(db_task)
    return db_task


@router.put("/tasks/{task_id}")
def update_task(task_id: str, updates: TaskUpdate, db: Session = Depends(get_db)):
    task = (
        db.query(models_scheduling.Task)
        .filter(models_scheduling.Task.task_id == task_id)
        .first()
    )
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    version = (
        db.query(models_scheduling.ScheduleVersion)
        .filter(models_scheduling.ScheduleVersion.version_id == task.schedule_version_id)
        .first()
    )
    if version:
        _assert_version_mutable(version)
        try:
            job_manager.ensure_no_active_job(db, version.version_id)
        except JobConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    if updates.resource_id is not None:
        task.resource_id = updates.resource_id
    if updates.period_id is not None:
        task.period_id = updates.period_id
    if updates.activity_area_id is not None:
        task.activity_area_id = updates.activity_area_id
    if updates.planned_quantity is not None:
        task.planned_quantity = updates.planned_quantity
    if updates.rate_factor_applied is not None:
        task.rate_factor_applied = updates.rate_factor_applied
    if updates.status is not None:
        task.status = updates.status
    task.updated_at = datetime.utcnow()

    db.commit()
    db.refresh(task)
    return task


@router.delete("/tasks/{task_id}")
def delete_task(task_id: str, db: Session = Depends(get_db)):
    task = (
        db.query(models_scheduling.Task)
        .filter(models_scheduling.Task.task_id == task_id)
        .first()
    )
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    version = (
        db.query(models_scheduling.ScheduleVersion)
        .filter(models_scheduling.ScheduleVersion.version_id == task.schedule_version_id)
        .first()
    )
    if version:
        _assert_version_mutable(version)
        try:
            job_manager.ensure_no_active_job(db, version.version_id)
        except JobConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    db.delete(task)
    db.commit()
    return {"message": "Task deleted"}


@router.post("/versions/{version_id}/publish")
def publish_version(version_id: str, db: Session = Depends(get_db)):
    """Publish a schedule version (makes it immutable)."""
    vq = db.query(models_scheduling.ScheduleVersion).filter(
        models_scheduling.ScheduleVersion.version_id == version_id
    )
    if db.get_bind() is not None and db.get_bind().dialect.name == "postgresql":
        vq = vq.with_for_update()
    version = vq.first()
    if not version:
        raise HTTPException(status_code=404, detail="Schedule version not found")
    if (version.status or "").lower() in {"published", "archived"}:
        raise HTTPException(
            status_code=409,
            detail=f"Schedule version is already '{version.status}' and cannot be re-published.",
        )
    try:
        job_manager.ensure_no_active_job(db, version_id)
    except JobConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    task_count = (
        db.query(models_scheduling.Task)
        .filter(models_scheduling.Task.schedule_version_id == version_id)
        .count()
    )
    if task_count == 0:
        raise HTTPException(
            status_code=422,
            detail="Cannot publish an empty schedule version with zero tasks.",
        )

    version.status = "Published"
    version.published_at = datetime.utcnow()
    db.commit()
    db.refresh(version)
    return {
        "version_id": version.version_id,
        "status": version.status,
        "published_at": version.published_at.isoformat() if version.published_at else None,
    }


@router.get("/versions/{version_id}/diagnostics")
def get_diagnostics(version_id: str, db: Session = Depends(get_db)):
    """Get real OR-Tools optimization diagnostics & DecisionExplanations for a version."""
    version = (
        db.query(models_scheduling.ScheduleVersion)
        .filter(models_scheduling.ScheduleVersion.version_id == version_id)
        .first()
    )
    if not version:
        raise HTTPException(status_code=404, detail="Schedule version not found")

    tasks = (
        db.query(models_scheduling.Task)
        .filter(models_scheduling.Task.schedule_version_id == version_id)
        .all()
    )
    explanations = (
        db.query(DecisionExplanation)
        .filter(DecisionExplanation.schedule_version_id == version_id)
        .all()
    )

    total_tasks = len(tasks)
    total_tonnes = sum(t.planned_quantity or 0.0 for t in tasks)
    diag_meta = version.run_diagnostics_summary or {}
    binding_all = []
    for exp in explanations:
        if isinstance(exp.binding_constraints, list):
            binding_all.extend(exp.binding_constraints)

    return {
        "summary": {
            "status": version.status,
            "totalTasks": total_tasks,
            "totalTonnes": round(total_tonnes, 2),
            "solver": diag_meta.get("solver", "OR-Tools"),
            "coalTonnes": diag_meta.get("coal_tonnes"),
            "wasteTonnes": diag_meta.get("waste_tonnes"),
            "strippingRatio": diag_meta.get("stripping_ratio"),
            "solverStatus": diag_meta.get("status", version.status),
            "massConservationVerified": bool(diag_meta.get("mass_conservation_verified", False)),
            "valuationSource": diag_meta.get("valuation_source", "unknown"),
            "openingTonnes": diag_meta.get("opening_tonnes"),
            "unminedClosingTonnes": diag_meta.get("unmined_closing_tonnes"),
            "solverObjectiveValue": diag_meta.get("solver_objective_value"),
            "totalPenalty": diag_meta.get("total_penalty", 0.0),
            "feasibilityScore": 1.0 if total_tasks > 0 else 0.0,
        },
        "warnings": diag_meta.get("warnings", []),
        "bindingConstraints": binding_all,
        "decisions": [
            {
                "id": exp.explanation_id,
                "decisionType": exp.decision_type,
                "summary": exp.summary_text,
                "bindingConstraints": exp.binding_constraints or [],
                "penaltyBreakdown": exp.penalty_breakdown or [],
                "totalPenalty": exp.total_penalty or 0.0,
                "sensitivityNotes": exp.sensitivity_notes,
            }
            for exp in explanations
        ],
    }


@router.get("/versions/{version_id}/playback-4d")
def get_playback_4d(version_id: str, db: Session = Depends(get_db)):
    """Return ordered calendar periods, canonicalized areas, and 5-state 4D excavation frames."""
    from ..services.playback_4d_service import Playback4DService

    try:
        return Playback4DService(db).build_playback_4d(version_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/versions/{version_id}/eop-surface/{period_id}")
def get_eop_surface(version_id: str, period_id: str, db: Session = Depends(get_db)):
    """Compute an End-of-Period (EOP) dynamic excavated pit terrain TIN surface."""
    from ..services.playback_4d_service import Playback4DService

    try:
        return Playback4DService(db).build_eop_surface(version_id, period_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
