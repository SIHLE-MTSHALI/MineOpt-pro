"""
Settings Router — Site & DB-Backed User Preferences API.

Replaces process-local preference storage with multi-worker safe
persistence on the authenticated `User.preferences` column.
"""

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from ..schemas.base import FiniteBaseModel
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from ..database import get_db
from ..domain import models_core
from ..services.security import UserContext, assert_site_access, get_current_user

router = APIRouter(prefix="/settings", tags=["Settings"])

DEFAULT_PREFS: Dict[str, Any] = {
    "theme": "dark",
    "sidebar_collapsed": False,
    "default_site_id": None,
    "notifications_enabled": True,
    "date_format": "DD/MM/YYYY",
    "number_format": "en-US",
}


class SiteSettingsUpdate(FiniteBaseModel):
    name: Optional[str] = None
    time_zone: Optional[str] = None
    unit_system: Optional[str] = None
    crs_epsg: Optional[int] = None
    crs_name: Optional[str] = None
    default_quality_basis_preferences: Optional[Dict[str, Any]] = None


class UserPreferencesUpdate(FiniteBaseModel):
    theme: Optional[str] = None
    sidebar_collapsed: Optional[bool] = None
    default_site_id: Optional[str] = None
    notifications_enabled: Optional[bool] = None
    date_format: Optional[str] = None
    number_format: Optional[str] = None


@router.get("/site/{site_id}")
def get_site_settings(site_id: str, db: Session = Depends(get_db)):
    """Get settings for a site."""
    site = db.query(models_core.Site).filter(models_core.Site.site_id == site_id).first()
    if not site:
        raise HTTPException(status_code=404, detail="Site not found")

    return {
        "site_id": site.site_id,
        "name": site.name,
        "time_zone": site.time_zone,
        "unit_system": site.unit_system,
        "crs_epsg": site.crs_epsg,
        "crs_name": site.crs_name,
        "crs_wkt": site.crs_wkt,
        "default_quality_basis_preferences": site.default_quality_basis_preferences,
    }


@router.put("/site/{site_id}")
def update_site_settings(
    site_id: str, updates: SiteSettingsUpdate, db: Session = Depends(get_db)
):
    """Update settings for a site."""
    site = db.query(models_core.Site).filter(models_core.Site.site_id == site_id).first()
    if not site:
        raise HTTPException(status_code=404, detail="Site not found")

    for key, value in updates.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(site, key, value)

    db.commit()
    db.refresh(site)

    return {
        "message": "Settings updated successfully",
        "site_id": site.site_id,
        "name": site.name,
    }


@router.get("/preferences")
def get_user_preferences(
    current_user: UserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Get authenticated user's persisted preferences from database."""
    user = (
        db.query(models_core.User)
        .filter(models_core.User.user_id == current_user.user_id)
        .first()
    )
    stored = (user.preferences or {}) if user and isinstance(user.preferences, dict) else {}
    return {**DEFAULT_PREFS, **stored}


@router.put("/preferences")
def update_user_preferences(
    updates: UserPreferencesUpdate,
    current_user: UserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Persist authenticated user's preferences in the database."""
    user = (
        db.query(models_core.User)
        .filter(models_core.User.user_id == current_user.user_id)
        .first()
    )
    if not user:
        raise HTTPException(status_code=404, detail="Authenticated user record not found")

    merged = dict(user.preferences or {}) if isinstance(user.preferences, dict) else {}
    updates_dict = updates.model_dump(exclude_unset=True)
    if updates_dict.get("default_site_id"):
        assert_site_access(db, current_user, updates_dict["default_site_id"])
    for key, value in updates_dict.items():
        if value is not None:
            merged[key] = value
    user.preferences = merged
    flag_modified(user, "preferences")
    db.commit()
    db.refresh(user)

    return {
        "message": "Preferences updated successfully",
        "preferences": {**DEFAULT_PREFS, **(user.preferences or {})},
    }
