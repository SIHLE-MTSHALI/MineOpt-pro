"""Flexible Multi-Granularity Schedule Calendar Engine (Wave 4 / v2.16.0).

Supports:
- Shift, Day, Week, Fortnight, Month, Quarter, SemiAnnual, Year, Custom, and Hybrid
  multi-resolution calendars with exact calendar arithmetic (leap years, true 28/29/30/31-day
  months, fiscal year offsets, custom week start day).
- Atomic per-site default calendar management.
- Period CRUD, splitting (e.g. Year -> Quarters/Months, Month -> Days, Day -> Shifts),
  and contiguous merging with automatic re-sequencing and overlap validation.
"""

from __future__ import annotations

import calendar as _pycal
from datetime import datetime, timedelta, timezone as _dt_tz
from typing import Any, Dict, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy.orm import Session

from ..domain import models_calendar


class PeriodInUseError(Exception):
    """Raised when a period/calendar cannot be modified or deleted due to referencing rows."""


class PeriodOverlapError(ValueError):
    """Raised when creating or updating a period overlaps an existing period in the same calendar."""


class HeterogeneousMergeError(ValueError):
    """Raised when merging periods with conflicting working/maintenance flags without explicit opt-in."""


MAX_GENERATED_PERIODS = 1095


def validate_timezone(tz_name: Optional[str]) -> str:
    """Validate IANA timezone identifier (CAL-05)."""
    name = (tz_name or "UTC").strip() or "UTC"
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, KeyError, ValueError) as exc:
        raise ValueError(f"Invalid IANA timezone '{name}'") from exc
    return name


def _is_nonexistent_local_time(dt_naive: datetime, tz: ZoneInfo) -> bool:
    """Return True if a naive wall-clock time falls in a DST spring-forward gap."""
    aware = dt_naive.replace(tzinfo=tz)
    round_trip = aware.astimezone(_dt_tz.utc).astimezone(tz).replace(tzinfo=None)
    return round_trip != dt_naive


def _snap_valid_local_boundary(dt_naive: datetime, tz: ZoneInfo) -> datetime:
    """Snap a nonexistent spring-forward boundary forward to the first valid local instant (FIN-8-03)."""
    if dt_naive.tzinfo is not None or not _is_nonexistent_local_time(dt_naive, tz):
        return dt_naive
    # Step forward in 1-minute increments (DST transitions are typically 30 or 60 min; bound at 180 min)
    for mins in range(1, 181):
        cand = dt_naive + timedelta(minutes=mins)
        if not _is_nonexistent_local_time(cand, tz):
            return cand
    return dt_naive.replace(tzinfo=tz).astimezone(_dt_tz.utc).astimezone(tz).replace(tzinfo=None)


def normalize_calendar_datetime(raw_value: Any, tz_name: Optional[str] = "UTC") -> datetime:
    """Strictly parse and normalize an ISO date/datetime to naive local wall time in ``tz_name``.

    - Accepts ISO strings with ``Z`` or explicit UTC offsets, converting them cleanly into ``tz_name``.
    - Rejects spring-forward nonexistent wall times in ``tz_name`` (CAL-F07 / CAL-F08 / CAL-F12).
    """
    tz = ZoneInfo(validate_timezone(tz_name))
    if isinstance(raw_value, datetime):
        parsed = raw_value
    else:
        txt = str(raw_value or "").strip()
        if not txt:
            raise ValueError("INVALID_DATETIME: empty datetime string")
        if txt.endswith("Z") or txt.endswith("z"):
            txt = txt[:-1] + "+00:00"
        parsed = datetime.fromisoformat(txt)

    if parsed.tzinfo is not None:
        local_dt = parsed.astimezone(tz).replace(tzinfo=None)
    else:
        if _is_nonexistent_local_time(parsed, tz):
            raise ValueError(
                f"NONEXISTENT_DST_LOCAL_TIME: '{parsed.isoformat()}' does not exist in timezone '{tz.key}'"
            )
        local_dt = parsed
    return local_dt


def elapsed_hours(start_dt: datetime, end_dt: datetime, tz_name: Optional[str] = "UTC") -> float:
    """Compute true UTC elapsed hours between wall-clock datetimes in ``tz_name`` (DST-aware, CAL-05)."""
    tz = ZoneInfo(validate_timezone(tz_name))
    if start_dt.tzinfo is None and _is_nonexistent_local_time(start_dt, tz):
        raise ValueError(
            f"NONEXISTENT_DST_LOCAL_TIME: '{start_dt.isoformat()}' does not exist in timezone '{tz.key}'"
        )
    if end_dt.tzinfo is None and _is_nonexistent_local_time(end_dt, tz):
        raise ValueError(
            f"NONEXISTENT_DST_LOCAL_TIME: '{end_dt.isoformat()}' does not exist in timezone '{tz.key}'"
        )
    s_aware = start_dt.replace(tzinfo=tz) if start_dt.tzinfo is None else start_dt
    e_aware = end_dt.replace(tzinfo=tz) if end_dt.tzinfo is None else end_dt
    s_utc = s_aware.astimezone(_dt_tz.utc)
    e_utc = e_aware.astimezone(_dt_tz.utc)
    return round((e_utc - s_utc).total_seconds() / 3600.0, 4)


