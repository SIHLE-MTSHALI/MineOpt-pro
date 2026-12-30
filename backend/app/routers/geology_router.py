"""
Geology Router - API endpoints for geology block data

Provides endpoints for:
- Geology blocks by site
"""

from typing import Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from ..schemas.base import FiniteBaseModel
from sqlalchemy.orm import Session
from ..database import get_db
from ..domain import models_core, models_resource
from ..services.compositing_service import CompositingService
from ..services.seam_modeling_service import SeamModelingService
from ..services.security import UserContext, assert_site_access, get_current_user

router = APIRouter(prefix="/geology", tags=["Geology"])


class CompositeRequest(FiniteBaseModel):
    site_id: str
    mode: str = "seam"
    seam_name: Optional[str] = None
    composite_length_m: float = Field(5.0, gt=0.2, le=50.0)
    quality_fields: Optional[List[str]] = None
    default_density: float = Field(1.45, gt=0.5, le=6.0)
    top_cuts: Optional[Dict[str, float]] = None


class BuildSeamRequest(FiniteBaseModel):
    site_id: str
    seam_name: str
    grid_spacing_m: float = Field(25.0, gt=1.0, le=500.0)
    top_surface_id: Optional[str] = None
    bow_depth_m: float = Field(0.0, ge=0.0, le=100.0)
    density_t_m3: float = Field(1.45, gt=0.5, le=6.0)
    quality_fields: Optional[List[str]] = None


class StratigraphicModelRequest(FiniteBaseModel):
    site_id: str
    seam_order: Optional[List[str]] = None
    grid_spacing_m: float = Field(120.0, gt=5.0, le=1000.0)
    top_surface_id: Optional[str] = None
    bow_depth_m: float = Field(4.0, ge=0.0, le=100.0)
    fault_lines: Optional[List[List[List[float]]]] = None
    min_mining_thickness_m: float = Field(0.5, gt=0.05, le=20.0)
    roof_loss_m: float = Field(0.05, ge=0.0, le=2.0)
    floor_loss_m: float = Field(0.05, ge=0.0, le=2.0)
    roof_dilution_m: float = Field(0.05, ge=0.0, le=2.0)
    floor_dilution_m: float = Field(0.05, ge=0.0, le=2.0)
    dilution_density: float = Field(2.35, gt=0.5, le=5.0)
    dilution_ash: float = Field(75.0, ge=0.0, le=100.0)
    coal_density: float = Field(1.38, gt=0.5, le=3.5)
    waste_density: float = Field(2.30, gt=0.5, le=5.0)
    measured_radius_m: float = Field(450.0, gt=10.0, le=5000.0)
    indicated_radius_m: float = Field(950.0, gt=10.0, le=10000.0)
    save_surfaces: bool = True


class ContourRequest(FiniteBaseModel):
    site_id: str
    attribute: str = "elevation"
    seam_name: Optional[str] = None
    surface_id: Optional[str] = None
    interval: float = Field(10.0, gt=0.05, le=500.0)
    save_as_cad: bool = False


class PolygonReservesRequest(FiniteBaseModel):
    site_id: str
    vertices: List[List[float]] = Field(..., min_length=3)


class GridMathRequest(FiniteBaseModel):
    site_id: str
    operation: str = "economic_sr_mask"
    seam_a: Optional[str] = None
    seam_b: Optional[str] = None
    max_strip_ratio: float = Field(8.0, gt=0.1, le=50.0)
    min_thickness_m: float = Field(0.6, ge=0.05, le=20.0)


@router.get("/site/{site_id}/seams")
def list_site_seams(site_id: str, db: Session = Depends(get_db)):
    """List distinct geological seams discovered across imported drillhole intervals."""
    return SeamModelingService(db).list_seams(site_id)


