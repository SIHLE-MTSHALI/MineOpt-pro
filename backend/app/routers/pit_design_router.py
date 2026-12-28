"""Pit, Ramp, Strip Block Cutting & 2D Cross-Section API Router (Phase 2)."""

from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from ..schemas.base import FiniteBaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..domain.models_core import Site
from ..services.pit_design_service import PitDesignService
from ..services.pit_optimizer_service import PitOptimizerService

router = APIRouter(prefix="/design", tags=["Pit & Strip Design"])


class ProjectPitRequest(FiniteBaseModel):
    model_config = ConfigDict(extra="forbid")
    site_id: str
    base_vertices: List[List[float]] = Field(..., min_length=3)
    direction: str = Field("down", description="down (from crest, default) | up (from toe)")

    @field_validator("direction")
    @classmethod
    def _validate_direction(cls, v: str) -> str:
        norm = (v or "").strip().lower()
        if norm not in {"down", "up"}:
            raise ValueError("direction must be 'down' or 'up'")
        return norm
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
    slope_domains: Optional[List[Dict[str, Any]]] = None


class CarvePitRequest(FiniteBaseModel):
    site_id: str
    base_surface_id: str
    pit_surface_id: str
    outer_ring_2d: Optional[List[List[float]]] = None
    name: str = "Excavated Mine Topography"


class GenerateMiningModelRequest(FiniteBaseModel):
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


class CutFillRequest(FiniteBaseModel):
    site_id: str
    base_surface_id: str
    design_surface_id: str
    boundary_vertices: Optional[List[List[float]]] = None
    grid_spacing_m: float = Field(35.0, gt=2.0, le=500.0)


class SliceBlocksRequest(FiniteBaseModel):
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


class DesignDumpRequest(FiniteBaseModel):
    site_id: str
    toe_vertices: List[List[float]] = Field(..., min_length=3)
    num_lifts: int = Field(3, ge=1, le=20)
    lift_height_m: float = Field(15.0, gt=1.0, le=50.0)
    batter_angle_deg: float = Field(37.0, ge=15.0, le=60.0)
    berm_width_m: float = Field(10.0, ge=0.0, le=50.0)
    swell_factor: float = Field(1.25, ge=1.0, le=2.0)
    name_prefix: str = "Dump"


class PushbackRequest(FiniteBaseModel):
    site_id: str
    ultimate_vertices: List[List[float]] = Field(..., min_length=3)
    num_phases: int = Field(3, ge=2, le=8)
    starter_scale_pct: float = Field(45.0, ge=20.0, le=85.0)
    bench_height_m: float = Field(15.0, gt=1.0, le=50.0)
    batter_angle_deg: float = Field(65.0, ge=15.0, le=89.5)
    berm_width_m: float = Field(8.0, ge=0.0, le=40.0)
    top_surface_id: Optional[str] = None
    name_prefix: str = "Phase"


class BlastPatternRequest(FiniteBaseModel):
    site_id: str
    boundary_vertices: List[List[float]] = Field(..., min_length=3)
    bench_height_m: float = Field(12.0, gt=1.0, le=40.0)
    burden_m: float = Field(4.5, gt=1.0, le=20.0)
    spacing_m: float = Field(5.5, gt=1.0, le=25.0)
    pattern_type: str = "staggered"
    azimuth_deg: float = 0.0
    hole_diameter_mm: float = Field(165.0, gt=50.0, le=450.0)
    subdrill_m: float = Field(1.0, ge=0.0, le=5.0)
    stemming_m: float = Field(3.5, ge=0.5, le=12.0)
    explosive_density_g_cc: float = Field(0.85, gt=0.4, le=1.6)
    explosive_cost_per_kg: float = Field(1.45, ge=0.1, le=20.0)
    drilling_cost_per_m: float = Field(14.0, ge=0.5, le=200.0)
    rock_factor_a: float = Field(8.0, ge=0.8, le=22.0)
    explosive_rws: float = Field(100.0, ge=50.0, le=160.0)
    tie_in_pattern: str = "v_cut"
    row_delay_ms: float = Field(42.0, ge=5.0, le=500.0)
    hole_delay_ms: float = Field(17.0, ge=1.0, le=200.0)
    monitor_distance_m: float = Field(300.0, ge=30.0, le=5000.0)


