"""
Borehole Router - Phase 2 Borehole Data Workflows

REST API endpoints for borehole data management:
- POST /boreholes/import - Import borehole data from files
- GET /boreholes/{site_id} - List boreholes for a site
- GET /boreholes/{collar_id}/details - Get borehole details with intervals
- GET /boreholes/{collar_id}/trace - Get 3D trace coordinates
- DELETE /boreholes/{collar_id} - Delete a borehole
"""

from fastapi import APIRouter, UploadFile, File, Form, HTTPException, Depends, Query
from pydantic import BaseModel, Field
from typing import List, Dict, Optional, Any
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import get_db
from ._upload_utils import read_upload_bounded
from ..services.borehole_import_service import get_borehole_import_service, BoreholeImportResult
from ..domain.models_borehole import (
    BoreholeCollar, BoreholeSurvey, BoreholeInterval, 
    BoreholeAssay, Borehole3DTrace
)


router = APIRouter(prefix="/boreholes", tags=["Boreholes"])


# Response Models

class ImportErrorResponse(BaseModel):
    """Import error/warning in response."""
    hole_id: str
    field: str
    message: str
    row_number: Optional[int]
    severity: str


class BoreholeImportResponse(BaseModel):
    """Response from borehole import operation."""
    success: bool
    collars_imported: int
    surveys_imported: int
    intervals_imported: int
    assays_imported: int
    traces_calculated: int
    errors: List[ImportErrorResponse]
    warnings: List[ImportErrorResponse]
    collar_ids: List[str]


class CollarSummaryResponse(BaseModel):
    """Summary of a borehole collar."""
    collar_id: str
    hole_id: str
    easting: float
    northing: float
    elevation: float
    total_depth: Optional[float]
    hole_type: str
    interval_count: int
    has_surveys: bool


class SurveyResponse(BaseModel):
    """Survey measurement response."""
    survey_id: str
    depth: float
    azimuth: float
    dip: float


class IntervalResponse(BaseModel):
    """Interval response with quality data."""
    interval_id: str
    from_depth: float
    to_depth: float
    thickness: float
    seam_name: Optional[str]
    lithology_code: Optional[str]
    quality_vector: Optional[Dict[str, float]]


class TracePointResponse(BaseModel):
    """3D trace point response."""
    sequence: int
    depth: float
    easting: float
    northing: float
    elevation: float


class BoreholeDetailResponse(BaseModel):
    """Full borehole details."""
    collar_id: str
    hole_id: str
    hole_name: Optional[str]
    easting: float
    northing: float
    elevation: float
    azimuth: float
    dip: float
    total_depth: Optional[float]
    hole_type: str
    status: str
    source_format: Optional[str]
    source_file: Optional[str]
    surveys: List[SurveyResponse]
    intervals: List[IntervalResponse]
    trace_point_count: int


# Endpoints

