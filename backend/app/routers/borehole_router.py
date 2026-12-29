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
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from ..schemas.base import FiniteBaseModel
from typing import List, Dict, Optional, Any
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import get_db
from ._upload_utils import read_upload_bounded
from ..services.borehole_import_service import get_borehole_import_service, BoreholeImportResult
from ..services.security import UserContext, assert_site_access, get_current_user
from ..domain.models_borehole import (
    BoreholeCollar, BoreholeSurvey, BoreholeInterval, 
    BoreholeAssay, Borehole3DTrace
)


router = APIRouter(prefix="/boreholes", tags=["Boreholes"])


# Response Models

class ImportErrorResponse(FiniteBaseModel):
    """Import error/warning in response."""
    hole_id: str
    field: str
    message: str
    row_number: Optional[int]
    severity: str


class BoreholeImportResponse(FiniteBaseModel):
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


class CollarSummaryResponse(FiniteBaseModel):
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


class SurveyResponse(FiniteBaseModel):
    """Survey measurement response."""
    survey_id: str
    depth: float
    azimuth: float
    dip: float


class IntervalResponse(FiniteBaseModel):
    """Interval response with quality data."""
    interval_id: str
    from_depth: float
    to_depth: float
    thickness: float
    seam_name: Optional[str]
    lithology_code: Optional[str]
    quality_vector: Optional[Dict[str, float]]


class TracePointResponse(FiniteBaseModel):
    """3D trace point response."""
    sequence: int
    depth: float
    easting: float
    northing: float
    elevation: float


class BoreholeDetailResponse(FiniteBaseModel):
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
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """
    Import borehole data from up to 4 linked CSV/TXT files (Collar, Survey, Lithology, Assay).
    Uses chunked bulk inserts capable of ingesting 2,500+ boreholes / 30,000+ intervals rapidly.
    """
    assert_site_access(db, current_user, site_id)
    service = get_borehole_import_service(db)

    collar_content = read_upload_bounded(collar_file)
    survey_content = read_upload_bounded(survey_file) if survey_file else None
    lith_content = read_upload_bounded(lithology_file) if lithology_file else None
    assay_content = read_upload_bounded(assay_file) if assay_file else None

    try:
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
    except ValueError as exc:
        msg = str(exc)
        low = msg.lower()
        code = 403 if "does not belong" in low else (404 if "not found" in low else 422)
        raise HTTPException(status_code=code, detail=msg) from exc
    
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


