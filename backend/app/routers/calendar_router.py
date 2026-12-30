"""Flexible Multi-Granularity Schedule Calendar REST Router (Wave 4 / v2.16.0)."""

from datetime import datetime, timezone as _dt_tz
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from ..schemas.base import FiniteBaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..domain import models_calendar, models_core, models_scheduling
from ..services import calendar_service
from ..services.security import UserContext, get_current_user, scope_query_to_user_sites

router = APIRouter(prefix="/calendar", tags=["Calendar"])


class CalendarCreateRequest(FiniteBaseModel):
    name: str
    site_id: str
    period_type: Optional[str] = "Shift"
    description: Optional[str] = None
    fiscal_year_start_month: int = Field(1, ge=1, le=12)
    week_start_day: int = Field(0, ge=0, le=6)
    timezone: Optional[str] = None
    is_default: bool = False


class CalendarUpdateRequest(FiniteBaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    fiscal_year_start_month: Optional[int] = Field(None, ge=1, le=12)
    week_start_day: Optional[int] = Field(None, ge=0, le=6)
    timezone: Optional[str] = None
    is_default: Optional[bool] = None


class CalendarGenerateRequest(FiniteBaseModel):
    site_id: str
    name: str
    start_date: str = Field(..., description="ISO date or datetime string")
    num_periods: int = Field(14, ge=1, le=1095)
    granularity: str = Field(
        "Shift",
        description="Shift | Day | Week | Fortnight | Month | Quarter | SemiAnnual | Year | Custom | Hybrid",
    )
    shift_hours: float = Field(12.0, gt=0.0, le=24.0)
    shifts_per_day: int = Field(2, ge=1, le=4)
    non_working_dates: List[str] = Field(default_factory=list)
    maintenance_dates: List[str] = Field(default_factory=list)
    working_days_of_week: Optional[List[int]] = None
    fiscal_year_start_month: int = Field(1, ge=1, le=12)
    week_start_day: int = Field(0, ge=0, le=6)
    timezone: Optional[str] = None
    is_default: bool = False
    custom_hours: Optional[float] = Field(None, gt=0.0)
    custom_days: Optional[int] = Field(None, ge=1)
    custom_months: Optional[int] = Field(None, ge=1)
    custom_periods: Optional[List[Dict[str, Any]]] = None
    segments: Optional[List[Dict[str, Any]]] = None
    description: Optional[str] = None


class PeriodCreateRequest(FiniteBaseModel):
    name: str
    start_datetime: str
    end_datetime: str
    is_working_period: bool = True
    is_maintenance_window: bool = False
    notes: Optional[str] = None


class PeriodUpdateRequest(FiniteBaseModel):
    name: Optional[str] = None
    start_datetime: Optional[str] = None
    end_datetime: Optional[str] = None
    is_working_period: Optional[bool] = None
    is_maintenance_window: Optional[bool] = None
    notes: Optional[str] = None


class PeriodSplitRequest(FiniteBaseModel):
    target_granularity: str
    shift_hours: float = Field(12.0, ge=0.5, le=24.0)
    shifts_per_day: int = Field(2, ge=1, le=4)


class PeriodMergeRequest(FiniteBaseModel):
    period_ids: List[str] = Field(..., min_length=2)
    new_name: Optional[str] = None
    allow_heterogeneous: bool = False


@router.post("/generate", status_code=201)
def generate_calendar(payload: CalendarGenerateRequest, db: Session = Depends(get_db)):
    """Create a flexible multi-granularity calendar (Shift/Day/Week/Fortnight/Month/Quarter/Year/Custom/Hybrid)."""
    site = db.query(models_core.Site).filter(models_core.Site.site_id == payload.site_id).first()
    if not site:
        raise HTTPException(status_code=404, detail="Site not found")
    effective_tz = (payload.timezone or "").strip() or (getattr(site, "time_zone", None) or "UTC")
    try:
        return calendar_service.generate_flexible_calendar(
            db=db,
            site_id=payload.site_id,
            name=payload.name,
            start_date=payload.start_date,
            granularity=payload.granularity,
            num_periods=payload.num_periods,
            shift_hours=payload.shift_hours,
            shifts_per_day=payload.shifts_per_day,
            non_working_dates=payload.non_working_dates,
            maintenance_dates=payload.maintenance_dates,
            working_days_of_week=payload.working_days_of_week,
            fiscal_year_start_month=payload.fiscal_year_start_month,
            week_start_day=payload.week_start_day,
            timezone=effective_tz,
            is_default=payload.is_default,
            custom_hours=payload.custom_hours,
            custom_days=payload.custom_days,
            custom_months=payload.custom_months,
            custom_periods=payload.custom_periods,
            segments=payload.segments,
            description=payload.description,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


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
    return query.order_by(
        models_calendar.Calendar.is_default.desc(),
        models_calendar.Calendar.created_at.asc(),
    ).all()


@router.post("/calendars")
def create_calendar(payload: CalendarCreateRequest, db: Session = Depends(get_db)):
    """Create an empty calendar container for custom period authoring."""
    site = db.query(models_core.Site).filter(models_core.Site.site_id == payload.site_id).first()
    if not site:
        raise HTTPException(status_code=400, detail="Site not found")
    if payload.is_default:
        db.query(models_calendar.Calendar).filter(
            models_calendar.Calendar.site_id == payload.site_id
        ).update({"is_default": False}, synchronize_session=False)

    effective_tz = (payload.timezone or "").strip() or (getattr(site, "time_zone", None) or "UTC")
    try:
        tz_name = calendar_service.validate_timezone(effective_tz)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    existing_default = (
        db.query(models_calendar.Calendar)
        .filter(
            models_calendar.Calendar.site_id == payload.site_id,
            models_calendar.Calendar.is_default == True,  # noqa: E712
        )
        .first()
    )
    calendar = models_calendar.Calendar(
        site_id=payload.site_id,
        name=payload.name,
        description=payload.description,
        period_granularity_type=calendar_service.normalize_granularity(payload.period_type or "Shift"),
        fiscal_year_start_month=payload.fiscal_year_start_month,
        week_start_day=payload.week_start_day,
        timezone=tz_name,
        is_default=bool(payload.is_default or existing_default is None),
    )
    db.add(calendar)
    db.commit()
    db.refresh(calendar)
    return calendar


@router.get("/site/{site_id}")
def get_site_calendars(site_id: str, db: Session = Depends(get_db)):
    """Get all calendars associated with a site."""
    return (
        db.query(models_calendar.Calendar)
        .filter(models_calendar.Calendar.site_id == site_id)
        .order_by(
            models_calendar.Calendar.is_default.desc(),
            models_calendar.Calendar.created_at.asc(),
        )
        .all()
    )


@router.get("/site/{site_id}/default")
def get_site_default_calendar(site_id: str, db: Session = Depends(get_db)):
    """Return the active default calendar for a site."""
    cal = calendar_service.get_default_calendar(db, site_id)
    if not cal:
        raise HTTPException(status_code=404, detail="No calendars configured for site")
    return cal


@router.put("/{calendar_id}")
def update_calendar(
    calendar_id: str,
    payload: CalendarUpdateRequest,
    db: Session = Depends(get_db),
):
    """Update calendar metadata or mark it as the site's default calendar."""
    cal = (
        db.query(models_calendar.Calendar)
        .filter(models_calendar.Calendar.calendar_id == calendar_id)
        .first()
    )
    if not cal:
        raise HTTPException(status_code=404, detail="Calendar not found")

    if payload.name is not None:
        cal.name = payload.name.strip()
    if payload.description is not None:
        cal.description = payload.description
    settings_changed = False
    if payload.fiscal_year_start_month is not None and payload.fiscal_year_start_month != cal.fiscal_year_start_month:
        cal.fiscal_year_start_month = payload.fiscal_year_start_month
        settings_changed = True
    if payload.week_start_day is not None and payload.week_start_day != cal.week_start_day:
        cal.week_start_day = payload.week_start_day
        settings_changed = True
    if payload.timezone is not None:
        raw_tz = payload.timezone.strip()
        if not raw_tz:
            raise HTTPException(status_code=400, detail="timezone cannot be blank")
        try:
            new_tz = calendar_service.validate_timezone(raw_tz)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if new_tz != cal.timezone:
            cal.timezone = new_tz
            settings_changed = True
    if settings_changed:
        try:
            calendar_service.recompute_calendar_periods(db, cal)
        except ValueError as exc:
            db.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if payload.is_default is True:
        return calendar_service.set_default_calendar(db, cal.site_id, calendar_id)
    if payload.is_default is False:
        cal.is_default = False

    db.commit()
    db.refresh(cal)
    return cal


@router.delete("/{calendar_id}")
def delete_calendar(calendar_id: str, db: Session = Depends(get_db)):
    """Delete a calendar if none of its periods are referenced by scheduled tasks."""
    cal = (
        db.query(models_calendar.Calendar)
        .filter(models_calendar.Calendar.calendar_id == calendar_id)
        .first()
    )
    if not cal:
        raise HTTPException(status_code=404, detail="Calendar not found")
    period_ids = [
        p.period_id
        for p in db.query(models_calendar.Period.period_id)
        .filter(models_calendar.Period.calendar_id == calendar_id)
        .all()
    ]
    if period_ids:
        try:
            calendar_service.assert_periods_unused(db, period_ids)
        except calendar_service.PeriodInUseError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    try:
        db.query(models_calendar.Period).filter(
            models_calendar.Period.calendar_id == calendar_id
        ).delete(synchronize_session=False)
        db.delete(cal)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Cannot delete calendar because one or more periods are referenced.",
        ) from exc
    return {"deleted": True, "calendar_id": calendar_id}


@router.get("/{calendar_id}/periods")
def get_periods(
    calendar_id: str,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    db: Session = Depends(get_db),
):
    """Get periods for a calendar, optionally filtered by date range (TZ-normalized)."""
    cal = (
        db.query(models_calendar.Calendar)
        .filter(models_calendar.Calendar.calendar_id == calendar_id)
        .first()
    )
    tz_name = cal.timezone if cal else "UTC"
    query = db.query(models_calendar.Period).filter(
        models_calendar.Period.calendar_id == calendar_id
    )
    try:
        if start_date:
            sd_norm = calendar_service.normalize_calendar_datetime(start_date, tz_name)
            query = query.filter(models_calendar.Period.end_datetime > sd_norm)
        if end_date:
            ed_norm = calendar_service.normalize_calendar_datetime(end_date, tz_name)
            query = query.filter(models_calendar.Period.start_datetime < ed_norm)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return query.order_by(models_calendar.Period.start_datetime).all()


@router.post("/{calendar_id}/periods", status_code=201)
def add_period(
    calendar_id: str, payload: PeriodCreateRequest, db: Session = Depends(get_db)
):
    """Add a custom period to an existing calendar."""
    cal = (
        db.query(models_calendar.Calendar)
        .filter(models_calendar.Calendar.calendar_id == calendar_id)
        .first()
    )
    if not cal:
        raise HTTPException(status_code=404, detail="Calendar not found")
    if payload.is_working_period and payload.is_maintenance_window:
        raise HTTPException(
            status_code=422,
            detail="Period cannot simultaneously have is_working_period=True and is_maintenance_window=True",
        )
    from ..services.time_contract import parse_to_local_and_utc

    tz_name = calendar_service.validate_timezone(cal.timezone or "UTC")
    try:
        ps, ps_utc = parse_to_local_and_utc(payload.start_datetime, tz_name, strict_dst=True)
        pe, pe_utc = parse_to_local_and_utc(payload.end_datetime, tz_name, strict_dst=True)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if pe_utc <= ps_utc:
        raise HTTPException(status_code=422, detail="end_datetime must be after start_datetime (UTC instant order)")
    if pe <= ps:
        raise HTTPException(
            status_code=422,
            detail="Sub-hour DST fold-crossing periods where local end_datetime <= start_datetime are not supported by ck_periods_valid_bounds.",
        )
    try:
        dur_h = round((pe_utc - ps_utc).total_seconds() / 3600.0, 4)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if dur_h <= 0:
        raise HTTPException(status_code=422, detail=f"Period has non-positive DST duration ({dur_h}h)")
    try:
        calendar_service.assert_no_overlap(db, calendar_id, ps, pe, start_utc=ps_utc, end_utc=pe_utc)
    except calendar_service.PeriodOverlapError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    grp_year, grp_q = calendar_service.fiscal_year_and_quarter(
        ps, cal.fiscal_year_start_month or 1
    )
    period = models_calendar.Period(
        calendar_id=calendar_id,
        name=payload.name.strip(),
        start_datetime=ps,
        end_datetime=pe,
        start_utc=ps_utc,
        end_utc=pe_utc,
        duration_hours=dur_h,
        working_hours=dur_h if (payload.is_working_period and not payload.is_maintenance_window) else 0.0,
        group_shift="Custom",
        group_day=ps.strftime("%Y-%m-%d"),
        group_week=calendar_service.week_bucket_label(ps, week_start_day=cal.week_start_day or 0),
        group_month=ps.strftime("%Y-%m"),
        group_quarter=grp_q,
        group_year=grp_year,
        period_granularity="Custom",
        is_working_period=payload.is_working_period,
        is_maintenance_window=payload.is_maintenance_window,
        notes=payload.notes,
    )
    db.add(period)
    try:
        db.flush()
        calendar_service._resequence_periods(db, calendar_id)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Period overlaps an existing period in this calendar.",
        ) from exc
    db.refresh(period)
    return period


