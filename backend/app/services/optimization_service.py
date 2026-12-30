"""
Optimization Service Wrapper — Milestone 5.

Delegates legacy `OptimizationService.run_greedy` callers directly to the unified
Google OR-Tools MILP `ProductionOptimizer` so no divergent heuristic remains.
"""

from sqlalchemy.orm import Session

from .production_optimizer import ProductionScheduleConfig, production_optimizer


class OptimizationService:
    """Unified optimization service delegating to Google OR-Tools MILP."""

    def run_greedy(
        self,
        db: Session,
        site_id: str,
        schedule_version_id: str,
        commit: bool = True,
        cancel_check=None,
        solver_register_hook=None,
    ):
        """Execute production schedule optimization using OR-Tools MILP."""
        res = production_optimizer.optimize(
            db,
            ProductionScheduleConfig(
                site_id=site_id,
                schedule_version_id=schedule_version_id,
                mode="fast",
            ),
            commit=commit,
            cancel_check=cancel_check,
            solver_register_hook=solver_register_hook,
        )
        if not res.success:
            return {
                "success": False,
                "status": "error",
                "solver_status": res.solver_status,
                "message": "; ".join(res.diagnostics) if res.diagnostics else "Optimization failed",
                "tasks_created": 0,
                "total_tonnes": 0.0,
            }
        return {
            "success": True,
            "status": "success",
            "solver_status": res.solver_status,
            "tasks_created": res.tasks_created,
            "total_tonnes": res.total_tonnes,
            "diagnostics": res.diagnostics,
        }


optimizer = OptimizationService()
