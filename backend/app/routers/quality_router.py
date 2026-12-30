"""
Quality Router - API endpoints for quality management

Provides endpoints for:
- Quality field CRUD operations
- Quality blending calculations
- Constraint evaluation
- Basis conversion
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from ..database import get_db
from ..domain.models_resource import QualityField
from ..services.security import UserContext, get_current_user, scope_query_to_user_sites
from ..services.quality_service import (
    QualityService, 
    quality_service,
    THERMAL_COAL_QUALITY_FIELDS
)
from pydantic import BaseModel, Field, field_validator
from ..schemas.base import FiniteBaseModel
from typing import Any, Dict, List, Optional
import math
import uuid

router = APIRouter(prefix="/quality", tags=["Quality Management"])


# =============================================================================
# Pydantic Models
# =============================================================================

class QualityFieldCreate(FiniteBaseModel):
    """Request body for creating a quality field."""
    site_id: str
    name: str
    display_name: Optional[str] = None
    unit: Optional[str] = None
    unit_basis: Optional[str] = None  # ARB, ADB, DB, DAF
    aggregation_rule: str = "WeightedAverage"  # WeightedAverage, Sum, Min, Max
    penalty_function_type: Optional[str] = "Linear"  # Linear, Quadratic, Step
    missing_data_policy: str = "Warning"  # Error, Warning, Ignore, UseDefault
    default_value: Optional[float] = None
    display_precision: int = 2


class QualityFieldUpdate(FiniteBaseModel):
    """Request body for updating a quality field."""
    display_name: Optional[str] = None
    unit: Optional[str] = None
    unit_basis: Optional[str] = None
    aggregation_rule: Optional[str] = None
    penalty_function_type: Optional[str] = None
    missing_data_policy: Optional[str] = None
    default_value: Optional[float] = None
    display_precision: Optional[int] = None


class BlendRequest(FiniteBaseModel):
    """Request body for blend calculation."""
    sources: List[Dict]  # Each: {quality_vector: {...}, quantity_tonnes: float}


class ConstraintCheckRequest(FiniteBaseModel):
    """Request body for constraint evaluation."""
    quality_vector: Dict[str, Optional[float]]
    constraints: List[Dict]
    tolerance: float = Field(0.0, ge=0.0)
    field_coverage: Optional[Dict[str, Any]] = None
    allow_unassessed: bool = False

    @field_validator("field_coverage")
    @classmethod
    def _validate_field_coverage(cls, val: Optional[Dict[str, Any]]) -> Optional[Dict[str, float]]:
        if val is None:
            return None
        out: Dict[str, float] = {}
        for k, v in val.items():
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise ValueError(f"field_coverage[{k!r}] must be a finite number in [0, 1]")
            fv = float(v)
            if not math.isfinite(fv) or not (0.0 <= fv <= 1.0):
                raise ValueError(f"field_coverage[{k!r}] must be a finite number in [0, 1]")
            out[str(k)] = fv
        return out


class BasisConversionRequest(FiniteBaseModel):
    """Request body for basis conversion."""
    value: float
    start_basis: str  # ARB, ADB, DB, DAF
    target_basis: str
    moisture_arb: Optional[float] = None
    moisture_adb: Optional[float] = None
    ash_adb: Optional[float] = None
    ash_db: Optional[float] = None


# =============================================================================
# Quality Field CRUD Endpoints
# =============================================================================

@router.get("/fields/site/{site_id}")
def get_quality_fields(site_id: str, db: Session = Depends(get_db)):
    """Get all quality fields defined for a site."""
    fields = db.query(QualityField)\
        .filter(QualityField.site_id == site_id)\
        .all()
    return fields


@router.get("/fields")
def list_quality_fields(
    site_id: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Legacy-compatible endpoint: list quality fields, optionally filtered by site."""
    query = scope_query_to_user_sites(
        db.query(QualityField),
        QualityField.site_id,
        current_user,
        site_id=site_id,
        db=db,
    )
    return query.all()


@router.get("/site/{site_id}/specs")
def get_quality_specs(site_id: str, db: Session = Depends(get_db)):
    """Alias: Get quality specifications for a site (same as /fields/site/{site_id})."""
    fields = db.query(QualityField)\
        .filter(QualityField.site_id == site_id)\
        .all()
    
    # Return in a specs format the frontend expects
    return {
        "specs": [
            {
                "field_id": f.quality_field_id,
                "name": f.name,
                "display_name": f.description if f.description else f.name,
                "unit": f.units,
                "basis": f.basis,
                "aggregation_rule": f.aggregation_rule,
                "constraints": []
            }
            for f in fields
        ],
        "site_id": site_id
    }