@router.put("/periods/{period_id}")
def update_period(
    period_id: str, payload: PeriodUpdateRequest, db: Session = Depends(get_db)
):
    """Update period label, bounds, working flag, or maintenance status."""
    period = (
        db.query(models_calendar.Period)
        .filter(models_calendar.Period.period_id == period_id)
        .first()
    )
    if not period:
        raise HTTPException(status_code=404, detail="Period not found")
    cal = (
        db.query(models_calendar.Calendar)
        .filter(models_calendar.Calendar.calendar_id == period.calendar_id)
        .first()
    )
    from ..services.time_contract import parse_to_local_and_utc, period_utc_bounds

    tz_name = calendar_service.validate_timezone(cal.timezone if cal else "UTC")
    if payload.name is not None:
        period.name = payload.name.strip()
    old_start_utc, old_end_utc = period_utc_bounds(period, tz_name)
    try:
        if payload.start_datetime is not None:
            new_start, new_start_utc = parse_to_local_and_utc(payload.start_datetime, tz_name, strict_dst=True)
        else:
            new_start, new_start_utc = period.start_datetime, old_start_utc
        if payload.end_datetime is not None:
            new_end, new_end_utc = parse_to_local_and_utc(payload.end_datetime, tz_name, strict_dst=True)
        else:
            new_end, new_end_utc = period.end_datetime, old_end_utc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if (new_start_utc is not None and new_end_utc is not None and new_end_utc <= new_start_utc) or (
        (new_start_utc is None or new_end_utc is None) and new_end <= new_start
    ):
        raise HTTPException(status_code=422, detail="end_datetime must be after start_datetime (UTC instant order)")
    if new_end <= new_start:
        raise HTTPException(
            status_code=422,
            detail="Sub-hour DST fold-crossing periods where local end_datetime <= start_datetime are not supported by ck_periods_valid_bounds.",
        )
    bounds_changed = (
        new_start != period.start_datetime
        or new_end != period.end_datetime
        or new_start_utc != old_start_utc
        or new_end_utc != old_end_utc
    )
    if bounds_changed:
        try:
            calendar_service.assert_periods_unused(db, [period.period_id])
        except calendar_service.PeriodInUseError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    new_work = payload.is_working_period if payload.is_working_period is not None else bool(period.is_working_period)
    new_maint = payload.is_maintenance_window if payload.is_maintenance_window is not None else bool(period.is_maintenance_window)
    if new_work and new_maint:
        raise HTTPException(
            status_code=422,
            detail="Period cannot simultaneously have is_working_period=True and is_maintenance_window=True",
        )
    try:
        dur_h = (
            round((new_end_utc - new_start_utc).total_seconds() / 3600.0, 4)
            if (new_start_utc is not None and new_end_utc is not None)
            else calendar_service.elapsed_hours(new_start, new_end, tz_name)
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if dur_h <= 0:
        raise HTTPException(status_code=422, detail=f"Period has non-positive DST duration ({dur_h}h)")
    try:
        calendar_service.assert_no_overlap(
            db,
            period.calendar_id,
            new_start,
            new_end,
            exclude_period_id=period.period_id,
            start_utc=new_start_utc,
            end_utc=new_end_utc,
        )
    except calendar_service.PeriodOverlapError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    prev_work = bool(period.is_working_period)
    prev_maint = bool(period.is_maintenance_window)
    period.start_datetime = new_start
    period.end_datetime = new_end
    period.start_utc = new_start_utc
    period.end_utc = new_end_utc
    period.duration_hours = dur_h
    if bounds_changed or new_work != prev_work or new_maint != prev_maint:
        if not new_work or new_maint:
            period.working_hours = 0.0
        elif cal and isinstance(cal.calendar_config, dict) and (
            cal.calendar_config.get("non_working_dates")
            or cal.calendar_config.get("maintenance_dates")
            or len(cal.calendar_config.get("working_days_of_week") or [0, 1, 2, 3, 4, 5, 6]) < 7
        ):
            cfg = cal.calendar_config
            work_dow = {int(d) for d in (cfg.get("working_days_of_week") if cfg.get("working_days_of_week") is not None else [0, 1, 2, 3, 4, 5, 6])}
            off_dates = {str(d)[:10] for d in (cfg.get("non_working_dates") or []) if d}
            maint_dates = {str(d)[:10] for d in (cfg.get("maintenance_dates") or []) if d}
            _cw, _cm, calc_wh = calendar_service._compute_interval_capacity(
                new_start, new_end, period.period_granularity, work_dow, off_dates, maint_dates, tz_name=tz_name
            )
            period.working_hours = min(calc_wh, dur_h)
        else:
            period.working_hours = dur_h
    if cal:
        grp_year, grp_q = calendar_service.fiscal_year_and_quarter(
            new_start, cal.fiscal_year_start_month or 1
        )
        period.group_day = new_start.strftime("%Y-%m-%d")
        period.group_week = calendar_service.week_bucket_label(new_start, week_start_day=cal.week_start_day or 0)
        period.group_month = new_start.strftime("%Y-%m")
        period.group_quarter = grp_q
        period.group_year = grp_year
    period.is_working_period = new_work
    period.is_maintenance_window = new_maint
    if payload.notes is not None:
        period.notes = payload.notes
    calendar_service._resequence_periods(db, period.calendar_id)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Period overlaps an existing period in this calendar.",
        ) from exc
    db.refresh(period)
    return period


