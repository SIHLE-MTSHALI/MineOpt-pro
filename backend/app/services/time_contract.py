"""Canonical Site-Local Timezone Contract (Wave 34 / v2.45.0, FIN-7-01).

Single authoritative representation across calendars, reconciliation actuals,
budget actual bucketing, and shift fatigue validation:

- All stored/compared ``Period.start_datetime``, ``Period.end_datetime``, and
  ``ActualProductionRecord.record_date`` values are **naive local wall-clock
  datetimes** in the effective IANA timezone:
  ``calendar.timezone`` > ``Site.time_zone`` > ``"UTC"``.
- Timezone-aware inputs (``Z`` or ``±HH:MM``) are ALWAYS **converted** into the
  effective site/calendar timezone before dropping ``tzinfo`` — never stripped
  in place and never converted to UTC-naive when comparing against local periods.
- Elapsed-hour / duration calculations across DST boundaries convert both
  endpoints to UTC via ``ZoneInfo(tz_name)`` first.
"""

from __future__ import annotations

from datetime import datetime, timezone as _dt_tz
from typing import Any, Optional, Union
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session


def resolve_site_timezone(
    db: Optional[Session],
    site_id: Optional[str] = None,
    *,
    calendar: Any = None,
    calendar_id: Optional[str] = None,
    period_id: Optional[str] = None,
) -> str:
    """Resolve effective validated IANA timezone: calendar > site default calendar > Site > UTC."""
    from .calendar_service import get_default_calendar, validate_timezone

    if calendar is not None:
        raw = getattr(calendar, "timezone", None)
        if raw:
            try:
                return validate_timezone(str(raw))
            except ValueError:
                pass

    if db is not None and period_id:
        from ..domain.models_calendar import Calendar, Period

        per = db.query(Period).filter(Period.period_id == period_id).first()
        if per is not None:
            cal = db.query(Calendar).filter(Calendar.calendar_id == per.calendar_id).first()
            if cal is not None:
                if site_id and cal.site_id != site_id:
                    raise ValueError(
                        f"Period '{period_id}' belongs to site '{cal.site_id}', not '{site_id}'"
                    )
                if getattr(cal, "timezone", None):
                    try:
                        return validate_timezone(str(cal.timezone))
                    except ValueError:
                        pass
                if not site_id:
                    site_id = cal.site_id

    if db is not None and calendar_id:
        from ..domain.models_calendar import Calendar

        cal = db.query(Calendar).filter(Calendar.calendar_id == calendar_id).first()
        if cal is not None:
            if site_id and cal.site_id != site_id:
                raise ValueError(
                    f"Calendar '{calendar_id}' belongs to site '{cal.site_id}', not '{site_id}'"
                )
            if getattr(cal, "timezone", None):
                try:
                    return validate_timezone(str(cal.timezone))
                except ValueError:
                    pass

    if db is not None and site_id:
        def_cal = get_default_calendar(db, site_id)
        if def_cal is not None and getattr(def_cal, "timezone", None):
            try:
                return validate_timezone(str(def_cal.timezone))
            except ValueError:
                pass

        from ..domain.models_core import Site

        site = db.query(Site).filter(Site.site_id == site_id).first()
        if site is not None and getattr(site, "time_zone", None):
            try:
                return validate_timezone(str(site.time_zone))
            except ValueError:
                pass

    return "UTC"


def site_now_local_naive(tz_name: str = "UTC") -> datetime:
    """Return current instant as naive local wall-clock datetime in ``tz_name``."""
    from .calendar_service import validate_timezone

    tz = ZoneInfo(validate_timezone(tz_name))
    return datetime.now(_dt_tz.utc).astimezone(tz).replace(tzinfo=None)


def to_site_local_naive(dt_or_str: Union[datetime, str], tz_name: str = "UTC") -> datetime:
    """Convert an aware datetime or ISO offset/Z string into naive local wall-clock time.

    Already-naive ``datetime`` objects (or offset-free ISO strings) are treated as
    already expressed in ``tz_name`` wall-clock time and returned naive.
    """
    from .calendar_service import validate_timezone

    tz = ZoneInfo(validate_timezone(tz_name))
    if isinstance(dt_or_str, datetime):
        parsed = dt_or_str
    else:
        txt = str(dt_or_str or "").strip()
        if not txt:
            raise ValueError("INVALID_DATETIME: empty datetime string")
        if txt.endswith("Z") or txt.endswith("z"):
            txt = txt[:-1] + "+00:00"
        parsed = datetime.fromisoformat(txt)

    if parsed.tzinfo is not None:
        return parsed.astimezone(tz).replace(tzinfo=None)
    return parsed


def to_utc_aware(dt_val: datetime, tz_name: str = "UTC", *, strict_dst: bool = True) -> datetime:
    """Interpret a naive datetime in ``tz_name`` (or keep aware) and convert to UTC-aware.

    Rejects nonexistent spring-forward naive wall times when ``strict_dst=True``.
    """
    from .calendar_service import _is_nonexistent_local_time, validate_timezone

    if dt_val.tzinfo is not None:
        return dt_val.astimezone(_dt_tz.utc)
    tz = ZoneInfo(validate_timezone(tz_name))
    if strict_dst and _is_nonexistent_local_time(dt_val, tz):
        raise ValueError(
            f"NONEXISTENT_DST_LOCAL_TIME: '{dt_val.isoformat()}' does not exist in timezone '{tz.key}'"
        )
    return dt_val.replace(tzinfo=tz).astimezone(_dt_tz.utc)


def elapsed_hours_between(start_dt: datetime, end_dt: datetime, tz_name: str = "UTC") -> float:
    """Return true UTC elapsed hours from ``start_dt`` to ``end_dt`` (DST-safe)."""
    s_utc = to_utc_aware(start_dt, tz_name)
    e_utc = to_utc_aware(end_dt, tz_name)
    return (e_utc - s_utc).total_seconds() / 3600.0
