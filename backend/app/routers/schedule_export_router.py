"""Multi-Format Stakeholder Schedule Export Router (Wave 30 / v2.41.0)."""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..database import get_db
from ..services.schedule_export_service import (
    SUPPORTED_FORMATS,
    ScheduleExportService,
    weasyprint_available,
)

router = APIRouter(prefix="/schedule", tags=["Schedule Export Suite"])


@router.get("/versions/{version_id}/export/formats")
def list_schedule_export_formats(version_id: str, db: Session = Depends(get_db)):
    """List supported multi-format stakeholder & engineering schedule exports and PDF engine status."""
    from ..domain.models_scheduling import ScheduleVersion

    sv = db.query(ScheduleVersion).filter(ScheduleVersion.version_id == version_id).first()
    if not sv:
        raise HTTPException(status_code=404, detail=f"Schedule version '{version_id}' not found")
    wp_ok = weasyprint_available()
    return {
        "schedule_version_id": version_id,
        "pdf_engine": "weasyprint" if wp_ok else "builtin_pdf14_fallback",
        "formats": SUPPORTED_FORMATS,
    }


@router.get("/versions/{version_id}/export")
def export_schedule_pack(
    version_id: str,
    format: str = Query(..., description="html_deck|pdf|xlsx|dxf|geojson|msp_xml|csv_zip"),
    period_ids: Optional[str] = Query(default=None, description="Optional comma-separated period_ids"),
    include_chpp: bool = Query(default=True),
    include_shifts: bool = Query(default=True),
    theme: str = Query(default="light", pattern="^(light|dark)$"),
    audience: str = Query(default="executive", pattern="^(executive|operations|technical)$"),
    db: Session = Depends(get_db),
):
    """Export a schedule version in stakeholder, spreadsheet, CAD, GIS, MS Project, or CSV/ZIP format."""
    pids: Optional[List[str]]
    if period_ids is None:
        pids = None
    else:
        pids = [p.strip() for p in period_ids.split(",") if p.strip()]
        if not pids:
            raise HTTPException(
                status_code=422,
                detail="period_ids cannot be blank; omit the parameter to export all schedule periods.",
            )
    svc = ScheduleExportService(db)
    try:
        payload, media_type, filename = svc.export(
            version_id=version_id,
            fmt=format,
            period_ids=pids,
            include_chpp=include_chpp,
            include_shifts=include_shifts,
            theme=theme,
            audience=audience,
        )
    except ValueError as exc:
        msg = str(exc)
        status = 404 if "not found" in msg.lower() else 422
        raise HTTPException(status_code=status, detail=msg) from exc

    return Response(
        content=payload,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
