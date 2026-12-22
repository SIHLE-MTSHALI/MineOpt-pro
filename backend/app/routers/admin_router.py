"""
Enterprise Admin RBAC, Audit Log Viewer & System Health Router (Phase 8).
"""

import json
from typing import Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..database import engine, get_db
from ..domain.models_borehole import BoreholeCollar, BoreholeInterval
from ..domain.models_core import AuditLog, Role, Site, User
from ..domain.models_reconciliation import ActualProductionRecord
from ..domain.models_scheduling import ScheduleVersion, Task
from ..domain.models_surface import Surface
from ..services.auth_service import AuthService
from ..services.raster_service import get_raster_service
from ..services.security import UserContext, require_role

router = APIRouter(prefix="/admin", tags=["Admin & Governance"])

ROLE_PERMISSIONS = {
    "admin": ["ALL"],
    "planner": ["SITE_READ", "SCHEDULE_EDIT", "FLOW_EDIT", "GEOLOGY_EDIT", "SHIFT_EDIT"],
    "geologist": ["SITE_READ", "GEOLOGY_EDIT"],
    "viewer": ["SITE_READ"],
}


class AdminUserCreate(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=8, max_length=128)
    email: Optional[str] = None
    display_name: Optional[str] = None
    role: str = Field("planner", pattern="^(admin|planner|geologist|viewer)$")


class RoleUpdateRequest(BaseModel):
    role: str = Field(..., pattern="^(admin|planner|geologist|viewer)$")


def _get_or_create_role(db: Session, name: str) -> Role:
    role = db.query(Role).filter(Role.name == name).first()
    if not role:
        role = Role(name=name, permissions=ROLE_PERMISSIONS.get(name, ["SITE_READ"]))
        db.add(role)
        db.flush()
    return role


class SiteAccessGrantRequest(BaseModel):
    site_id: str
    access_level: str = Field("viewer", pattern="^(viewer|planner|geologist|admin)$")


@router.get("/users")
def list_users(
    db: Session = Depends(get_db),
    _admin: UserContext = Depends(require_role("admin")),
):
    users = db.query(User).order_by(User.created_at.desc()).all()
    return [
        {
            "user_id": u.user_id,
            "username": u.username,
            "display_name": u.display_name,
            "email": u.email,
            "is_active": u.is_active,
            "roles": [r.name for r in u.roles],
            "created_at": u.created_at.isoformat() if u.created_at else None,
        }
        for u in users
    ]


@router.post("/users")
def create_admin_user(
    req: AdminUserCreate,
    current_user: UserContext = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    if db.query(User).filter(User.username == req.username).first():
        raise HTTPException(status_code=400, detail="Username already exists")
    role_obj = _get_or_create_role(db, req.role)
    new_user = User(
        user_id=str(uuid.uuid4()),
        username=req.username,
        display_name=req.display_name or req.username,
        email=req.email or None,
        password_hash=AuthService.get_password_hash(req.password),
        is_active=True,
    )
    new_user.roles.append(role_obj)
    db.add(new_user)
    db.add(
        AuditLog(
            log_id=str(uuid.uuid4()),
            action="USER_CREATED",
            resource_type="User",
            resource_id=new_user.user_id,
            username=current_user.username,
            user_id=current_user.user_id,
            details=json.dumps({"created_username": req.username, "role": req.role}),
        )
    )
    db.commit()
    db.refresh(new_user)
    return {
        "user_id": new_user.user_id,
        "username": new_user.username,
        "roles": [r.name for r in new_user.roles],
        "is_active": new_user.is_active,
    }


@router.put("/users/{user_id}/role")
def update_user_role(
    user_id: str,
    req: RoleUpdateRequest,
    current_user: UserContext = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    target = db.query(User).filter(User.user_id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    role_obj = _get_or_create_role(db, req.role)
    prev_roles = [r.name for r in target.roles]
    target.roles = [role_obj]
    db.add(
        AuditLog(
            log_id=str(uuid.uuid4()),
            action="USER_ROLE_UPDATED",
            resource_type="User",
            resource_id=target.user_id,
            username=current_user.username,
            user_id=current_user.user_id,
            details=json.dumps({"target_username": target.username, "from": prev_roles, "to": [req.role]}),
        )
    )
    db.commit()
    return {"user_id": target.user_id, "username": target.username, "roles": [req.role]}


@router.post("/users/{user_id}/sites")
def grant_user_site_access(
    user_id: str,
    req: SiteAccessGrantRequest,
    current_user: UserContext = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    from ..domain.models_core import UserSiteAccess

    target = db.query(User).filter(User.user_id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if not db.query(Site).filter(Site.site_id == req.site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    existing = (
        db.query(UserSiteAccess)
        .filter(UserSiteAccess.user_id == user_id, UserSiteAccess.site_id == req.site_id)
        .first()
    )
    if existing:
        existing.access_level = req.access_level
    else:
        db.add(UserSiteAccess(user_id=user_id, site_id=req.site_id, access_level=req.access_level))
    db.add(
        AuditLog(
            log_id=str(uuid.uuid4()),
            action="USER_SITE_ACCESS_UPDATED",
            resource_type="UserSiteAccess",
            resource_id=f"{user_id}:{req.site_id}",
            site_id=req.site_id,
            username=current_user.username,
            user_id=current_user.user_id,
            details=json.dumps({"target_username": target.username, "access_level": req.access_level}),
        )
    )
    db.commit()
    return {"user_id": user_id, "site_id": req.site_id, "access_level": req.access_level}


@router.get("/audit-logs")
def get_audit_logs(
    action: Optional[str] = Query(default=None),
    limit: int = Query(50, ge=1, le=500),
    db: Session = Depends(get_db),
    _admin: UserContext = Depends(require_role("admin")),
):
    q = db.query(AuditLog).order_by(AuditLog.timestamp.desc())
    if action:
        q = q.filter(AuditLog.action == action)
    rows = q.limit(limit).all()
    return [
        {
            "audit_id": r.log_id,
            "timestamp": r.timestamp.isoformat() if r.timestamp else None,
            "username": r.username,
            "action": r.action,
            "resource_type": r.resource_type,
            "resource_id": r.resource_id,
            "site_id": r.site_id,
            "details": r.details or "",
        }
        for r in rows
    ]


@router.get("/system-health")
def get_system_health(
    db: Session = Depends(get_db),
    _admin: UserContext = Depends(require_role("admin")),
):
    raster_caps = get_raster_service().detect_raster_capabilities()
    return {
        "database_dialect": engine.dialect.name,
        "counts": {
            "sites": db.query(Site).count(),
            "boreholes": db.query(BoreholeCollar).count(),
            "intervals": db.query(BoreholeInterval).count(),
            "surfaces": db.query(Surface).count(),
            "schedule_versions": db.query(ScheduleVersion).count(),
            "tasks": db.query(Task).count(),
            "actual_records": db.query(ActualProductionRecord).count(),
            "users": db.query(User).count(),
        },
        "raster_capabilities": raster_caps,
    }
