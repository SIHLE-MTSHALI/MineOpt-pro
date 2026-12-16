"""Pit, Ramp, Strip Block Cutting & 2D Cross-Section API Router (Phase 2)."""

from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..domain.models_core import Site
from ..services.pit_design_service import PitDesignService

router = APIRouter(prefix="/design", tags=["Pit & Strip Design"])


class ProjectPitRequest(BaseModel):
    site_id: str
    base_vertices: List[List[float]] = Field(..., min_length=3)
    direction: str = Field("up", description="up (from toe) | down (from crest)")
    num_benches: int = Field(3, ge=1, le=40)
    bench_height_m: float = Field(10.0, gt=0.5, le=50.0)
    batter_angle_deg: float = Field(70.0, ge=15.0, le=89.5)
    berm_width_m: float = Field(6.0, ge=0.0, le=40.0)
    ramp_width_m: float = Field(0.0, ge=0.0, le=60.0)
    ramp_gradient_pct: float = Field(10.0, ge=2.0, le=20.0)
    ramp_clockwise: bool = True
    clip_to_surface_id: Optional[str] = None
    carve_into_surface_id: Optional[str] = None
    name_prefix: str = "Pit"


class CarvePitRequest(BaseModel):
    site_id: str
    base_surface_id: str
    pit_surface_id: str
    outer_ring_2d: Optional[List[List[float]]] = None
    name: str = "Excavated Mine Topography"


class GenerateMiningModelRequest(BaseModel):
    site_id: str
    boundary_vertices: List[List[float]] = Field(..., min_length=3)
    azimuth_deg: float = 0.0
    strip_width_m: float = Field(220.0, gt=10.0, le=2000.0)
    block_length_m: float = Field(320.0, gt=10.0, le=2000.0)
    seam_names: Optional[List[str]] = None
    top_surface_id: Optional[str] = None
    bench_height_m: float = Field(25.0, gt=2.0, le=100.0)
    min_coal_thickness_m: float = Field(0.6, gt=0.1, le=20.0)
    roof_loss_m: float = Field(0.05, ge=0.0, le=2.0)
    floor_loss_m: float = Field(0.05, ge=0.0, le=2.0)
    roof_dilution_m: float = Field(0.05, ge=0.0, le=2.0)
    floor_dilution_m: float = Field(0.05, ge=0.0, le=2.0)
    ob_density: float = Field(2.30, gt=0.5, le=5.0)
    coal_density: float = Field(1.38, gt=0.5, le=3.5)
    name_prefix: str = "S"
    replace_existing: bool = False
    auto_precedence: bool = True


class CutFillRequest(BaseModel):
    site_id: str
    base_surface_id: str
    design_surface_id: str
    boundary_vertices: Optional[List[List[float]]] = None
    grid_spacing_m: float = Field(35.0, gt=2.0, le=500.0)


class SliceBlocksRequest(BaseModel):
    site_id: str
    boundary_vertices: List[List[float]] = Field(..., min_length=3)
    azimuth_deg: float = 0.0
    strip_width_m: float = Field(40.0, gt=2.0, le=500.0)
    block_length_m: float = Field(50.0, gt=2.0, le=500.0)
    top_rl: float = 20.0
    bottom_rl: float = 10.0
    block_model_id: Optional[str] = None
    material_type_id: Optional[str] = None
    density_t_m3: float = Field(1.45, gt=0.5, le=6.0)
    name_prefix: str = "Strip"


class DesignDumpRequest(BaseModel):
    site_id: str
    toe_vertices: List[List[float]] = Field(..., min_length=3)
    num_lifts: int = Field(3, ge=1, le=20)
    lift_height_m: float = Field(15.0, gt=1.0, le=50.0)
    batter_angle_deg: float = Field(37.0, ge=15.0, le=60.0)
    berm_width_m: float = Field(10.0, ge=0.0, le=50.0)
    swell_factor: float = Field(1.25, ge=1.0, le=2.0)
    name_prefix: str = "Dump"


class SectionSliceRequest(BaseModel):
    site_id: str
    start: List[float] = Field(..., min_length=2)
    end: List[float] = Field(..., min_length=2)
    swath_width_m: float = Field(40.0, gt=1.0, le=1000.0)
    surface_ids: Optional[List[str]] = None
    block_model_id: Optional[str] = None


