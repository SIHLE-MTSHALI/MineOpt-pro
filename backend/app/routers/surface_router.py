"""
Surface Router - Phase 2 TIN Surface Generation API

REST API endpoints for surface creation, querying, and export.
"""

from fastapi import APIRouter, HTTPException, Query, File, Form, UploadFile, Depends
from pydantic import BaseModel, Field
from ..schemas.base import FiniteBaseModel
from typing import List, Dict, Optional, Any, Tuple
from datetime import datetime

from ..database import get_db
from ._upload_utils import read_upload_bounded
from sqlalchemy.orm import Session
from ..services.surface_service import get_surface_service, TINSurface, Point3D, VolumeResult, SeamTonnage
from ..services.ascii_grid_service import get_ascii_grid_service
from ..services.dxf_service import get_dxf_service
from ..services.security import UserContext, assert_site_access, get_current_user
from fastapi.responses import Response


router = APIRouter(prefix="/surfaces", tags=["Surfaces"])


# =============================================================================
# Request/Response Models
# =============================================================================

class PointInput(FiniteBaseModel):
    """A 3D point input."""
    x: float
    y: float
    z: float


class CreateFromPointsRequest(FiniteBaseModel):
    """Request to create TIN from points."""
    site_id: str
    name: str
    surface_type: str = "terrain"
    points: List[List[float]]  # [[x, y, z], ...]
    seam_name: Optional[str] = None


class CreateFromBoreholesRequest(FiniteBaseModel):
    """Request to create surface from borehole data."""
    site_id: str
    name: str
    surface_type: str = "terrain"  # terrain, seam_roof, seam_floor
    collar_ids: List[str]
    seam_name: Optional[str] = None


class VolumeRequest(FiniteBaseModel):
    """Request to calculate volume between surfaces."""
    upper_surface_id: str
    lower_surface_id: str
    grid_spacing: float = 5.0
    boundary: Optional[List[List[float]]] = None  # [[x, y], ...]
    density_t_m3: float = 1.4
    swell_factor: float = 1.0


class SeamTonnageRequest(FiniteBaseModel):
    """Request to calculate seam tonnage."""
    roof_surface_id: str
    floor_surface_id: str
    density_t_m3: float = 1.4
    mining_loss_pct: float = 5.0
    yield_pct: float = 85.0
    grid_spacing: float = 5.0
    boundary: Optional[List[List[float]]] = None


class SurfaceResponse(FiniteBaseModel):
    """Response containing surface data."""
    surface_id: str
    name: str
    surface_type: str
    seam_name: Optional[str]
    source_type: Optional[str] = None
    source_reference: Optional[str] = None
    vertex_count: int
    triangle_count: int
    area_m2: Optional[float]
    extent_min: Optional[List[float]]
    extent_max: Optional[List[float]]
    created_at: datetime


class SurfaceDetailResponse(SurfaceResponse):
    """Detailed surface response with geometry."""
    vertices: List[List[float]]
    triangles: List[List[int]]


class VolumeResponse(FiniteBaseModel):
    """Volume calculation response."""
    volume_m3: float
    tonnage: float
    cut_volume: float
    fill_volume: float
    net_volume: float
    area_m2: float
    density_used: float
    swell_factor: float


class SeamTonnageResponse(FiniteBaseModel):
    """Seam tonnage calculation response."""
    in_situ_tonnes: float
    rom_tonnes: float
    product_tonnes: float
    seam_name: str
    thickness_avg: float
    thickness_min: float
    thickness_max: float
    area_m2: float
    volume_m3: float


class ContourResponse(FiniteBaseModel):
    """Contour line response."""
    elevation: float
    points: List[List[float]]
    is_closed: bool


class ElevationQueryResponse(FiniteBaseModel):
    """Elevation query response."""
    x: float
    y: float
    elevation: Optional[float]
    found: bool


# =============================================================================
# Endpoints
# =============================================================================