class PitOptimizerRequest(FiniteBaseModel):
    site_id: str
    coal_price_per_t: float = Field(82.0, gt=1.0, le=1000.0)
    coal_mining_cost_per_t: float = Field(4.80, ge=0.0)
    waste_mining_cost_per_bcm: float = Field(3.85, ge=0.0)
    chpp_cost_per_t: float = Field(3.10, ge=0.0)
    chpp_yield_pct: float = Field(86.5, gt=10.0, le=100.0)
    royalty_pct: float = Field(5.0, ge=0.0, le=45.0)
    overall_slope_angle_deg: float = Field(45.0, ge=20.0, le=75.0)
    bench_height_m: float = Field(15.0, gt=2.0, le=60.0)
    discount_rate_pct: float = Field(10.0, ge=1.0, le=35.0)
    annual_capacity_mtpa: float = Field(8.0, gt=0.1, le=120.0)
    revenue_factors: Optional[List[float]] = None


class MaterializeShellRequest(FiniteBaseModel):
    model_config = ConfigDict(extra="forbid")
    site_id: str
    crest_vertices: List[List[float]] = Field(..., min_length=3)
    rf: float = 1.0
    bench_height_m: float = Field(15.0, gt=1.0, le=50.0)
    batter_angle_deg: float = Field(65.0, ge=15.0, le=89.5)
    berm_width_m: float = Field(8.0, ge=0.0, le=40.0)
    ramp_width_m: float = Field(24.0, ge=0.0, le=60.0)
    three_phase_pushbacks: bool = False
    num_benches: Optional[int] = Field(None, ge=1, le=40)
    base_rl: Optional[float] = None
    top_surface_id: Optional[str] = None


class AuditRampRequest(FiniteBaseModel):
    site_id: str
    string_id: str
    max_grade_pct: float = Field(10.0, gt=1.0, le=30.0)
    min_turn_radius_m: float = Field(25.0, gt=2.0, le=200.0)


class SectionSliceRequest(FiniteBaseModel):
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
            slope_domains=payload.slope_domains,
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
    """Geo-Model -> Mining Model: slice pit boundary across modeled coal seams into ActivityAreas."""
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


@router.post("/generate-pushbacks")
def generate_pushbacks(payload: PushbackRequest, db: Session = Depends(get_db)):
    """Generate nested starter-to-ultimate open-cast pushback phases with incremental strip ratio."""
    _ensure_site(db, payload.site_id)
    try:
        return PitDesignService(db).generate_pushback_phases(**payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/blast-pattern")
def design_blast_pattern(payload: BlastPatternRequest, db: Session = Depends(get_db)):
    """Design rectangular or staggered drill & blast hole layout with powder factor and unit cost."""
    _ensure_site(db, payload.site_id)
    try:
        return PitDesignService(db).design_blast_pattern(**payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/audit-ramp")
def audit_haul_ramp(payload: AuditRampRequest, db: Session = Depends(get_db)):
    """Audit haul ramp CAD string for gradient compliance and horizontal turning radii."""
    _ensure_site(db, payload.site_id)
    try:
        return PitDesignService(db).audit_haul_ramp(**payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/pit-optimizer/run")
def run_pit_optimizer(payload: PitOptimizerRequest, db: Session = Depends(get_db)):
    """Run exact 3D Max-Flow / Min-Cut nested Revenue-Factor Ultimate Pit Optimization."""
    _ensure_site(db, payload.site_id)
    try:
        return PitOptimizerService(db).run_pit_optimization(**payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/pit-optimizer/materialize")
def materialize_pit_shell(payload: MaterializeShellRequest, db: Session = Depends(get_db)):
    """Materialize an optimized Revenue Factor shell into persistent 3D benches, TIN & pushbacks."""
    _ensure_site(db, payload.site_id)
    try:
        return PitOptimizerService(db).materialize_pit_shell(**payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