def _ensure_site(db: Session, site_id: str):
    if not db.query(Site).filter(Site.site_id == site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")


@router.post("/project-pit")
def project_pit(payload: ProjectPitRequest, db: Session = Depends(get_db)):
    """Project multi-bench open-pit shell strings, optional haul ramp, and PIT_DESIGN TIN surface."""
    _ensure_site(db, payload.site_id)
    try:
        return PitDesignService(db).project_pit_benches(
            site_id=payload.site_id,
            base_vertices=payload.base_vertices,
            direction=payload.direction,
            num_benches=payload.num_benches,
            bench_height_m=payload.bench_height_m,
            batter_angle_deg=payload.batter_angle_deg,
            berm_width_m=payload.berm_width_m,
            ramp_width_m=payload.ramp_width_m,
            name_prefix=payload.name_prefix,
            ramp_gradient_pct=payload.ramp_gradient_pct,
            ramp_clockwise=payload.ramp_clockwise,
            clip_to_surface_id=payload.clip_to_surface_id,
            carve_into_surface_id=payload.carve_into_surface_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/carve-pit")
def carve_pit_surface(payload: CarvePitRequest, db: Session = Depends(get_db)):
    """Cut a polygonal open-pit daylight opening out of a Topography DTM TIN."""
    _ensure_site(db, payload.site_id)
    try:
        return PitDesignService(db).carve_pit_into_surface(**payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/generate-mining-model")
def generate_mining_model(payload: GenerateMiningModelRequest, db: Session = Depends(get_db)):
    """Vulcan Geo-Model -> Mining Model: slice pit boundary across modeled coal seams into ActivityAreas."""
    _ensure_site(db, payload.site_id)
    try:
        return PitDesignService(db).generate_mining_model_from_geomodel(**payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/cut-fill-volume")
def compute_cut_fill_volume(payload: CutFillRequest, db: Session = Depends(get_db)):
    """Compute surface-to-surface Cut, Fill, Net BCM, and Max Depth between two TIN surfaces."""
    _ensure_site(db, payload.site_id)
    try:
        return PitDesignService(db).compute_cut_fill_volume(**payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/slice-blocks")
def slice_blocks(payload: SliceBlocksRequest, db: Session = Depends(get_db)):
    """Cut a pit/panel polygon into oriented strip/block ActivityAreas with volumes & grades."""
    _ensure_site(db, payload.site_id)
    try:
        return PitDesignService(db).slice_polygon_into_blocks(
            site_id=payload.site_id,
            boundary_vertices=payload.boundary_vertices,
            azimuth_deg=payload.azimuth_deg,
            strip_width_m=payload.strip_width_m,
            block_length_m=payload.block_length_m,
            top_rl=payload.top_rl,
            bottom_rl=payload.bottom_rl,
            block_model_id=payload.block_model_id,
            material_type_id=payload.material_type_id,
            density_t_m3=payload.density_t_m3,
            name_prefix=payload.name_prefix,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/dump-lifts")
def design_dump(payload: DesignDumpRequest, db: Session = Depends(get_db)):
    """Project upward waste dump lifts and compute swell-adjusted capacity."""
    _ensure_site(db, payload.site_id)
    try:
        return PitDesignService(db).design_dump_lifts(
            site_id=payload.site_id,
            toe_vertices=payload.toe_vertices,
            num_lifts=payload.num_lifts,
            lift_height_m=payload.lift_height_m,
            batter_angle_deg=payload.batter_angle_deg,
            berm_width_m=payload.berm_width_m,
            swell_factor=payload.swell_factor,
            name_prefix=payload.name_prefix,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/section-slice")
def section_slice(payload: SectionSliceRequest, db: Session = Depends(get_db)):
    """Slice DTMs, boreholes, and blocks along a 2D cross-section corridor."""
    _ensure_site(db, payload.site_id)
    try:
        return PitDesignService(db).compute_section_slice(
            site_id=payload.site_id,
            start=payload.start,
            end=payload.end,
            swath_width_m=payload.swath_width_m,
            surface_ids=payload.surface_ids,
            block_model_id=payload.block_model_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
