"""
OR-Tools CP-SAT Shift Scheduling Service — Milestone 4 (Pillar 4).

Solves customizable mining crew/personnel-to-equipment shift assignments with:
- Arbitrary RosterTemplate cycles (4-panel 2D/2N/4O, 7-on/7-off, custom shifts)
- Personnel qualification & expiry verification
- Leave and planned maintenance windows
- Hard fatigue rules (min rest hours, max consecutive shifts/nights, rolling 7-day cap)
- Fairness balancing across operators
- Direct roll-up of manned fleet hours into ResourcePeriodParameters.availability_fraction
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Dict, List, Optional, Tuple
import uuid

from ortools.sat.python import cp_model
from sqlalchemy.orm import Session

from ..domain.models_calendar import Period
from ..domain.models_resource import Resource, ResourcePeriodParameters
from ..domain.models_scheduling import ScheduleVersion
from ..domain.models_shift_scheduling import (
    Crew,
    EquipmentUnit,
    FatigueRuleSet,
    LeaveAndMaintenanceWindow,
    Personnel,
    PersonnelQualification,
    RosterTemplate,
    ShiftAssignment,
)


def _normalize_shift_token(token: Optional[str]) -> str:
    """Normalize shift pattern tokens ('D' -> 'day', 'N' -> 'night', etc.)."""
    raw = (token or "").strip().lower()
    if raw in {"d", "day", "day shift", "am"}:
        return "day"
    if raw in {"n", "night", "night shift", "pm"}:
        return "night"
    if raw in {"a", "afternoon", "swing"}:
        return "afternoon"
    if raw in {"on", "work", "working", "duty", "any", "shift"}:
        return "on"
    if raw in {"off", "o", "rest", "-", ""}:
        return "off"
    return raw


ALLOWED_SHIFT_TOKENS = {"day", "night", "afternoon", "on", "off"}


def validate_roster_pattern(pattern: List[str]) -> List[str]:
    """Validate roster pattern tokens against strict allowlist (SHIFT-04)."""
    if not pattern:
        raise ValueError("Roster pattern must contain at least one token.")
    bad: List[str] = []
    for tok in pattern:
        norm = _normalize_shift_token(str(tok))
        if norm not in ALLOWED_SHIFT_TOKENS:
            bad.append(str(tok))
    if bad:
        raise ValueError(
            f"Unsupported roster pattern token(s): {bad}. "
            "Allowed: Day/D, Night/N, Afternoon/A, On/Work, Off/O/Rest."
        )
    return pattern


class ShiftSchedulingService:
    """Google OR-Tools CP-SAT shift scheduling and ResourcePeriodParameters roll-up."""

    @staticmethod
    def period_utc_interval(
        period: Period,
        tz_name: str = "UTC",
    ) -> Tuple[Optional[datetime], Optional[datetime]]:
        """Return UTC-aware ``(start_utc, end_utc)`` preferring persisted UTC columns (SOL-9-02)."""
        from .time_contract import period_utc_bounds

        su, eu = period_utc_bounds(period, tz_name)
        s_aw = su.replace(tzinfo=timezone.utc) if su is not None else None
        e_aw = eu.replace(tzinfo=timezone.utc) if eu is not None else None
        return s_aw, e_aw

    @staticmethod
    def classify_shift_scale_period(
        period: Period,
        tz_name: str = "UTC",
    ) -> Tuple[bool, float]:
        """Return ``(is_shift_scale, elapsed_hours)`` allowing 25h DST fall-back days (SOL-9-02)."""
        from .time_contract import elapsed_hours_between

        s_utc, e_utc = ShiftSchedulingService.period_utc_interval(period, tz_name)
        if s_utc is not None and e_utc is not None:
            el_h = max(0.0, (e_utc - s_utc).total_seconds() / 3600.0)
        elif period.start_datetime is not None and period.end_datetime is not None:
            el_h = max(0.0, elapsed_hours_between(period.start_datetime, period.end_datetime, tz_name))
        else:
            el_h = max(0.0, float(period.calculated_duration_hours or 0.0))
        if period.start_datetime is not None and period.end_datetime is not None:
            wall_h = max(0.0, (period.end_datetime - period.start_datetime).total_seconds() / 3600.0)
        else:
            wall_h = el_h
        # Accept <=24h wall-clock (allowing up to 25h elapsed on DST fall-back; rejects non-DST 25h custom!)
        return (wall_h <= 24.0 + 1e-6 and el_h <= 25.0 + 1e-6), el_h

    @staticmethod
    def evaluate_crew_shift(
        crew: Optional[Crew],
        template: Optional[RosterTemplate],
        period: Period,
        anchor_date: date,
        tz_name: str = "UTC",
    ) -> Tuple[bool, str]:
        """
        Determine whether a crew is rostered on duty during `period`.

        Fails closed (Re-Audit #28): missing/inactive crews, missing/inactive
        templates, or empty patterns return `(False, reason)` instead of `"ANY"`.
        """
        if crew is None:
            return False, "NO_CREW"
        if not getattr(crew, "is_active", True):
            return False, "INACTIVE_CREW"
        if template is None:
            return False, "NO_TEMPLATE"
        if not getattr(template, "is_active", True):
            return False, "INACTIVE_TEMPLATE"
        pattern = template.pattern_json or []
        if not pattern:
            return False, "EMPTY_PATTERN"

        from .time_contract import to_site_local_naive

        p_s_utc, _p_e_utc = ShiftSchedulingService.period_utc_interval(period, tz_name)
        period_date = (
            to_site_local_naive(p_s_utc, tz_name).date()
            if p_s_utc is not None
            else period.start_datetime.date()
        )
        eff_anchor = getattr(template, "roster_epoch_date", None) or anchor_date
        day_offset = (period_date - eff_anchor).days + int(crew.cycle_offset_days or 0)
        idx = day_offset % len(pattern)
        raw_token = str(pattern[idx])
        norm_token = _normalize_shift_token(raw_token)
        if norm_token not in ALLOWED_SHIFT_TOKENS:
            return False, f"UNKNOWN_TOKEN:{raw_token}"
        if norm_token == "off":
            return False, "OFF"

        if period.group_shift and norm_token in {"day", "night", "afternoon"}:
            period_shift = _normalize_shift_token(period.group_shift)
            if period_shift not in {"off", "on"} and period_shift != norm_token:
                return False, raw_token

        return True, raw_token

    @staticmethod
    def is_window_overlapping(
        window: LeaveAndMaintenanceWindow,
        period: Period,
        tz_name: str = "UTC",
    ) -> bool:
        """Return True if a leave or maintenance window overlaps a scheduling period (UTC-instant safe)."""
        from .time_contract import to_utc_aware

        p_s_utc, p_e_utc = ShiftSchedulingService.period_utc_interval(period, tz_name)
        if p_s_utc is None:
            p_s_utc = to_utc_aware(period.start_datetime, tz_name, strict_dst=False)
        if p_e_utc is None:
            p_e_utc = to_utc_aware(period.end_datetime, tz_name, strict_dst=False)
        w_s_utc = to_utc_aware(window.start_datetime, tz_name, strict_dst=False)
        w_e_utc = to_utc_aware(window.end_datetime, tz_name, strict_dst=False)
        return w_s_utc < p_e_utc and w_e_utc > p_s_utc

    @staticmethod
    def _align_dt(dt_val: datetime, ref: datetime, tz_name: str = "UTC") -> datetime:
        """Convert aware/naive datetimes safely into a common timezone before comparing (FIN-7-01).

        Never strips ``tzinfo`` without converting offsets first.
        """
        from .time_contract import to_site_local_naive, to_utc_aware

        if ref.tzinfo is not None:
            return to_utc_aware(dt_val, tz_name).astimezone(ref.tzinfo)
        return to_site_local_naive(dt_val, tz_name)

    @staticmethod
    def has_valid_qualification(
        person_quals: List[PersonnelQualification],
        required_qual_id: Optional[str],
        at_time: datetime,
        period_end: Optional[datetime] = None,
        allow_undated: bool = False,
        tz_name: str = "UTC",
    ) -> bool:
        """Verify personnel holds an active, dated qualification valid across [at_time, period_end] (Re-Audit #29, SOL-MINOR).

        Safety-first default: qualifications missing BOTH issued_date and expiry_date
        are rejected unless allow_undated=True is explicitly requested.
        """
        if not required_qual_id:
            return True
        shift_end = period_end if period_end is not None else at_time
        for pq in person_quals:
            if not pq.is_active:
                continue
            if pq.qualification_id != required_qual_id:
                continue
            if pq.issued_date is None and pq.expiry_date is None and not allow_undated:
                continue
            issued = (
                ShiftSchedulingService._align_dt(pq.issued_date, at_time, tz_name=tz_name)
                if pq.issued_date is not None
                else None
            )
            expiry = (
                ShiftSchedulingService._align_dt(pq.expiry_date, shift_end, tz_name=tz_name)
                if pq.expiry_date is not None
                else None
            )
            if issued is not None and expiry is not None:
                cmp_expiry = ShiftSchedulingService._align_dt(expiry, issued, tz_name=tz_name)
                if cmp_expiry < issued:
                    continue
            if issued is not None and issued > at_time:
                continue
            if expiry is not None and expiry < shift_end:
                continue
            return True
        return False

    @staticmethod
    def _resolve_fatigue_rules(
        db: Session, site_id: str, fatigue_rule_set_id: Optional[str]
    ) -> Tuple[int, int, float, float, Optional[str]]:
        rule_set = None
        if fatigue_rule_set_id:
            rule_set = (
                db.query(FatigueRuleSet)
                .filter(
                    FatigueRuleSet.rule_set_id == fatigue_rule_set_id,
                    FatigueRuleSet.site_id == site_id,
                )
                .first()
            )
            if rule_set is None:
                raise ValueError(
                    f"INVALID_FATIGUE_RULE_SET: Rule set '{fatigue_rule_set_id}' not found for site '{site_id}'."
                )
        if rule_set is None:
            rule_set = (
                db.query(FatigueRuleSet)
                .filter(
                    FatigueRuleSet.site_id == site_id,
                    FatigueRuleSet.is_default.is_(True),
                )
                .first()
            )
        if rule_set is None:
            rule_set = (
                db.query(FatigueRuleSet)
                .filter(FatigueRuleSet.site_id == site_id)
                .first()
            )
        if rule_set is None:
            return 4, 2, 12.0, 60.0, None
        return (
            max(1, int(rule_set.max_consecutive_shifts)),
            max(1, int(rule_set.max_consecutive_nights)),
            max(0.0, float(rule_set.min_rest_hours_between_shifts)),
            max(1.0, float(rule_set.max_hours_per_rolling_week)),
            rule_set.rule_set_id,
        )

    def recompute_resource_period_availability(
        self,
        db: Session,
        site_id: str,
        resource_id: str,
        period: Period,
        note_prefix: str = "Shift roll-up",
        schedule_version_id: Optional[str] = None,
    ) -> Optional[Dict]:
        """Shared RPP availability roll-up excluding Retired units and upserting missing rows (SIX-11, SOL-9-02)."""
        from .time_contract import resolve_site_timezone

        tz_name = resolve_site_timezone(
            db, site_id, calendar_id=getattr(period, "calendar_id", None)
        )
        is_shift, p_dur = self.classify_shift_scale_period(period, tz_name)
        if not is_shift:
            return None
        res_units = (
            db.query(EquipmentUnit)
            .filter(
                EquipmentUnit.site_id == site_id,
                EquipmentUnit.resource_id == resource_id,
                EquipmentUnit.status != "Retired",
            )
            .all()
        )
        fleet_cap = sum(
            max(0.0, min(float(u.rated_hours_per_shift or p_dur), p_dur))
            for u in res_units
        )
        unit_ids = [u.unit_id for u in res_units]
        manned_by_unit: Dict[str, float] = {}
        if unit_ids:
            sa_q = db.query(ShiftAssignment).filter(
                ShiftAssignment.site_id == site_id,
                ShiftAssignment.period_id == period.period_id,
                ShiftAssignment.equipment_unit_id.in_(unit_ids),
                ShiftAssignment.status == "Assigned",
            )
            if schedule_version_id is not None:
                sa_q = sa_q.filter(ShiftAssignment.schedule_version_id == schedule_version_id)
            else:
                sa_q = sa_q.filter(ShiftAssignment.schedule_version_id.is_(None))
            for sa_row in sa_q.all():
                # Multi-operator units (min_operators_required >= 2) count unit productive hours ONCE.
                manned_by_unit[sa_row.equipment_unit_id] = max(
                    manned_by_unit.get(sa_row.equipment_unit_id, 0.0),
                    float(sa_row.planned_productive_hours or 0.0),
                )
        manned_hrs = sum(manned_by_unit.values())
        avail = round(min(1.0, max(0.0, manned_hrs / fleet_cap)), 4) if fleet_cap > 0 else 0.0
        note = f"{note_prefix}: {manned_hrs:.2f}h / {fleet_cap:.2f}h manned"
        rp = (
            db.query(ResourcePeriodParameters)
            .filter(
                ResourcePeriodParameters.resource_id == resource_id,
                ResourcePeriodParameters.period_id == period.period_id,
            )
            .first()
        )
        if rp is None:
            rp = ResourcePeriodParameters(
                resource_id=resource_id,
                period_id=period.period_id,
                availability_fraction=avail,
                utilisation_fraction=1.0,
                efficiency_fraction=1.0,
                rate_factor=1.0,
                notes=note,
            )
            db.add(rp)
        else:
            rp.availability_fraction = avail
            rp.notes = note
        return {
            "resource_id": resource_id,
            "period_id": period.period_id,
            "period_name": period.name,
            "manned_hours": round(manned_hrs, 2),
            "fleet_capacity_hours": round(fleet_cap, 2),
            "availability_fraction": avail,
            "notes": note,
        }

    def validate_assignment_candidate(
        self,
        db: Session,
        site_id: str,
        period: Period,
        unit: Optional[EquipmentUnit],
        person: Personnel,
        exclude_assignment_id: Optional[str] = None,
        fatigue_rule_set_id: Optional[str] = None,
        schedule_version_id: Optional[str] = None,
    ) -> List[str]:
        """Shared full-window eligibility, roster, leave & fatigue validator (SHIFT-03)."""
        from .time_contract import elapsed_hours_between, resolve_site_timezone

        tz_name = resolve_site_timezone(
            db, site_id, calendar_id=getattr(period, "calendar_id", None)
        )
        errors: List[str] = []
        if not getattr(person, "is_active", True):
            errors.append(f"Operator '{person.full_name}' is inactive.")
            return errors

        dup_q = db.query(ShiftAssignment).filter(
            ShiftAssignment.period_id == period.period_id,
            ShiftAssignment.personnel_id == person.personnel_id,
            ShiftAssignment.status == "Assigned",
        )
        if schedule_version_id is not None:
            dup_q = dup_q.filter(ShiftAssignment.schedule_version_id == schedule_version_id)
        else:
            dup_q = dup_q.filter(ShiftAssignment.schedule_version_id.is_(None))
        if exclude_assignment_id:
            dup_q = dup_q.filter(ShiftAssignment.assignment_id != exclude_assignment_id)
        if dup_q.first():
            errors.append(f"{person.full_name} is already assigned to another unit in this shift period.")

        from .time_contract import elapsed_hours_between as _el_h_between, period_utc_bounds as _p_utc_bounds

        def _is_shift_scale_dur(p_obj: Period, p_tz: str) -> tuple[bool, float]:
            return self.classify_shift_scale_period(p_obj, p_tz)

        cur_is_shift, cur_dur_h = _is_shift_scale_dur(period, tz_name)
        if not bool(period.is_working_period):
            errors.append(f"Period '{period.name}' is not a working period.")
        if bool(period.is_maintenance_window):
            errors.append(f"Period '{period.name}' is marked as a maintenance window.")
        if not cur_is_shift:
            errors.append(
                f"Period '{period.name}' spans {cur_dur_h:.1f}h (>24h shift-scale limit, incl. DST fall-back) "
                "and cannot be assigned as a single shift."
            )

        if unit is not None:
            if (unit.status or "").strip().lower() in ("maintenance", "retired"):
                errors.append(f"Equipment unit '{unit.name}' is in {unit.status.lower()} status.")
            eq_windows = (
                db.query(LeaveAndMaintenanceWindow)
                .filter(
                    LeaveAndMaintenanceWindow.site_id == site_id,
                    LeaveAndMaintenanceWindow.target_type == "equipment",
                    LeaveAndMaintenanceWindow.target_id == unit.unit_id,
                )
                .all()
            )
            for win in eq_windows:
                if self.is_window_overlapping(win, period, tz_name=tz_name):
                    errors.append(f"Equipment unit '{unit.name}' has an overlapping maintenance window.")
                    break

        if unit and unit.required_qualification_id:
            pqs = (
                db.query(PersonnelQualification)
                .filter(
                    PersonnelQualification.personnel_id == person.personnel_id,
                    PersonnelQualification.is_active.is_(True),
                )
                .all()
            )
            # SHIFT-R1 / SOL-9-02: Compare qualification validity against persisted UTC instants when available.
            p_s_utc_q, p_e_utc_q = self.period_utc_interval(period, tz_name)
            if not self.has_valid_qualification(
                pqs,
                unit.required_qualification_id,
                p_s_utc_q if p_s_utc_q is not None else period.start_datetime,
                p_e_utc_q if p_e_utc_q is not None else period.end_datetime,
                tz_name=tz_name,
            ):
                errors.append(
                    f"{person.full_name} lacks valid certification for '{unit.name}' across the full shift window."
                )

        # SHIFT-R1: General-pool operators (crew_id=None) are permitted just like solve_roster!
        if person.crew_id:
            crew = (
                db.query(Crew)
                .filter(Crew.crew_id == person.crew_id, Crew.site_id == site_id)
                .first()
            )
            template = (
                db.query(RosterTemplate)
                .filter(RosterTemplate.template_id == crew.roster_template_id)
                .first()
                if (crew and crew.roster_template_id)
                else None
            )
            anchor = getattr(template, "roster_epoch_date", None) or date(2026, 1, 1)
            on_duty, reason = self.evaluate_crew_shift(crew, template, period, anchor, tz_name=tz_name)
            if not on_duty:
                errors.append(f"{person.full_name} is not rostered on duty ({reason}).")

        windows = (
            db.query(LeaveAndMaintenanceWindow)
            .filter(
                LeaveAndMaintenanceWindow.site_id == site_id,
                LeaveAndMaintenanceWindow.target_type == "personnel",
                LeaveAndMaintenanceWindow.target_id == person.personnel_id,
            )
            .all()
        )
        for win in windows:
            if self.is_window_overlapping(win, period, tz_name=tz_name):
                errors.append(f"{person.full_name} has an overlapping leave/absence window.")
                break

        # SOL-F02: Honor explicit/persisted fatigue_rule_set_id instead of always using default.
        (
            max_consec_shifts,
            max_consec_nights,
            min_rest_h,
            max_weekly_hours,
            _rs_id,
        ) = self._resolve_fatigue_rules(db, site_id, fatigue_rule_set_id)

        if cur_is_shift:
            existing_q = (
                db.query(ShiftAssignment, Period)
                .join(Period, Period.period_id == ShiftAssignment.period_id)
                .filter(
                    ShiftAssignment.site_id == site_id,
                    ShiftAssignment.personnel_id == person.personnel_id,
                    ShiftAssignment.period_id != period.period_id,
                    ShiftAssignment.status == "Assigned",
                )
            )
            if schedule_version_id is not None:
                existing_q = existing_q.filter(ShiftAssignment.schedule_version_id == schedule_version_id)
            else:
                existing_q = existing_q.filter(ShiftAssignment.schedule_version_id.is_(None))
            if exclude_assignment_id:
                existing_q = existing_q.filter(ShiftAssignment.assignment_id != exclude_assignment_id)
            from .time_contract import to_site_local_naive

            tz_cache: Dict[str, str] = {}

            def _period_tz(p_obj: Period) -> str:
                cid = getattr(p_obj, "calendar_id", None) or ""
                if cid not in tz_cache:
                    tz_cache[cid] = (
                        resolve_site_timezone(db, site_id, calendar_id=cid) if cid else tz_name
                    )
                return tz_cache[cid]

            def _period_elapsed_h(p_obj: Period) -> float:
                return _is_shift_scale_dur(p_obj, _period_tz(p_obj))[1]

            def _p_utc_pair(p_obj: Period) -> tuple[datetime, datetime]:
                from datetime import timezone as _dt_tz
                su, eu = _p_utc_bounds(p_obj, _period_tz(p_obj))
                return su.replace(tzinfo=_dt_tz.utc), eu.replace(tzinfo=_dt_tz.utc)

            cur_s_utc, cur_e_utc = _p_utc_pair(period)
            shift_periods: List[Period] = [period]
            for _ex_a, ex_p in existing_q.all():
                ex_is_shift, _ex_dur_h = _is_shift_scale_dur(ex_p, _period_tz(ex_p))
                if not ex_is_shift:
                    continue
                shift_periods.append(ex_p)
                ex_s_utc, ex_e_utc = _p_utc_pair(ex_p)
                # Always reject actual time overlap across calendars even when min_rest_h == 0 (SOL-8-02)
                if ex_s_utc < cur_e_utc and cur_s_utc < ex_e_utc:
                    errors.append(
                        f"Shift overlap violation: overlaps existing assignment in period '{ex_p.name}'."
                    )
                elif min_rest_h > 0:
                    if ex_e_utc <= cur_s_utc:
                        gap = (cur_s_utc - ex_e_utc).total_seconds() / 3600.0
                    else:
                        gap = (ex_s_utc - cur_e_utc).total_seconds() / 3600.0
                    if gap < min_rest_h - 1e-6:
                        errors.append(
                            f"Fatigue rest violation: only {gap:.1f}h rest vs required {min_rest_h:.1f}h."
                        )

            # SOL-F03 / SIX-12: Enforce EXACT same rules as CP-SAT using UTC instants for gaps
            # and site-local TZ dates for calendar-day spans.
            shift_periods.sort(key=lambda p: _p_utc_pair(p)[0])
            consec_run = 1
            max_run = 1
            for i in range(1, len(shift_periods)):
                prev_e_utc = _p_utc_pair(shift_periods[i - 1])[1]
                cur_next_s_utc = _p_utc_pair(shift_periods[i])[0]
                gap_h = (cur_next_s_utc - prev_e_utc).total_seconds() / 3600.0
                if gap_h <= 24.0 + 1e-6:
                    consec_run += 1
                    if consec_run > max_run:
                        max_run = consec_run
                else:
                    consec_run = 1
            span_max = 1
            for p_anchor in shift_periods:
                d_anchor = to_site_local_naive(_p_utc_pair(p_anchor)[0], tz_name).date()
                in_span = sum(
                    1 for q in shift_periods
                    if 0 <= (
                        to_site_local_naive(_p_utc_pair(q)[0], tz_name).date() - d_anchor
                    ).days <= max_consec_shifts
                )
                if in_span > span_max:
                    span_max = in_span
            distinct_dates = sorted({
                to_site_local_naive(_p_utc_pair(p)[0], tz_name).date()
                for p in shift_periods
            })
            cal_day_max = 1
            cal_day_run = 1
            for i in range(1, len(distinct_dates)):
                if (distinct_dates[i] - distinct_dates[i - 1]).days <= 1:
                    cal_day_run += 1
                    if cal_day_run > cal_day_max:
                        cal_day_max = cal_day_run
                else:
                    cal_day_run = 1
            eff_max_run = max(max_run, cal_day_max, span_max)
            if eff_max_run > max_consec_shifts:
                errors.append(
                    f"Fatigue consecutive-shift violation: {eff_max_run} shifts in rolling window vs max {max_consec_shifts}."
                )

            # Consecutive night shifts (calendar-day span matching CP-SAT rule 3 — SIX-12)
            if _normalize_shift_token(period.group_shift) == "night":
                night_periods = [p for p in shift_periods if _normalize_shift_token(p.group_shift) == "night"]
                night_dates = sorted({
                    to_site_local_naive(_p_utc_pair(p)[0], tz_name).date()
                    for p in night_periods
                })
                n_run = 1
                n_max = 1
                for i in range(1, len(night_dates)):
                    if (night_dates[i] - night_dates[i - 1]).days <= 1:
                        n_run += 1
                        if n_run > n_max:
                            n_max = n_run
                    else:
                        n_run = 1
                n_span_max = 1
                for np_anchor in night_periods:
                    nd_anchor = to_site_local_naive(_p_utc_pair(np_anchor)[0], tz_name).date()
                    n_in_span = sum(
                        1 for q in night_periods
                        if 0 <= (
                            to_site_local_naive(_p_utc_pair(q)[0], tz_name).date() - nd_anchor
                        ).days <= max_consec_nights
                    )
                    if n_in_span > n_span_max:
                        n_span_max = n_in_span
                n_eff = max(n_max, n_span_max)
                if n_eff > max_consec_nights:
                    errors.append(
                        f"Fatigue consecutive-night violation: {n_eff} night shifts vs max {max_consec_nights}."
                    )

            # Rolling 7-day hours cap (DST-aware UTC elapsed hours across calendars — SOL-8-02)
            for anchor_p in shift_periods:
                a_utc = _p_utc_pair(anchor_p)[0]
                win_hrs = 0.0
                for q in shift_periods:
                    q_utc = _p_utc_pair(q)[0]
                    delta_h = (q_utc - a_utc).total_seconds() / 3600.0
                    if -1e-6 <= delta_h < 7 * 24.0 - 1e-6:
                        win_hrs += _period_elapsed_h(q)
                if win_hrs > max_weekly_hours + 1e-6:
                    errors.append(
                        f"Fatigue rolling 7-day hours violation: {win_hrs:.1f}h vs max {max_weekly_hours:.1f}h."
                    )
                    break

        return errors

    def solve_roster(
        self,
        db: Session,
        site_id: str,
        calendar_id: str,
        fatigue_rule_set_id: Optional[str] = None,
        respect_crew_rosters: bool = True,
        persist: bool = True,
        roll_up_capacity: bool = True,
        time_limit_seconds: float = 10.0,
        schedule_version_id: Optional[str] = None,
        commit: bool = True,
        skip_active_job_check: bool = False,
    ) -> Dict:
        """
        Solve personnel-to-equipment shift assignments with OR-Tools CP-SAT
        and optionally persist ShiftAssignment rows & roll up fleet availability
        into ResourcePeriodParameters.
        """
        if schedule_version_id is not None:
            sv = (
                db.query(ScheduleVersion)
                .filter(
                    ScheduleVersion.version_id == schedule_version_id,
                    ScheduleVersion.site_id == site_id,
                )
                .first()
            )
            if sv is None:
                raise ValueError(
                    f"INVALID_SCHEDULE_VERSION: Schedule version '{schedule_version_id}' not found for site '{site_id}'."
                )
            if (sv.status or "").strip().lower() in {"published", "archived"}:
                raise PermissionError(
                    f"Schedule version '{sv.name}' is {sv.status} and immutable; fork a Draft before modifying shifts."
                )
            if not skip_active_job_check:
                from .job_manager import job_manager
                job_manager.ensure_no_active_job(db, schedule_version_id)

        periods: List[Period] = (
            db.query(Period)
            .filter(Period.calendar_id == calendar_id)
            .order_by(Period.start_datetime.asc())
            .all()
        )
        if not periods:
            return {
                "solved": False,
                "success": False,
                "status": "NO_PERIODS",
                "site_id": site_id,
                "calendar_id": calendar_id,
                "schedule_version_id": schedule_version_id,
                "assignments_created": 0,
                "manned_unit_shifts": 0,
                "unmanned_unit_shifts": 0,
                "maintenance_unit_shifts": 0,
                "coverage_pct": 0.0,
                "capacity_updates": 0,
                "assignments": [],
                "capacity_rollup": [],
            }

        units: List[EquipmentUnit] = (
            db.query(EquipmentUnit)
            .filter(
                EquipmentUnit.site_id == site_id,
                EquipmentUnit.status != "Retired",
            )
            .order_by(EquipmentUnit.unit_code.asc())
            .all()
        )
        personnel: List[Personnel] = (
            db.query(Personnel)
            .filter(Personnel.site_id == site_id, Personnel.is_active.is_(True))
            .order_by(Personnel.employee_code.asc())
            .all()
        )
        # Load ALL crews (including inactive) so inactive crews fail closed instead of resolving to None (Re-Audit #28)
        crews: Dict[str, Crew] = {
            c.crew_id: c
            for c in db.query(Crew)
            .filter(Crew.site_id == site_id)
            .all()
        }
        roster_warnings: List[str] = []
        templates: Dict[str, RosterTemplate] = {
            t.template_id: t
            for t in db.query(RosterTemplate)
            .filter(RosterTemplate.site_id == site_id)
            .all()
        }
        windows: List[LeaveAndMaintenanceWindow] = (
            db.query(LeaveAndMaintenanceWindow)
            .filter(LeaveAndMaintenanceWindow.site_id == site_id)
            .all()
        )
        all_quals: List[PersonnelQualification] = (
            db.query(PersonnelQualification)
            .join(Personnel, Personnel.personnel_id == PersonnelQualification.personnel_id)
            .filter(Personnel.site_id == site_id)
            .all()
        )
        quals_by_person: Dict[str, List[PersonnelQualification]] = defaultdict(list)
        for pq in all_quals:
            quals_by_person[pq.personnel_id].append(pq)

        equip_windows: Dict[str, List[LeaveAndMaintenanceWindow]] = defaultdict(list)
        person_windows: Dict[str, List[LeaveAndMaintenanceWindow]] = defaultdict(list)
        for w in windows:
            if w.target_type == "equipment":
                equip_windows[w.target_id].append(w)
            elif w.target_type == "personnel":
                person_windows[w.target_id].append(w)

        (
            max_consec_shifts,
            max_consec_nights,
            min_rest_hours,
            max_weekly_hours,
            resolved_rule_set_id,
        ) = self._resolve_fatigue_rules(db, site_id, fatigue_rule_set_id)

        # Fixed default roster epoch prevents cycle phase drift when query start shifts (SHIFT-05).
        from .time_contract import resolve_site_timezone, to_site_local_naive

        solve_tz = resolve_site_timezone(
            db, site_id, calendar_id=(periods[0].calendar_id if periods else None)
        )
        anchor_date = date(2026, 1, 1)

        # SOL-9-02: Sort target periods by persisted UTC start (never naive wall clock during fall-back).
        _utc_max = datetime.max.replace(tzinfo=timezone.utc)
        periods.sort(
            key=lambda p: (self.period_utc_interval(p, solve_tz)[0] or _utc_max, p.period_id)
        )
        target_utc_bounds: List[Tuple[Optional[datetime], Optional[datetime]]] = [
            self.period_utc_interval(p, solve_tz) for p in periods
        ]
        target_local_dates: List[date] = [
            to_site_local_naive(su, solve_tz).date() if su is not None else p.start_datetime.date()
            for p, (su, _eu) in zip(periods, target_utc_bounds)
        ]

        # SHIFT-R2 / SOL-8-02 / SOL-9-02: Unified shift-scale classifier allowing 25h DST fall-back days.
        period_class = [self.classify_shift_scale_period(p, solve_tz) for p in periods]
        is_shift_scale = [c[0] for c in period_class]
        period_hours = [c[1] for c in period_class]
        non_shift_working = [
            periods[i]
            for i, p in enumerate(periods)
            if p.is_working_period and not p.is_maintenance_window and not is_shift_scale[i]
        ]
        if non_shift_working:
            roster_warnings.append(
                f"Skipped {len(non_shift_working)} working period(s) exceeding 24.0h "
                "(shift rostering requires shift-scale periods <= 24h)."
            )
        shift_scale_working_count = sum(
            1
            for i, p in enumerate(periods)
            if p.is_working_period and not p.is_maintenance_window and is_shift_scale[i]
        )
        if shift_scale_working_count == 0 and non_shift_working:
            return {
                "solved": False,
                "success": False,
                "persisted": False,
                "status": "INVALID_CALENDAR_GRANULARITY",
                "site_id": site_id,
                "calendar_id": calendar_id,
                "schedule_version_id": schedule_version_id,
                "fatigue_rule_set_id": resolved_rule_set_id,
                "error": (
                    "Selected calendar contains no shift-scale working periods (<= 24.0h). "
                    "Split periods to Day or Shift granularity before running shift rostering."
                ),
                "warnings": roster_warnings,
                "assignments_created": 0,
                "manned_unit_shifts": 0,
                "unmanned_unit_shifts": 0,
                "maintenance_unit_shifts": 0,
                "coverage_pct": 0.0,
                "capacity_updates": 0,
                "assignments": [],
                "capacity_rollup": [],
            }

        model = cp_model.CpModel()
        x: Dict[Tuple[int, int, int], cp_model.IntVar] = {}
        manned: Dict[Tuple[int, int], cp_model.IntVar] = {}
        unit_maint: Dict[Tuple[int, int], bool] = {}
        eligible_reason: Dict[Tuple[int, int], str] = {}

        for u_idx, unit in enumerate(units):
            min_ops = max(1, int(unit.min_operators_required or 1))
            for t_idx, period in enumerate(periods):
                is_maint = (
                    (unit.status or "").lower() == "maintenance"
                    or bool(period.is_maintenance_window)
                    or any(
                        self.is_window_overlapping(w, period, tz_name=solve_tz)
                        for w in equip_windows.get(unit.unit_id, [])
                    )
                )
                unit_maint[(u_idx, t_idx)] = is_maint
                if is_maint or not period.is_working_period or not is_shift_scale[t_idx]:
                    continue

                eligible_p: List[int] = []
                for p_idx, person in enumerate(personnel):
                    if any(
                        self.is_window_overlapping(w, period, tz_name=solve_tz)
                        for w in person_windows.get(person.personnel_id, [])
                    ):
                        continue
                    p_s_utc_q, p_e_utc_q = target_utc_bounds[t_idx]
                    if not self.has_valid_qualification(
                        quals_by_person.get(person.personnel_id, []),
                        unit.required_qualification_id,
                        p_s_utc_q if p_s_utc_q is not None else period.start_datetime,
                        p_e_utc_q if p_e_utc_q is not None else period.end_datetime,
                        tz_name=solve_tz,
                    ):
                        continue
                    if respect_crew_rosters and person.crew_id:
                        crew = crews.get(person.crew_id)
                        tpl = (
                            templates.get(crew.roster_template_id)
                            if crew and crew.roster_template_id
                            else None
                        )
                        on_duty, token = self.evaluate_crew_shift(
                            crew, tpl, period, anchor_date, tz_name=solve_tz
                        )
                        if not on_duty:
                            if token in {"NO_CREW", "INACTIVE_CREW", "NO_TEMPLATE", "INACTIVE_TEMPLATE", "EMPTY_PATTERN"}:
                                msg = f"Operator {person.employee_code} excluded ({token})."
                                if msg not in roster_warnings:
                                    roster_warnings.append(msg)
                            continue

                    var = model.NewBoolVar(f"x_p{p_idx}_u{u_idx}_t{t_idx}")
                    x[(p_idx, u_idx, t_idx)] = var
                    eligible_p.append(p_idx)

                m_var = model.NewBoolVar(f"manned_u{u_idx}_t{t_idx}")
                manned[(u_idx, t_idx)] = m_var
                if len(eligible_p) < min_ops:
                    model.Add(m_var == 0)
                    eligible_reason[(u_idx, t_idx)] = "INSUFFICIENT_QUALIFIED_OPERATORS"
                else:
                    model.Add(
                        sum(x[(p_idx, u_idx, t_idx)] for p_idx in eligible_p)
                        == min_ops * m_var
                    )
                    eligible_reason[(u_idx, t_idx)] = "FATIGUE_OR_ROSTER_LIMIT"

        # Build work[p_idx, t_idx] and enforce fatigue / non-overlap rules
        work: Dict[Tuple[int, int], cp_model.IntVar] = {}
        person_shift_counts: List[cp_model.IntVar] = []

        # SOL-9-01 / SOL-9-02: Load ALL existing Assigned shifts on OTHER calendars for this site/version
        # as fixed workload events so CP-SAT enforces overlap, min_rest, max_consec_shifts (span + contiguous DP),
        # max_consec_nights, and rolling 7-day hours identically to validate_assignment_candidate.
        @dataclass
        class _FatigueEvent:
            s_utc: datetime
            e_utc: datetime
            dur_sec: int
            local_date: date
            is_night: bool
            var: Optional[cp_model.IntVar]
            is_fixed: bool

        other_cal_q = (
            db.query(ShiftAssignment, Period)
            .join(Period, Period.period_id == ShiftAssignment.period_id)
            .filter(
                ShiftAssignment.site_id == site_id,
                Period.calendar_id != calendar_id,
                ShiftAssignment.status == "Assigned",
            )
        )
        if schedule_version_id is not None:
            other_cal_q = other_cal_q.filter(ShiftAssignment.schedule_version_id == schedule_version_id)
        else:
            other_cal_q = other_cal_q.filter(ShiftAssignment.schedule_version_id.is_(None))
        other_cal_assigned = other_cal_q.all()

        fixed_events_by_person: Dict[int, List[_FatigueEvent]] = defaultdict(list)
        if other_cal_assigned:
            other_tz_cache: Dict[str, str] = {}
            p_id_to_idx = {p.personnel_id: i for i, p in enumerate(personnel)}
            for oa, op_per in other_cal_assigned:
                p_idx_o = p_id_to_idx.get(oa.personnel_id)
                if p_idx_o is None:
                    continue
                ocid = op_per.calendar_id or ""
                if ocid not in other_tz_cache:
                    other_tz_cache[ocid] = (
                        resolve_site_timezone(db, site_id, calendar_id=ocid) if ocid else solve_tz
                    )
                op_tz = other_tz_cache[ocid]
                op_is_shift, op_dur_h = self.classify_shift_scale_period(op_per, op_tz)
                if not op_is_shift:
                    continue
                o_su, o_eu = self.period_utc_interval(op_per, op_tz)
                if o_su is None or o_eu is None:
                    continue
                import math as _fmath
                fixed_events_by_person[p_idx_o].append(
                    _FatigueEvent(
                        s_utc=o_su,
                        e_utc=o_eu,
                        dur_sec=int(_fmath.ceil(op_dur_h * 3600.0 - 1e-6)),
                        local_date=to_site_local_naive(o_su, solve_tz).date(),
                        is_night=(_normalize_shift_token(op_per.group_shift) == "night"),
                        var=None,
                        is_fixed=True,
                    )
                )

        # Exact integer-second precision eliminates rounding drift vs validator (L1)
        import math as _math
        max_weekly_sec = int(_math.floor(max_weekly_hours * 3600.0 + 1e-6))
        period_sec = [int(_math.ceil(h * 3600.0 - 1e-6)) for h in period_hours]
        is_night_period = [_normalize_shift_token(p.group_shift) == "night" for p in periods]

        for p_idx in range(len(personnel)):
            active_ts: List[int] = []
            person_var_events: List[_FatigueEvent] = []
            for t_idx in range(len(periods)):
                vars_t = [
                    x[(p_idx, u_idx, t_idx)]
                    for u_idx in range(len(units))
                    if (p_idx, u_idx, t_idx) in x
                ]
                if not vars_t:
                    continue
                w_var = model.NewBoolVar(f"work_p{p_idx}_t{t_idx}")
                model.Add(sum(vars_t) == w_var)
                work[(p_idx, t_idx)] = w_var
                active_ts.append(t_idx)
                t_su, t_eu = target_utc_bounds[t_idx]
                if is_shift_scale[t_idx] and t_su is not None and t_eu is not None:
                    person_var_events.append(
                        _FatigueEvent(
                            s_utc=t_su,
                            e_utc=t_eu,
                            dur_sec=period_sec[t_idx],
                            local_date=target_local_dates[t_idx],
                            is_night=is_night_period[t_idx],
                            var=w_var,
                            is_fixed=False,
                        )
                    )

            events: List[_FatigueEvent] = sorted(
                person_var_events + fixed_events_by_person.get(p_idx, []),
                key=lambda e: (e.s_utc, e.e_utc, 0 if e.is_fixed else 1),
            )
            has_var_events = bool(person_var_events)

            if has_var_events:
                # 1. Cross-calendar overlap & min rest hours between shifts (persisted UTC instants)
                n_ev = len(events)
                for i in range(n_ev):
                    ei = events[i]
                    for j in range(i + 1, n_ev):
                        ej = events[j]
                        if ei.is_fixed and ej.is_fixed:
                            continue
                        overlaps = (
                            (ei.s_utc < ej.e_utc and ej.s_utc < ei.e_utc)
                            or (ei.s_utc == ei.e_utc and ej.s_utc <= ei.s_utc < ej.e_utc)
                            or (ej.s_utc == ej.e_utc and ei.s_utc <= ej.s_utc < ei.e_utc)
                        )
                        if not overlaps:
                            gap_h = (ej.s_utc - ei.e_utc).total_seconds() / 3600.0
                            if min_rest_hours <= 0 or gap_h >= min_rest_hours - 1e-6:
                                continue
                        if ei.is_fixed:
                            model.Add(ej.var == 0)
                        elif ej.is_fixed:
                            model.Add(ei.var == 0)
                        else:
                            model.Add(ei.var + ej.var <= 1)

                # 2a. Max consecutive shifts by calendar-day span (including cross-calendar fixed shifts)
                ev_dates = sorted({e.local_date for e in events})
                for d0 in ev_dates:
                    w_ev = [e for e in events if 0 <= (e.local_date - d0).days <= max_consec_shifts]
                    vars_w = [e.var for e in w_ev if not e.is_fixed]
                    if not vars_w:
                        continue
                    fixed_cnt = sum(1 for e in w_ev if e.is_fixed)
                    if fixed_cnt >= max_consec_shifts:
                        for v in vars_w:
                            model.Add(v == 0)
                    else:
                        model.Add(sum(vars_w) <= max_consec_shifts - fixed_cnt)

                # 2b. Max consecutive shifts in temporally contiguous runs (exact DP with touches_var)
                if n_ev > max_consec_shifts:
                    m_cap = n_ev
                    chain_vars = []
                    touch_vars = []
                    for i in range(m_cap):
                        ei = events[i]
                        act_i = 1 if ei.is_fixed else ei.var
                        ch_i = model.NewIntVar(0, m_cap, f"ch_p{p_idx}_{i}")
                        tv_i = model.NewBoolVar(f"tv_p{p_idx}_{i}")
                        chain_vars.append(ch_i)
                        touch_vars.append(tv_i)
                        model.Add(ch_i >= act_i)
                        if not ei.is_fixed:
                            model.Add(tv_i >= ei.var)
                        for j in range(i):
                            ej = events[j]
                            if ej.e_utc <= ei.s_utc:
                                gap_h = (ei.s_utc - ej.e_utc).total_seconds() / 3600.0
                                if gap_h <= 24.0 + 1e-6:
                                    act_j = 1 if ej.is_fixed else ej.var
                                    model.Add(ch_i >= chain_vars[j] + 1 - m_cap * (2 - act_i - act_j))
                                    model.Add(tv_i >= touch_vars[j] - (2 - act_i - act_j))
                        # Only constrain chains that include at least one decision variable (touches_i == 1)
                        model.Add(ch_i <= max_consec_shifts + m_cap * (1 - tv_i))

                # 3. Max consecutive night shifts (calendar-day span including cross-calendar fixed nights)
                night_events = [e for e in events if e.is_night]
                night_dates = sorted({e.local_date for e in night_events})
                for nd0 in night_dates:
                    w_nev = [
                        e for e in night_events if 0 <= (e.local_date - nd0).days <= max_consec_nights
                    ]
                    vars_nw = [e.var for e in w_nev if not e.is_fixed]
                    if not vars_nw:
                        continue
                    fixed_ncnt = sum(1 for e in w_nev if e.is_fixed)
                    if fixed_ncnt >= max_consec_nights:
                        for v in vars_nw:
                            model.Add(v == 0)
                    else:
                        model.Add(sum(vars_nw) <= max_consec_nights - fixed_ncnt)

                # 4. Rolling 7-day hours cap across combined UTC windows (fixed + variable anchors)
                for e0 in events:
                    w_hev = [
                        e
                        for e in events
                        if -1e-6 <= (e.s_utc - e0.s_utc).total_seconds() / 3600.0 < 7 * 24.0 - 1e-6
                    ]
                    var_hev = [e for e in w_hev if not e.is_fixed]
                    if not var_hev:
                        continue
                    fixed_sec = sum(e.dur_sec for e in w_hev if e.is_fixed)
                    if fixed_sec >= max_weekly_sec:
                        for e in var_hev:
                            model.Add(e.var == 0)
                    else:
                        model.Add(
                            sum(e.dur_sec * e.var for e in var_hev)
                            <= max_weekly_sec - fixed_sec
                        )

            p_cnt = model.NewIntVar(0, len(periods), f"cnt_p{p_idx}")
            model.Add(p_cnt == sum(work[(p_idx, t_idx)] for t_idx in active_ts))
            person_shift_counts.append(p_cnt)

        # Objective: maximize manned effective equipment hours, secondary balance workload
        obj_terms = []
        for (u_idx, t_idx), m_var in manned.items():
            eff_hours = min(
                float(units[u_idx].rated_hours_per_shift or period_hours[t_idx]),
                period_hours[t_idx],
            )
            weight = max(1, int(round(eff_hours * 10)) * 1000)
            obj_terms.append(weight * m_var)

        if len(person_shift_counts) > 1:
            max_cnt = model.NewIntVar(0, len(periods), "max_person_shifts")
            min_cnt = model.NewIntVar(0, len(periods), "min_person_shifts")
            model.AddMaxEquality(max_cnt, person_shift_counts)
            model.AddMinEquality(min_cnt, person_shift_counts)
            obj_terms.append(-10 * (max_cnt - min_cnt))

        model.Maximize(sum(obj_terms) if obj_terms else 0)

        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = float(time_limit_seconds)
        solver.parameters.num_search_workers = 1  # deterministic reproducible solves
        status_code = solver.Solve(model)
        status_name = solver.StatusName(status_code)

        solved_ok = status_code in (cp_model.OPTIMAL, cp_model.FEASIBLE)
        if not solved_ok:
            from .observability import record_domain_event

            record_domain_event(
                "shift_solver_infeasible",
                site_id=site_id,
                details={"calendar_id": calendar_id, "status": status_name},
                metric_name="solver_infeasible_total",
            )
            # Never wipe existing ShiftAssignment rows or zero ResourcePeriodParameters on failure!
            return {
                "solved": False,
                "persisted": False,
                "status": status_name,
                "site_id": site_id,
                "calendar_id": calendar_id,
                "schedule_version_id": schedule_version_id,
                "fatigue_rule_set_id": resolved_rule_set_id,
                "error": (
                    f"Shift roster solver did not find a feasible solution (status={status_name}); "
                    "existing roster and equipment capacities were preserved unchanged."
                ),
                "assignments_created": 0,
                "manned_unit_shifts": 0,
                "unmanned_unit_shifts": 0,
                "maintenance_unit_shifts": 0,
                "coverage_pct": 0.0,
                "capacity_updates": 0,
                "assignments": [],
                "capacity_rollup": [],
            }

        # Build output records
        shift_scale_period_ids = [periods[i].period_id for i in range(len(periods)) if is_shift_scale[i]]
        if persist and shift_scale_period_ids:
            del_q = db.query(ShiftAssignment).filter(
                ShiftAssignment.site_id == site_id,
                ShiftAssignment.period_id.in_(shift_scale_period_ids),
            )
            if schedule_version_id is not None:
                del_q = del_q.filter(ShiftAssignment.schedule_version_id == schedule_version_id)
            else:
                del_q = del_q.filter(ShiftAssignment.schedule_version_id.is_(None))
            del_q.delete(synchronize_session=False)

        assignments_out: List[Dict] = []
        manned_unit_shifts = 0
        unmanned_unit_shifts = 0
        maintenance_unit_shifts = 0

        # Track unique manned productive hours per (resource_id, period_id) for capacity roll-up
        resource_manned_hours: Dict[Tuple[str, str], float] = defaultdict(float)

        for u_idx, unit in enumerate(units):
            for t_idx, period in enumerate(periods):
                p_dur = period_hours[t_idx]
                if not is_shift_scale[t_idx]:
                    continue
                if unit_maint.get((u_idx, t_idx), False) or not period.is_working_period:
                    maintenance_unit_shifts += 1
                    row_dict = {
                        "assignment_id": str(uuid.uuid4()),
                        "site_id": site_id,
                        "period_id": period.period_id,
                        "schedule_version_id": schedule_version_id,
                        "crew_id": None,
                        "equipment_unit_id": unit.unit_id,
                        "personnel_id": None,
                        "role": "Maintenance",
                        "planned_productive_hours": 0.0,
                        "status": "Maintenance",
                        "conflict_flags": ["MAINTENANCE_WINDOW"],
                    }
                    if persist:
                        db.add(ShiftAssignment(**row_dict))
                    assignments_out.append(row_dict)
                    continue

                assigned_people: List[Personnel] = []
                if solved_ok:
                    for p_idx, person in enumerate(personnel):
                        var = x.get((p_idx, u_idx, t_idx))
                        if var is not None and solver.Value(var) == 1:
                            assigned_people.append(person)

                if assigned_people:
                    manned_unit_shifts += 1
                    # Determine changeover loss from assigned crew's RosterTemplate
                    changeover = 0.5
                    lead_crew_id = assigned_people[0].crew_id
                    if lead_crew_id and lead_crew_id in crews:
                        tpl = templates.get(crews[lead_crew_id].roster_template_id or "")
                        if tpl is not None:
                            changeover = float(tpl.changeover_loss_hours or 0.0)
                    prod_hours = round(
                        max(
                            0.0,
                            min(
                                float(unit.rated_hours_per_shift or p_dur),
                                max(0.0, p_dur - changeover),
                                p_dur,
                            ),
                        ),
                        4,
                    )
                    # Count unit productive hours ONCE per (resource_id, period_id)
                    resource_manned_hours[(unit.resource_id, period.period_id)] += prod_hours

                    for person in assigned_people:
                        row_dict = {
                            "assignment_id": str(uuid.uuid4()),
                            "site_id": site_id,
                            "period_id": period.period_id,
                            "schedule_version_id": schedule_version_id,
                            "crew_id": person.crew_id,
                            "equipment_unit_id": unit.unit_id,
                            "personnel_id": person.personnel_id,
                            "fatigue_rule_set_id": resolved_rule_set_id,
                            "role": person.role or "Operator",
                            "planned_productive_hours": prod_hours,
                            "status": "Assigned",
                            "conflict_flags": [],
                        }
                        if persist:
                            db.add(ShiftAssignment(**row_dict))
                        assignments_out.append(row_dict)
                else:
                    unmanned_unit_shifts += 1
                    reason = eligible_reason.get((u_idx, t_idx), "NO_ELIGIBLE_OPERATOR")
                    row_dict = {
                        "assignment_id": str(uuid.uuid4()),
                        "site_id": site_id,
                        "period_id": period.period_id,
                        "schedule_version_id": schedule_version_id,
                        "crew_id": None,
                        "equipment_unit_id": unit.unit_id,
                        "personnel_id": None,
                        "role": "Operator",
                        "planned_productive_hours": 0.0,
                        "status": "Unmanned",
                        "conflict_flags": [reason],
                    }
                    if persist:
                        db.add(ShiftAssignment(**row_dict))
                    assignments_out.append(row_dict)

        capacity_rollup_out: List[Dict] = []
        if persist:
            db.flush()
        if roll_up_capacity and units:
            units_by_res: Dict[str, List[EquipmentUnit]] = defaultdict(list)
            for u in units:
                units_by_res[u.resource_id].append(u)

            resources_map: Dict[str, Resource] = {
                r.resource_id: r
                for r in db.query(Resource)
                .filter(Resource.resource_id.in_(list(units_by_res.keys())))
                .all()
            }

            for res_id in units_by_res.keys():
                res_obj = resources_map.get(res_id)
                for t_idx, period in enumerate(periods):
                    # SOL-F05: Never overwrite ResourcePeriodParameters on non-shift-scale (>24h) periods!
                    if not is_shift_scale[t_idx]:
                        continue
                    # W43-R3-H1: Never overwrite shared non-versioned ResourcePeriodParameters on version-scoped solves.
                    if persist and schedule_version_id is None:
                        info = self.recompute_resource_period_availability(
                            db=db,
                            site_id=site_id,
                            resource_id=res_id,
                            period=period,
                            note_prefix="Shift CP-SAT roll-up",
                            schedule_version_id=None,
                        )
                        if info is not None:
                            info["resource_name"] = res_obj.name if res_obj else res_id
                            capacity_rollup_out.append(info)
                    else:
                        p_dur = period_hours[t_idx]
                        fleet_cap = sum(
                            max(0.0, min(float(u.rated_hours_per_shift or p_dur), p_dur))
                            for u in units_by_res[res_id]
                        )
                        manned_hrs = resource_manned_hours.get((res_id, period.period_id), 0.0)
                        avail = round(min(1.0, max(0.0, manned_hrs / fleet_cap)), 4) if fleet_cap > 0 else 0.0
                        capacity_rollup_out.append(
                            {
                                "resource_id": res_id,
                                "resource_name": res_obj.name if res_obj else res_id,
                                "period_id": period.period_id,
                                "period_name": period.name,
                                "manned_hours": round(manned_hrs, 2),
                                "fleet_capacity_hours": round(fleet_cap, 2),
                                "availability_fraction": avail,
                                "schedule_version_id": schedule_version_id,
                            }
                        )
            if persist and schedule_version_id is not None:
                roster_warnings.append(
                    "Version-scoped roster solved; shared ResourcePeriodParameters preserved unchanged across schedule versions."
                )

        if persist:
            if commit:
                db.commit()
            else:
                db.flush()

        available_shifts = manned_unit_shifts + unmanned_unit_shifts
        coverage_pct = (
            round(100.0 * manned_unit_shifts / available_shifts, 1)
            if available_shifts > 0
            else 0.0
        )

        return {
            "solved": True,
            "success": True,
            "status": status_name,
            "site_id": site_id,
            "calendar_id": calendar_id,
            "schedule_version_id": schedule_version_id,
            "fatigue_rule_set_id": resolved_rule_set_id,
            "assignments_created": len(assignments_out),
            "manned_unit_shifts": manned_unit_shifts,
            "unmanned_unit_shifts": unmanned_unit_shifts,
            "maintenance_unit_shifts": maintenance_unit_shifts,
            "coverage_pct": coverage_pct,
            "capacity_updates": len(capacity_rollup_out),
            "assignments": assignments_out,
            "capacity_rollup": capacity_rollup_out,
            "warnings": roster_warnings,
        }


shift_scheduling_service = ShiftSchedulingService()