@router.get("/{site_id}/pack-3d")
@router.get("/{site_id}/scene-pack")
def get_borehole_scene_pack(site_id: str, db: Session = Depends(get_db)):
    """
    Compact packed geometry payload for high-speed WebGL rendering of 5,000+ boreholes.
    Returns collars, minimum-curvature trace line segments, site UTM bounds, and
    3D downhole lithology/seam interval segments for cylindrical 3D borehole rendering.
    """
    from ..services.compositing_service import interpolate_point_on_trace

    collars = (
        db.query(BoreholeCollar)
        .filter(BoreholeCollar.site_id == site_id)
        .order_by(BoreholeCollar.hole_id)
        .all()
    )
    if not collars:
        return {
            "count": 0,
            "origin": [0.0, 0.0, 0.0],
            "bounds": {"min_e": 0.0, "max_e": 0.0, "min_n": 0.0, "max_n": 0.0, "min_rl": 0.0, "max_rl": 0.0},
            "collar_ids": [],
            "hole_ids": [],
            "collars_xyz": [],
            "trace_segments_xyz": [],
            "total_depths": [],
            "interval_segments": [],
            "lithologies": [],
            "seams": [],
        }

    cids = [c.collar_id for c in collars]
    ox = sum(c.easting for c in collars) / len(collars)
    oy = sum(c.northing for c in collars) / len(collars)
    oz = sum(c.elevation for c in collars) / len(collars)

    min_e = min(c.easting for c in collars)
    max_e = max(c.easting for c in collars)
    min_n = min(c.northing for c in collars)
    max_n = max(c.northing for c in collars)
    min_rl = min(c.elevation - float(c.total_depth or 40.0) for c in collars)
    max_rl = max(c.elevation for c in collars)

    traces = (
        db.query(Borehole3DTrace)
        .filter(Borehole3DTrace.collar_id.in_(cids))
        .order_by(Borehole3DTrace.collar_id, Borehole3DTrace.sequence)
        .all()
    )

    by_cid_pts: Dict[str, List[Any]] = {}
    by_cid_traces: Dict[str, List[Borehole3DTrace]] = {}
    for tr in traces:
        by_cid_pts.setdefault(tr.collar_id, []).append((tr.easting, tr.northing, tr.elevation))
        by_cid_traces.setdefault(tr.collar_id, []).append(tr)

    segments: List[float] = []
    collars_xyz: List[float] = []
    collar_ids: List[str] = []
    hole_ids: List[str] = []
    total_depths: List[float] = []
    collar_map: Dict[str, BoreholeCollar] = {}

    for c in collars:
        cid = c.collar_id
        collar_map[cid] = c
        collar_ids.append(cid)
        hole_ids.append(c.hole_id)
        td_val = float(c.total_depth or 40.0)
        total_depths.append(td_val)
        collars_xyz.extend([float(c.easting), float(c.northing), float(c.elevation)])
        pts = by_cid_pts.get(cid)
        if pts and len(pts) >= 2:
            for k in range(len(pts) - 1):
                p0, p1 = pts[k], pts[k + 1]
                segments.extend([p0[0], p0[1], p0[2], p1[0], p1[1], p1[2]])
        else:
            segments.extend([float(c.easting), float(c.northing), float(c.elevation), float(c.easting), float(c.northing), float(c.elevation - td_val)])

    intervals = (
        db.query(
            BoreholeInterval.collar_id,
            BoreholeInterval.from_depth,
            BoreholeInterval.to_depth,
            BoreholeInterval.lithology_code,
            BoreholeInterval.seam_name,
            BoreholeInterval.quality_vector,
        )
        .filter(BoreholeInterval.collar_id.in_(cids))
        .order_by(BoreholeInterval.collar_id, BoreholeInterval.from_depth)
        .limit(25000)
        .all()
    )

    interval_segments: List[Dict[str, Any]] = []
    lith_set = set()
    seam_set = set()
    for cid_iv, f_dep, t_dep, lith_c, seam_n, qv_raw in intervals:
        col = collar_map.get(cid_iv)
        if not col or t_dep <= f_dep:
            continue
        tr_list = by_cid_traces.get(cid_iv)
        if not tr_list:
            e0 = round(float(col.easting), 2)
            n0 = round(float(col.northing), 2)
            el0 = float(col.elevation)
            p0_xyz = [e0, n0, round(el0 - float(f_dep), 2)]
            p1_xyz = [e0, n0, round(el0 - float(t_dep), 2)]
        else:
            p0 = interpolate_point_on_trace(col, tr_list, float(f_dep))
            p1 = interpolate_point_on_trace(col, tr_list, float(t_dep))
            p0_xyz = [round(float(p0[0]), 2), round(float(p0[1]), 2), round(float(p0[2]), 2)]
            p1_xyz = [round(float(p1[0]), 2), round(float(p1[1]), 2), round(float(p1[2]), 2)]
        lith = (lith_c or "Unknown").strip()
        seam = (seam_n or "").strip() or None
        is_coal = bool(seam) or ("coal" in lith.lower())
        if lith:
            lith_set.add(lith)
        if seam:
            seam_set.add(seam)
        qv = qv_raw or {}
        ash_val = qv.get("Ash_ADB", qv.get("Ash", qv.get("ash")))
        cv_val = qv.get("CV_ARB", qv.get("CV", qv.get("cv")))
        interval_segments.append({
            "cid": cid_iv,
            "hid": col.hole_id,
            "p0": p0_xyz,
            "p1": p1_xyz,
            "from_m": round(float(f_dep), 2),
            "to_m": round(float(t_dep), 2),
            "lith": lith,
            "seam": seam,
            "is_coal": is_coal,
            "ash": round(float(ash_val), 2) if ash_val is not None else None,
            "cv": round(float(cv_val), 2) if cv_val is not None else None,
        })

    return JSONResponse(content={
        "count": len(collars),
        "origin": [round(ox, 4), round(oy, 4), round(oz, 4)],
        "bounds": {
            "min_e": round(float(min_e), 2),
            "max_e": round(float(max_e), 2),
            "min_n": round(float(min_n), 2),
            "max_n": round(float(max_n), 2),
            "min_rl": round(float(min_rl), 2),
            "max_rl": round(float(max_rl), 2),
        },
        "collar_ids": collar_ids,
        "hole_ids": hole_ids,
        "collars_xyz": collars_xyz,
        "trace_segments_xyz": segments,
        "total_depths": total_depths,
        "interval_segments": interval_segments,
        "lithologies": sorted(lith_set),
        "seams": sorted(seam_set),
    })


