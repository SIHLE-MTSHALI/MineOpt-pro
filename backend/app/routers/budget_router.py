"""Mine Budgeting, Cashflow, NPV/IRR & Sensitivity API Router."""

from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field
from ..schemas.base import FiniteBaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..domain.models_core import Site
from ..services.budget_service import BudgetService
from ..services.security import UserContext, get_current_user, user_can_write_site

router = APIRouter(prefix="/budget", tags=["Mine Budgeting & Economics"])


class BudgetScenarioCreate(FiniteBaseModel):
    name: str = "New Budget Scenario"
    description: Optional[str] = None
    currency: str = "USD"
    status: str = "Draft"
    schedule_version_id: Optional[str] = None
    export_price_per_t: float = Field(92.0, gt=0.0)
    domestic_price_per_t: float = Field(46.0, gt=0.0)
    export_split_pct: float = Field(65.0, ge=0.0, le=100.0)
    royalty_pct: float = Field(5.0, ge=0.0, le=50.0)
    waste_mining_cost_per_bcm: float = Field(3.45, ge=0.0)
    coal_mining_cost_per_t: float = Field(4.80, ge=0.0)
    drill_blast_cost_per_bcm: float = Field(0.72, ge=0.0)
    haulage_cost_per_t_km: float = Field(0.28, ge=0.0)
    avg_haul_distance_km: float = Field(3.2, ge=0.0)
    chpp_processing_cost_per_t: float = Field(3.10, ge=0.0)
    chpp_yield_pct: float = Field(86.5, gt=0.0, le=100.0)
    rehab_closure_cost_per_bcm: float = Field(0.35, ge=0.0)
    fixed_overhead_per_period: float = Field(420000.0, ge=0.0)
    labor_cost_per_shift_hour: float = Field(85.0, ge=0.0)
    discount_rate_pct: float = Field(10.0, ge=0.0, le=100.0)
    corporate_tax_pct: float = Field(28.0, ge=0.0, le=100.0)
    periods_per_year: float = Field(4.0, ge=1.0, le=365.0)
    capex_items: Optional[List[Dict[str, Any]]] = None


