"""
Schedule Engine — Milestone 5 Unified Orchestrator.

Delegates production scheduling & optimization cleanly to Google OR-Tools
via `ProductionOptimizer` and persists valid DB-backed `ScheduleRunRequest`
tracking records (no process-local run status stores).
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Dict, List, Optional
import uuid

from sqlalchemy.orm import Session

from ..domain.models_calendar import Calendar, Period
from ..domain.models_schedule_results import ScheduleRunRequest
from .production_optimizer import (
    ProductionScheduleConfig,
    production_optimizer,
)


@dataclass
class ScheduleRunConfig:
    """Configuration for a schedule optimization run."""

    site_id: str
    schedule_version_id: str
    horizon_start_period_id: Optional[str] = None
    horizon_end_period_id: Optional[str] = None
    calendar_id: Optional[str] = None
    planning_horizon_id: Optional[str] = None
    objective_profile_id: Optional[str] = None
    time_limit_seconds: Optional[float] = None
    coal_value_per_tonne: Optional[float] = None
    waste_value_per_tonne: Optional[float] = None
    discount_rate_per_period: Optional[float] = None
    enforce_full_extraction: bool = False
    max_iterations: int = 5
    target_gap_percent: float = 0.01
    use_lp_solver: bool = True
    enable_quality_feedback: bool = True
    min_rate_factor_global: float = 0.5
    blend_adjustment_step: float = 0.05


@dataclass
class ScheduleRunResult:
    """Result returned by ScheduleEngine runs."""

    success: bool
    schedule_version_id: str
    tasks_created: int = 0
    flows_created: int = 0
    total_tonnes: float = 0.0
    total_cost: float = 0.0
    total_benefit: float = 0.0
    total_penalty: float = 0.0
    diagnostics: List[str] = field(default_factory=list)
    explanation_count: int = 0
    solver_status: Optional[str] = None
    mass_conservation_verified: bool = False
    valuation_source: str = "default_fallback"
    opening_tonnes: float = 0.0
    unmined_closing_tonnes: float = 0.0
    solver_objective_value: float = 0.0
    stage_timings: Dict[str, float] = field(default_factory=dict)


class ScheduleEngine:
    """Unified Schedule Engine backed by Google OR-Tools MILP."""

    def __init__(
        self,
        db: Session,
        progress_callback: Optional[Callable[[dict], None]] = None,
    ):
        self.db = db
        self.progress_callback = progress_callback

    def _emit_progress(self, stage: str, progress_pct: float) -> None:
        if self.progress_callback:
            self.progress_callback({"stage": stage, "progress_pct": progress_pct})

    def validate_calendar_and_horizon(
        self, config: ScheduleRunConfig
    ) -> tuple[str, str]:
        """Validate site calendar, non-empty periods, and explicit horizon bounds BEFORE persisting (H-01, CAL-F02)."""
        from .calendar_service import get_default_calendar

        if config.calendar_id:
            selected_cal = (
                self.db.query(Calendar)
                .filter(
                    Calendar.calendar_id == config.calendar_id,
                    Calendar.site_id == config.site_id,
                )
                .first()
            )
            if selected_cal is None:
                raise ValueError(
                    f"INVALID_CALENDAR: Calendar '{config.calendar_id}' not found for site '{config.site_id}'."
                )
        else:
            selected_cal = get_default_calendar(self.db, config.site_id)
            if selected_cal is None:
                raise ValueError(
                    f"NO_CALENDAR: No calendar configured for site '{config.site_id}'."
                )

        periods = (
            self.db.query(Period)
            .filter(Period.calendar_id == selected_cal.calendar_id)
            .order_by(Period.start_datetime.asc())
            .all()
        )
        if not periods:
            raise ValueError(
                f"NO_PERIODS: Calendar '{selected_cal.name}' contains no scheduling periods."
            )

        period_by_id = {p.period_id: p for p in periods}
        if config.horizon_start_period_id:
            if config.horizon_start_period_id not in period_by_id:
                raise ValueError(
                    f"INVALID_HORIZON_BOUND: Start period '{config.horizon_start_period_id}' "
                    f"does not belong to calendar '{selected_cal.name}'."
                )
            start_dt = period_by_id[config.horizon_start_period_id].start_datetime
            start_id = config.horizon_start_period_id
        else:
            start_dt = periods[0].start_datetime
            start_id = periods[0].period_id

        if config.horizon_end_period_id:
            if config.horizon_end_period_id not in period_by_id:
                raise ValueError(
                    f"INVALID_HORIZON_BOUND: End period '{config.horizon_end_period_id}' "
                    f"does not belong to calendar '{selected_cal.name}'."
                )
            end_dt = period_by_id[config.horizon_end_period_id].start_datetime
            end_id = config.horizon_end_period_id
        else:
            end_dt = periods[-1].start_datetime
            end_id = periods[-1].period_id

        if start_dt > end_dt:
            raise ValueError(
                "INVALID_HORIZON_BOUND: horizon_start_period_id must be on or before horizon_end_period_id."
            )
        return start_id, end_id

    def _resolve_horizon_bounds(self, config: ScheduleRunConfig) -> tuple[Optional[str], Optional[str]]:
        return self.validate_calendar_and_horizon(config)

    def create_run_request(
        self,
        config: ScheduleRunConfig,
        schedule_type: str = "FullPass",
        initiated_by: str = "system",
    ) -> ScheduleRunRequest:
        """Persist a new ScheduleRunRequest row after validating calendar & horizon bounds (H-01)."""
        start_id, end_id = self.validate_calendar_and_horizon(config)
        req = ScheduleRunRequest(
            request_id=str(uuid.uuid4()),
            site_id=config.site_id,
            schedule_type=schedule_type,
            target_version_id=config.schedule_version_id,
            horizon_start_period=start_id,
            horizon_end_period=end_id,
            objective_profile_id=config.objective_profile_id,
            run_initiated_by=initiated_by,
            status="Running",
            progress_percent=0.0,
            current_stage="Initializing OR-Tools MILP",
            started_at=datetime.utcnow(),
        )
        self.db.add(req)
        self.db.commit()
        self.db.refresh(req)
        return req

    def update_run_status(
        self,
        request_id: str,
        status: str,
        progress_percent: float,
        stage: Optional[str] = None,
        summary_stats: Optional[Dict] = None,
        error_message: Optional[str] = None,
    ) -> Optional[ScheduleRunRequest]:
        """Update ScheduleRunRequest status in the database."""
        req = (
            self.db.query(ScheduleRunRequest)
            .filter(ScheduleRunRequest.request_id == request_id)
            .first()
        )
        if not req:
            return None
        req.status = status
        req.progress_percent = progress_percent
        if stage:
            req.current_stage = stage
        if summary_stats is not None:
            req.summary_stats = summary_stats
        if error_message is not None:
            req.error_message = error_message
        if status in ("Complete", "Failed", "Cancelled"):
            req.completed_at = datetime.utcnow()
            if req.started_at:
                req.duration_seconds = round(
                    (req.completed_at - req.started_at).total_seconds(), 3
                )
        self.db.commit()
        return req

    def _run_unified(
        self,
        config: ScheduleRunConfig,
        mode: str,
        commit: bool = True,
        cancel_check: Optional[Callable[[], bool]] = None,
        solver_register_hook: Optional[Callable[[object], None]] = None,
    ) -> ScheduleRunResult:
        t0 = datetime.utcnow()
        self._emit_progress("Building OR-Tools MILP model", 25.0)
        opt_cfg = ProductionScheduleConfig(
            site_id=config.site_id,
            schedule_version_id=config.schedule_version_id,
            horizon_start_period_id=config.horizon_start_period_id,
            horizon_end_period_id=config.horizon_end_period_id,
            calendar_id=config.calendar_id,
            planning_horizon_id=config.planning_horizon_id,
            objective_profile_id=config.objective_profile_id,
            mode=mode,
            time_limit_seconds=config.time_limit_seconds,
            coal_value_per_tonne=config.coal_value_per_tonne,
            waste_value_per_tonne=config.waste_value_per_tonne,
            discount_rate_per_period=config.discount_rate_per_period,
            enforce_full_extraction=config.enforce_full_extraction,
        )
        res = production_optimizer.optimize(
            self.db,
            opt_cfg,
            commit=commit,
            cancel_check=cancel_check,
            solver_register_hook=solver_register_hook,
        )
        elapsed_ms = round((datetime.utcnow() - t0).total_seconds() * 1000.0, 2)
        self._emit_progress("Done", 100.0)
        return ScheduleRunResult(
            success=res.success,
            schedule_version_id=res.schedule_version_id,
            tasks_created=res.tasks_created,
            flows_created=res.flows_created,
            total_tonnes=res.total_tonnes,
            total_cost=res.total_cost,
            total_benefit=res.total_benefit,
            total_penalty=res.total_penalty,
            diagnostics=res.diagnostics,
            explanation_count=res.explanation_count,
            solver_status=res.solver_status,
            mass_conservation_verified=res.mass_conservation_verified,
            valuation_source=res.valuation_source,
            opening_tonnes=res.opening_tonnes,
            unmined_closing_tonnes=res.unmined_closing_tonnes,
            solver_objective_value=res.solver_objective_value,
            stage_timings={"ortools_milp_ms": elapsed_ms},
        )

    def run_fast_pass(
        self,
        config: ScheduleRunConfig,
        commit: bool = True,
        cancel_check: Optional[Callable[[], bool]] = None,
        solver_register_hook: Optional[Callable[[object], None]] = None,
    ) -> ScheduleRunResult:
        """Execute FastPass (<5s time-limited) OR-Tools MILP optimization."""
        return self._run_unified(
            config,
            mode="fast",
            commit=commit,
            cancel_check=cancel_check,
            solver_register_hook=solver_register_hook,
        )

    def run_full_pass(
        self,
        config: ScheduleRunConfig,
        commit: bool = True,
        cancel_check: Optional[Callable[[], bool]] = None,
        solver_register_hook: Optional[Callable[[object], None]] = None,
    ) -> ScheduleRunResult:
        """Execute FullPass OR-Tools MILP optimization."""
        return self._run_unified(
            config,
            mode="full",
            commit=commit,
            cancel_check=cancel_check,
            solver_register_hook=solver_register_hook,
        )