def _compute_interval_capacity(
    p_start: datetime,
    p_end: datetime,
    gran: Optional[str],
    work_dow: set[int],
    off_dates: set[str],
    maint_dates: set[str],
    tz_name: str = "UTC",
) -> Tuple[bool, bool, float]:
    """Compute (is_working_period, is_maintenance_window, working_hours) over [p_start, p_end) (SIX-16)."""
    last_moment = p_end - timedelta(microseconds=1) if p_end > p_start else p_start
    d_cur = p_start.date()
    d_end = last_moment.date()
    has_maint = False
    has_work = False
    working_hours = 0.0
    steps = 0
    while d_cur <= d_end and steps < 4000:
        ds = d_cur.strftime("%Y-%m-%d")
        day_start = max(p_start, datetime(d_cur.year, d_cur.month, d_cur.day, 0, 0, 0))
        next_day = d_cur + timedelta(days=1)
        day_end = min(p_end, datetime(next_day.year, next_day.month, next_day.day, 0, 0, 0))
        day_maint = ds in maint_dates
        if day_maint:
            has_maint = True
        if not day_maint and ds not in off_dates and d_cur.weekday() in work_dow:
            has_work = True
            if day_end > day_start:
                tz_obj = ZoneInfo(validate_timezone(tz_name))
                ds_s = _snap_valid_local_boundary(day_start, tz_obj)
                de_s = _snap_valid_local_boundary(day_end, tz_obj)
                if de_s > ds_s:
                    try:
                        working_hours += max(0.0, elapsed_hours(ds_s, de_s, tz_name))
                    except ValueError:
                        working_hours += max(0.0, (de_s - ds_s).total_seconds() / 3600.0)
        d_cur = next_day
        steps += 1
    working_hours = round(working_hours, 4)
    try:
        cap_dur = max(0.0, elapsed_hours(p_start, p_end, tz_name))
    except ValueError:
        cap_dur = max(0.0, (p_end - p_start).total_seconds() / 3600.0)
    working_hours = min(working_hours, cap_dur)
    if gran in ("Shift", "Day"):
        if has_maint:
            return False, True, 0.0
        return has_work, False, working_hours
    # Coarse periods: avoid marking working=True AND maintenance=True (which PUT rejects)
    # and never zero a full month/week because of a single maintenance day (SIX-16).
    if working_hours > 0:
        return True, False, working_hours
    return False, has_maint, 0.0


def _compute_interval_flags(
    p_start: datetime,
    p_end: datetime,
    gran: Optional[str],
    work_dow: set[int],
    off_dates: set[str],
    maint_dates: set[str],
) -> Tuple[bool, bool]:
    """Compute (is_working_period, is_maintenance_window) over the full [p_start, p_end) interval."""
    is_work, is_maint, _wh = _compute_interval_capacity(
        p_start, p_end, gran, work_dow, off_dates, maint_dates
    )
    return is_work, is_maint


def recompute_calendar_periods(db: Session, cal: models_calendar.Calendar) -> int:
    """Recompute derived duration_hours and group labels for all periods after calendar setting changes."""
    tz_name = validate_timezone(cal.timezone or "UTC")
    wsd = int(cal.week_start_day or 0)
    fy_start = int(cal.fiscal_year_start_month or 1)
    periods = (
        db.query(models_calendar.Period)
        .filter(models_calendar.Period.calendar_id == cal.calendar_id)
        .order_by(models_calendar.Period.start_datetime.asc())
        .all()
    )
    cfg = dict(cal.calendar_config) if isinstance(cal.calendar_config, dict) else {}
    work_dow = (
        {int(d) for d in cfg["working_days_of_week"]}
        if "working_days_of_week" in cfg and cfg["working_days_of_week"] is not None
        else {0, 1, 2, 3, 4, 5, 6}
    )
    off_dates = {str(d)[:10] for d in (cfg.get("non_working_dates") or []) if d}
    maint_dates = {str(d)[:10] for d in (cfg.get("maintenance_dates") or []) if d}
    tz_obj = ZoneInfo(tz_name)
    for p in periods:
        dur = elapsed_hours(p.start_datetime, p.end_datetime, tz_name)
        if dur <= 0:
            raise ValueError(
                f"INVALID_PERIOD_DURATION: period '{p.name}' has non-positive duration ({dur}h) in '{tz_name}'"
            )
        p.duration_hours = dur
        p.start_utc = p.start_datetime.replace(tzinfo=tz_obj).astimezone(_dt_tz.utc).replace(tzinfo=None)
        p.end_utc = p.end_datetime.replace(tzinfo=tz_obj).astimezone(_dt_tz.utc).replace(tzinfo=None)
        if p.is_working_period and not p.is_maintenance_window:
            _cw, _cm, calc_wh = _compute_interval_capacity(
                p.start_datetime, p.end_datetime, p.period_granularity, work_dow, off_dates, maint_dates, tz_name=tz_name
            )
            p.working_hours = calc_wh if (off_dates or maint_dates or len(work_dow) < 7) else dur
        else:
            p.working_hours = 0.0
        grp_year, grp_q = fiscal_year_and_quarter(p.start_datetime, fy_start)
        p.group_day = p.start_datetime.strftime("%Y-%m-%d")
        p.group_week = week_bucket_label(p.start_datetime, week_start_day=wsd)
        p.group_month = p.start_datetime.strftime("%Y-%m")
        p.group_quarter = grp_q
        p.group_year = grp_year

    cfg["fiscal_year_start_month"] = fy_start
    cfg["week_start_day"] = wsd
    cfg["timezone"] = tz_name
    cal.calendar_config = cfg
    if periods:
        cal.default_period_hours = round(
            sum(p.duration_hours or 0.0 for p in periods) / len(periods), 2
        )
    return len(periods)


