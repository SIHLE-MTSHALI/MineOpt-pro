"""
Operational Reconciliation & Auto-Depletion Router (Phase 7).
"""

from datetime import datetime
from typing import List, Optional
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from ..schemas.base import FiniteBaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..services.reconciliation_service import ReconciliationService
from ..services.security import UserContext, get_current_user, user_can_write_site

router = APIRouter(prefix="/reconciliation", tags=["Reconciliation"])


class SurveyDepleteRequest(FiniteBaseModel):
    site_id: str
    period_id: Optional[str] = None
    surface_id: Optional[str] = None
    survey_points: Optional[List[List[float]]] = None
    density_t_m3: float = Field(1.45, gt=0.5, le=6.0)


class StockpileAdjustRequest(FiniteBaseModel):
    node_id: str
    surveyed_tonnes: float = Field(..., ge=0.0)
    reason: str = Field(..., min_length=2)
    adjusted_by: str = "engineer"


@router.post("/survey-deplete")
def survey_deplete(req: SurveyDepleteRequest, db: Session = Depends(get_db)):
    """Compute surveyed cut volume against mining blocks and auto-deplete slice_states."""
    try:
        return ReconciliationService(db).survey_deplete(
            site_id=req.site_id,
            period_id=req.period_id,
            surface_id=req.surface_id,
            survey_points=req.survey_points,
            density_t_m3=req.density_t_m3,
        )
    except ValueError as exc:
        msg = str(exc)
        status_code = 422 if any(k in msg for k in ("DUAL_TAGGED_LOCATION", "INVALID_HORIZON", "INVALID_RECORD_DATE", "NONEXISTENT_DST_LOCAL_TIME")) else 400
        raise HTTPException(status_code=status_code, detail=msg) from exc


@router.post("/actuals-import")
async def import_actuals_csv(
    site_id: str = Query(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """Import operational actuals (weighbridge, plant_feed, lab_assay, survey) from CSV."""
    max_bytes = 25 * 1024 * 1024
    chunks = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail="CSV upload exceeds 25 MB limit")
        chunks.append(chunk)
    raw = b"".join(chunks)
    try:
        return ReconciliationService(db).import_actuals_csv(site_id=site_id, csv_bytes=raw)
    except ValueError as exc:
        msg = str(exc)
        status_code = 422 if any(k in msg for k in ("DUAL_TAGGED_LOCATION", "INVALID_HORIZON", "INVALID_RECORD_DATE", "NONEXISTENT_DST_LOCAL_TIME")) else 400
        raise HTTPException(status_code=status_code, detail=msg) from exc


@router.get("/site/{site_id}/kpis")
def get_reconciliation_kpis(
    site_id: str,
    schedule_version_id: Optional[str] = Query(default=None),
    save_snapshot: bool = Query(default=False),
    start_date: Optional[datetime] = Query(default=None),
    end_date: Optional[datetime] = Query(default=None),
    current_user: UserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return F1 (Model-to-Mine), F2 (Mine-to-Plant), F3, spatial compliance & quality variances."""
    if save_snapshot and not user_can_write_site(db, current_user, site_id):
        raise HTTPException(
            status_code=403,
            detail="Saving reconciliation snapshots requires write access to this site",
        )
    try:
        return ReconciliationService(db).compute_kpis(
            site_id=site_id,
            schedule_version_id=schedule_version_id,
            save_snapshot=save_snapshot,
            start_date=start_date,
            end_date=end_date,
        )
    except ValueError as exc:
        msg = str(exc)
        if "SCHEDULE_VERSION_NOT_FOUND" in msg:
            status_code = 404
        elif "INVALID_HORIZON" in msg:
            status_code = 422
        else:
            status_code = 400
        raise HTTPException(status_code=status_code, detail=msg) from exc


@router.post("/site/{site_id}/snapshots")
def create_reconciliation_snapshot(
    site_id: str,
    schedule_version_id: Optional[str] = Query(default=None),
    start_date: Optional[datetime] = Query(default=None),
    end_date: Optional[datetime] = Query(default=None),
    current_user: UserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Compute and persist a reconciliation KPI snapshot (write-authorized users only)."""
    if not user_can_write_site(db, current_user, site_id):
        raise HTTPException(
            status_code=403,
            detail="Saving reconciliation snapshots requires write access to this site",
        )
    try:
        return ReconciliationService(db).compute_kpis(
            site_id=site_id,
            schedule_version_id=schedule_version_id,
            save_snapshot=True,
            start_date=start_date,
            end_date=end_date,
        )
    except ValueError as exc:
        msg = str(exc)
        if "SCHEDULE_VERSION_NOT_FOUND" in msg:
            status_code = 404
        elif "INVALID_HORIZON" in msg:
            status_code = 422
        else:
            status_code = 400
        raise HTTPException(status_code=status_code, detail=msg) from exc


@router.post("/stockpile-adjust")
def adjust_stockpile_survey(req: StockpileAdjustRequest, db: Session = Depends(get_db)):
    """Apply an audited survey adjustment to a FlowNode StockpileConfig."""
    try:
        return ReconciliationService(db).adjust_stockpile(
            node_id=req.node_id,
            surveyed_tonnes=req.surveyed_tonnes,
            reason=req.reason,
            adjusted_by=req.adjusted_by,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
