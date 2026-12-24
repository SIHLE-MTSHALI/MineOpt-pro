from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from ..database import get_db
from ..domain import models_calendar, models_core
from ..services.security import UserContext, get_current_user, scope_query_to_user_sites
from typing import List, Optional
from datetime import datetime, timedelta
from pydantic import BaseModel, Field

router = APIRouter(prefix="/calendar", tags=["Calendar"])


class CalendarCreateRequest(BaseModel):
    name: str
    site_id: str
    period_type: Optional[str] = "Shift"
    description: Optional[str] = None


class CalendarGenerateRequest(BaseModel):
    site_id: str
    name: str
    start_date: str = Field(..., description="ISO date or datetime string")
    num_periods: int = Field(14, ge=1, le=730)
    granularity: str = Field("Shift", description="Shift | Day | Week | Month")
    shift_hours: float = Field(12.0, gt=0.0, le=24.0)
    shifts_per_day: int = Field(2, ge=1, le=4)
    non_working_dates: List[str] = Field(default_factory=list)


@router.post("/generate", status_code=201)
def generate_calendar(payload: CalendarGenerateRequest, db: Session = Depends(get_db)):
    """Create a calendar and bulk-generate chronological planning periods."""
    site = db.query(models_core.Site).filter(models_core.Site.site_id == payload.site_id).first()
    if not site:
        raise HTTPException(status_code=404, detail="Site not found")

    try:
        base_dt = datetime.fromisoformat(payload.start_date.replace("Z", ""))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid start_date format (expected ISO date)")
    if base_dt.hour == 0 and base_dt.minute == 0 and payload.granularity.lower() == "shift":
        base_dt = base_dt.replace(hour=6, minute=0, second=0, microsecond=0)

    cal = models_calendar.Calendar(
        site_id=payload.site_id,
        name=payload.name.strip(),
        period_granularity_type=payload.granularity,
        default_period_hours=payload.shift_hours
        if payload.granularity.lower() == "shift"
        else (24.0 if payload.granularity.lower() == "day" else 168.0),
    )
    db.add(cal)
    db.flush()

    off_dates = {d[:10] for d in payload.non_working_dates}
    periods = []
    gran = payload.granularity.lower()
    cur = base_dt
    for idx in range(payload.num_periods):
        if gran == "shift":
            dur = payload.shift_hours
            delta = timedelta(hours=dur)
            shift_num = idx % payload.shifts_per_day
            day_num = idx // payload.shifts_per_day + 1
            if payload.shifts_per_day == 2:
                shift_lbl = "Day" if shift_num == 0 else "Night"
            else:
                shift_lbl = f"S{shift_num + 1}"
            p_name = f"D{day_num} {shift_lbl}"
        elif gran == "day":
            dur = 24.0
            delta = timedelta(days=1)
            shift_lbl = "Day"
            p_name = cur.strftime("Day %Y-%m-%d")
        elif gran == "week":
            dur = 168.0
            delta = timedelta(days=7)
            shift_lbl = "Week"
            p_name = f"W{idx + 1:02d} ({cur.strftime('%m/%d')})"
        else:
            dur = 720.0
            delta = timedelta(days=30)
            shift_lbl = "Month"
            p_name = cur.strftime("%Y-%m")

        p_end = cur + delta
        day_str = cur.strftime("%Y-%m-%d")
        periods.append(
            models_calendar.Period(
                calendar_id=cal.calendar_id,
                name=p_name,
                start_datetime=cur,
                end_datetime=p_end,
                duration_hours=dur,
                group_shift=shift_lbl,
                group_day=day_str,
                is_working_period=day_str not in off_dates,
                sequence=idx + 1,
            )
        )
        cur = p_end

    db.add_all(periods)
    db.commit()
    db.refresh(cal)
    return {
        "calendar_id": cal.calendar_id,
        "name": cal.name,
        "granularity": cal.period_granularity_type,
        "periods_created": len(periods),
    }


@router.get("/calendars")
def list_calendars(
    site_id: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """List calendars scoped to authorized sites (optionally filtered by site_id)."""
    query = db.query(models_calendar.Calendar)
    query = scope_query_to_user_sites(
        query, models_calendar.Calendar.site_id, current_user, site_id=site_id, db=db
    )
    return query.all()


@router.post("/calendars")
def create_calendar(payload: CalendarCreateRequest, db: Session = Depends(get_db)):
    """Legacy-compatible calendar create endpoint."""
    site = db.query(models_core.Site).filter(models_core.Site.site_id == payload.site_id).first()
    if not site:
        raise HTTPException(status_code=400, detail="Site not found")

    calendar = models_calendar.Calendar(
        site_id=payload.site_id,
        name=payload.name,
        description=payload.description,
        period_granularity_type=payload.period_type or "Shift"
    )
    db.add(calendar)
    db.commit()
    db.refresh(calendar)
    return calendar

@router.get("/site/{site_id}")
def get_site_calendars(site_id: str, db: Session = Depends(get_db)):
    """Get all calendars associated with a site."""
    return db.query(models_calendar.Calendar).filter(models_calendar.Calendar.site_id == site_id).all()

@router.get("/{calendar_id}/periods")
def get_periods(
    calendar_id: str, 
    start_date: Optional[datetime] = None, 
    end_date: Optional[datetime] = None,
    db: Session = Depends(get_db)
):
    """Get periods for a calendar, optionally filtered by date range."""
    query = db.query(models_calendar.Period).filter(models_calendar.Period.calendar_id == calendar_id)
    
    if start_date:
        query = query.filter(models_calendar.Period.end_datetime >= start_date)
    if end_date:
        query = query.filter(models_calendar.Period.start_datetime <= end_date)
        
    return query.order_by(models_calendar.Period.start_datetime).all()

@router.get("/{calendar_id}/current-period")
def get_current_period(calendar_id: str, db: Session = Depends(get_db)):
    """Get the period that officially contains 'now'."""
    now = datetime.utcnow() # In a real app we'd use site timezone
    period = db.query(models_calendar.Period).filter(
        models_calendar.Period.calendar_id == calendar_id,
        models_calendar.Period.start_datetime <= now,
        models_calendar.Period.end_datetime > now
    ).first()
    return period

