"""
Resources Router - API endpoints for resource management

Provides endpoints for:
- Resource maintenance schedules
"""

from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from ..schemas.base import FiniteBaseModel
from sqlalchemy.orm import Session
from ..database import get_db
from ..domain import models_core, models_resource
from ..services.security import UserContext, get_current_user, scope_query_to_user_sites

router = APIRouter(prefix="/resources", tags=["Resources"])


class ResourceCreateRequest(FiniteBaseModel):
    site_id: str
    name: str = Field(..., min_length=1, max_length=160)
    resource_type: str = "Excavator"
    capacity_type: str = "Throughput"
    base_rate: Optional[float] = 500.0
    base_rate_units: Optional[str] = "t/h"
    cost_per_hour: Optional[float] = 450.0
    cost_per_tonne: Optional[float] = None
    can_reduce_rate_for_blend: bool = False
    min_rate_factor: float = 0.0
    max_rate_factor: float = 1.0


class ResourceUpdateRequest(FiniteBaseModel):
    name: Optional[str] = None
    resource_type: Optional[str] = None
    capacity_type: Optional[str] = None
    base_rate: Optional[float] = None
    base_rate_units: Optional[str] = None
    cost_per_hour: Optional[float] = None
    cost_per_tonne: Optional[float] = None
    can_reduce_rate_for_blend: Optional[bool] = None
    min_rate_factor: Optional[float] = None
    max_rate_factor: Optional[float] = None


@router.get("")
@router.get("/")
def list_resources(
    site_id: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """List equipment fleets/resources."""
    q = scope_query_to_user_sites(
        db.query(models_resource.Resource),
        models_resource.Resource.site_id,
        current_user,
        site_id=site_id,
        db=db,
    )
    return q.all()


@router.post("", status_code=201)
@router.post("/", status_code=201)
def create_resource(payload: ResourceCreateRequest, db: Session = Depends(get_db)):
    """Create a fleet / equipment resource for a site."""
    if not db.query(models_core.Site).filter(models_core.Site.site_id == payload.site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    res = models_resource.Resource(**payload.model_dump())
    db.add(res)
    db.commit()
    db.refresh(res)
    return res


@router.put("/{resource_id}")
def update_resource(
    resource_id: str,
    payload: ResourceUpdateRequest,
    db: Session = Depends(get_db),
):
    res = (
        db.query(models_resource.Resource)
        .filter(models_resource.Resource.resource_id == resource_id)
        .first()
    )
    if not res:
        raise HTTPException(status_code=404, detail="Resource not found")
    for k, v in payload.model_dump(exclude_unset=True).items():
        if v is not None:
            setattr(res, k, v)
    db.commit()
    db.refresh(res)
    return res


@router.delete("/{resource_id}")
def delete_resource(resource_id: str, db: Session = Depends(get_db)):
    res = (
        db.query(models_resource.Resource)
        .filter(models_resource.Resource.resource_id == resource_id)
        .first()
    )
    if not res:
        raise HTTPException(status_code=404, detail="Resource not found")
    db.delete(res)
    db.commit()
    return {"deleted": True, "resource_id": resource_id}


@router.get("/maintenance")
def get_resources_maintenance(
    site_id: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Get maintenance schedule for resources."""
    query = scope_query_to_user_sites(
        db.query(models_resource.Resource),
        models_resource.Resource.site_id,
        current_user,
        site_id=site_id,
        db=db,
    )
    
    resources = query.all()
    
    # Build maintenance schedule
    maintenance = []
    for r in resources:
        maintenance.append({
            "resource_id": r.resource_id,
            "resource_name": r.name,
            "resource_type": r.resource_type,
            "base_rate": r.base_rate,
            "next_scheduled_maintenance": None,
            "maintenance_status": "operational",
            "availability": 1.0,
            "notes": None
        })
    
    return {"maintenance_schedule": maintenance, "count": len(maintenance)}