@router.post("/import", response_model=BoreholeImportResponse)
def import_boreholes(
    site_id: str = Form(...),
    collar_file: UploadFile = File(..., description="Collar CSV file"),
    survey_file: Optional[UploadFile] = File(None, description="Optional survey CSV file"),
    lithology_file: Optional[UploadFile] = File(None, description="Optional lithology/seam CSV file"),
    assay_file: Optional[UploadFile] = File(None, description="Optional assay CSV file"),
    dtm_surface_id: Optional[str] = Form(None, description="Optional DTM surface ID for collar RL check"),
    source_format: str = Form("CSV"),
    db: Session = Depends(get_db)
):
    """
    Import borehole data from up to 4 linked CSV/TXT files (Collar, Survey, Lithology, Assay).
    Uses chunked bulk inserts capable of ingesting 2,500+ boreholes / 30,000+ intervals rapidly.
    """
    service = get_borehole_import_service(db)

    collar_content = read_upload_bounded(collar_file)
    survey_content = read_upload_bounded(survey_file) if survey_file else None
    lith_content = read_upload_bounded(lithology_file) if lithology_file else None
    assay_content = read_upload_bounded(assay_file) if assay_file else None

    result = service.import_boreholes_bulk(
        site_id=site_id,
        collar_content=collar_content,
        collar_filename=collar_file.filename or "collar.csv",
        survey_content=survey_content,
        survey_filename=survey_file.filename if survey_file else None,
        lithology_content=lith_content,
        lithology_filename=lithology_file.filename if lithology_file else None,
        assay_content=assay_content,
        assay_filename=assay_file.filename if assay_file else None,
        source_format=source_format,
        dtm_surface_id=dtm_surface_id,
    )
    
    # Convert to response
    return BoreholeImportResponse(
        success=result.success,
        collars_imported=result.collars_imported,
        surveys_imported=result.surveys_imported,
        intervals_imported=result.intervals_imported,
        assays_imported=result.assays_imported,
        traces_calculated=result.traces_calculated,
        errors=[
            ImportErrorResponse(
                hole_id=e.hole_id,
                field=e.field,
                message=e.message,
                row_number=e.row_number,
                severity=e.severity
            ) for e in result.errors
        ],
        warnings=[
            ImportErrorResponse(
                hole_id=e.hole_id,
                field=e.field,
                message=e.message,
                row_number=e.row_number,
                severity=e.severity
            ) for e in result.warnings
        ],
        collar_ids=result.collar_ids
    )


@router.get("/site/{site_id}", response_model=List[CollarSummaryResponse])
def list_boreholes(
    site_id: str,
    hole_type: Optional[str] = Query(None, description="Filter by hole type"),
    status: Optional[str] = Query(None, description="Filter by status"),
    limit: Optional[int] = Query(None, ge=1, le=10000),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db)
):
    """List boreholes for a site using aggregated counts (no N+1 queries)."""
    query = db.query(BoreholeCollar).filter(BoreholeCollar.site_id == site_id)
    if hole_type:
        query = query.filter(BoreholeCollar.hole_type == hole_type)
    if status:
        query = query.filter(BoreholeCollar.status == status)
    query = query.order_by(BoreholeCollar.hole_id)
    if limit is not None:
        query = query.offset(offset).limit(limit)
    collars = query.all()
    if not collars:
        return []

    iv_counts = dict(
        db.query(BoreholeInterval.collar_id, func.count(BoreholeInterval.interval_id))
        .join(BoreholeCollar, BoreholeCollar.collar_id == BoreholeInterval.collar_id)
        .filter(BoreholeCollar.site_id == site_id)
        .group_by(BoreholeInterval.collar_id)
        .all()
    )
    sv_counts = dict(
        db.query(BoreholeSurvey.collar_id, func.count(BoreholeSurvey.survey_id))
        .join(BoreholeCollar, BoreholeCollar.collar_id == BoreholeSurvey.collar_id)
        .filter(BoreholeCollar.site_id == site_id)
        .group_by(BoreholeSurvey.collar_id)
        .all()
    )

    return [
        CollarSummaryResponse(
            collar_id=c.collar_id,
            hole_id=c.hole_id,
            easting=c.easting,
            northing=c.northing,
            elevation=c.elevation,
            total_depth=c.total_depth,
            hole_type=c.hole_type,
            interval_count=int(iv_counts.get(c.collar_id, 0)),
            has_surveys=int(sv_counts.get(c.collar_id, 0)) > 0,
        )
        for c in collars
    ]


@router.get("/{site_id}/paged")
def list_boreholes_paged(
    site_id: str,
    search: Optional[str] = Query(None),
    hole_type: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    """Server-side paginated borehole table lookup for multi-thousand-hole sites."""
    query = db.query(BoreholeCollar).filter(BoreholeCollar.site_id == site_id)
    if search:
        pattern = f"%{search.strip()}%"
        query = query.filter(BoreholeCollar.hole_id.ilike(pattern))
    if hole_type:
        query = query.filter(BoreholeCollar.hole_type == hole_type)
    total = query.count()
    items_raw = query.order_by(BoreholeCollar.hole_id).offset(offset).limit(limit).all()

    iv_counts = {}
    if items_raw:
        cids = [c.collar_id for c in items_raw]
        iv_counts = dict(
            db.query(BoreholeInterval.collar_id, func.count(BoreholeInterval.interval_id))
            .filter(BoreholeInterval.collar_id.in_(cids))
            .group_by(BoreholeInterval.collar_id)
            .all()
        )
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [
            {
                "collar_id": c.collar_id,
                "hole_id": c.hole_id,
                "easting": c.easting,
                "northing": c.northing,
                "elevation": c.elevation,
                "total_depth": c.total_depth,
                "hole_type": c.hole_type,
                "interval_count": int(iv_counts.get(c.collar_id, 0)),
            }
            for c in items_raw
        ],
    }


