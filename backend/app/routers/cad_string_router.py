"""
CAD String Router - Phase 2

REST API endpoints for CAD string operations.

Endpoints cover:
- CRUD operations
- Vertex manipulation
- Geometry operations (split, merge, offset, etc.)
- Analysis (length, area, gradient, intersections)
"""

from fastapi import APIRouter, HTTPException, Query, Depends, UploadFile, File, Form
from fastapi.responses import Response
from pydantic import BaseModel, Field
from ..schemas.base import FiniteBaseModel
from typing import List, Dict, Optional, Any
from sqlalchemy.orm import Session

from ..database import get_db
from ._upload_utils import read_upload_bounded
from ..services.cad_string_service import CADStringService, GradientInfo
from ..services.security import UserContext, assert_site_access, get_current_user


router = APIRouter(prefix="/strings", tags=["CAD Strings"])


# =============================================================================
# Request/Response Models
# =============================================================================

class VertexModel(FiniteBaseModel):
    """A 3D vertex."""
    x: float
    y: float
    z: float = 0.0


class CreateStringRequest(FiniteBaseModel):
    """Request to create a CAD string."""
    site_id: str
    name: str
    vertices: List[List[float]] = Field(..., description="List of [x, y, z] coordinates")
    string_type: str = "custom"
    is_closed: bool = False
    layer: str = "DEFAULT"
    description: Optional[str] = None
    color: Optional[str] = None
    line_weight: float = 1.0
    elevation: Optional[float] = None
    surface_id: Optional[str] = None


class UpdateStringRequest(FiniteBaseModel):
    """Request to update string properties."""
    name: Optional[str] = None
    description: Optional[str] = None
    layer: Optional[str] = None
    string_type: Optional[str] = None
    is_closed: Optional[bool] = None
    color: Optional[str] = None
    line_weight: Optional[float] = None
    elevation: Optional[float] = None
    surface_id: Optional[str] = None


class SetVerticesRequest(FiniteBaseModel):
    """Request to set all vertices."""
    vertices: List[List[float]] = Field(..., description="List of [x, y, z] coordinates")


class InsertVertexRequest(FiniteBaseModel):
    """Request to insert a vertex."""
    index: int
    x: float
    y: float
    z: float = 0.0


class MoveVertexRequest(FiniteBaseModel):
    """Request to move a vertex."""
    index: int
    x: float
    y: float
    z: float


class MergeStringsRequest(FiniteBaseModel):
    """Request to merge two strings."""
    string_id_1: str
    string_id_2: str
    new_name: Optional[str] = None


class BooleanStringsRequest(FiniteBaseModel):
    """Request for polygon boolean operation across two closed strings."""
    site_id: str
    string_id_1: str
    string_id_2: str
    operation: str = "union"
    output_name: Optional[str] = None


class StringResponse(FiniteBaseModel):
    """CAD string response."""
    string_id: str
    site_id: str
    name: str
    description: Optional[str]
    layer: str
    string_type: str
    vertices: List[List[float]]
    vertex_count: int
    is_closed: bool
    surface_id: Optional[str]
    parent_string_id: Optional[str] = None
    elevation: Optional[float]
    color: Optional[str]
    line_weight: float
    length: Optional[float]


class GradientResponse(FiniteBaseModel):
    """Gradient analysis response."""
    min_gradient: float
    max_gradient: float
    avg_gradient: float
    segment_gradients: List[float]


class IntersectionResponse(FiniteBaseModel):
    """Intersection point response."""
    x: float
    y: float
    z: Optional[float]


class StringTypesResponse(FiniteBaseModel):
    """Available string types response."""
    types: List[Dict[str, str]]


# =============================================================================
# Helper Functions
# =============================================================================

def string_to_response(string) -> StringResponse:
    """Convert CADString to response model."""
    return StringResponse(
        string_id=string.string_id,
        site_id=string.site_id,
        name=string.name,
        description=string.description,
        layer=string.layer,
        string_type=string.string_type,
        vertices=[list(v) for v in string.vertices],
        vertex_count=len(string.vertices),
        is_closed=string.is_closed,
        surface_id=string.surface_id,
        parent_string_id=getattr(string, "parent_string_id", None),
        elevation=string.elevation,
        color=string.color,
        line_weight=string.line_weight,
        length=string.length
    )