def week_bucket_label(dt: datetime, week_start_day: int = 0) -> str:
    """Compute week bucket label honoring ``week_start_day`` (0=Mon..6=Sun, CAL-10)."""
    wsd = int(week_start_day) % 7
    if wsd == 0:
        iso_year, iso_week, _ = dt.isocalendar()
        return f"{iso_year}-W{iso_week:02d}"
    d = dt.date()
    days_since_start = (d.weekday() - wsd) % 7
    wk_start = d - timedelta(days=days_since_start)
    # First week of wk_start.year begins at the first occurrence of wsd in that year.
    jan1 = wk_start.replace(month=1, day=1)
    first_wsd = jan1 + timedelta(days=(wsd - jan1.weekday()) % 7)
    if wk_start < first_wsd:
        prev_jan1 = wk_start.replace(year=wk_start.year - 1, month=1, day=1)
        prev_first_wsd = prev_jan1 + timedelta(days=(wsd - prev_jan1.weekday()) % 7)
        wk_num = ((wk_start - prev_first_wsd).days // 7) + 1
        return f"{wk_start.year - 1}-W{wk_num:02d}"
    wk_num = ((wk_start - first_wsd).days // 7) + 1
    return f"{wk_start.year}-W{wk_num:02d}"


def assert_periods_unused(db: Session, period_ids: Sequence[str]) -> None:
    """Dynamically preflight ALL ForeignKey references to ``periods`` before split/merge/delete (CAL-02)."""
    from sqlalchemy import func, select
    from ..database import Base

    ids = [pid for pid in set(period_ids) if pid]
    if not ids:
        return
    refs: List[str] = []
    for name, tbl in sorted(Base.metadata.tables.items()):
        if name == "periods":
            continue
        for col in tbl.columns:
            if any(fk.column.table.name == "periods" for fk in col.foreign_keys):
                cnt = db.execute(
                    select(func.count()).select_from(tbl).where(col.in_(ids))
                ).scalar_one()
                if cnt and int(cnt) > 0:
                    refs.append(f"{name}.{col.name} ({cnt})")
    if refs:
        raise PeriodInUseError(
            f"Period(s) cannot be modified or deleted while referenced by: {', '.join(refs)}."
        )


def assert_no_overlap(
    db: Session,
    calendar_id: str,
    start_dt: datetime,
    end_dt: datetime,
    exclude_period_id: Optional[str] = None,
    start_utc: Optional[datetime] = None,
    end_utc: Optional[datetime] = None,
) -> None:
    """Enforce strict non-overlapping [start, end) intervals within a calendar (UTC-aware, CAL-06 / FIN-8-01)."""
    from sqlalchemy import and_, or_

    if start_utc is not None and end_utc is not None:
        overlap_expr = or_(
            and_(
                models_calendar.Period.start_utc.isnot(None),
                models_calendar.Period.end_utc.isnot(None),
                models_calendar.Period.start_utc < end_utc,
                models_calendar.Period.end_utc > start_utc,
            ),
            and_(
                or_(
                    models_calendar.Period.start_utc.is_(None),
                    models_calendar.Period.end_utc.is_(None),
                ),
                models_calendar.Period.start_datetime < end_dt,
                models_calendar.Period.end_datetime > start_dt,
            ),
        )
    else:
        overlap_expr = and_(
            models_calendar.Period.start_datetime < end_dt,
            models_calendar.Period.end_datetime > start_dt,
        )
    q = db.query(models_calendar.Period).filter(
        models_calendar.Period.calendar_id == calendar_id,
        overlap_expr,
    )
    if exclude_period_id:
        q = q.filter(models_calendar.Period.period_id != exclude_period_id)
    clash = q.first()
    if clash is not None:
        raise PeriodOverlapError(
            f"Period [{start_dt.isoformat()}, {end_dt.isoformat()}) overlaps existing period "
            f"'{clash.name}' [{clash.start_datetime.isoformat()}, {clash.end_datetime.isoformat()})."
        )

SUPPORTED_GRANULARITIES = {
    "shift": "Shift",
    "day": "Day",
    "week": "Week",
    "fortnight": "Fortnight",
    "month": "Month",
    "quarter": "Quarter",
    "semiannual": "SemiAnnual",
    "year": "Year",
    "custom": "Custom",
    "hybrid": "Hybrid",
}


def normalize_granularity(value: str) -> str:
    key = (value or "").strip().lower().replace("-", "").replace("_", "").replace(" ", "")
    aliases = {
        "daily": "day",
        "weekly": "week",
        "biweekly": "fortnight",
        "fortnightly": "fortnight",
        "monthly": "month",
        "quarterly": "quarter",
        "semiannually": "semiannual",
        "halfyear": "semiannual",
        "yearly": "year",
        "annual": "year",
        "annually": "year",
    }
    key = aliases.get(key, key)
    if key not in SUPPORTED_GRANULARITIES:
        raise ValueError(
            f"Unsupported granularity '{value}'. Supported: {sorted(SUPPORTED_GRANULARITIES.values())}"
        )
    return SUPPORTED_GRANULARITIES[key]


def add_calendar_months(dt: datetime, months: int) -> datetime:
    """Advance ``dt`` by exact calendar months (clamping day to end of target month)."""
    total_months = (dt.year * 12 + (dt.month - 1)) + int(months)
    year = total_months // 12
    month = (total_months % 12) + 1
    last_day = _pycal.monthrange(year, month)[1]
    return dt.replace(year=year, month=month, day=min(dt.day, last_day))


def fiscal_year_and_quarter(dt: datetime, fiscal_year_start_month: int = 1) -> Tuple[str, str]:
    """Return ``(group_year, group_quarter)`` honoring fiscal year start month (1..12)."""
    fy_start = max(1, min(12, int(fiscal_year_start_month)))
    if fy_start == 1:
        q = ((dt.month - 1) // 3) + 1
        return f"{dt.year}", f"{dt.year}-Q{q}"
    month_offset = (dt.month - fy_start) % 12
    fy = dt.year + 1 if dt.month >= fy_start else dt.year
    q = (month_offset // 3) + 1
    return f"FY{fy}", f"FY{fy}-Q{q}"


def _period_labels(
    cur: datetime,
    gran: str,
    idx: int,
    shifts_per_day: int,
    fiscal_year_start_month: int,
    prefix: str = "",
    week_start_day: int = 0,
) -> Tuple[str, str, Dict[str, Optional[str]]]:
    """Compute ``(period_name, shift_label, grouping_dict)`` for a generated period."""
    grp_year, grp_q = fiscal_year_and_quarter(cur, fiscal_year_start_month)
    day_str = cur.strftime("%Y-%m-%d")
    week_str = week_bucket_label(cur, week_start_day=week_start_day)
    month_str = cur.strftime("%Y-%m")

    if gran == "Shift":
        shift_num = idx % max(1, shifts_per_day)
        day_num = idx // max(1, shifts_per_day) + 1
        if shifts_per_day == 2:
            shift_lbl = "Day" if shift_num == 0 else "Night"
        elif shifts_per_day == 3:
            shift_lbl = ("Day", "Afternoon", "Night")[shift_num]
        else:
            shift_lbl = f"S{shift_num + 1}"
        p_name = f"{prefix}D{day_num} {shift_lbl}"
    elif gran == "Day":
        shift_lbl = "Day"
        p_name = f"{prefix}{day_str}"
    elif gran == "Week":
        shift_lbl = "Week"
        p_name = f"{prefix}{week_str} ({cur.strftime('%m/%d')})"
    elif gran == "Fortnight":
        shift_lbl = "Fortnight"
        p_name = f"{prefix}FN{idx + 1:02d} ({day_str})"
    elif gran == "Month":
        shift_lbl = "Month"
        p_name = f"{prefix}{cur.strftime('%b %Y')}"
    elif gran == "Quarter":
        shift_lbl = "Quarter"
        p_name = f"{prefix}{grp_q}"
    elif gran == "SemiAnnual":
        shift_lbl = "SemiAnnual"
        half = "H1" if grp_q.endswith(("Q1", "Q2")) else "H2"
        p_name = f"{prefix}{grp_year}-{half}"
    elif gran == "Year":
        shift_lbl = "Year"
        p_name = f"{prefix}{grp_year}"
    else:
        shift_lbl = "Custom"
        p_name = f"{prefix}P{idx + 1:02d} ({day_str})"

    return p_name, shift_lbl, {
        "group_shift": shift_lbl,
        "group_day": day_str,
        "group_week": week_str,
        "group_month": month_str,
        "group_quarter": grp_q,
        "group_year": grp_year,
        "period_granularity": gran,
    }


def _advance_from_origin(
    origin: datetime,
    gran: str,
    step_index: int,
    shift_hours: float = 12.0,
    custom_hours: Optional[float] = None,
    custom_days: Optional[int] = None,
    custom_months: Optional[int] = None,
) -> datetime:
    """Compute exact boundary ``step_index`` from an IMMUTABLE ``origin`` (prevents anchor drift, CAL-01)."""
    k = int(step_index)
    if gran == "Shift":
        return origin + timedelta(hours=float(shift_hours) * k)
    if gran == "Day":
        return origin + timedelta(days=k)
    if gran == "Week":
        return origin + timedelta(days=7 * k)
    if gran == "Fortnight":
        return origin + timedelta(days=14 * k)
    if gran == "Month":
        return add_calendar_months(origin, k)
    if gran == "Quarter":
        return add_calendar_months(origin, 3 * k)
    if gran == "SemiAnnual":
        return add_calendar_months(origin, 6 * k)
    if gran == "Year":
        return add_calendar_months(origin, 12 * k)
    if gran == "Custom":
        if custom_months and int(custom_months) > 0:
            return add_calendar_months(origin, int(custom_months) * k)
        if custom_days and int(custom_days) > 0:
            return origin + timedelta(days=int(custom_days) * k)
        if custom_hours and float(custom_hours) > 0:
            return origin + timedelta(hours=float(custom_hours) * k)
        raise ValueError("Custom granularity requires custom_hours, custom_days, custom_months, or custom_periods.")
    raise ValueError(f"Unsupported single-period granularity: {gran}")


def _next_period_end(
    cur: datetime,
    gran: str,
    shift_hours: float = 12.0,
    custom_hours: Optional[float] = None,
    custom_days: Optional[int] = None,
    custom_months: Optional[int] = None,
) -> datetime:
    """Compute exact end datetime for one period of granularity ``gran``."""
    return _advance_from_origin(
        cur,
        gran,
        1,
        shift_hours=shift_hours,
        custom_hours=custom_hours,
        custom_days=custom_days,
        custom_months=custom_months,
    )


def _resequence_periods(db: Session, calendar_id: str) -> List[models_calendar.Period]:
    rows = (
        db.query(models_calendar.Period)
        .filter(models_calendar.Period.calendar_id == calendar_id)
        .order_by(models_calendar.Period.start_datetime.asc(), models_calendar.Period.end_datetime.asc())
        .all()
    )
    for idx, p in enumerate(rows, start=1):
        p.sequence = idx
    return rows


def get_default_calendar(db: Session, site_id: str) -> Optional[models_calendar.Calendar]:
    """Return site's default calendar (falling back to oldest site calendar)."""
    cal = (
        db.query(models_calendar.Calendar)
        .filter(
            models_calendar.Calendar.site_id == site_id,
            models_calendar.Calendar.is_default == True,  # noqa: E712
        )
        .first()
    )
    if cal is not None:
        return cal
    return (
        db.query(models_calendar.Calendar)
        .filter(models_calendar.Calendar.site_id == site_id)
        .order_by(models_calendar.Calendar.created_at.asc())
        .first()
    )


def set_default_calendar(
    db: Session, site_id: str, calendar_id: str
) -> models_calendar.Calendar:
    """Atomically mark one calendar as the default for ``site_id``."""
    target = (
        db.query(models_calendar.Calendar)
        .filter(
            models_calendar.Calendar.calendar_id == calendar_id,
            models_calendar.Calendar.site_id == site_id,
        )
        .first()
    )
    if not target:
        raise ValueError("Calendar not found for site")
    db.query(models_calendar.Calendar).filter(
        models_calendar.Calendar.site_id == site_id
    ).update({"is_default": False}, synchronize_session=False)
    target.is_default = True
    db.commit()
    db.refresh(target)
    return target


def generate_flexible_calendar(
    db: Session,
    site_id: str,
    name: str,
    start_date: str,
    granularity: str = "Shift",
    num_periods: int = 14,
    shift_hours: float = 12.0,
    shifts_per_day: int = 2,
    non_working_dates: Optional[Sequence[str]] = None,
    maintenance_dates: Optional[Sequence[str]] = None,
    working_days_of_week: Optional[Sequence[int]] = None,
    fiscal_year_start_month: int = 1,
    week_start_day: int = 0,
    timezone: str = "UTC",
    is_default: bool = False,
    custom_hours: Optional[float] = None,
    custom_days: Optional[int] = None,
    custom_months: Optional[int] = None,
    custom_periods: Optional[List[Dict[str, Any]]] = None,
    segments: Optional[List[Dict[str, Any]]] = None,
    description: Optional[str] = None,
) -> Dict[str, Any]:
    """Create a flexible single-granularity, custom, or hybrid multi-resolution calendar."""
    gran = normalize_granularity(granularity)
    if not (1 <= int(fiscal_year_start_month) <= 12):
        raise ValueError("fiscal_year_start_month must be between 1 and 12")
    if not (0 <= int(week_start_day) <= 6):
        raise ValueError("week_start_day must be between 0 (Mon) and 6 (Sun)")
    tz_name = validate_timezone(timezone)

    is_date_only_start = len(str(start_date or "").strip()) == 10
    try:
        base_dt = normalize_calendar_datetime(start_date, tz_name)
    except ValueError as exc:
        if "NONEXISTENT_DST_LOCAL_TIME" in str(exc) and is_date_only_start:
            raw_d = datetime.fromisoformat(str(start_date).strip())
            base_dt = _snap_valid_local_boundary(raw_d, ZoneInfo(tz_name))
        else:
            raise

    if gran == "Shift" and (
        (base_dt.hour == 0 and base_dt.minute == 0)
        or is_date_only_start
    ):
        base_dt = _snap_valid_local_boundary(
            base_dt.replace(hour=6, minute=0, second=0, microsecond=0),
            ZoneInfo(tz_name),
        )

    off_dates = {d[:10] for d in (non_working_dates or []) if d}
    maint_dates = {d[:10] for d in (maintenance_dates or []) if d}
    work_dow = {int(d) for d in working_days_of_week} if working_days_of_week is not None else {0, 1, 2, 3, 4, 5, 6}

    if is_default:
        db.query(models_calendar.Calendar).filter(
            models_calendar.Calendar.site_id == site_id
        ).update({"is_default": False}, synchronize_session=False)

    # First calendar created for a site becomes default automatically if none exists.
    existing_default = (
        db.query(models_calendar.Calendar)
        .filter(
            models_calendar.Calendar.site_id == site_id,
            models_calendar.Calendar.is_default == True,  # noqa: E712
        )
        .first()
    )
    eff_default = bool(is_default or existing_default is None)

    cal_config = {
        "granularity": gran,
        "start_date": base_dt.isoformat(),
        "fiscal_year_start_month": int(fiscal_year_start_month),
        "week_start_day": int(week_start_day),
        "working_days_of_week": sorted(work_dow),
        "non_working_dates": sorted(off_dates),
        "maintenance_dates": sorted(maint_dates),
        "segments": segments or None,
    }

    default_hrs_map = {
        "Shift": float(shift_hours),
        "Day": 24.0,
        "Week": 168.0,
        "Fortnight": 336.0,
        "Month": 720.0,
        "Quarter": 2160.0,
        "SemiAnnual": 4380.0,
        "Year": 8760.0,
    }
    cal = models_calendar.Calendar(
        site_id=site_id,
        name=name.strip(),
        description=description,
        period_granularity_type=gran,
        default_period_hours=default_hrs_map.get(gran, float(custom_hours or (custom_days or 1) * 24.0)),
        is_default=eff_default,
        fiscal_year_start_month=int(fiscal_year_start_month),
        week_start_day=int(week_start_day),
        timezone=tz_name,
        calendar_config=cal_config,
    )
    db.add(cal)
    db.flush()

    periods: List[models_calendar.Period] = []
    cur = base_dt
    seq = 1

    def _append_period(
        p_start: datetime,
        p_end: datetime,
        p_name: str,
        grps: Dict[str, Optional[str]],
        working_override: Optional[bool] = None,
        maint_override: Optional[bool] = None,
    ) -> None:
        nonlocal seq
        tz_obj = ZoneInfo(tz_name)
        p_start = _snap_valid_local_boundary(p_start, tz_obj)
        p_end = _snap_valid_local_boundary(p_end, tz_obj)
        if p_end <= p_start:
            raise ValueError(f"Period '{p_name}' end_datetime must be after start_datetime")
        dur_h = elapsed_hours(p_start, p_end, tz_name)
        if dur_h <= 0:
            raise ValueError(f"Period '{p_name}' has non-positive DST duration ({dur_h}h)")
        calc_work, calc_maint, calc_work_hrs = _compute_interval_capacity(
            p_start, p_end, grps.get("period_granularity"), work_dow, off_dates, maint_dates, tz_name=tz_name
        )
        is_maint = bool(maint_override) if maint_override is not None else calc_maint
        if working_override is not None:
            is_work = bool(working_override)
            if is_work and is_maint:
                raise ValueError(
                    f"Period '{p_name}' cannot simultaneously have is_working_period=True and is_maintenance_window=True"
                )
        else:
            is_work = calc_work
        eff_work_hrs = calc_work_hrs if (working_override is None and maint_override is None) else (dur_h if is_work else 0.0)
        eff_work_hrs = min(eff_work_hrs, dur_h)
        s_utc = p_start.replace(tzinfo=tz_obj).astimezone(_dt_tz.utc).replace(tzinfo=None)
        e_utc = p_end.replace(tzinfo=tz_obj).astimezone(_dt_tz.utc).replace(tzinfo=None)

        periods.append(
            models_calendar.Period(
                calendar_id=cal.calendar_id,
                name=p_name,
                start_datetime=p_start,
                end_datetime=p_end,
                start_utc=s_utc,
                end_utc=e_utc,
                duration_hours=dur_h,
                working_hours=eff_work_hrs,
                group_shift=grps.get("group_shift"),
                group_day=grps.get("group_day"),
                group_week=grps.get("group_week"),
                group_month=grps.get("group_month"),
                group_quarter=grps.get("group_quarter"),
                group_year=grps.get("group_year"),
                period_granularity=grps.get("period_granularity"),
                is_working_period=is_work,
                is_maintenance_window=is_maint,
                sequence=seq,
            )
        )
        seq += 1

    if gran == "Custom" and custom_periods is not None:
        if not custom_periods:
            raise ValueError("Custom calendar with 'custom_periods' requires at least one period.")
        if len(custom_periods) > MAX_GENERATED_PERIODS:
            raise ValueError(f"Cannot generate more than {MAX_GENERATED_PERIODS} custom periods.")
        parsed_custom: List[Tuple[datetime, datetime, Dict[str, Any]]] = []
        for idx, cp in enumerate(custom_periods):
            if "start_datetime" not in cp or "end_datetime" not in cp:
                raise ValueError(f"Custom period #{idx + 1} missing start_datetime or end_datetime.")
            ps = normalize_calendar_datetime(cp["start_datetime"], tz_name)
            pe = normalize_calendar_datetime(cp["end_datetime"], tz_name)
            parsed_custom.append((ps, pe, cp))
        parsed_custom.sort(key=lambda item: item[0])
        prev_end: Optional[datetime] = None
        for idx, (ps, pe, cp) in enumerate(parsed_custom):
            if prev_end is not None and ps < prev_end:
                raise ValueError(f"Custom period #{idx + 1} overlaps the previous period.")
            p_name, _lbl, grps = _period_labels(
                ps, "Custom", idx, 1, fiscal_year_start_month, week_start_day=week_start_day
            )
            _append_period(
                ps,
                pe,
                str(cp.get("name") or p_name).strip(),
                grps,
                working_override=cp.get("is_working_period"),
                maint_override=cp.get("is_maintenance_window"),
            )
            prev_end = pe
    elif gran == "Hybrid":
        if not segments:
            raise ValueError("Hybrid granularity requires at least one segment in 'segments'.")
        total_hybrid = 0
        for seg_idx, seg in enumerate(segments):
            s_gran = normalize_granularity(str(seg.get("granularity", "Month")))
            if s_gran == "Hybrid":
                raise ValueError("Nested Hybrid segments are not permitted.")
            s_count = int(seg.get("num_periods", 1))
            if s_count < 1:
                raise ValueError(f"Hybrid segment #{seg_idx + 1} num_periods must be >= 1.")
            total_hybrid += s_count
            if total_hybrid > MAX_GENERATED_PERIODS:
                raise ValueError(f"Hybrid segments exceed maximum of {MAX_GENERATED_PERIODS} periods.")
            s_hrs = float(seg.get("shift_hours", shift_hours))
            s_spd = int(seg.get("shifts_per_day", shifts_per_day))
            s_ch = seg.get("custom_hours")
            s_cd = seg.get("custom_days")
            s_cm = seg.get("custom_months")
            prefix = str(seg.get("label_prefix") or "")
            seg_origin = cur
            for i in range(s_count):
                p_start = _advance_from_origin(seg_origin, s_gran, i, s_hrs, s_ch, s_cd, s_cm)
                p_end = _advance_from_origin(seg_origin, s_gran, i + 1, s_hrs, s_ch, s_cd, s_cm)
                p_name, _lbl, grps = _period_labels(
                    p_start, s_gran, i, s_spd, fiscal_year_start_month,
                    prefix=prefix, week_start_day=week_start_day,
                )
                _append_period(p_start, p_end, p_name, grps)
                cur = p_end
    else:
        for idx in range(int(num_periods)):
            p_start = _advance_from_origin(base_dt, gran, idx, shift_hours, custom_hours, custom_days, custom_months)
            p_end = _advance_from_origin(base_dt, gran, idx + 1, shift_hours, custom_hours, custom_days, custom_months)
            p_name, _lbl, grps = _period_labels(
                p_start, gran, idx, shifts_per_day, fiscal_year_start_month,
                week_start_day=week_start_day,
            )
            _append_period(p_start, p_end, p_name, grps)
            cur = p_end

    if periods:
        cal.default_period_hours = round(
            sum(p.duration_hours or 0.0 for p in periods) / len(periods), 2
        )

    db.add_all(periods)
    db.commit()
    db.refresh(cal)
    return {
        "calendar_id": cal.calendar_id,
        "name": cal.name,
        "granularity": cal.period_granularity_type,
        "is_default": cal.is_default,
        "fiscal_year_start_month": cal.fiscal_year_start_month,
        "week_start_day": cal.week_start_day,
        "timezone": cal.timezone,
        "periods_created": len(periods),
        "total_duration_hours": round(sum(p.duration_hours or 0.0 for p in periods), 2),
    }


def split_period(
    db: Session,
    calendar_id: str,
    period_id: str,
    target_granularity: str,
    shift_hours: float = 12.0,
    shifts_per_day: int = 2,
) -> List[models_calendar.Period]:
    """Split one period into finer non-overlapping buckets covering the exact same [start, end)."""
    cal = (
        db.query(models_calendar.Calendar)
        .filter(models_calendar.Calendar.calendar_id == calendar_id)
        .first()
    )
    if not cal:
        raise ValueError("Calendar not found")
    target = (
        db.query(models_calendar.Period)
        .filter(
            models_calendar.Period.period_id == period_id,
            models_calendar.Period.calendar_id == calendar_id,
        )
        .first()
    )
    if not target:
        raise ValueError("Period not found")

    sub_gran = normalize_granularity(target_granularity)
    if sub_gran in ("Hybrid", "Custom"):
        raise ValueError(f"Cannot split period into '{sub_gran}'.")
    if sub_gran == "Shift" and float(shift_hours) < 0.5:
        raise ValueError("shift_hours must be >= 0.5 when splitting into Shift periods.")

    # CAL-02: Preflight ALL referencing tables before deleting target period.
    assert_periods_unused(db, [target.period_id])

    tz_name = validate_timezone(cal.timezone or "UTC")
    wsd = int(cal.week_start_day or 0)
    cfg = cal.calendar_config if isinstance(cal.calendar_config, dict) else {}
    work_dow = (
        {int(d) for d in cfg["working_days_of_week"]}
        if "working_days_of_week" in cfg and cfg["working_days_of_week"] is not None
        else {0, 1, 2, 3, 4, 5, 6}
    )
    off_dates = {str(d)[:10] for d in (cfg.get("non_working_dates") or []) if d}
    maint_dates = {str(d)[:10] for d in (cfg.get("maintenance_dates") or []) if d}

    # CAL-01: Advance strictly from immutable origin = target.start_datetime.
    origin = target.start_datetime
    end = target.end_datetime
    cur = origin
    new_periods: List[models_calendar.Period] = []
    idx = 0
    tz_obj = ZoneInfo(tz_name)
    while cur < end:
        if len(new_periods) >= MAX_GENERATED_PERIODS:
            raise ValueError(f"Split would exceed maximum of {MAX_GENERATED_PERIODS} child periods.")
        candidate_next = _snap_valid_local_boundary(
            _advance_from_origin(origin, sub_gran, idx + 1, shift_hours=shift_hours),
            tz_obj,
        )
        nxt = min(end, candidate_next)
        if nxt <= cur:
            break
        p_name, _lbl, grps = _period_labels(
            cur, sub_gran, idx, shifts_per_day, cal.fiscal_year_start_month or 1,
            week_start_day=wsd,
        )
        # CAL-F04 / SIX-16: Always recompute child working/maintenance flags and working_hours
        # independently across child interval rather than inheriting a coarse parent's flag.
        child_work, child_maint, child_work_hrs = _compute_interval_capacity(
            cur, nxt, sub_gran, work_dow, off_dates, maint_dates, tz_name=tz_name
        )
        c_dur = elapsed_hours(cur, nxt, tz_name)
        s_utc = cur.replace(tzinfo=tz_obj).astimezone(_dt_tz.utc).replace(tzinfo=None)
        e_utc = nxt.replace(tzinfo=tz_obj).astimezone(_dt_tz.utc).replace(tzinfo=None)

        new_periods.append(
            models_calendar.Period(
                calendar_id=calendar_id,
                name=p_name,
                start_datetime=cur,
                end_datetime=nxt,
                start_utc=s_utc,
                end_utc=e_utc,
                duration_hours=c_dur,
                working_hours=min(child_work_hrs, c_dur),
                group_shift=grps["group_shift"],
                group_day=grps["group_day"],
                group_week=grps["group_week"],
                group_month=grps["group_month"],
                group_quarter=grps["group_quarter"],
                group_year=grps["group_year"],
                period_granularity=grps["period_granularity"],
                is_working_period=child_work,
                is_maintenance_window=child_maint,
            )
        )
        cur = nxt
        idx += 1

    if len(new_periods) < 2:
        raise ValueError(
            f"Target granularity '{sub_gran}' is not finer than period '{target.name}'."
        )

    db.delete(target)
    db.flush()
    db.add_all(new_periods)
    db.flush()
    _resequence_periods(db, calendar_id)
    db.commit()
    for p in new_periods:
        db.refresh(p)
    return new_periods


def merge_periods(
    db: Session,
    calendar_id: str,
    period_ids: Sequence[str],
    new_name: Optional[str] = None,
    allow_heterogeneous: bool = False,
) -> models_calendar.Period:
    """Merge 2+ strictly contiguous periods into a single coarser period and re-sequence."""
    unique_ids = list(dict.fromkeys(period_ids))
    if len(unique_ids) < 2:
        raise ValueError("Select at least 2 distinct contiguous periods to merge.")
    rows = (
        db.query(models_calendar.Period)
        .filter(
            models_calendar.Period.calendar_id == calendar_id,
            models_calendar.Period.period_id.in_(unique_ids),
        )
        .order_by(models_calendar.Period.start_datetime.asc())
        .all()
    )
    if len(rows) != len(unique_ids):
        raise ValueError("One or more period IDs not found in calendar.")

    # CAL-02: Preflight ALL referencing tables before deleting merged periods.
    assert_periods_unused(db, [r.period_id for r in rows])

    # CAL-04: Enforce EXACT contiguity (0s gap/overlap tolerance).
    for i in range(len(rows) - 1):
        if rows[i + 1].start_datetime != rows[i].end_datetime:
            diff = (rows[i + 1].start_datetime - rows[i].end_datetime).total_seconds()
            kind = "gap" if diff > 0 else "overlap"
            raise ValueError(
                f"Periods to merge must be strictly contiguous with no gaps or overlaps "
                f"(detected {abs(diff):.3f}s {kind} between '{rows[i].name}' and '{rows[i + 1].name}')."
            )

    # CAL-F05: Reject heterogeneous merges unconditionally (even with allow_heterogeneous=True)
    # because merging collapses distinct interval semantics.
    work_flags = {bool(r.is_working_period) for r in rows}
    maint_flags = {bool(r.is_maintenance_window) for r in rows}
    is_hetero = len(work_flags) > 1 or len(maint_flags) > 1
    if is_hetero:
        raise HeterogeneousMergeError(
            "HETEROGENEOUS_MERGE_FORBIDDEN: Cannot merge periods with differing is_working_period or "
            "is_maintenance_window flags because merging collapses interval semantics."
        )

    m_start = rows[0].start_datetime
    m_end = rows[-1].end_datetime
    cal = (
        db.query(models_calendar.Calendar)
        .filter(models_calendar.Calendar.calendar_id == calendar_id)
        .first()
    )
    tz_name = validate_timezone(cal.timezone if cal else "UTC")
    wsd = int(cal.week_start_day or 0) if cal else 0
    fy_start = cal.fiscal_year_start_month if cal else 1
    grp_year, grp_q = fiscal_year_and_quarter(m_start, fy_start)
    merged_dur = elapsed_hours(m_start, m_end, tz_name)
    union_dur = round(sum(elapsed_hours(r.start_datetime, r.end_datetime, tz_name) for r in rows), 4)
    if abs(merged_dur - union_dur) > 1e-3:
        raise ValueError(
            f"Merged duration ({merged_dur}h) does not equal union of component durations ({union_dur}h)."
        )
    merged_work_hrs = round(sum(float(r.effective_working_hours) for r in rows), 4)
    if is_hetero:
        merged_is_work = merged_work_hrs > 0
        merged_is_maint = (not merged_is_work) and any(bool(r.is_maintenance_window) for r in rows)
    else:
        merged_is_work = bool(rows[0].is_working_period)
        merged_is_maint = bool(rows[0].is_maintenance_window)

    m_tz = ZoneInfo(tz_name)
    m_start_utc = m_start.replace(tzinfo=m_tz).astimezone(_dt_tz.utc).replace(tzinfo=None)
    m_end_utc = m_end.replace(tzinfo=m_tz).astimezone(_dt_tz.utc).replace(tzinfo=None)
    merged = models_calendar.Period(
        calendar_id=calendar_id,
        name=(new_name or f"{rows[0].name} → {rows[-1].name}").strip(),
        start_datetime=m_start,
        end_datetime=m_end,
        start_utc=m_start_utc,
        end_utc=m_end_utc,
        duration_hours=merged_dur,
        working_hours=min(merged_work_hrs, merged_dur),
        group_shift="Merged",
        group_day=m_start.strftime("%Y-%m-%d"),
        group_week=week_bucket_label(m_start, week_start_day=wsd),
        group_month=m_start.strftime("%Y-%m"),
        group_quarter=grp_q,
        group_year=grp_year,
        period_granularity="Custom",
        is_working_period=merged_is_work,
        is_maintenance_window=merged_is_maint,
    )
    for r in rows:
        db.delete(r)
    db.flush()
    db.add(merged)
    db.flush()
    _resequence_periods(db, calendar_id)
    db.commit()
    db.refresh(merged)
    return merged


def generate_standard_roster(db: Session, site_id: str, start_date: datetime, days: int = 14):
    """Legacy wrapper delegating to ``generate_flexible_calendar``."""
    res = generate_flexible_calendar(
        db=db,
        site_id=site_id,
        name="Standard 12h Roster",
        start_date=start_date.isoformat(),
        granularity="Shift",
        num_periods=days * 2,
        shift_hours=12.0,
        shifts_per_day=2,
    )
    return (
        db.query(models_calendar.Calendar)
        .filter(models_calendar.Calendar.calendar_id == res["calendar_id"])
        .first()
    )