@router.get("/{site_id}/scene-pack")
def get_borehole_scene_pack(site_id: str, db: Session = Depends(get_db)):
    """
    Compact packed geometry payload for high-speed WebGL rendering of 5,000+ boreholes.
    Returns collars and minimum-curvature trace line segments in 2 bulk DB queries.
    """
    collars = (
        db.query(
            BoreholeCollar.collar_id,
            BoreholeCollar.hole_id,
            BoreholeCollar.easting,
            BoreholeCollar.northing,
            BoreholeCollar.elevation,
            BoreholeCollar.total_depth,
        )
        .filter(BoreholeCollar.site_id == site_id)
        .order_by(BoreholeCollar.hole_id)
        .all()
    )
    if not collars:
        return {
            "count": 0,
            "origin": [0.0, 0.0, 0.0],
            "collar_ids": [],
            "hole_ids": [],
            "collars_xyz": [],
            "trace_segments_xyz": [],
            "total_depths": [],
        }

    ox = sum(c.easting for c in collars) / len(collars)
    oy = sum(c.northing for c in collars) / len(collars)
    oz = sum(c.elevation for c in collars) / len(collars)

    traces = (
        db.query(
            Borehole3DTrace.collar_id,
            Borehole3DTrace.sequence,
            Borehole3DTrace.easting,
            Borehole3DTrace.northing,
            Borehole3DTrace.elevation,
        )
        .join(BoreholeCollar, BoreholeCollar.collar_id == Borehole3DTrace.collar_id)
        .filter(BoreholeCollar.site_id == site_id)
        .order_by(Borehole3DTrace.collar_id, Borehole3DTrace.sequence)
        .all()
    )

    by_cid: Dict[str, List[Any]] = {}
    for cid, _seq, e, n, z in traces:
        by_cid.setdefault(cid, []).append((e, n, z))

    segments: List[float] = []
    collars_xyz: List[float] = []
    collar_ids: List[str] = []
    hole_ids: List[str] = []
    total_depths: List[float] = []

    for cid, hid, e, n, z, td in collars:
        collar_ids.append(cid)
        hole_ids.append(hid)
        td_val = float(td or 40.0)
        total_depths.append(td_val)
        collars_xyz.extend([float(e), float(n), float(z)])
        pts = by_cid.get(cid)
        if pts and len(pts) >= 2:
            for k in range(len(pts) - 1):
                p0, p1 = pts[k], pts[k + 1]
                segments.extend([p0[0], p0[1], p0[2], p1[0], p1[1], p1[2]])
        else:
            segments.extend([float(e), float(n), float(z), float(e), float(n), float(z - td_val)])

    return {
        "count": len(collars),
        "origin": [round(ox, 4), round(oy, 4), round(oz, 4)],
        "collar_ids": collar_ids,
        "hole_ids": hole_ids,
        "collars_xyz": collars_xyz,
        "trace_segments_xyz": segments,
        "total_depths": total_depths,
    }