class FenceCorrelationRequest(FiniteBaseModel):
    site_id: str
    collar_ids: Optional[List[str]] = None
    start: Optional[List[float]] = None
    end: Optional[List[float]] = None
    swath_width_m: float = Field(350.0, gt=5.0, le=5000.0)
    max_holes: int = Field(16, ge=2, le=40)


@router.post("/fence-correlation")
def compute_fence_correlation(
    payload: FenceCorrelationRequest,
    db: Session = Depends(get_db),
):
    """
    Build a multi-borehole stratigraphic correlation fence diagram.
    Projects holes within `swath_width_m` of an arbitrary E-W/N-S/oblique line (or ordered explicit `collar_ids`),
    samples the site topography TIN if available, and builds seam-by-seam roof/floor correlation polygons.
    """
    import math
    from ..domain.models_surface import Surface, SurfaceType
    from ..services.surface_service import SurfaceService

    collars = db.query(BoreholeCollar).filter(BoreholeCollar.site_id == payload.site_id).all()
    if not collars:
        raise HTTPException(404, "No boreholes found for site")

    if payload.collar_ids:
        cmap = {c.collar_id: c for c in collars}
        selected = [cmap[cid] for cid in payload.collar_ids if cid in cmap]
        if len(selected) < 2:
            raise HTTPException(400, "At least 2 valid collar_ids required")
        sx, sy = float(selected[0].easting), float(selected[0].northing)
        ex, ey = float(selected[-1].easting), float(selected[-1].northing)
        dx, dy = ex - sx, ey - sy
        line_len = math.hypot(dx, dy) or 1.0
        ux, uy = dx / line_len, dy / line_len
        projected = []
        ch_acc = 0.0
        for idx, c in enumerate(selected):
            if idx > 0:
                ch_acc += math.hypot(c.easting - selected[idx - 1].easting, c.northing - selected[idx - 1].northing)
            projected.append((ch_acc, c))
    else:
        if payload.start and payload.end and len(payload.start) >= 2 and len(payload.end) >= 2:
            sx, sy = float(payload.start[0]), float(payload.start[1])
            ex, ey = float(payload.end[0]), float(payload.end[1])
        else:
            min_e = min(c.easting for c in collars)
            max_e = max(c.easting for c in collars)
            mid_n = 0.5 * (min(c.northing for c in collars) + max(c.northing for c in collars))
            sx, sy, ex, ey = min_e, mid_n, max_e, mid_n

        dx, dy = ex - sx, ey - sy
        line_len = math.hypot(dx, dy) or 1.0
        ux, uy = dx / line_len, dy / line_len
        candidates = []
        for c in collars:
            vx, vy = float(c.easting) - sx, float(c.northing) - sy
            chain = vx * ux + vy * uy
            perp = abs(-vy * ux + vx * uy)
            if -50.0 <= chain <= line_len + 50.0 and perp <= payload.swath_width_m:
                candidates.append((chain, perp, c))
        candidates.sort(key=lambda item: (item[0], item[1]))

        if len(candidates) > payload.max_holes:
            # Subsample evenly across chainage while preferring smallest perpendicular offset
            step = len(candidates) / float(payload.max_holes)
            picked = []
            for k in range(payload.max_holes):
                seg = candidates[int(k * step) : max(int(k * step) + 1, int((k + 1) * step))]
                best = min(seg, key=lambda x: x[1])
                picked.append(best)
            candidates = picked
        elif len(candidates) < 2:
            # Widen automatically if swath missed
            all_sorted = sorted(
                (( (float(c.easting) - sx) * ux + (float(c.northing) - sy) * uy, c ) for c in collars),
                key=lambda x: x[0],
            )
            step = max(1, len(all_sorted) // min(len(all_sorted), payload.max_holes))
            candidates = [(ch, 0.0, c) for ch, c in all_sorted[::step][: payload.max_holes]]

        projected = [(max(0.0, float(ch)), c) for ch, _p, c in candidates]

    hole_cids = [c.collar_id for _ch, c in projected]
    ivs_all = (
        db.query(BoreholeInterval)
        .filter(BoreholeInterval.collar_id.in_(hole_cids))
        .order_by(BoreholeInterval.collar_id, BoreholeInterval.from_depth)
        .all()
    )
    ivs_by_cid: Dict[str, List[BoreholeInterval]] = {}
    for iv in ivs_all:
        ivs_by_cid.setdefault(iv.collar_id, []).append(iv)

    # Terrain profile along the section line
    surf_row = (
        db.query(Surface)
        .filter(Surface.site_id == payload.site_id, Surface.surface_type == SurfaceType.TERRAIN.value)
        .order_by(Surface.created_at.desc())
        .first()
    )
    terrain_profile = []
    if surf_row:
        ssvc = SurfaceService(db)
        tin = ssvc.load_surface(surf_row.surface_id)
        if tin:
            for k in range(41):
                t = k / 40.0
                px = sx + t * dx
                py = sy + t * dy
                pz = ssvc.query_elevation(tin, px, py)
                if pz is not None:
                    terrain_profile.append({"chainage_m": round(t * line_len, 1), "elevation_m": round(float(pz), 2)})

    holes_out = []
    seam_names_order: List[str] = []
    seen_seams = set()
    z_min = float("inf")
    z_max = float("-inf")

    for ch, c in projected:
        el = float(c.elevation)
        td = float(c.total_depth or 40.0)
        z_max = max(z_max, el)
        z_min = min(z_min, el - td)
        iv_list = []
        for iv in ivs_by_cid.get(c.collar_id, []):
            top_rl = round(el - float(iv.from_depth), 2)
            bot_rl = round(el - float(iv.to_depth), 2)
            z_min = min(z_min, bot_rl)
            seam = (iv.seam_name or "").strip() or None
            lith = (iv.lithology_code or "Rock").strip()
            is_coal = bool(seam) or ("coal" in lith.lower())
            if seam and seam not in seen_seams:
                seen_seams.add(seam)
                seam_names_order.append(seam)
            qv = iv.quality_vector or {}
            iv_list.append({
                "from_m": round(float(iv.from_depth), 2),
                "to_m": round(float(iv.to_depth), 2),
                "top_rl": top_rl,
                "bot_rl": bot_rl,
                "thickness_m": round(float(iv.to_depth - iv.from_depth), 2),
                "lithology": lith,
                "seam": seam,
                "is_coal": is_coal,
                "ash": qv.get("Ash_ADB", qv.get("Ash")),
                "cv": qv.get("CV_ARB", qv.get("CV")),
            })
        holes_out.append({
            "collar_id": c.collar_id,
            "hole_id": c.hole_id,
            "chainage_m": round(ch, 1),
            "easting": round(c.easting, 2),
            "northing": round(c.northing, 2),
            "elevation": round(el, 2),
            "total_depth": round(td, 2),
            "intervals": iv_list,
        })

    # Correlate seams across consecutive holes
    seam_correlations = []
    for sname in seam_names_order:
        picks = []
        for idx, h in enumerate(holes_out):
            matching = [iv for iv in h["intervals"] if iv["seam"] == sname]
            if matching:
                roof = max(m["top_rl"] for m in matching)
                floor = min(m["bot_rl"] for m in matching)
                picks.append((idx, h["chainage_m"], roof, floor, round(roof - floor, 2)))
            else:
                picks.append(None)

        segments_out = []
        prev_valid = None
        for cur in picks:
            if cur is None:
                continue
            if prev_valid is not None:
                i0, c0, r0, f0, th0 = prev_valid
                i1, c1, r1, f1, th1 = cur
                segments_out.append({
                    "h0_idx": i0,
                    "h1_idx": i1,
                    "ch0": c0,
                    "roof0": r0,
                    "floor0": f0,
                    "thick0": th0,
                    "ch1": c1,
                    "roof1": r1,
                    "floor1": f1,
                    "thick1": th1,
                    "pinched_gap": (i1 - i0) > 1,
                })
            prev_valid = cur
        if picks:
            seam_correlations.append({"seam_name": sname, "segments": segments_out})

    return {
        "site_id": payload.site_id,
        "section_start": [round(sx, 2), round(sy, 2)],
        "section_end": [round(ex, 2), round(ey, 2)],
        "total_length_m": round(max(line_len, *(h["chainage_m"] for h in holes_out), 1.0), 1),
        "z_min": round(z_min if math.isfinite(z_min) else 0.0, 1),
        "z_max": round((z_max + 5.0) if math.isfinite(z_max) else 100.0, 1),
        "terrain_profile": terrain_profile,
        "holes": holes_out,
        "seam_correlations": seam_correlations,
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
    try:
        issues = get_borehole_import_service(db).check_qaqc(
            collars, surveys, intervals, dtm_surface_id=dtm_surface_id, site_id=site_id
        )
    except ValueError as exc:
        msg = str(exc)
        low = msg.lower()
        status_c = 403 if "does not belong" in low else (404 if "not found" in low else 422)
        raise HTTPException(status_code=status_c, detail=msg) from exc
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