@router.delete("/periods/{period_id}")
def delete_period(period_id: str, db: Session = Depends(get_db)):
    """Delete a period if not referenced by tasks, shifts, flows, or targets."""
    period = (
        db.query(models_calendar.Period)
        .filter(models_calendar.Period.period_id == period_id)
        .first()
    )
    if not period:
        raise HTTPException(status_code=404, detail="Period not found")
    try:
        calendar_service.assert_periods_unused(db, [period_id])
    except calendar_service.PeriodInUseError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    cal_id = period.calendar_id
    try:
        db.delete(period)
        db.flush()
        calendar_service._resequence_periods(db, cal_id)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Period is referenced by dependent records and cannot be deleted.",
        ) from exc
    return {"deleted": True, "period_id": period_id}


@router.post("/{calendar_id}/periods/{period_id}/split")
def split_calendar_period(
    calendar_id: str,
    period_id: str,
    payload: PeriodSplitRequest,
    db: Session = Depends(get_db),
):
    """Split a coarse period into finer periods (e.g. Year -> Quarters/Months, Month -> Days)."""
    try:
        return calendar_service.split_period(
            db=db,
            calendar_id=calendar_id,
            period_id=period_id,
            target_granularity=payload.target_granularity,
            shift_hours=payload.shift_hours,
            shifts_per_day=payload.shifts_per_day,
        )
    except calendar_service.PeriodInUseError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Cannot split period because it is referenced by dependent records.",
        ) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{calendar_id}/periods/merge")