@router.get("/fields/{field_id}")
def get_quality_field(field_id: str, db: Session = Depends(get_db)):
    """Get a specific quality field by ID."""
    field = db.query(QualityField)\
        .filter(QualityField.quality_field_id == field_id)\
        .first()
    if not field:
        raise HTTPException(status_code=404, detail="Quality field not found")
    return field


@router.post("/fields")
def create_quality_field(field: QualityFieldCreate, db: Session = Depends(get_db)):
    """Create a new quality field for a site."""
    # Check for duplicate name
    existing = db.query(QualityField)\
        .filter(QualityField.site_id == field.site_id)\
        .filter(QualityField.name == field.name)\
        .first()
    if existing:
        raise HTTPException(
            status_code=400, 
            detail=f"Quality field '{field.name}' already exists for this site"
        )
    
    db_field = QualityField(
        quality_field_id=str(uuid.uuid4()),
        site_id=field.site_id,
        name=field.name,
        display_name=field.display_name or field.name,
        unit=field.unit,
        unit_basis=field.unit_basis,
        aggregation_rule=field.aggregation_rule,
        penalty_function_type=field.penalty_function_type,
        missing_data_policy=field.missing_data_policy,
        default_value=field.default_value,
        display_precision=field.display_precision
    )
    db.add(db_field)
    db.commit()
    db.refresh(db_field)
    return db_field


@router.put("/fields/{field_id}")
def update_quality_field(
    field_id: str, 
    updates: QualityFieldUpdate, 
    db: Session = Depends(get_db)
):
    """Update a quality field."""
    field = db.query(QualityField)\
        .filter(QualityField.quality_field_id == field_id)\
        .first()
    
    if not field:
        raise HTTPException(status_code=404, detail="Quality field not found")
    
    # Apply updates
    update_data = updates.dict(exclude_unset=True)
    for key, value in update_data.items():
        if value is not None:
            setattr(field, key, value)
    
    db.commit()
    db.refresh(field)
    return field


@router.delete("/fields/{field_id}")
def delete_quality_field(field_id: str, db: Session = Depends(get_db)):
    """Delete a quality field."""
    field = db.query(QualityField)\
        .filter(QualityField.quality_field_id == field_id)\
        .first()
    
    if not field:
        raise HTTPException(status_code=404, detail="Quality field not found")
    
    db.delete(field)
    db.commit()
    return {"message": f"Quality field '{field.name}' deleted"}


@router.post("/fields/seed-thermal-coal/{site_id}")
def seed_thermal_coal_fields(site_id: str, db: Session = Depends(get_db)):
    """
    Seed standard thermal coal quality fields for a site.
    Creates CV, Ash, Moisture, Sulphur, VM, FC, HGI, and size fields.
    """
    created = []
    for field_def in THERMAL_COAL_QUALITY_FIELDS:
        # Check if already exists
        existing = db.query(QualityField)\
            .filter(QualityField.site_id == site_id)\
            .filter(QualityField.name == field_def["name"])\
            .first()
        
        if not existing:
            db_field = QualityField(
                quality_field_id=str(uuid.uuid4()),
                site_id=site_id,
                name=field_def["name"],
                display_name=field_def["display_name"],
                unit=field_def["unit"],
                unit_basis=field_def.get("unit_basis"),
                aggregation_rule=field_def["aggregation_rule"],
                display_precision=field_def["display_precision"]
            )
            db.add(db_field)
            created.append(field_def["name"])
    
    db.commit()
    return {
        "message": f"Created {len(created)} thermal coal quality fields",
        "fields_created": created,
        "total_fields": len(THERMAL_COAL_QUALITY_FIELDS)
    }


# =============================================================================
# Quality Calculation Endpoints
# =============================================================================

@router.post("/blend")
def calculate_blend(request: BlendRequest, db: Session = Depends(get_db)):
    """
    Calculate blended quality from multiple sources.
    
    Each source should have:
    - quality_vector: {field_name: value, ...}
    - quantity_tonnes: float
    """
    result = quality_service.calculate_blend_quality(request.sources)
    return {
        "quality_vector": result.quality_vector,
        "total_tonnes": result.total_tonnes,
        "source_count": result.source_count,
        "warnings": result.warnings,
        "field_coverage": result.field_coverage,
        "partial_fields": result.partial_fields,
    }