# =============================================================================
# CRUD Endpoints
# =============================================================================

@router.post("/", response_model=StringResponse)
def create_string(request: CreateStringRequest, db: Session = Depends(get_db)):
    """Create a new CAD string."""
    service = CADStringService(db)
    
    # Convert vertices
    vertices = [tuple(v) for v in request.vertices]
    
    try:
        string = service.create_string(
            site_id=request.site_id,
            name=request.name,
            vertices=vertices,
            string_type=request.string_type,
            is_closed=request.is_closed,
            layer=request.layer,
            description=request.description,
            color=request.color,
            line_weight=request.line_weight,
            elevation=request.elevation,
            surface_id=request.surface_id
        )
        return string_to_response(string)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/intersections")
def find_intersections(
    string_id_1: str = Query(...),
    string_id_2: str = Query(...),
    db: Session = Depends(get_db)
):
    """Find intersection points between two strings."""
    service = CADStringService(db)
    
    try:
        intersections = service.find_intersections(string_id_1, string_id_2)
        
        return {
            "count": len(intersections),
            "intersections": [
                {"x": i.x, "y": i.y, "z": i.z}
                for i in intersections
            ]
        }
    except ImportError as e:
        raise HTTPException(status_code=501, detail=str(e))


@router.get("/types", response_model=StringTypesResponse)
def get_string_types(db: Session = Depends(get_db)):
    """Get list of available string types."""
    service = CADStringService(db)
    return StringTypesResponse(types=service.get_string_types())