@router.post("/create-from-points", response_model=SurfaceResponse)
def create_surface_from_points(
    request: CreateFromPointsRequest,
    db: Session = Depends(get_db)
):
    """
    Create a TIN surface from a list of 3D points.
    
    Uses Delaunay triangulation to create a triangulated mesh.
    """
    service = get_surface_service(db)
    
    try:
        # Convert points
        points = [(p[0], p[1], p[2]) for p in request.points if len(p) >= 3]
        
        if len(points) < 3:
            raise HTTPException(status_code=400, detail="At least 3 points required")
        
        # Create TIN
        tin = service.create_tin_from_points(
            points=points,
            name=request.name,
            surface_type=request.surface_type
        )
        tin.seam_name = request.seam_name
        
        # Save to database atomically: validate response before commit
        surface_id = service.save_surface(tin, request.site_id, commit=False)
        
        extent_min, extent_max = tin.get_extent()
        
        resp = SurfaceResponse(
            surface_id=surface_id,
            name=tin.name,
            surface_type=tin.surface_type,
            seam_name=tin.seam_name,
            vertex_count=tin.vertex_count,
            triangle_count=tin.triangle_count,
            area_m2=service.calculate_surface_area(tin),
            extent_min=[extent_min.x, extent_min.y, extent_min.z],
            extent_max=[extent_max.x, extent_max.y, extent_max.z],
            created_at=datetime.utcnow()
        )
        db.commit()
        return resp
        
    except HTTPException:
        db.rollback()
        raise
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to create surface: {str(e)}")