@router.post("/calculate-blend")
def calculate_blend_alias(request: BlendRequest, db: Session = Depends(get_db)):
    """Legacy-compatible alias for blend calculation."""
    return calculate_blend(request, db)


@router.post("/check-constraints")
def check_constraints(request: ConstraintCheckRequest):
    """
    Evaluate quality against constraints.
    
    Each constraint should have:
    - field: quality field name
    - type: Min, Max, Target, or Range
    - value/min_value/max_value as appropriate
    - penalty_weight (optional, default 1.0)
    - penalty_type (optional: Linear, Quadratic, Step)
    - hard_constraint (optional, default false)
    """
    result = quality_service.evaluate_constraints(
        request.quality_vector,
        request.constraints,
        request.tolerance,
        field_coverage=request.field_coverage,
        allow_unassessed=request.allow_unassessed,
    )
    return {
        "is_compliant": result.is_compliant,
        "compliance_percent": result.compliance_percent,
        "violations": result.violations,
        "penalties": result.penalties,
        "total_penalty": result.total_penalty,
        "hard_constraint_violated": result.hard_constraint_violated,
        "status": result.status,
        "missing_fields": result.missing_fields,
        "checks_total": result.checks_total,
        "checks_passed": result.checks_passed,
        "checks_unknown": result.checks_unknown,
    }


@router.post("/convert-basis")
def convert_basis(request: BasisConversionRequest):
    """
    Convert a quality value between bases (ARB <-> ADB <-> DB <-> DAF).
    Requires explicit moisture/ash inputs; fails closed with HTTP 422 on invalid inputs.
    """
    try:
        result = quality_service.convert_basis(
            request.value,
            request.start_basis,
            request.target_basis,
            moisture_arb=request.moisture_arb,
            moisture_adb=request.moisture_adb,
            ash_adb=request.ash_adb,
            ash_db=request.ash_db,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "original_value": request.value,
        "original_basis": request.start_basis,
        "converted_value": result,
        "target_basis": request.target_basis
    }


# =============================================================================
# Quality Tracking Endpoints
# =============================================================================

@router.get("/defaults/thermal-coal")
def get_thermal_coal_defaults():
    """Get the default thermal coal quality field definitions."""
    return {
        "fields": THERMAL_COAL_QUALITY_FIELDS,
        "count": len(THERMAL_COAL_QUALITY_FIELDS)
    }


@router.get("/aggregation-rules")
def get_aggregation_rules():
    """Get list of supported aggregation rules."""
    return {
        "rules": [
            {"name": "WeightedAverage", "description": "Mass-weighted average (default)"},
            {"name": "Sum", "description": "Sum of all values"},
            {"name": "Min", "description": "Minimum value"},
            {"name": "Max", "description": "Maximum value"}
        ]
    }


@router.get("/penalty-types")
def get_penalty_types():
    """Get list of supported penalty function types."""
    return {
        "types": [
            {"name": "Linear", "description": "penalty = weight × deviation"},
            {"name": "Quadratic", "description": "penalty = weight × deviation²"},
            {"name": "Step", "description": "penalty = step_value if violated"},
            {"name": "Exponential", "description": "penalty = weight × (e^deviation - 1)"}
        ]
    }


@router.get("/basis-types")
def get_basis_types():
    """Get list of supported quality bases."""
    return {
        "bases": [
            {"name": "ARB", "description": "As Received Basis (includes total moisture)"},
            {"name": "ADB", "description": "Air Dried Basis (includes inherent moisture)"},
            {"name": "DB", "description": "Dry Basis (moisture-free)"},
            {"name": "DAF", "description": "Dry Ash Free (moisture and ash-free)"}
        ]
    }


# =============================================================================
# Monte Carlo Simulation Endpoints
# =============================================================================

class SimulationSource(FiniteBaseModel):
    """Source for simulation."""
    parcel_id: str
    source_reference: str = ""
    quantity_tonnes: float
    quality_vector: Dict[str, float]
    uncertainty_factors: Optional[Dict[str, float]] = None  # field -> relative std dev


class SimulationSpec(FiniteBaseModel):
    """Quality specification for compliance check."""
    field_name: str
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    is_hard_constraint: bool = True


