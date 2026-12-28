"""3D Haulage Physics & Truck Fleet Sizing Router (Phase 4)."""

from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from ..schemas.base import FiniteBaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..domain.models_core import Site
from ..services.haulage_service import TRUCK_LIBRARY, HaulageService

router = APIRouter(prefix="/haulage", tags=["Haulage & Fleet Sizing"])


class EvaluateRouteRequest(FiniteBaseModel):
    vertices_3d: List[List[float]] = Field(..., min_length=2)
    truck_model: str = "CAT_785D"
    rolling_resistance_pct: float = Field(3.0, ge=0.5, le=20.0)
    fixed_load_min: float = Field(3.5, ge=0.5, le=20.0)
    fixed_spot_turn_dump_min: float = Field(2.5, ge=0.5, le=20.0)
    efficiency_factor: float = Field(0.88, ge=0.3, le=1.0)


class FleetSizingRequest(FiniteBaseModel):
    site_id: str
    schedule_version_id: Optional[str] = None
    calendar_id: Optional[str] = None
    truck_model: str = "CAT_785D"
    rolling_resistance_pct: float = Field(3.0, ge=0.5, le=20.0)
    shift_hours: float = Field(11.5, gt=1.0, le=24.0)
    availability: float = Field(0.85, gt=0.1, le=1.0)
    utilization: float = Field(0.82, gt=0.1, le=1.0)


@router.get("/trucks")
def list_truck_models():
    """Return built-in mining haul truck specifications & rimpull curves."""
    return [
        {
            "code": code,
            "name": spec["name"],
            "payload_tonnes": spec["payload_tonnes"],
            "max_speed_kph": spec["max_speed_kph"],
            "hourly_cost": spec["hourly_cost"],
        }
        for code, spec in TRUCK_LIBRARY.items()
    ]


@router.post("/evaluate-route")
def evaluate_route(payload: EvaluateRouteRequest, db: Session = Depends(get_db)):
    """Compute rimpull cycle time, EFH, productivity & $/t across a 3D haul road."""
    try:
        return HaulageService(db).evaluate_haul_route(
            vertices_3d=payload.vertices_3d,
            truck_model=payload.truck_model,
            rolling_resistance_pct=payload.rolling_resistance_pct,
            fixed_load_min=payload.fixed_load_min,
            fixed_spot_turn_dump_min=payload.fixed_spot_turn_dump_min,
            efficiency_factor=payload.efficiency_factor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/fleet-sizing")
def fleet_sizing(payload: FleetSizingRequest, db: Session = Depends(get_db)):
    """Size truck fleet requirements across a production schedule version."""
    if not db.query(Site).filter(Site.site_id == payload.site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    try:
        return HaulageService(db).size_site_truck_fleet(
            site_id=payload.site_id,
            schedule_version_id=payload.schedule_version_id,
            calendar_id=payload.calendar_id,
            truck_model=payload.truck_model,
            rolling_resistance_pct=payload.rolling_resistance_pct,
            shift_hours=payload.shift_hours,
            availability=payload.availability,
            utilization=payload.utilization,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