@router.post("/create-from-file")
def create_surface_from_file(
    site_id: str = Query(...),
    name: str = Query(...),
    surface_type: str = Query("terrain"),
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    """
    Create a TIN surface from an uploaded XYZ or ASC file.
    """
    service = get_surface_service(db)
    grid_service = get_ascii_grid_service()
    
    content = read_upload_bounded(file)
    filename = file.filename.lower()
    
    try:
        if filename.endswith('.xyz') or filename.endswith('.txt'):
            result = grid_service.parse_xyz_bytes(content, file.filename)
            if not result.success:
                raise HTTPException(status_code=400, detail=result.errors[0])
            points = [(p.x, p.y, p.z) for p in result.points]
            
        elif filename.endswith('.asc'):
            result = grid_service.parse_asc_bytes(content, file.filename)
            if not result.success:
                raise HTTPException(status_code=400, detail=result.errors[0])
            points = [(p.x, p.y, p.z) for p in result.grid.to_points()]
            
        else:
            raise HTTPException(
                status_code=400, 
                detail=f"Unsupported file format. Use .xyz, .txt, or .asc"
            )
        
        # Create TIN
        tin = service.create_tin_from_points(
            points=points,
            name=name,
            surface_type=surface_type
        )
        
        # Save to database atomically: validate response before commit
        surface_id = service.save_surface(tin, site_id, commit=False)
        extent_min, extent_max = tin.get_extent()
        # Validate finiteness via SurfaceResponse before committing
        SurfaceResponse(
            surface_id=surface_id,
            name=name,
            surface_type=surface_type,
            seam_name=tin.seam_name,
            vertex_count=tin.vertex_count,
            triangle_count=tin.triangle_count,
            area_m2=service.calculate_surface_area(tin),
            extent_min=[extent_min.x, extent_min.y, extent_min.z],
            extent_max=[extent_max.x, extent_max.y, extent_max.z],
            created_at=datetime.utcnow(),
        )
        db.commit()
        
        return {
            "surface_id": surface_id,
            "name": name,
            "vertex_count": tin.vertex_count,
            "triangle_count": tin.triangle_count,
            "source_file": file.filename,
            "points_imported": len(points)
        }
        
    except HTTPException:
        db.rollback()
        raise
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{surface_id}", response_model=SurfaceDetailResponse)
def get_surface(
    surface_id: str,
    db: Session = Depends(get_db)
):
    """Get a surface by ID with full geometry."""
    from ..domain.models_surface import Surface
    
    surface = db.query(Surface).filter(Surface.surface_id == surface_id).first()
    
    if not surface:
        raise HTTPException(status_code=404, detail="Surface not found")
    
    return SurfaceDetailResponse(
        surface_id=surface.surface_id,
        name=surface.name,
        surface_type=surface.surface_type,
        seam_name=surface.seam_name,
        source_type=surface.source_type,
        source_reference=surface.source_reference,
        vertex_count=surface.vertex_count,
        triangle_count=surface.triangle_count,
        area_m2=surface.area_m2,
        extent_min=[surface.min_x, surface.min_y, surface.min_z] if surface.min_x is not None else None,
        extent_max=[surface.max_x, surface.max_y, surface.max_z] if surface.max_x is not None else None,
        vertices=surface.vertex_data or [],
        triangles=surface.triangle_data or [],
        created_at=surface.created_at
    )


@router.get("/site/{site_id}", response_model=List[SurfaceResponse])
def list_surfaces_for_site(
    site_id: str,
    surface_type: Optional[str] = None,
    db: Session = Depends(get_db)
):
    """List all surfaces for a site."""
    from ..domain.models_surface import Surface
    
    query = db.query(Surface).filter(Surface.site_id == site_id, Surface.is_active == True)
    
    if surface_type:
        query = query.filter(Surface.surface_type == surface_type)
    
    surfaces = query.all()
    
    return [
        SurfaceResponse(
            surface_id=s.surface_id,
            name=s.name,
            surface_type=s.surface_type,
            seam_name=s.seam_name,
            source_type=s.source_type,
            source_reference=s.source_reference,
            vertex_count=s.vertex_count,
            triangle_count=s.triangle_count,
            area_m2=s.area_m2,
            extent_min=[s.min_x, s.min_y, s.min_z] if s.min_x is not None else None,
            extent_max=[s.max_x, s.max_y, s.max_z] if s.max_x is not None else None,
            created_at=s.created_at
        )
        for s in surfaces
    ]


@router.get("/{surface_id}/query")
def query_elevation(
    surface_id: str,
    x: float = Query(..., allow_inf_nan=False),
    y: float = Query(..., allow_inf_nan=False),
    db: Session = Depends(get_db)
):
    """Query elevation at a specific XY location on the surface."""
    service = get_surface_service(db)
    
    tin = service.load_surface(surface_id)
    if not tin:
        raise HTTPException(status_code=404, detail="Surface not found")
    
    elevation = service.query_elevation(tin, x, y)
    
    return ElevationQueryResponse(
        x=x,
        y=y,
        elevation=elevation,
        found=elevation is not None
    )


@router.post("/volume-between", response_model=VolumeResponse)
def calculate_volume_between(
    request: VolumeRequest,
    db: Session = Depends(get_db)
):
    """Calculate volume between two surfaces."""
    service = get_surface_service(db)
    
    upper = service.load_surface(request.upper_surface_id)
    if not upper:
        raise HTTPException(status_code=404, detail="Upper surface not found")
    
    lower = service.load_surface(request.lower_surface_id)
    if not lower:
        raise HTTPException(status_code=404, detail="Lower surface not found")
    
    boundary = None
    if request.boundary:
        boundary = [(p[0], p[1]) for p in request.boundary]
    
    try:
        result = service.calculate_volume_between_surfaces(
            upper=upper,
            lower=lower,
            grid_spacing=request.grid_spacing,
            boundary=boundary
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    
    # Calculate tonnage
    result.tonnage = result.volume_m3 * request.density_t_m3
    result.density_used = request.density_t_m3
    
    return VolumeResponse(
        volume_m3=result.volume_m3,
        tonnage=result.tonnage,
        cut_volume=result.cut_volume,
        fill_volume=result.fill_volume,
        net_volume=result.net_volume,
        area_m2=result.area_m2,
        density_used=result.density_used,
        swell_factor=request.swell_factor
    )


@router.post("/seam-tonnage", response_model=SeamTonnageResponse)
def calculate_seam_tonnage(
    request: SeamTonnageRequest,
    db: Session = Depends(get_db)
):
    """Calculate coal seam tonnage between roof and floor surfaces."""
    service = get_surface_service(db)
    
    roof = service.load_surface(request.roof_surface_id)
    if not roof:
        raise HTTPException(status_code=404, detail="Roof surface not found")
    
    floor = service.load_surface(request.floor_surface_id)
    if not floor:
        raise HTTPException(status_code=404, detail="Floor surface not found")
    
    boundary = None
    if request.boundary:
        boundary = [(p[0], p[1]) for p in request.boundary]
    
    try:
        result = service.calculate_seam_tonnage(
            roof=roof,
            floor=floor,
            density_t_m3=request.density_t_m3,
            mining_loss_pct=request.mining_loss_pct,
            yield_pct=request.yield_pct,
            grid_spacing=request.grid_spacing,
            boundary=boundary
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    
    return SeamTonnageResponse(
        in_situ_tonnes=result.in_situ_tonnes,
        rom_tonnes=result.rom_tonnes,
        product_tonnes=result.product_tonnes,
        seam_name=result.seam_name,
        thickness_avg=result.thickness_avg,
        thickness_min=result.thickness_min,
        thickness_max=result.thickness_max,
        area_m2=result.area_m2,
        volume_m3=result.volume_m3
    )


@router.get("/{surface_id}/contours", response_model=List[ContourResponse])
def generate_contours(
    surface_id: str,
    interval: float = Query(5.0, gt=0.0, allow_inf_nan=False, description="Contour interval in meters"),
    db: Session = Depends(get_db)
):
    """Generate contour lines for a surface."""
    service = get_surface_service(db)
    
    tin = service.load_surface(surface_id)
    if not tin:
        raise HTTPException(status_code=404, detail="Surface not found")
    
    try:
        contours = service.generate_contours(tin, interval=interval)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    
    return [
        ContourResponse(
            elevation=c.elevation,
            points=[list(p) for p in c.points],
            is_closed=c.is_closed
        )
        for c in contours
    ]


@router.get("/{surface_id}/export")
def export_surface(
    surface_id: str,
    format: str = Query("dxf", pattern="^(dxf|xyz|asc|landxml)$"),
    db: Session = Depends(get_db)
):
    """Export a surface to file format (DXF, XYZ, LandXML, or ASC)."""
    service = get_surface_service(db)

    tin = service.load_surface(surface_id)
    if not tin:
        raise HTTPException(status_code=404, detail="Surface not found")

    import os as _os
    import re as _re

    def _safe_cd_name(raw_name: str, ext: str) -> str:
        base = _os.path.basename(str(raw_name or "surface").replace("\\", "/")).strip()
        slug = _re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._-") or "surface"
        return f"{slug[:80]}.{ext}"

    if format == "dxf":
        content = service.export_to_dxf(tin)
        filename = _safe_cd_name(tin.name, "dxf")
        media_type = "application/dxf"
    elif format == "xyz":
        content = service.export_to_xyz(tin)
        if content:
            content = content.encode('utf-8')
        filename = _safe_cd_name(tin.name, "xyz")
        media_type = "text/plain"
    elif format == "landxml":
        safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in (tin.name or "surface"))
        pts_xml = "\n".join(
            f'          <P id="{idx + 1}">{v.y:.4f} {v.x:.4f} {v.z:.4f}</P>'
            for idx, v in enumerate(tin.vertices)
        )
        faces_xml = "\n".join(
            f'          <F>{t.i + 1} {t.j + 1} {t.k + 1}</F>'
            for t in tin.triangles
        )
        content = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<LandXML xmlns="http://www.landxml.org/schema/LandXML-1.2" version="1.2">\n'
            '  <Surfaces>\n'
            f'    <Surface name="{safe_name}">\n'
            '      <Definition surfType="TIN">\n'
            f'        <Pnts>\n{pts_xml}\n        </Pnts>\n'
            f'        <Faces>\n{faces_xml}\n        </Faces>\n'
            '      </Definition>\n'
            '    </Surface>\n'
            '  </Surfaces>\n'
            '</LandXML>\n'
        ).encode("utf-8")
        filename = _safe_cd_name(safe_name, "xml")
        media_type = "application/xml"
    else:
        raise HTTPException(status_code=400, detail="ASC export not yet supported for TIN")
    
    if not content:
        raise HTTPException(status_code=500, detail="Failed to generate export")
    
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )


@router.delete("/{surface_id}")
def delete_surface(
    surface_id: str,
    db: Session = Depends(get_db)
):
    """Delete a surface (soft delete)."""
    from ..domain.models_surface import Surface
    
    surface = db.query(Surface).filter(Surface.surface_id == surface_id).first()
    
    if not surface:
        raise HTTPException(status_code=404, detail="Surface not found")
    
    surface.is_active = False
    surface.updated_at = datetime.utcnow()
    db.commit()
    
    return {"message": "Surface deleted", "surface_id": surface_id}


# =============================================================================
# Issue #73 — Full 3D Surface Build Pipeline
# =============================================================================


class CreateWithBreaklinesRequest(FiniteBaseModel):
    """Request to create TIN with breakline-honored triangulation."""
    site_id: str
    name: str
    surface_type: str = "terrain"
    points: List[List[float]]  # [[x, y, z], ...]
    breaklines: List[List[List[float]]]  # [[[x, y, z], ...], ...]


class CreateFromContoursRequest(FiniteBaseModel):
    """Request to create a TIN surface from contour lines via interpolation."""
    site_id: str
    name: str
    surface_type: str = "terrain"
    contours: List[Dict[str, Any]]  # [{"elevation": 100, "points": [[x,y], ...]}, ...]
    grid_spacing: float = 5.0