class SimulationRequest(FiniteBaseModel):
    """Request body for Monte Carlo simulation."""
    sources: List[SimulationSource]
    specs: Optional[List[SimulationSpec]] = None
    n_simulations: int = Field(default=1000, ge=1, le=100_000)
    include_wash_plant: bool = False
    wash_plant_yield: float = Field(default=0.85, ge=0.0, le=1.0)
    wash_plant_yield_std: float = Field(default=0.02, ge=0.0, le=1.0)
    random_seed: Optional[int] = None
    quantiles: Optional[List[float]] = None

    @field_validator("quantiles")
    @classmethod
    def _validate_quantiles(cls, v: Optional[List[float]]) -> Optional[List[float]]:
        if v is None:
            return None
        for q in v:
            if not math.isfinite(q) or q < 0.0 or q > 100.0:
                raise ValueError(f"quantile must be finite and within [0, 100], got {q}")
        return v


@router.post("/simulate")
def run_quality_simulation(request: SimulationRequest):
    """
    Run Monte Carlo simulation for quality uncertainty.
    
    Returns:
    - Quality statistics (mean, std, percentiles)
    - Probability of meeting specs
    - Confidence intervals
    - Sensitivity analysis (which sources drive variance)
    """
    from ..services.quality_simulator import (
        QualitySimulator, ParcelQualityModel, 
        QualityDistribution, QualitySpec
    )
    
    # Build parcel models
    parcels = []
    for source in request.sources:
        distributions = {}
        uncertainty = source.uncertainty_factors or {
            'CV': 0.03, 'CV_ARB': 0.03, 'CV_ADB': 0.03,
            'Ash': 0.08, 'Ash_ADB': 0.08, 'Ash_DB': 0.08, 'Ash_ARB': 0.08,
            'Moisture': 0.10, 'TM': 0.10, 'IM': 0.08,
            'Sulphur': 0.05, 'Sulphur_ADB': 0.05,
            'Volatile': 0.05, 'VM_ADB': 0.05, 'FC_ADB': 0.04,
        }
        
        for field, value in source.quality_vector.items():
            if isinstance(value, (int, float)):
                rel_std = uncertainty.get(field, 0.05)
                distributions[field] = QualityDistribution(
                    field_name=field,
                    mean=float(value),
                    std_dev=float(value) * rel_std,
                    distribution_type="normal"
                )
        
        parcels.append(ParcelQualityModel(
            parcel_id=source.parcel_id,
            source_reference=source.source_reference,
            quantity_tonnes=source.quantity_tonnes,
            quality_distributions=distributions
        ))
    
    # Build specs
    specs = None
    if request.specs:
        specs = [
            QualitySpec(
                field_name=s.field_name,
                min_value=s.min_value,
                max_value=s.max_value,
                is_hard_constraint=s.is_hard_constraint
            )
            for s in request.specs
        ]
    
    # Create simulator and run
    simulator = QualitySimulator(
        n_simulations=request.n_simulations,
        random_seed=request.random_seed,
        quantiles=tuple(request.quantiles) if request.quantiles else (5.0, 50.0, 95.0),
    )
    
    if request.include_wash_plant:
        result = simulator.simulate_with_wash_plant(
            parcels, 
            yield_mean=request.wash_plant_yield,
            yield_std=request.wash_plant_yield_std,
            specs=specs
        )
    else:
        result = simulator.simulate_blend(parcels, specs)
    
    return result.to_dict()


@router.post("/simulate/quick")
def run_quick_simulation(request: BlendRequest, n_simulations: int = 500):
    """
    Quick simulation using existing blend request format.
    Uses default uncertainty factors.
    """
    from ..services.quality_simulator import (
        QualitySimulator, ParcelQualityModel, QualityDistribution
    )
    
    parcels = []
    for i, source in enumerate(request.sources):
        quality = source.get('quality_vector', {})
        qty = source.get('quantity_tonnes', 0)
        
        distributions = {}
        for field, value in quality.items():
            if isinstance(value, (int, float)):
                distributions[field] = QualityDistribution(
                    field_name=field,
                    mean=float(value),
                    std_dev=float(value) * 0.05,
                    distribution_type="normal"
                )
        
        parcels.append(ParcelQualityModel(
            parcel_id=f"source_{i}",
            source_reference="",
            quantity_tonnes=qty,
            quality_distributions=distributions
        ))
    
    simulator = QualitySimulator(n_simulations=n_simulations)
    result = simulator.simulate_blend(parcels)
    
    return result.to_dict()