@router.get("/{site_id}/qaqc")
def get_borehole_qaqc(
    site_id: str,
    dtm_surface_id: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    """Run geological QA/QC checks over persisted boreholes for a site."""
    from ..services.borehole_import_service import CollarRecord, IntervalRecord, SurveyRecord

    collars_db = (
        db.query(BoreholeCollar).filter(BoreholeCollar.site_id == site_id).all()
    )
    if not collars_db:
        return {"total_holes": 0, "issue_count": 0, "issues": []}

    cid_to_hid = {c.collar_id: c.hole_id for c in collars_db}
    collars = [
        CollarRecord(
            hole_id=c.hole_id,
            easting=c.easting,
            northing=c.northing,
            elevation=c.elevation,
            total_depth=c.total_depth,
            azimuth=c.azimuth or 0.0,
            dip=c.dip if c.dip is not None else -90.0,
            hole_type=c.hole_type or "Exploration",
        )
        for c in collars_db
    ]
    surveys = [
        SurveyRecord(hole_id=cid_to_hid[s.collar_id], depth=s.depth, azimuth=s.azimuth, dip=s.dip)
        for s in db.query(BoreholeSurvey)
        .filter(BoreholeSurvey.collar_id.in_(list(cid_to_hid.keys())))
        .all()
    ]
    intervals = [
        IntervalRecord(
            hole_id=cid_to_hid[iv.collar_id],
            from_depth=iv.from_depth,
            to_depth=iv.to_depth,
            seam_name=iv.seam_name,
            lithology_code=iv.lithology_code,
            quality_values=iv.quality_vector or {},
        )
        for iv in db.query(BoreholeInterval)
        .filter(BoreholeInterval.collar_id.in_(list(cid_to_hid.keys())))
        .all()
    ]
    issues = get_borehole_import_service(db).check_qaqc(
        collars, surveys, intervals, dtm_surface_id=dtm_surface_id
    )
    return {
        "total_holes": len(collars),
        "total_intervals": len(intervals),
        "issue_count": len(issues),
        "issues": [
            {
                "hole_id": i.hole_id,
                "field": i.field,
                "message": i.message,
                "severity": i.severity,
            }
            for i in issues[:500]
        ],
    }


@router.get("/{collar_id}", response_model=BoreholeDetailResponse)
def get_borehole_details(
    collar_id: str,
    db: Session = Depends(get_db)
):
    """Get full details for a borehole including surveys and intervals."""
    collar = db.query(BoreholeCollar).filter(
        BoreholeCollar.collar_id == collar_id
    ).first()
    
    if not collar:
        raise HTTPException(404, "Borehole not found")
    
    # Get surveys
    surveys = db.query(BoreholeSurvey).filter(
        BoreholeSurvey.collar_id == collar_id
    ).order_by(BoreholeSurvey.depth).all()
    
    # Get intervals
    intervals = db.query(BoreholeInterval).filter(
        BoreholeInterval.collar_id == collar_id
    ).order_by(BoreholeInterval.from_depth).all()
    
    # Get trace count
    trace_count = db.query(Borehole3DTrace).filter(
        Borehole3DTrace.collar_id == collar_id
    ).count()
    
    return BoreholeDetailResponse(
        collar_id=collar.collar_id,
        hole_id=collar.hole_id,
        hole_name=collar.hole_name,
        easting=collar.easting,
        northing=collar.northing,
        elevation=collar.elevation,
        azimuth=collar.azimuth,
        dip=collar.dip,
        total_depth=collar.total_depth,
        hole_type=collar.hole_type,
        status=collar.status,
        source_format=collar.source_format,
        source_file=collar.source_file,
        surveys=[
            SurveyResponse(
                survey_id=s.survey_id,
                depth=s.depth,
                azimuth=s.azimuth,
                dip=s.dip
            ) for s in surveys
        ],
        intervals=[
            IntervalResponse(
                interval_id=i.interval_id,
                from_depth=i.from_depth,
                to_depth=i.to_depth,
                thickness=i.thickness,
                seam_name=i.seam_name,
                lithology_code=i.lithology_code,
                quality_vector=i.quality_vector
            ) for i in intervals
        ],
        trace_point_count=trace_count
    )


@router.get("/{collar_id}/trace", response_model=List[TracePointResponse])
def get_borehole_trace(
    collar_id: str,
    db: Session = Depends(get_db)
):
    """Get the 3D trace coordinates for a borehole."""
    collar = db.query(BoreholeCollar).filter(
        BoreholeCollar.collar_id == collar_id
    ).first()
    
    if not collar:
        raise HTTPException(404, "Borehole not found")
    
    traces = db.query(Borehole3DTrace).filter(
        Borehole3DTrace.collar_id == collar_id
    ).order_by(Borehole3DTrace.sequence).all()
    
    return [
        TracePointResponse(
            sequence=t.sequence,
            depth=t.depth,
            easting=t.easting,
            northing=t.northing,
            elevation=t.elevation
        ) for t in traces
    ]


@router.get("/{collar_id}/assays/{quality_field}")
def get_borehole_assays(
    collar_id: str,
    quality_field: str,
    db: Session = Depends(get_db)
):
    """
    Get assay values for a specific quality field.
    
    Returns depth vs value data suitable for plotting.
    """
    collar = db.query(BoreholeCollar).filter(
        BoreholeCollar.collar_id == collar_id
    ).first()
    
    if not collar:
        raise HTTPException(404, "Borehole not found")
    
    intervals = db.query(BoreholeInterval).filter(
        BoreholeInterval.collar_id == collar_id
    ).order_by(BoreholeInterval.from_depth).all()
    
    data = []
    for interval in intervals:
        if interval.quality_vector and quality_field in interval.quality_vector:
            data.append({
                "from_depth": interval.from_depth,
                "to_depth": interval.to_depth,
                "mid_depth": (interval.from_depth + interval.to_depth) / 2,
                "value": interval.quality_vector[quality_field],
                "seam": interval.seam_name
            })
    
    return {
        "hole_id": collar.hole_id,
        "quality_field": quality_field,
        "data": data
    }


@router.delete("/{collar_id}")
def delete_borehole(
    collar_id: str,
    db: Session = Depends(get_db)
):
    """Delete a borehole and all related data."""
    collar = db.query(BoreholeCollar).filter(
        BoreholeCollar.collar_id == collar_id
    ).first()
    
    if not collar:
        raise HTTPException(404, "Borehole not found")
    
    # Delete related trace records
    db.query(Borehole3DTrace).filter(
        Borehole3DTrace.collar_id == collar_id
    ).delete()
    
    # Cascade delete will handle surveys, intervals, assays
    db.delete(collar)
    db.commit()
    
    return {"message": f"Borehole {collar.hole_id} deleted"}


@router.get("/site/{site_id}/quality-summary")
def get_quality_summary(
    site_id: str,
    db: Session = Depends(get_db)
):
    """
    Get a summary of quality data across all boreholes for a site.
    
    Returns available quality fields and basic statistics.
    """
    # Get all intervals for the site
    collars = db.query(BoreholeCollar.collar_id).filter(
        BoreholeCollar.site_id == site_id
    ).all()
    collar_ids = [c.collar_id for c in collars]
    
    if not collar_ids:
        return {"quality_fields": [], "borehole_count": 0, "interval_count": 0}
    
    intervals = db.query(BoreholeInterval).filter(
        BoreholeInterval.collar_id.in_(collar_ids)
    ).all()
    
    # Collect all quality fields
    quality_stats: Dict[str, Dict[str, Any]] = {}
    
    for interval in intervals:
        if interval.quality_vector:
            for field, value in interval.quality_vector.items():
                if field not in quality_stats:
                    quality_stats[field] = {
                        "count": 0,
                        "min": float('inf'),
                        "max": float('-inf'),
                        "sum": 0
                    }
                
                stats = quality_stats[field]
                stats["count"] += 1
                stats["min"] = min(stats["min"], value)
                stats["max"] = max(stats["max"], value)
                stats["sum"] += value
    
    # Calculate averages
    quality_fields = []
    for field, stats in quality_stats.items():
        if stats["count"] > 0:
            quality_fields.append({
                "name": field,
                "count": stats["count"],
                "min": stats["min"],
                "max": stats["max"],
                "avg": stats["sum"] / stats["count"]
            })
    
    return {
        "borehole_count": len(collar_ids),
        "interval_count": len(intervals),
        "quality_fields": quality_fields
    }