class CreateFromGridRequest(FiniteBaseModel):
    """Request to create TIN from regular grid data."""
    site_id: str
    name: str
    surface_type: str = "terrain"
    grid_data: List[List[float]]  # 2D array of elevations
    x_origin: float
    y_origin: float
    cell_size: float
    nodata: float = -9999.0


@router.post("/create-with-breaklines", response_model=SurfaceResponse)
def create_surface_with_breaklines(
    request: CreateWithBreaklinesRequest,
    db: Session = Depends(get_db),
):
    """
    Create a TIN surface with breakline-honored triangulation.

    Breakline vertices are merged into the point set before Delaunay
    triangulation, ensuring triangle edges align with breaklines.
    """
    service = get_surface_service(db)

    try:
        points = [tuple(p[:3]) for p in request.points if len(p) >= 3]
        breaklines = [
            [tuple(p[:3]) for p in bl if len(p) >= 3]
            for bl in request.breaklines
        ]

        tin = service.create_tin_with_breaklines(
            points=points,
            breaklines=breaklines,
            name=request.name,
            surface_type=request.surface_type,
        )

        surface_id = service.save_surface(tin, request.site_id, commit=False)
        extent_min, extent_max = tin.get_extent()

        resp = SurfaceResponse(
            surface_id=surface_id,
            name=tin.name,
            surface_type=tin.surface_type,
            seam_name=tin.seam_name,
            vertex_count=tin.vertex_count,
            triangle_count=tin.triangle_count,
            area_m2=service.calculate_surface_area(tin),
            extent_min=[extent_min.x, extent_min.y, extent_min.z],
            extent_max=[extent_max.x, extent_max.y, extent_max.z],
            created_at=datetime.utcnow(),
        )
        db.commit()
        return resp

    except HTTPException:
        db.rollback()
        raise
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to create surface: {str(e)}")


@router.post("/create-from-contours", response_model=SurfaceResponse)
def create_surface_from_contours(
    request: CreateFromContoursRequest,
    db: Session = Depends(get_db),
):
    """
    Create a TIN surface by interpolating between contour lines.

    Uses scipy.interpolate.griddata (linear) to fill between elevation
    contours, then triangulates the resulting grid.
    """
    service = get_surface_service(db)

    try:
        tin = service.create_tin_from_contours(
            contours=request.contours,
            grid_spacing=request.grid_spacing,
            name=request.name,
            surface_type=request.surface_type,
        )

        surface_id = service.save_surface(tin, request.site_id, commit=False)
        extent_min, extent_max = tin.get_extent()

        resp = SurfaceResponse(
            surface_id=surface_id,
            name=tin.name,
            surface_type=tin.surface_type,
            seam_name=tin.seam_name,
            vertex_count=tin.vertex_count,
            triangle_count=tin.triangle_count,
            area_m2=service.calculate_surface_area(tin),
            extent_min=[extent_min.x, extent_min.y, extent_min.z],
            extent_max=[extent_max.x, extent_max.y, extent_max.z],
            created_at=datetime.utcnow(),
        )
        db.commit()
        return resp

    except HTTPException:
        db.rollback()
        raise
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to create surface: {str(e)}")