class BudgetScenarioUpdate(FiniteBaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    currency: Optional[str] = None
    status: Optional[str] = None
    schedule_version_id: Optional[str] = None
    export_price_per_t: Optional[float] = Field(None, gt=0.0)
    domestic_price_per_t: Optional[float] = Field(None, gt=0.0)
    export_split_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    royalty_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    waste_mining_cost_per_bcm: Optional[float] = Field(None, ge=0.0)
    coal_mining_cost_per_t: Optional[float] = Field(None, ge=0.0)
    drill_blast_cost_per_bcm: Optional[float] = Field(None, ge=0.0)
    haulage_cost_per_t_km: Optional[float] = Field(None, ge=0.0)
    avg_haul_distance_km: Optional[float] = Field(None, ge=0.0)
    chpp_processing_cost_per_t: Optional[float] = Field(None, ge=0.0)
    chpp_yield_pct: Optional[float] = Field(None, gt=0.0, le=100.0)
    rehab_closure_cost_per_bcm: Optional[float] = Field(None, ge=0.0)
    fixed_overhead_per_period: Optional[float] = Field(None, ge=0.0)
    labor_cost_per_shift_hour: Optional[float] = Field(None, ge=0.0)
    discount_rate_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    corporate_tax_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    periods_per_year: Optional[float] = Field(None, ge=1.0, le=365.0)
    capex_items: Optional[List[Dict[str, Any]]] = None


class MonteCarloRequest(FiniteBaseModel):
    iterations: int = Field(1000, ge=1, le=50000)
    price_vol_pct: float = Field(15.0, ge=0.0, le=60.0)
    opex_vol_pct: float = Field(12.0, ge=0.0, le=60.0)
    yield_vol_pct: float = Field(4.0, ge=0.0, le=25.0)
    capex_vol_pct: float = Field(15.0, ge=0.0, le=60.0)
    seed: int = 42
    price_opex_corr: float = Field(0.25, ge=-0.99, le=0.99)
    price_yield_corr: float = Field(0.0, ge=-0.99, le=0.99)
    opex_capex_corr: float = Field(0.20, ge=-0.99, le=0.99)


def _budget_error_status(msg: str) -> int:
    if msg.startswith((
        "INSUFFICIENT_PLAN_DATA",
        "INVALID_BUDGET_PARAMETER",
        "INVALID_CAPEX_PERIOD",
        "MIXED_CALENDAR_SCHEDULE",
        "INVALID_CALENDAR",
        "INVALID_CORRELATION_MATRIX",
    )):
        return 422
    return 404


def _ser_scenario(sc) -> Dict[str, Any]:
    return {
        "scenario_id": sc.scenario_id,
        "site_id": sc.site_id,
        "name": sc.name,
        "description": sc.description,
        "currency": sc.currency,
        "status": sc.status,
        "schedule_version_id": sc.schedule_version_id,
        "export_price_per_t": sc.export_price_per_t,
        "domestic_price_per_t": sc.domestic_price_per_t,
        "export_split_pct": sc.export_split_pct,
        "royalty_pct": sc.royalty_pct,
        "waste_mining_cost_per_bcm": sc.waste_mining_cost_per_bcm,
        "coal_mining_cost_per_t": sc.coal_mining_cost_per_t,
        "drill_blast_cost_per_bcm": sc.drill_blast_cost_per_bcm,
        "haulage_cost_per_t_km": sc.haulage_cost_per_t_km,
        "avg_haul_distance_km": sc.avg_haul_distance_km,
        "chpp_processing_cost_per_t": sc.chpp_processing_cost_per_t,
        "chpp_yield_pct": sc.chpp_yield_pct,
        "rehab_closure_cost_per_bcm": sc.rehab_closure_cost_per_bcm,
        "fixed_overhead_per_period": sc.fixed_overhead_per_period,
        "labor_cost_per_shift_hour": sc.labor_cost_per_shift_hour,
        "discount_rate_pct": sc.discount_rate_pct,
        "corporate_tax_pct": sc.corporate_tax_pct,
        "periods_per_year": sc.periods_per_year,
        "capex_items": sc.capex_items or [],
        "last_eval_summary": sc.last_eval_summary,
    }


@router.get("/site/{site_id}/scenarios")
def list_budget_scenarios(
    site_id: str,
    current_user: UserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not db.query(Site).filter(Site.site_id == site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    can_write = user_can_write_site(db, current_user, site_id)
    rows = BudgetService(db).list_scenarios(site_id, auto_seed=can_write)
    return [_ser_scenario(r) for r in rows]


@router.post("/site/{site_id}/scenarios")
def create_budget_scenario(site_id: str, payload: BudgetScenarioCreate, db: Session = Depends(get_db)):
    if not db.query(Site).filter(Site.site_id == site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    try:
        sc = BudgetService(db).create_scenario(site_id, payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=_budget_error_status(str(exc)), detail=str(exc)) from exc
    return _ser_scenario(sc)


@router.put("/scenarios/{scenario_id}")
def update_budget_scenario(scenario_id: str, payload: BudgetScenarioUpdate, db: Session = Depends(get_db)):
    try:
        sc = BudgetService(db).update_scenario(scenario_id, payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=_budget_error_status(str(exc)), detail=str(exc)) from exc
    if not sc:
        raise HTTPException(status_code=404, detail="Budget scenario not found")
    return _ser_scenario(sc)


@router.delete("/scenarios/{scenario_id}")
def delete_budget_scenario(scenario_id: str, db: Session = Depends(get_db)):
    if not BudgetService(db).delete_scenario(scenario_id):
        raise HTTPException(status_code=404, detail="Budget scenario not found")
    return {"deleted": True, "scenario_id": scenario_id}


@router.post("/scenarios/{scenario_id}/evaluate")
def evaluate_budget_scenario(
    scenario_id: str,
    actuals_source_type: str = Query("survey", description="survey | weighbridge | plant_feed"),
    calendar_id: Optional[str] = Query(None, description="Explicit calendar ID for mixed-calendar schedules"),
    current_user: UserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    svc = BudgetService(db)
    sc = svc.get_scenario(scenario_id)
    if not sc:
        raise HTTPException(status_code=404, detail="Budget scenario not found")
    persist = user_can_write_site(db, current_user, sc.site_id)
    try:
        return svc.evaluate_scenario(
            scenario_id,
            actuals_source_type=actuals_source_type,
            calendar_id=calendar_id,
            persist=persist,
        )
    except ValueError as exc:
        msg = str(exc)
        raise HTTPException(status_code=_budget_error_status(msg), detail=msg) from exc


@router.post("/scenarios/{scenario_id}/monte-carlo")
def run_monte_carlo(
    scenario_id: str,
    payload: Optional[MonteCarloRequest] = None,
    actuals_source_type: str = Query("survey", description="survey | weighbridge | plant_feed"),
    calendar_id: Optional[str] = Query(None, description="Explicit calendar ID for mixed-calendar schedules"),
    db: Session = Depends(get_db),
):
    """Run vectorized Monte Carlo NPV simulation with P10/P50/P90 & cumulative probability S-curve."""
    req = payload or MonteCarloRequest()
    try:
        return BudgetService(db).run_monte_carlo(
            scenario_id,
            actuals_source_type=actuals_source_type,
            calendar_id=calendar_id,
            **req.model_dump(),
        )
    except ValueError as exc:
        msg = str(exc)
        raise HTTPException(status_code=_budget_error_status(msg), detail=msg) from exc


@router.post("/site/{site_id}/compare")
def compare_site_scenarios(
    site_id: str,
    calendar_id: Optional[str] = Query(None, description="Explicit calendar ID for mixed-calendar schedules"),
    db: Session = Depends(get_db),
):
    """Evaluate and rank all budget scenarios for a site side-by-side."""
    if not db.query(Site).filter(Site.site_id == site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    try:
        return BudgetService(db).compare_scenarios(site_id, calendar_id=calendar_id)
    except ValueError as exc:
        msg = str(exc)
        raise HTTPException(status_code=_budget_error_status(msg), detail=msg) from exc


@router.get("/scenarios/{scenario_id}/export")
def export_budget_scenario(
    scenario_id: str,
    format: str = Query("csv", description="csv | html"),
    actuals_source_type: str = Query("survey", description="survey | weighbridge | plant_feed"),
    calendar_id: Optional[str] = Query(None, description="Explicit calendar ID for mixed-calendar schedules"),
    db: Session = Depends(get_db),
):
    svc = BudgetService(db)
    try:
        if format.lower().strip() == "html":
            return HTMLResponse(
                content=svc.export_html(
                    scenario_id, actuals_source_type=actuals_source_type, calendar_id=calendar_id
                )
            )
        import re as _re
        safe_id = _re.sub(r"[^A-Za-z0-9_-]", "", str(scenario_id)[:8]) or "export"
        return PlainTextResponse(
            content=svc.export_csv(
                scenario_id, actuals_source_type=actuals_source_type, calendar_id=calendar_id
            ),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="mine_budget_{safe_id}.csv"'},
        )
    except ValueError as exc:
        msg = str(exc)
        raise HTTPException(status_code=_budget_error_status(msg), detail=msg) from exc
