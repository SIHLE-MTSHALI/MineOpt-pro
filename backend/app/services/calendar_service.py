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
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from ..domain import models_calendar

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
) -> Tuple[str, str, Dict[str, Optional[str]]]:
    """Compute ``(period_name, shift_label, grouping_dict)`` for a generated period."""
    iso_year, iso_week, _ = cur.isocalendar()
    grp_year, grp_q = fiscal_year_and_quarter(cur, fiscal_year_start_month)
    day_str = cur.strftime("%Y-%m-%d")
    week_str = f"{iso_year}-W{iso_week:02d}"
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


def _next_period_end(
    cur: datetime,
    gran: str,
    shift_hours: float = 12.0,
    custom_hours: Optional[float] = None,
    custom_days: Optional[int] = None,
    custom_months: Optional[int] = None,
) -> datetime:
    """Compute exact end datetime for one period of granularity ``gran``."""
    if gran == "Shift":
        return cur + timedelta(hours=float(shift_hours))
    if gran == "Day":
        return cur + timedelta(days=1)
    if gran == "Week":
        return cur + timedelta(days=7)
    if gran == "Fortnight":
        return cur + timedelta(days=14)
    if gran == "Month":
        return add_calendar_months(cur, 1)
    if gran == "Quarter":
        return add_calendar_months(cur, 3)
    if gran == "SemiAnnual":
        return add_calendar_months(cur, 6)
    if gran == "Year":
        return add_calendar_months(cur, 12)
    if gran == "Custom":
        if custom_months and int(custom_months) > 0:
            return add_calendar_months(cur, int(custom_months))
        if custom_days and int(custom_days) > 0:
            return cur + timedelta(days=int(custom_days))
        if custom_hours and float(custom_hours) > 0:
            return cur + timedelta(hours=float(custom_hours))
        raise ValueError("Custom granularity requires custom_hours, custom_days, custom_months, or custom_periods.")
    raise ValueError(f"Unsupported single-period granularity: {gran}")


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

    try:
        base_dt = datetime.fromisoformat(start_date.replace("Z", ""))
    except ValueError as exc:
        raise ValueError("Invalid start_date format (expected ISO date or datetime)") from exc

    if base_dt.hour == 0 and base_dt.minute == 0 and gran == "Shift":
        base_dt = base_dt.replace(hour=6, minute=0, second=0, microsecond=0)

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
        timezone=timezone or "UTC",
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
        if p_end <= p_start:
            raise ValueError(f"Period '{p_name}' end_datetime must be after start_datetime")
        dur_h = round((p_end - p_start).total_seconds() / 3600.0, 4)
        day_str = p_start.strftime("%Y-%m-%d")
        is_maint = bool(maint_override) if maint_override is not None else (day_str in maint_dates)
        if working_override is not None:
            is_work = bool(working_override)
        elif grps.get("period_granularity") in ("Shift", "Day"):
            is_work = (day_str not in off_dates) and (p_start.weekday() in work_dow) and (not is_maint)
        else:
            is_work = (day_str not in off_dates) and (not is_maint)

        periods.append(
            models_calendar.Period(
                calendar_id=cal.calendar_id,
                name=p_name,
                start_datetime=p_start,
                end_datetime=p_end,
                duration_hours=dur_h,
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

    if gran == "Custom" and custom_periods:
        prev_end: Optional[datetime] = None
        for idx, cp in enumerate(custom_periods):
            ps = datetime.fromisoformat(str(cp["start_datetime"]).replace("Z", ""))
            pe = datetime.fromisoformat(str(cp["end_datetime"]).replace("Z", ""))
            if prev_end is not None and ps < prev_end:
                raise ValueError(f"Custom period #{idx + 1} overlaps the previous period.")
            p_name, _lbl, grps = _period_labels(ps, "Custom", idx, 1, fiscal_year_start_month)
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
        for seg_idx, seg in enumerate(segments):
            s_gran = normalize_granularity(str(seg.get("granularity", "Month")))
            if s_gran == "Hybrid":
                raise ValueError("Nested Hybrid segments are not permitted.")
            s_count = int(seg.get("num_periods", 1))
            if s_count < 1:
                raise ValueError(f"Hybrid segment #{seg_idx + 1} num_periods must be >= 1.")
            s_hrs = float(seg.get("shift_hours", shift_hours))
            s_spd = int(seg.get("shifts_per_day", shifts_per_day))
            s_ch = seg.get("custom_hours")
            s_cd = seg.get("custom_days")
            s_cm = seg.get("custom_months")
            prefix = str(seg.get("label_prefix") or "")
            for i in range(s_count):
                p_end = _next_period_end(cur, s_gran, s_hrs, s_ch, s_cd, s_cm)
                p_name, _lbl, grps = _period_labels(
                    cur, s_gran, i, s_spd, fiscal_year_start_month, prefix=prefix
                )
                _append_period(cur, p_end, p_name, grps)
                cur = p_end
    else:
        for idx in range(int(num_periods)):
            p_end = _next_period_end(cur, gran, shift_hours, custom_hours, custom_days, custom_months)
            p_name, _lbl, grps = _period_labels(
                cur, gran, idx, shifts_per_day, fiscal_year_start_month
            )
            _append_period(cur, p_end, p_name, grps)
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

    cur = target.start_datetime
    end = target.end_datetime
    new_periods: List[models_calendar.Period] = []
    idx = 0
    while cur < end:
        nxt = min(end, _next_period_end(cur, sub_gran, shift_hours=shift_hours))
        if nxt <= cur:
            break
        p_name, _lbl, grps = _period_labels(
            cur, sub_gran, idx, shifts_per_day, cal.fiscal_year_start_month or 1
        )
        new_periods.append(
            models_calendar.Period(
                calendar_id=calendar_id,
                name=p_name,
                start_datetime=cur,
                end_datetime=nxt,
                duration_hours=round((nxt - cur).total_seconds() / 3600.0, 4),
                group_shift=grps["group_shift"],
                group_day=grps["group_day"],
                group_week=grps["group_week"],
                group_month=grps["group_month"],
                group_quarter=grps["group_quarter"],
                group_year=grps["group_year"],
                period_granularity=grps["period_granularity"],
                is_working_period=target.is_working_period,
                is_maintenance_window=target.is_maintenance_window,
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
) -> models_calendar.Period:
    """Merge 2+ contiguous periods into a single coarser period and re-sequence."""
    if len(period_ids) < 2:
        raise ValueError("Select at least 2 contiguous periods to merge.")
    rows = (
        db.query(models_calendar.Period)
        .filter(
            models_calendar.Period.calendar_id == calendar_id,
            models_calendar.Period.period_id.in_(list(period_ids)),
        )
        .order_by(models_calendar.Period.start_datetime.asc())
        .all()
    )
    if len(rows) != len(set(period_ids)):
        raise ValueError("One or more period IDs not found in calendar.")

    # Verify strict contiguity (no gaps between merged periods).
    for i in range(len(rows) - 1):
        gap = abs((rows[i + 1].start_datetime - rows[i].end_datetime).total_seconds())
        if gap > 60.0:
            raise ValueError("Periods to merge must be contiguous with no gaps.")

    m_start = rows[0].start_datetime
    m_end = rows[-1].end_datetime
    cal = (
        db.query(models_calendar.Calendar)
        .filter(models_calendar.Calendar.calendar_id == calendar_id)
        .first()
    )
    fy_start = cal.fiscal_year_start_month if cal else 1
    grp_year, grp_q = fiscal_year_and_quarter(m_start, fy_start)
    iso_y, iso_w, _ = m_start.isocalendar()

    merged = models_calendar.Period(
        calendar_id=calendar_id,
        name=(new_name or f"{rows[0].name} → {rows[-1].name}").strip(),
        start_datetime=m_start,
        end_datetime=m_end,
        duration_hours=round((m_end - m_start).total_seconds() / 3600.0, 4),
        group_shift="Merged",
        group_day=m_start.strftime("%Y-%m-%d"),
        group_week=f"{iso_y}-W{iso_w:02d}",
        group_month=m_start.strftime("%Y-%m"),
        group_quarter=grp_q,
        group_year=grp_year,
        period_granularity="Custom",
        is_working_period=any(bool(r.is_working_period) for r in rows),
        is_maintenance_window=all(bool(r.is_maintenance_window) for r in rows),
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