@router.post("/create-from-grid", response_model=SurfaceResponse)
def create_surface_from_grid(
    request: CreateFromGridRequest,
    db: Session = Depends(get_db),
):
    """
    Convert regular grid (raster/ASCII) data to a TIN surface.

    Two triangles are created per valid grid cell.
    """
    import numpy as np

    service = get_surface_service(db)

    try:
        grid = np.array(request.grid_data, dtype=float)

        tin = service.create_tin_from_grid(
            grid_data=grid,
            x_origin=request.x_origin,
            y_origin=request.y_origin,
            cell_size=request.cell_size,
            nodata=request.nodata,
            name=request.name,
            surface_type=request.surface_type,
        )

        surface_id = service.save_surface(tin, request.site_id, commit=False)
        extent_min, extent_max = tin.get_extent()

        resp = SurfaceResponse(
            surface_id=surface_id,
            name=tin.name,
            surface_type=tin.surface_type,
            seam_name=tin.seam_name,
            vertex_count=tin.vertex_count,
            triangle_count=tin.triangle_count,
            area_m2=service.calculate_surface_area(tin),
            extent_min=[extent_min.x, extent_min.y, extent_min.z],
            extent_max=[extent_max.x, extent_max.y, extent_max.z],
            created_at=datetime.utcnow(),
        )
        db.commit()
        return resp

    except HTTPException:
        db.rollback()
        raise
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to create surface: {str(e)}")


@router.get("/{surface_id}/validate")
def validate_surface(
    surface_id: str,
    db: Session = Depends(get_db),
):
    """
    Validate a TIN surface for common problems.

    Checks degenerate triangles, invalid vertex indices, duplicate
    vertices, and reports surface statistics.
    """
    service = get_surface_service(db)

    tin = service.load_surface(surface_id)
    if not tin:
        raise HTTPException(status_code=404, detail="Surface not found")

    return service.validate_surface(tin)


