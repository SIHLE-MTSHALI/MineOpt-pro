import os
from datetime import datetime
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from ..schemas.base import FiniteBaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from ..database import get_db
from ..domain import models_core, models_calendar, models_resource, models_flow, models_scheduling
from ..services import seed_service
from ..services.security import (
    UserContext,
    filter_query_by_site,
    get_current_user,
    require_role,
    scope_query_to_user_sites,
)

router = APIRouter(prefix="/config", tags=["Configuration"])

@router.post("/seed-demo-data")
def seed_data(
    db: Session = Depends(get_db),
    _admin: UserContext = Depends(require_role("admin")),
):
    if os.environ.get("ENVIRONMENT", "development").lower() == "production":
        raise HTTPException(
            status_code=403,
            detail="Demo seeding endpoint is disabled in production",
        )
    result = seed_service.seed_enterprise_data(db)
    return {
        "message": "Enterprise Demo data seeded",
        "site": {"name": "Enterprise Coal Mine", "site_id": result["site_id"]},
        "version": {"version_id": result["version_id"]},
    }

@router.get("/sites")
def get_sites(
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    return filter_query_by_site(db.query(models_core.Site), models_core.Site.site_id, current_user).all()


class SiteCreateRequest(FiniteBaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    time_zone: str = "UTC"
    unit_system: str = "Metric"
    crs_epsg: Optional[int] = 32735
    crs_name: Optional[str] = "WGS 84 / UTM zone 35S"
    crs_wkt: Optional[str] = None
    default_quality_basis_preferences: Optional[Dict[str, Any]] = None


class SiteUpdateRequest(FiniteBaseModel):
    name: Optional[str] = None
    time_zone: Optional[str] = None
    unit_system: Optional[str] = None
    crs_epsg: Optional[int] = None
    crs_name: Optional[str] = None
    crs_wkt: Optional[str] = None
    default_quality_basis_preferences: Optional[Dict[str, Any]] = None


@router.post("/sites", status_code=201)
def create_site(
    payload: SiteCreateRequest,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Create a blank mine site project and grant creator access."""
    site = models_core.Site(
        name=payload.name.strip(),
        time_zone=payload.time_zone,
        unit_system=payload.unit_system,
        crs_epsg=payload.crs_epsg,
        crs_name=payload.crs_name,
        crs_wkt=payload.crs_wkt,
        default_quality_basis_preferences=payload.default_quality_basis_preferences
        or {"CV": "ARB", "Ash": "ADB"},
    )
    db.add(site)
    db.flush()

    if current_user and current_user.user_id:
        user_exists = (
            db.query(models_core.User)
            .filter(models_core.User.user_id == current_user.user_id)
            .first()
        )
        if user_exists:
            db.add(
                models_core.UserSiteAccess(
                    user_id=current_user.user_id,
                    site_id=site.site_id,
                    access_level="admin",
                )
            )
    db.commit()
    db.refresh(site)
    return site


@router.put("/sites/{site_id}")
def update_site(site_id: str, payload: SiteUpdateRequest, db: Session = Depends(get_db)):
    """Update mine site metadata or CRS definition."""
    site = db.query(models_core.Site).filter(models_core.Site.site_id == site_id).first()
    if not site:
        raise HTTPException(status_code=404, detail="Site not found")
    for k, v in payload.model_dump(exclude_unset=True).items():
        if v is not None:
            setattr(site, k, v)
    db.commit()
    db.refresh(site)
    return site


@router.delete("/sites/{site_id}")
def delete_site(site_id: str, db: Session = Depends(get_db)):
    """Delete a mine site when no blocking references remain (returns 409 on dependents)."""
    site = db.query(models_core.Site).filter(models_core.Site.site_id == site_id).first()
    if not site:
        raise HTTPException(status_code=404, detail="Site not found")
    deps = {
        "resources": db.query(models_resource.Resource).filter(models_resource.Resource.site_id == site_id).count(),
        "calendars": db.query(models_calendar.Calendar).filter(models_calendar.Calendar.site_id == site_id).count(),
        "material_types": db.query(models_resource.MaterialType).filter(models_resource.MaterialType.site_id == site_id).count(),
        "activity_areas": db.query(models_resource.ActivityArea).filter(models_resource.ActivityArea.site_id == site_id).count(),
        "schedule_versions": db.query(models_scheduling.ScheduleVersion).filter(models_scheduling.ScheduleVersion.site_id == site_id).count(),
        "flow_networks": db.query(models_flow.FlowNetwork).filter(models_flow.FlowNetwork.site_id == site_id).count(),
    }
    blocking = {k: v for k, v in deps.items() if v > 0}
    if blocking:
        raise HTTPException(
            status_code=409,
            detail={"message": "Site cannot be deleted while dependent records exist", "dependents": blocking},
        )
    try:
        db.delete(site)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Site cannot be deleted because dependent records reference it.",
        ) from exc
    return {"deleted": True, "site_id": site_id}

@router.get("/resources")
def get_resources(
    site_id: str = None,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    query = filter_query_by_site(db.query(models_resource.Resource), models_resource.Resource.site_id, current_user)
    if site_id:
        query = query.filter(models_resource.Resource.site_id == site_id)
    return query.all()


@router.get("/material-types")
def get_material_types(
    site_id: str = None,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Get material types, optionally filtered by site."""
    query = filter_query_by_site(db.query(models_resource.MaterialType), models_resource.MaterialType.site_id, current_user)
    if site_id:
        query = query.filter(models_resource.MaterialType.site_id == site_id)
    return query.all()


class MaterialTypeCreateRequest(FiniteBaseModel):
    site_id: str
    name: str
    category: str = "Coal"
    default_density: Optional[float] = 1.45
    moisture_basis_for_quantity: str = "as-mined"
    reporting_group: Optional[str] = None


class MaterialTypeUpdateRequest(FiniteBaseModel):
    name: Optional[str] = None
    category: Optional[str] = None
    default_density: Optional[float] = None
    moisture_basis_for_quantity: Optional[str] = None
    reporting_group: Optional[str] = None


@router.post("/material-types", status_code=201)
def create_material_type(payload: MaterialTypeCreateRequest, db: Session = Depends(get_db)):
    """Create a material/lithology type for a site."""
    if not db.query(models_core.Site).filter(models_core.Site.site_id == payload.site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    mat = models_resource.MaterialType(
        site_id=payload.site_id,
        name=payload.name.strip(),
        category=payload.category,
        default_density=payload.default_density,
        moisture_basis_for_quantity=payload.moisture_basis_for_quantity,
        reporting_group=payload.reporting_group
        or ("Waste" if payload.category.lower() in {"waste", "overburden", "interburden"} else "Coal"),
    )
    db.add(mat)
    db.commit()
    db.refresh(mat)
    return mat


@router.put("/material-types/{material_type_id}")
def update_material_type(
    material_type_id: str,
    payload: MaterialTypeUpdateRequest,
    db: Session = Depends(get_db),
):
    mat = (
        db.query(models_resource.MaterialType)
        .filter(models_resource.MaterialType.material_type_id == material_type_id)
        .first()
    )
    if not mat:
        raise HTTPException(status_code=404, detail="MaterialType not found")
    for k, v in payload.model_dump(exclude_unset=True).items():
        if v is not None:
            setattr(mat, k, v)
    db.commit()
    db.refresh(mat)
    return mat


@router.delete("/material-types/{material_type_id}")
def delete_material_type(material_type_id: str, db: Session = Depends(get_db)):
    mat = (
        db.query(models_resource.MaterialType)
        .filter(models_resource.MaterialType.material_type_id == material_type_id)
        .first()
    )
    if not mat:
        raise HTTPException(status_code=404, detail="MaterialType not found")
    task_count = db.query(models_scheduling.Task).filter(
        models_scheduling.Task.material_type_id == material_type_id
    ).count()
    if task_count > 0:
        raise HTTPException(
            status_code=409,
            detail={"message": "MaterialType is referenced by schedule tasks", "dependents": {"tasks": task_count}},
        )
    try:
        db.delete(mat)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="MaterialType cannot be deleted because dependent records reference it.",
        ) from exc
    return {"deleted": True, "material_type_id": material_type_id}


class QualityFieldCreateRequest(FiniteBaseModel):
    site_id: str
    name: str
    description: Optional[str] = None
    units: Optional[str] = "%"
    basis: Optional[str] = "ADB"
    aggregation_rule: str = "WeightedAverage"
    constraint_direction_default: Optional[str] = "Max"
    default_value: Optional[float] = None


class QualityFieldUpdateRequest(FiniteBaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    units: Optional[str] = None
    basis: Optional[str] = None
    aggregation_rule: Optional[str] = None
    constraint_direction_default: Optional[str] = None
    default_value: Optional[float] = None


@router.get("/quality-fields")
def get_quality_fields(
    site_id: str = None,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Get quality fields, optionally filtered by site."""
    query = filter_query_by_site(db.query(models_resource.QualityField), models_resource.QualityField.site_id, current_user)
    if site_id:
        query = query.filter(models_resource.QualityField.site_id == site_id)
    return query.all()


@router.post("/quality-fields", status_code=201)
def create_quality_field(payload: QualityFieldCreateRequest, db: Session = Depends(get_db)):
    """Create a quality parameter definition (e.g., CV_ARB, Ash_ADB, TS_ADB)."""
    if not db.query(models_core.Site).filter(models_core.Site.site_id == payload.site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    qf = models_resource.QualityField(
        site_id=payload.site_id,
        name=payload.name.strip(),
        description=payload.description,
        units=payload.units,
        basis=payload.basis,
        aggregation_rule=payload.aggregation_rule,
        constraint_direction_default=payload.constraint_direction_default,
        default_value=payload.default_value,
    )
    db.add(qf)
    db.commit()
    db.refresh(qf)
    return qf


@router.put("/quality-fields/{quality_field_id}")
def update_quality_field(
    quality_field_id: str,
    payload: QualityFieldUpdateRequest,
    db: Session = Depends(get_db),
):
    qf = (
        db.query(models_resource.QualityField)
        .filter(models_resource.QualityField.quality_field_id == quality_field_id)
        .first()
    )
    if not qf:
        raise HTTPException(status_code=404, detail="QualityField not found")
    for k, v in payload.model_dump(exclude_unset=True).items():
        if v is not None:
            setattr(qf, k, v)
    db.commit()
    db.refresh(qf)
    return qf


@router.delete("/quality-fields/{quality_field_id}")
def delete_quality_field(quality_field_id: str, db: Session = Depends(get_db)):
    qf = (
        db.query(models_resource.QualityField)
        .filter(models_resource.QualityField.quality_field_id == quality_field_id)
        .first()
    )
    if not qf:
        raise HTTPException(status_code=404, detail="QualityField not found")
    obj_count = db.query(models_flow.ArcQualityObjective).filter(
        models_flow.ArcQualityObjective.quality_field_id == quality_field_id
    ).count()
    if obj_count > 0:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "QualityField is referenced by arc quality objectives",
                "dependents": {"arc_quality_objectives": obj_count},
            },
        )
    try:
        db.delete(qf)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="QualityField cannot be deleted because dependent records reference it.",
        ) from exc
    return {"deleted": True, "quality_field_id": quality_field_id}

@router.get("/activity-areas")
def get_activity_areas(
    site_id: str = None,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    query = filter_query_by_site(db.query(models_resource.ActivityArea), models_resource.ActivityArea.site_id, current_user)
    if site_id:
        query = query.filter(models_resource.ActivityArea.site_id == site_id)
    return query.all()

@router.get("/network-nodes")
def get_network_nodes(
    site_id: str = None,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    # Join Network to filter by Site
    query = filter_query_by_site(
        db.query(models_flow.FlowNode).join(models_flow.FlowNetwork),
        models_flow.FlowNetwork.site_id,
        current_user,
    )
    if site_id:
        query = query.filter(models_flow.FlowNetwork.site_id == site_id)
    
    # Eager load configs
    # We rely on lazy loading default or simple JSON serialization
    return query.all()


# =============================================================================
# Additional Site Endpoints (Alias routes for frontend compatibility)
# =============================================================================

@router.get("/washplant/site/{site_id}")
def get_washplant_config(site_id: str, db: Session = Depends(get_db)):
    """Get wash plant configuration for a site."""
    # Get wash plant nodes (FlowNodes with type 'WashPlant')
    nodes = db.query(models_flow.FlowNode)\
        .join(models_flow.FlowNetwork)\
        .filter(models_flow.FlowNetwork.site_id == site_id)\
        .filter(models_flow.FlowNode.node_type == "WashPlant")\
        .all()
    
    result = []
    for node in nodes:
        result.append({
            "node_id": node.node_id,
            "name": node.name,
            "node_type": node.node_type,
            "capacity_tonnes_per_hour": node.capacity_tonnes_per_hour,
            "wash_plant_config": node.wash_plant_config.__dict__ if node.wash_plant_config else None
        })
    
    return {"wash_plants": result, "site_id": site_id}


@router.get("/geology/site/{site_id}/blocks")
def get_geology_blocks(site_id: str, db: Session = Depends(get_db)):
    """Get geology blocks for a site."""
    # Get activity areas which represent mining blocks with geology data
    areas = db.query(models_resource.ActivityArea)\
        .filter(models_resource.ActivityArea.site_id == site_id)\
        .all()
    
    blocks = []
    for area in areas:
        blocks.append({
            "block_id": area.area_id,
            "name": area.name,
            "bench_level": area.bench_level,
            "elevation_rl": area.elevation_rl,
            "geometry": area.geometry,
            "slice_states": area.slice_states,
            "priority": area.priority,
            "is_locked": area.is_locked
        })
    
    return {"blocks": blocks, "site_id": site_id, "count": len(blocks)}


@router.get("/settings/site/{site_id}")
def get_site_settings(site_id: str, db: Session = Depends(get_db)):
    """Get settings for a site."""
    site = db.query(models_core.Site).filter(models_core.Site.site_id == site_id).first()
    if not site:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Site not found")
    
    return {
        "site_id": site.site_id,
        "name": site.name,
        "time_zone": site.time_zone,
        "unit_system": site.unit_system,
        "crs_epsg": site.crs_epsg,
        "crs_name": site.crs_name,
        "default_quality_basis_preferences": site.default_quality_basis_preferences
    }


from pydantic import BaseModel
from typing import Optional, Dict, Any

class SiteSettingsUpdate(FiniteBaseModel):
    name: Optional[str] = None
    time_zone: Optional[str] = None
    unit_system: Optional[str] = None
    crs_epsg: Optional[int] = None
    crs_name: Optional[str] = None
    default_quality_basis_preferences: Optional[Dict[str, Any]] = None


@router.put("/settings/site/{site_id}")
def update_site_settings(site_id: str, updates: SiteSettingsUpdate, db: Session = Depends(get_db)):
    """Update settings for a site."""
    from fastapi import HTTPException
    
    site = db.query(models_core.Site).filter(models_core.Site.site_id == site_id).first()
    if not site:
        raise HTTPException(status_code=404, detail="Site not found")
    
    update_data = updates.dict(exclude_unset=True)
    for key, value in update_data.items():
        if value is not None:
            setattr(site, key, value)
    
    db.commit()
    db.refresh(site)
    
    return {
        "message": "Settings updated",
        "site_id": site.site_id,
        "name": site.name
    }


@router.get("/resources/maintenance")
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
    
    # Build maintenance schedule (placeholder - in production this would come from a maintenance table)
    maintenance = []
    for r in resources:
        maintenance.append({
            "resource_id": r.resource_id,
            "resource_name": r.name,
            "resource_type": r.resource_type,
            "next_scheduled_maintenance": None,
            "maintenance_status": "operational",
            "notes": None
        })
    
    return {"maintenance_schedule": maintenance, "count": len(maintenance)}