@router.post("/composite")
def composite_boreholes(payload: CompositeRequest, db: Session = Depends(get_db)):
    """Run seam or fixed-length mass-weighted borehole compositing."""
    if not db.query(models_core.Site).filter(models_core.Site.site_id == payload.site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    return CompositingService(db).composite_boreholes(
        site_id=payload.site_id,
        mode=payload.mode,
        seam_name=payload.seam_name,
        composite_length_m=payload.composite_length_m,
        quality_fields=payload.quality_fields,
        default_density=payload.default_density,
        top_cuts=payload.top_cuts,
    )


@router.post("/seams/build")
def build_seam_surfaces(payload: BuildSeamRequest, db: Session = Depends(get_db)):
    """Interpolate BOW-clipped Seam Roof/Floor TINs and compute insitu seam reserves."""
    if not db.query(models_core.Site).filter(models_core.Site.site_id == payload.site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    try:
        return SeamModelingService(db).build_seam_surfaces(
            site_id=payload.site_id,
            seam_name=payload.seam_name,
            grid_spacing_m=payload.grid_spacing_m,
            top_surface_id=payload.top_surface_id,
            bow_depth_m=payload.bow_depth_m,
            density_t_m3=payload.density_t_m3,
            quality_fields=payload.quality_fields,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/stratigraphy/build")
def build_stratigraphic_model(payload: StratigraphicModelRequest, db: Session = Depends(get_db)):
    """Build conformable multi-seam stratigraphic model with Loss/Dilution & JORC/SAMREC reserves."""
    if not db.query(models_core.Site).filter(models_core.Site.site_id == payload.site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    try:
        return SeamModelingService(db).build_stratigraphic_model(
            **payload.model_dump(),
            explicit_overrides=payload.model_fields_set,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/site/{site_id}/stratigraphy/summary")
def get_stratigraphy_summary(site_id: str, db: Session = Depends(get_db)):
    """Retrieve cached stratigraphic summary and reserve statement for a site."""
    if not db.query(models_core.Site).filter(models_core.Site.site_id == site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    summary = SeamModelingService(db).get_stratigraphy_summary(site_id)
    if not summary:
        return {"site_id": site_id, "seams_modeled": 0, "seams": []}
    return summary


@router.get("/site/{site_id}/surface-heatmap")
def get_surface_heatmap(
    site_id: str,
    attribute: str = "strip_ratio",
    seam_name: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """Return gridded spatial heatmap (strip ratio, cover depth, thickness, ash, CV) for 3D terrain."""
    if not db.query(models_core.Site).filter(models_core.Site.site_id == site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    try:
        return SeamModelingService(db).get_surface_heatmap(site_id, attribute=attribute, seam_name=seam_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/contours")
def generate_geology_contours(payload: ContourRequest, db: Session = Depends(get_db)):
    """Generate marching-squares contour lines for elevation, isopach, overburden, strip ratio, or coal quality."""
    if not db.query(models_core.Site).filter(models_core.Site.site_id == payload.site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    try:
        return SeamModelingService(db).generate_contours(**payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/reserves/evaluate-polygon")
def evaluate_polygon_reserves(payload: PolygonReservesRequest, db: Session = Depends(get_db)):
    """Evaluate ROM coal reserves, waste BCM, strip ratio, and JORC classification inside a polygon."""
    if not db.query(models_core.Site).filter(models_core.Site.site_id == payload.site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    try:
        return SeamModelingService(db).evaluate_polygon_reserves(payload.site_id, payload.vertices)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/grid-math")
def evaluate_grid_math(payload: GridMathRequest, db: Session = Depends(get_db)):
    """Evaluate multi-seam grid algebra (interburden, cumulative coal, economic cut-off corridor)."""
    if not db.query(models_core.Site).filter(models_core.Site.site_id == payload.site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    try:
        return SeamModelingService(db).evaluate_grid_math(**payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/site/{site_id}/seam-correlation")
def get_seam_correlation_matrix(site_id: str, limit: int = 80, db: Session = Depends(get_db)):
    """Return borehole-by-borehole seam intercept correlation matrix."""
    if not db.query(models_core.Site).filter(models_core.Site.site_id == site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    return SeamModelingService(db).get_seam_correlation_matrix(site_id, limit=limit)


@router.get("/site/{site_id}/quality-analytics")
def get_quality_analytics(
    site_id: str,
    seam_name: Optional[str] = None,
    x_field: Optional[str] = None,
    y_field: Optional[str] = None,
    cutoff_field: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Return dynamic multi-quality regression (R^2), correlation matrix, grade-tonnage, unit stats & E-W / N-S swath profiles."""
    assert_site_access(db, current_user, site_id, resource_type="site", resource_id=site_id)
    if not db.query(models_core.Site).filter(models_core.Site.site_id == site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    try:
        return SeamModelingService(db).get_quality_analytics(
            site_id,
            seam_name=seam_name,
            x_field=x_field,
            y_field=y_field,
            cutoff_field=cutoff_field,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/site/{site_id}/blocks")
def get_geology_blocks(site_id: str, db: Session = Depends(get_db)):
    """Get geology blocks for a site."""
    # Get activity areas which represent mining blocks with geology data
    areas = db.query(models_resource.ActivityArea)\
        .filter(models_resource.ActivityArea.site_id == site_id)\
        .all()
    
    blocks = []
    for area in areas:
        # Extract quality info from slice states if available
        quality_data = {}
        if area.slice_states and len(area.slice_states) > 0:
            first_slice = area.slice_states[0]
            quality_data = first_slice.get("quality_vector", {})
        
        blocks.append({
            "block_id": area.area_id,
            "name": area.name,
            "bench_level": area.bench_level,
            "elevation_rl": area.elevation_rl,
            "geometry": area.geometry,
            "slice_count": area.slice_count,
            "quality": quality_data,
            "priority": area.priority,
            "is_locked": area.is_locked,
            "lock_reason": area.lock_reason
        })
    
    return {"blocks": blocks, "site_id": site_id, "count": len(blocks)}