@router.post("/import/file", response_model=SurfaceResponse)
def import_surface_file(
    site_id: str = Form(...),
    name: Optional[str] = Form(None),
    surface_type: str = Form("terrain"),
    max_edge_length: Optional[float] = Form(None, gt=0.0, allow_inf_nan=False),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """
    Import a DTM / TIN surface from DXF (3DFACE/POLYFACE/POINT), ASCII Grid (.asc/.grd),
    LandXML (.xml), GeoTIFF DEM (.tif/.tiff), or XYZ/CSV survey points.
    """
    assert_site_access(db, current_user, site_id)
    import io
    import os
    import xml.etree.ElementTree as ET
    import numpy as np

    filename = file.filename or "surface.csv"
    ext = os.path.splitext(filename)[1].lower()
    raw = read_upload_bounded(file, max_bytes=50 * 1024 * 1024)
    svc = get_surface_service(db)
    surf_name = (name or os.path.splitext(filename)[0]).strip()
    tin = None

    try:
        if ext == ".dxf":
            from ..services.dxf_service import DXFEntityType

            dxf_svc = get_dxf_service()
            parsed = dxf_svc.parse_bytes(raw, filename)
            verts: List[Tuple[float, float, float]] = []
            tris: List[Tuple[int, int, int]] = []
            v_map: Dict[Tuple[float, float, float], int] = {}

            def _add_v(pt: Tuple[float, float, float]) -> int:
                key = (round(float(pt[0]), 4), round(float(pt[1]), 4), round(float(pt[2]), 4))
                if key not in v_map:
                    v_map[key] = len(verts)
                    verts.append((float(pt[0]), float(pt[1]), float(pt[2])))
                return v_map[key]

            import math as _math_dxf
            fallback_pts: List[Tuple[float, float, float]] = []
            for ent in getattr(parsed, "entities", []) or []:
                e_pts = [(float(p.x), float(p.y), float(p.z)) for p in (getattr(ent, "points", []) or [])]
                if any(not (_math_dxf.isfinite(px) and _math_dxf.isfinite(py) and _math_dxf.isfinite(pz)) for px, py, pz in e_pts):
                    raise HTTPException(status_code=422, detail="DXF surface contains non-finite coordinates (NaN/Inf)")
                if ent.entity_type == DXFEntityType.FACE3D and len(e_pts) >= 3:
                    idxs = [_add_v(p) for p in e_pts]
                    tris.append((idxs[0], idxs[1], idxs[2]))
                    if len(idxs) == 4 and idxs[3] != idxs[2]:
                        tris.append((idxs[0], idxs[2], idxs[3]))
                else:
                    fallback_pts.extend(e_pts)

            if tris:
                tin = TINSurface(
                    name=surf_name,
                    surface_type=surface_type,
                    vertices=[Point3D(*v) for v in verts],
                    triangles=[],
                )
                from ..services.surface_service import Triangle
                tin.triangles = [Triangle(a, b, c) for a, b, c in tris]
            else:
                if len(fallback_pts) < 3:
                    raise HTTPException(status_code=400, detail="DXF contains no 3DFACE meshes or >= 3 3D points")
                tin = svc.create_tin_from_points(fallback_pts, name=surf_name, surface_type=surface_type, max_edge_length=max_edge_length)

        elif ext in {".asc", ".grd"}:
            ascii_svc = get_ascii_grid_service()
            parsed_res = ascii_svc.parse_asc_bytes(raw, filename)
            if not parsed_res.success or parsed_res.grid is None:
                detail = "; ".join(parsed_res.errors) if parsed_res.errors else "Failed to parse ASCII grid"
                raise HTTPException(status_code=400, detail=detail)
            parsed_grid = parsed_res.grid
            tin = svc.create_tin_from_grid(
                grid_data=np.array(parsed_grid.data, dtype=float),
                x_origin=parsed_grid.xllcorner + 0.5 * parsed_grid.cellsize,
                y_origin=parsed_grid.yllcorner + 0.5 * parsed_grid.cellsize,
                cell_size=parsed_grid.cellsize,
                nodata=parsed_grid.nodata_value,
                name=surf_name,
                surface_type=surface_type,
            )

        elif ext == ".xml":
            xml_text = raw.decode("utf-8", errors="ignore")
            upper_xml = xml_text.upper()
            if "<!DOCTYPE" in upper_xml or "<!ENTITY" in upper_xml:
                raise HTTPException(
                    status_code=400,
                    detail="LandXML files containing DOCTYPE or ENTITY declarations are not permitted.",
                )
            root = ET.fromstring(xml_text)
            pts_list: List[Tuple[float, float, float]] = []
            id_to_idx: Dict[str, int] = {}
            tris_list: List[Tuple[int, int, int]] = []
            import math as _math_xml
            for elem in root.iter():
                tag = elem.tag.split("}")[-1]
                if tag == "P" and elem.text:
                    try:
                        parts = [float(x) for x in elem.text.strip().split()]
                    except ValueError as exc:
                        raise HTTPException(status_code=422, detail="LandXML <P> vertex contains non-numeric coordinates") from exc
                    if len(parts) >= 3:
                        if not (_math_xml.isfinite(parts[0]) and _math_xml.isfinite(parts[1]) and _math_xml.isfinite(parts[2])):
                            raise HTTPException(status_code=422, detail="LandXML surface contains non-finite coordinates (NaN/Inf)")
                        # LandXML order is typically Northing Easting Elevation
                        pid = elem.attrib.get("id", str(len(pts_list)))
                        id_to_idx[pid] = len(pts_list)
                        pts_list.append((parts[1], parts[0], parts[2]))
                elif tag == "F" and elem.text:
                    pids = elem.text.strip().split()
                    if len(pids) == 3 and all(p in id_to_idx for p in pids):
                        tris_list.append((id_to_idx[pids[0]], id_to_idx[pids[1]], id_to_idx[pids[2]]))
            if tris_list:
                from ..services.surface_service import Triangle
                tin = TINSurface(
                    name=surf_name,
                    surface_type=surface_type,
                    vertices=[Point3D(*v) for v in pts_list],
                    triangles=[Triangle(a, b, c) for a, b, c in tris_list],
                )
            elif len(pts_list) >= 3:
                tin = svc.create_tin_from_points(pts_list, name=surf_name, surface_type=surface_type, max_edge_length=max_edge_length)
            else:
                raise HTTPException(status_code=400, detail="LandXML file contains no surface <P>/<F> geometry")

        elif ext in {".tif", ".tiff"}:
            try:
                import rasterio
                from rasterio.io import MemoryFile
                with MemoryFile(raw) as memfile, memfile.open() as src:
                    step = max(1, max(src.width, src.height) // 160)
                    out_h = max(2, src.height // step)
                    out_w = max(2, src.width // step)
                    arr = src.read(1, out_shape=(out_h, out_w)).astype(float)
                    if src.nodata is not None:
                        arr = np.where(arr == src.nodata, np.nan, arr)
                    if abs(float(src.transform.b)) > 1e-6 or abs(float(src.transform.d)) > 1e-6:
                        raise HTTPException(
                            status_code=422,
                            detail="Rotated/sheared GeoTIFF transforms are not supported for direct grid import; reproject to north-up first.",
                        )
                    if float(src.transform.e) > 0:
                        arr = np.flipud(arr)
                    if float(src.transform.a) < 0:
                        arr = np.fliplr(arr)
                    import math as _math_tif
                    b = src.bounds
                    min_bx, max_bx = min(float(b.left), float(b.right)), max(float(b.left), float(b.right))
                    min_by, max_by = min(float(b.bottom), float(b.top)), max(float(b.bottom), float(b.top))
                    if not all(_math_tif.isfinite(v) for v in (min_bx, max_bx, min_by, max_by)):
                        raise HTTPException(status_code=422, detail="GeoTIFF bounds contain non-finite values")
                    dx = (max_bx - min_bx) / max(out_w, 1)
                    dy = (max_by - min_by) / max(out_h, 1)
                    if not (_math_tif.isfinite(dx) and _math_tif.isfinite(dy) and dx > 0.0 and dy > 0.0):
                        raise HTTPException(status_code=422, detail="GeoTIFF resolution must be finite and positive")
                    if np.any(np.isinf(arr)):
                        raise HTTPException(status_code=422, detail="GeoTIFF raster contains infinite elevation values")
                    tin = svc.create_tin_from_grid(
                        grid_data=arr,
                        x_origin=min_bx + 0.5 * dx,
                        y_origin=min_by + 0.5 * dy,
                        cell_size=dx,
                        cell_size_y=dy,
                        nodata=float(-9999.0),
                        name=surf_name,
                        surface_type=surface_type,
                    )
            except ImportError as exc:
                raise HTTPException(status_code=501, detail="rasterio unavailable for GeoTIFF DEM import") from exc

        else:
            # CSV / XYZ / TXT survey points
            text = raw.decode("utf-8", errors="ignore")
            pts_csv: List[Tuple[float, float, float]] = []
            import math as _math
            for line in io.StringIO(text):
                line_s = line.strip()
                if not line_s or line_s.startswith("#"):
                    continue
                sep = "," if "," in line_s else None
                toks = [t.strip() for t in (line_s.split(sep) if sep else line_s.split())]
                if len(toks) < 3:
                    continue
                try:
                    xv, yv, zv = float(toks[0]), float(toks[1]), float(toks[2])
                except ValueError:
                    continue
                if not (_math.isfinite(xv) and _math.isfinite(yv) and _math.isfinite(zv)):
                    raise HTTPException(status_code=422, detail="CSV/XYZ surface file contains non-finite coordinates (NaN/Inf)")
                pts_csv.append((xv, yv, zv))
            if len(pts_csv) < 3:
                raise HTTPException(status_code=400, detail="CSV/XYZ requires at least 3 valid (X, Y, Z) rows")
            tin = svc.create_tin_from_points(pts_csv, name=surf_name, surface_type=surface_type, max_edge_length=max_edge_length)

        surface_id = svc.save_surface(
            tin, site_id, source_type=ext.lstrip("."), source_reference=filename, commit=False
        )
        extent_min, extent_max = tin.get_extent()
        resp = SurfaceResponse(
            surface_id=surface_id,
            name=tin.name,
            surface_type=tin.surface_type,
            seam_name=tin.seam_name,
            vertex_count=tin.vertex_count,
            triangle_count=tin.triangle_count,
            area_m2=svc.calculate_surface_area(tin),
            extent_min=[extent_min.x, extent_min.y, extent_min.z],
            extent_max=[extent_max.x, extent_max.y, extent_max.z],
            source_type=ext.lstrip("."),
            source_reference=filename,
            created_at=datetime.utcnow(),
        )
        db.commit()
        return resp
    except HTTPException:
        db.rollback()
        raise
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to import surface: {str(exc)}") from exc