@router.post("/boolean")
def boolean_strings(request: BooleanStringsRequest, db: Session = Depends(get_db)):
    """Execute 2D polygon boolean operation (union, intersection, difference) between two strings."""
    service = CADStringService(db)
    try:
        res = service.boolean_strings(**request.model_dump())
        return {
            "operation": res["operation"],
            "area_ha": res["area_ha"],
            "primary_area_m2": round(float(res["primary_component_area_ha"]) * 10000.0, 2),
            "primary_component_area_ha": res["primary_component_area_ha"],
            "persisted_area_ha": res["persisted_area_ha"],
            "total_area_ha": res["total_area_ha"],
            "total_area_m2": round(float(res["total_area_ha"]) * 10000.0, 2),
            "component_count": res["component_count"],
            "hole_count": res["hole_count"],
            "holes": [string_to_response(h) for h in res["hole_strings"]],
            "string": string_to_response(res["string"]),
            "strings": [string_to_response(s) for s in res["strings"]],
            "hole_strings": [string_to_response(h) for h in res["hole_strings"]],
        }
    except (ValueError, ImportError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{string_id}", response_model=StringResponse)
def get_string(string_id: str, db: Session = Depends(get_db)):
    """Get a CAD string by ID."""
    service = CADStringService(db)
    string = service.get_string(string_id)
    
    if not string:
        raise HTTPException(status_code=404, detail="String not found")
    
    return string_to_response(string)


@router.get("/site/{site_id}", response_model=List[StringResponse])
def list_strings(
    site_id: str,
    string_type: Optional[str] = Query(None),
    layer: Optional[str] = Query(None),
    surface_id: Optional[str] = Query(None),
    db: Session = Depends(get_db)
):
    """List CAD strings for a site."""
    service = CADStringService(db)
    strings = service.list_strings(
        site_id=site_id,
        string_type=string_type,
        layer=layer,
        surface_id=surface_id
    )
    return [string_to_response(s) for s in strings]


@router.put("/{string_id}", response_model=StringResponse)
def update_string(
    string_id: str,
    request: UpdateStringRequest,
    db: Session = Depends(get_db)
):
    """Update CAD string properties."""
    service = CADStringService(db)
    
    # Filter out None values
    updates = {k: v for k, v in request.model_dump().items() if v is not None}
    
    string = service.update_string(string_id, **updates)
    
    if not string:
        raise HTTPException(status_code=404, detail="String not found")
    
    return string_to_response(string)


@router.delete("/{string_id}")
def delete_string(string_id: str, db: Session = Depends(get_db)):
    """Delete a CAD string."""
    service = CADStringService(db)
    
    if not service.delete_string(string_id):
        raise HTTPException(status_code=404, detail="String not found")
    
    return {"success": True, "message": "String deleted"}


# =============================================================================
# Vertex Endpoints
# =============================================================================

@router.get("/{string_id}/vertices")
def get_vertices(string_id: str, db: Session = Depends(get_db)):
    """Get vertices of a string."""
    service = CADStringService(db)
    vertices = service.get_vertices(string_id)
    
    if vertices is None:
        raise HTTPException(status_code=404, detail="String not found")
    
    return {"vertices": [list(v) for v in vertices], "count": len(vertices)}


@router.put("/{string_id}/vertices")
def set_vertices(
    string_id: str,
    request: SetVerticesRequest,
    db: Session = Depends(get_db)
):
    """Replace all vertices of a string."""
    service = CADStringService(db)
    
    vertices = [tuple(v) for v in request.vertices]
    
    try:
        if not service.set_vertices(string_id, vertices):
            raise HTTPException(status_code=404, detail="String not found")
        return {"success": True, "vertex_count": len(vertices)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{string_id}/vertices/insert")
def insert_vertex(
    string_id: str,
    request: InsertVertexRequest,
    db: Session = Depends(get_db)
):
    """Insert a vertex at the specified index."""
    service = CADStringService(db)
    
    try:
        if not service.insert_vertex(string_id, request.index, request.x, request.y, request.z):
            raise HTTPException(status_code=404, detail="String not found")
        return {"success": True}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/{string_id}/vertices/{index}")
def delete_vertex(
    string_id: str,
    index: int,
    db: Session = Depends(get_db)
):
    """Delete a vertex at the specified index."""
    service = CADStringService(db)
    
    try:
        if not service.delete_vertex(string_id, index):
            raise HTTPException(status_code=404, detail="String not found")
        return {"success": True}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.put("/{string_id}/vertices/{index}")
def move_vertex(
    string_id: str,
    index: int,
    request: MoveVertexRequest,
    db: Session = Depends(get_db)
):
    """Move a vertex to a new position."""
    service = CADStringService(db)
    
    try:
        if not service.move_vertex(string_id, index, request.x, request.y, request.z):
            raise HTTPException(status_code=404, detail="String not found")
        return {"success": True}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# =============================================================================
# Geometry Operation Endpoints
# =============================================================================

@router.post("/{string_id}/split")
def split_string(
    string_id: str,
    vertex_index: int = Query(..., description="Index of vertex to split at"),
    db: Session = Depends(get_db)
):
    """Split a string at the specified vertex."""
    service = CADStringService(db)
    
    try:
        string1, string2 = service.split_string(string_id, vertex_index)
        
        if not string1 or not string2:
            raise HTTPException(status_code=404, detail="String not found")
        
        return {
            "success": True,
            "part1": string_to_response(string1),
            "part2": string_to_response(string2)
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/merge")
def merge_strings(request: MergeStringsRequest, db: Session = Depends(get_db)):
    """Merge two strings into one."""
    service = CADStringService(db)
    
    try:
        merged = service.merge_strings(
            request.string_id_1,
            request.string_id_2,
            request.new_name
        )
        
        if not merged:
            raise HTTPException(status_code=404, detail="One or both strings not found")
        
        return {"success": True, "merged_string": string_to_response(merged)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{string_id}/reverse")
def reverse_string(string_id: str, db: Session = Depends(get_db)):
    """Reverse the direction of a string."""
    service = CADStringService(db)
    
    if not service.reverse_string(string_id):
        raise HTTPException(status_code=404, detail="String not found")
    
    return {"success": True, "message": "String reversed"}


@router.post("/{string_id}/close")
def close_string(string_id: str, db: Session = Depends(get_db)):
    """Close an open string."""
    service = CADStringService(db)
    
    if not service.close_string(string_id):
        raise HTTPException(status_code=404, detail="String not found")
    
    return {"success": True, "message": "String closed"}


@router.post("/{string_id}/open")
def open_string(string_id: str, db: Session = Depends(get_db)):
    """Open a closed string."""
    service = CADStringService(db)
    
    if not service.open_string(string_id):
        raise HTTPException(status_code=404, detail="String not found")
    
    return {"success": True, "message": "String opened"}


@router.post("/{string_id}/offset", response_model=StringResponse)
def offset_string(
    string_id: str,
    distance: float = Query(..., allow_inf_nan=False, description="Offset distance"),
    side: str = Query("left", description="Side: 'left' or 'right'"),
    db: Session = Depends(get_db)
):
    """Create an offset (parallel) string."""
    service = CADStringService(db)
    
    try:
        offset = service.offset_string(string_id, distance, side)
        
        if not offset:
            raise HTTPException(status_code=400, detail="Offset failed")
        
        return string_to_response(offset)
    except ImportError as e:
        raise HTTPException(status_code=501, detail=str(e))


@router.post("/{string_id}/smooth")
def smooth_string(
    string_id: str,
    factor: float = Query(0.5, ge=0.0, le=1.0, allow_inf_nan=False, description="Smoothing factor"),
    db: Session = Depends(get_db)
):
    """Smooth string vertices."""
    service = CADStringService(db)
    
    if not service.smooth_string(string_id, factor):
        raise HTTPException(status_code=404, detail="String not found or smoothing failed")
    
    return {"success": True, "message": f"String smoothed with factor {factor}"}


@router.post("/{string_id}/simplify")
def simplify_string(
    string_id: str,
    tolerance: float = Query(1.0, gt=0, allow_inf_nan=False, description="Simplification tolerance"),
    db: Session = Depends(get_db)
):
    """Simplify string using Douglas-Peucker algorithm."""
    service = CADStringService(db)
    
    try:
        if not service.simplify_string(string_id, tolerance):
            raise HTTPException(status_code=404, detail="String not found or simplification failed")
        
        return {"success": True, "message": f"String simplified with tolerance {tolerance}"}
    except ImportError as e:
        raise HTTPException(status_code=501, detail=str(e))


@router.post("/{string_id}/densify")
def densify_string(
    string_id: str,
    max_segment: float = Query(..., gt=0, allow_inf_nan=False, description="Maximum segment length"),
    db: Session = Depends(get_db)
):
    """Add vertices to ensure no segment exceeds max length."""
    service = CADStringService(db)
    
    if not service.densify_string(string_id, max_segment):
        raise HTTPException(status_code=404, detail="String not found")
    
    return {"success": True, "message": f"String densified with max segment {max_segment}"}


@router.post("/{string_id}/project-to-elevation")
def project_to_elevation(
    string_id: str,
    elevation: float = Query(..., allow_inf_nan=False, description="Target elevation"),
    db: Session = Depends(get_db)
):
    """Set all vertices to a constant elevation."""
    service = CADStringService(db)
    
    if not service.project_to_elevation(string_id, elevation):
        raise HTTPException(status_code=404, detail="String not found")
    
    return {"success": True, "message": f"String projected to elevation {elevation}"}


@router.post("/{string_id}/buffer", response_model=StringResponse)
def buffer_string(
    string_id: str,
    distance: float = Query(..., gt=0, allow_inf_nan=False, description="Buffer distance"),
    db: Session = Depends(get_db)
):
    """Create a buffer polygon around a string."""
    service = CADStringService(db)
    
    try:
        buffered = service.buffer_string(string_id, distance)
        
        if not buffered:
            raise HTTPException(status_code=400, detail="Buffer failed")
        
        return string_to_response(buffered)
    except ImportError as e:
        raise HTTPException(status_code=501, detail=str(e))


@router.post("/{string_id}/snap-to-grid")
def snap_to_grid(
    string_id: str,
    grid_size: float = Query(..., gt=0, allow_inf_nan=False, description="Grid cell size"),
    db: Session = Depends(get_db)
):
    """Snap all vertices to a regular grid."""
    service = CADStringService(db)
    
    if not service.snap_to_grid(string_id, grid_size):
        raise HTTPException(status_code=404, detail="String not found")
    
    return {"success": True, "message": f"String snapped to {grid_size}m grid"}


# =============================================================================
# Analysis Endpoints
# =============================================================================

@router.get("/{string_id}/length")
def get_string_length(string_id: str, db: Session = Depends(get_db)):
    """Calculate 3D polyline length."""
    service = CADStringService(db)
    
    length = service.calculate_length(string_id)
    
    if length is None:
        raise HTTPException(status_code=404, detail="String not found")
    
    return {"length_3d": length, "unit": "m"}


@router.get("/{string_id}/area")
def get_string_area(string_id: str, db: Session = Depends(get_db)):
    """Calculate area of closed polygon including aggregate m²/ha & hole metadata (GEO-R5)."""
    from ..domain.models_surface import CADString

    service = CADStringService(db)
    target = service.get_string(string_id)
    if not target:
        raise HTTPException(status_code=404, detail="String not found")
    if not target.is_closed:
        raise HTTPException(status_code=400, detail="String is not closed")

    primary_area_m2 = float(service.calculate_area(string_id) or 0.0)
    if target.string_type == "hole":
        return {
            "area": round(primary_area_m2, 2),
            "primary_area_m2": round(primary_area_m2, 2),
            "total_area_m2": round(primary_area_m2, 2),
            "area_ha": round(primary_area_m2 / 10000.0, 4),
            "total_area_ha": round(primary_area_m2 / 10000.0, 4),
            "hole_count": 0,
            "holes": [],
            "unit": "m²",
        }

    from sqlalchemy import or_

    group_root_id = target.parent_string_id or target.string_id
    siblings = (
        db.query(CADString)
        .filter(
            CADString.site_id == target.site_id,
            CADString.string_type != "hole",
            or_(CADString.string_id == group_root_id, CADString.parent_string_id == group_root_id),
        )
        .all()
    )
    sibling_ids = [s.string_id for s in siblings]
    holes = (
        db.query(CADString)
        .filter(CADString.parent_string_id.in_(sibling_ids), CADString.string_type == "hole")
        .all()
        if sibling_ids
        else []
    )
    total_area_m2 = sum(
        float(service.calculate_area(s.string_id) or 0.0) for s in siblings if s.is_closed
    )
    return {
        "area": round(primary_area_m2, 2),
        "primary_area_m2": round(primary_area_m2, 2),
        "total_area_m2": round(total_area_m2, 2),
        "area_ha": round(primary_area_m2 / 10000.0, 4),
        "total_area_ha": round(total_area_m2 / 10000.0, 4),
        "hole_count": len(holes),
        "holes": [string_to_response(h) for h in holes],
        "unit": "m²",
    }


@router.get("/{string_id}/gradient", response_model=GradientResponse)
def get_string_gradient(string_id: str, db: Session = Depends(get_db)):
    """Calculate gradient (slope) along string."""
    service = CADStringService(db)
    
    gradient = service.calculate_gradient(string_id)
    
    if gradient is None:
        raise HTTPException(status_code=404, detail="String not found")
    
    return GradientResponse(
        min_gradient=gradient.min_gradient,
        max_gradient=gradient.max_gradient,
        avg_gradient=gradient.avg_gradient,
        segment_gradients=gradient.segment_gradients
    )


@router.post("/{string_id}/fillet", response_model=StringResponse)
def fillet_string(
    string_id: str,
    radius_m: float = Query(15.0, gt=0.1, le=500.0, allow_inf_nan=False, description="Corner fillet radius (m)"),
    segments: int = Query(4, ge=2, le=16, description="Arc segments per corner"),
    db: Session = Depends(get_db),
):
    """Apply tangent circular-arc corner fillets to a CAD string."""
    service = CADStringService(db)
    res = service.fillet_string(string_id, radius_m=radius_m, segments=segments)
    if not res:
        raise HTTPException(status_code=404, detail="String not found")
    return string_to_response(res)


@router.post("/{string_id}/drape", response_model=StringResponse)
def drape_string_to_surface(
    string_id: str,
    surface_id: str = Query(..., description="Target TIN Surface ID"),
    z_offset: float = Query(0.0, allow_inf_nan=False, description="Vertical Z offset (m)"),
    db: Session = Depends(get_db),
):
    """Drape all vertices of a CAD string onto a persisted TIN surface."""
    service = CADStringService(db)
    try:
        res = service.drape_string_to_surface(string_id, surface_id=surface_id, z_offset=z_offset)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not res:
        raise HTTPException(status_code=404, detail="String not found")
    return string_to_response(res)


@router.get("/{string_id}/metrics")
def get_string_metrics(
    string_id: str,
    max_allowed_grade_pct: float = Query(10.0, gt=0.5, le=45.0, allow_inf_nan=False),
    db: Session = Depends(get_db),
):
    """Return full 2D/3D length, enclosed area (ha), segment gradients, and ramp grade compliance."""
    service = CADStringService(db)
    metrics = service.compute_string_metrics(string_id, max_allowed_grade_pct=max_allowed_grade_pct)
    if metrics is None:
        raise HTTPException(status_code=404, detail="String not found")
    return metrics


# Utility Endpoints (static routes registered before /{string_id})
# =============================================================================


@router.get("/{string_id}/export/dxf")
def export_string_dxf(string_id: str, db: Session = Depends(get_db)):
    """Export string as DXF entity data."""
    service = CADStringService(db)
    
    data = service.export_to_dxf_entities(string_id)
    
    if not data:
        raise HTTPException(status_code=404, detail="String not found")
    
    return data


@router.post("/import/file")
def import_strings_file(
    site_id: str = Form(...),
    default_string_type: str = Form("pit_boundary"),
    source_crs: Optional[int] = Form(None),
    target_crs: Optional[int] = Form(None),
    layer_filter: Optional[str] = Form(None),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Import CAD strings from DXF or Surpac .str directly into persistent site CADStrings."""
    assert_site_access(db, current_user, site_id)
    import os
    from ..services.dxf_service import get_dxf_service
    from ..services.surpac_parser import get_surpac_parser
    from ..services.crs_service import get_crs_service

    filename = file.filename or "strings.dxf"
    ext = os.path.splitext(filename)[1].lower()
    raw = read_upload_bounded(file, max_bytes=50 * 1024 * 1024)
    allowed_layers = (
        {x.strip() for x in layer_filter.split(",") if x.strip()} if layer_filter else None
    )

    crs_svc = get_crs_service() if (source_crs and target_crs and source_crs != target_crs) else None

    import math as _math

    def _xform_pts(pts):
        out = []
        for pt in pts:
            x, y = float(pt[0]), float(pt[1])
            z = float(pt[2]) if len(pt) > 2 else 0.0
            if not (_math.isfinite(x) and _math.isfinite(y) and _math.isfinite(z)):
                raise HTTPException(status_code=422, detail="CAD string import contains non-finite coordinates (NaN/Inf)")
            if crs_svc:
                x, y, z = crs_svc.transform_point(x, y, z, source_crs, target_crs)
                if not (_math.isfinite(x) and _math.isfinite(y) and _math.isfinite(z)):
                    raise HTTPException(status_code=422, detail="CRS transformation produced non-finite coordinates")
            out.append((x, y, z))
        return out

    cad_svc = CADStringService(db)
    pending_strings = []

    if ext == ".str":
        parsed = get_surpac_parser().parse_bytes(raw, filename)
        for s in getattr(parsed, "strings", []) or []:
            verts = [(float(p.x), float(p.y), float(p.z)) for p in getattr(s, "points", [])]
            if len(verts) < 2:
                continue
            verts = _xform_pts(verts)
            str_num = getattr(s, "string_number", 1)
            pending_strings.append((
                f"STR-{str_num}",
                verts,
                default_string_type,
                bool(getattr(s, "is_closed", False)),
                f"STR_{str_num}",
            ))
    elif ext == ".dxf":
        from ..services.dxf_service import DXFEntityType

        parsed = get_dxf_service().parse_bytes(raw, filename)
        poly_types = {DXFEntityType.POLYLINE, DXFEntityType.LWPOLYLINE, DXFEntityType.LINE}
        for idx, ent in enumerate(getattr(parsed, "entities", []) or []):
            if ent.entity_type not in poly_types:
                continue
            layer_name = getattr(ent, "layer", "DEFAULT") or "DEFAULT"
            if allowed_layers and layer_name not in allowed_layers:
                continue
            verts = [(float(p.x), float(p.y), float(p.z)) for p in (getattr(ent, "points", []) or [])]
            if len(verts) < 2:
                continue
            verts = _xform_pts(verts)
            inferred_type = default_string_type
            low = layer_name.lower()
            if "crest" in low:
                inferred_type = "bench_crest"
            elif "toe" in low:
                inferred_type = "bench_toe"
            elif "road" in low or "haul" in low:
                inferred_type = "haul_road"
            elif "ramp" in low:
                inferred_type = "ramp"
            elif "fault" in low:
                inferred_type = "fault"
            elif "contour" in low:
                inferred_type = "contour"
            pending_strings.append((
                f"{layer_name}_{idx + 1}",
                verts,
                inferred_type,
                bool(getattr(ent, "is_closed", False)),
                layer_name,
            ))
    else:
        raise HTTPException(status_code=400, detail="Only .dxf and .str files are supported")

    # Atomic single-transaction insert (SEC-8-02): all strings validated before any DB write!
    created_rows = []
    try:
        for s_name, verts, s_type, is_cl, layer_nm in pending_strings:
            st = cad_svc.create_string(
                site_id=site_id,
                name=s_name,
                vertices=verts,
                string_type=s_type,
                is_closed=is_cl,
                layer=layer_nm,
                commit=False,
            )
            created_rows.append(st)
        db.commit()
        for st in created_rows:
            db.refresh(st)
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise

    return {"imported_count": len(created_rows), "strings": [string_to_response(st) for st in created_rows]}


@router.get("/site/{site_id}/export")
def export_site_strings(
    site_id: str,
    format: str = Query("dxf", description="dxf | str"),
    db: Session = Depends(get_db),
):
    """Export all CAD strings for a site as downloadable DXF or Surpac .str."""
    import io
    cad_svc = CADStringService(db)
    strings = cad_svc.list_strings(site_id=site_id)
    fmt = format.lower().strip()

    import re as _re
    if fmt == "str":
        lines = ["MINEOPT_EXPORT, , , , "]
        for idx, st in enumerate(strings, start=1):
            safe_name = _re.sub(r"[\r\n\x00-\x1f\x7f,]+", " ", str(st.name or "")).strip()
            verts = st.vertices
            for vx, vy, vz in verts:
                lines.append(f"{idx}, {vy:.4f}, {vx:.4f}, {vz:.4f}, {safe_name}")
            if st.is_closed and verts:
                vx, vy, vz = verts[0]
                lines.append(f"{idx}, {vy:.4f}, {vx:.4f}, {vz:.4f}, {safe_name}")
            lines.append("0, 0.0, 0.0, 0.0, ")
        lines.append("0, 0.0, 0.0, 0.0, END")
        return Response(
            content="\n".join(lines).encode("utf-8"),
            media_type="text/plain",
            headers={"Content-Disposition": 'attachment; filename="mineopt_strings.str"'},
        )

    import ezdxf
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    for st in strings:
        raw_layer = _re.sub(r'[<>/\\":;?*|=,`\r\n\x00-\x1f\x7f]+', "_", (st.layer or "DEFAULT")).strip(" .") or "DEFAULT"
        layer = raw_layer[:31].strip(" .") or "DEFAULT"
        if layer not in doc.layers:
            doc.layers.add(layer)
        verts = st.vertices
        if len(verts) >= 2:
            msp.add_polyline3d(
                [(float(x), float(y), float(z)) for x, y, z in verts],
                close=bool(st.is_closed),
                dxfattribs={"layer": layer},
            )
    buf = io.StringIO()
    doc.write(buf)
    return Response(
        content=buf.getvalue().encode("utf-8"),
        media_type="application/dxf",
        headers={"Content-Disposition": 'attachment; filename="mineopt_strings.dxf"'},
    )