def merge_calendar_periods(
    calendar_id: str,
    payload: PeriodMergeRequest,
    db: Session = Depends(get_db),
):
    """Merge 2+ strictly contiguous periods into one coarser period."""
    try:
        return calendar_service.merge_periods(
            db=db,
            calendar_id=calendar_id,
            period_ids=payload.period_ids,
            new_name=payload.new_name,
            allow_heterogeneous=payload.allow_heterogeneous,
        )
    except calendar_service.PeriodInUseError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except calendar_service.HeterogeneousMergeError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Cannot merge periods because one or more are referenced by dependent records.",
        ) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{calendar_id}/current-period")
def get_current_period(calendar_id: str, db: Session = Depends(get_db)):
    """Get the period that officially contains 'now' in the calendar's local timezone."""
    cal = (
        db.query(models_calendar.Calendar)
        .filter(models_calendar.Calendar.calendar_id == calendar_id)
        .first()
    )
    if not cal:
        raise HTTPException(status_code=404, detail="Calendar not found")
    tz = ZoneInfo(calendar_service.validate_timezone(cal.timezone or "UTC"))
    now = datetime.now(_dt_tz.utc).astimezone(tz).replace(tzinfo=None)
    period = (
        db.query(models_calendar.Period)
        .filter(
            models_calendar.Period.calendar_id == calendar_id,
            models_calendar.Period.start_datetime <= now,
            models_calendar.Period.end_datetime > now,
        )
        .first()
    )
    return period
