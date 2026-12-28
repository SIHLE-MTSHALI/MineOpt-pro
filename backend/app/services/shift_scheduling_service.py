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
from datetime import date, datetime
from typing import Dict, List, Optional, Tuple
import uuid

from ortools.sat.python import cp_model
from sqlalchemy.orm import Session

from ..domain.models_calendar import Period
from ..domain.models_resource import Resource, ResourcePeriodParameters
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
    def evaluate_crew_shift(
        crew: Optional[Crew],
        template: Optional[RosterTemplate],
        period: Period,
        anchor_date: date,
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

        period_date = period.start_datetime.date()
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
        """Return True if a leave or maintenance window overlaps a scheduling period (TZ-aware)."""
        w_start = ShiftSchedulingService._align_dt(window.start_datetime, period.end_datetime, tz_name=tz_name)
        w_end = ShiftSchedulingService._align_dt(window.end_datetime, period.start_datetime, tz_name=tz_name)
        p_start = ShiftSchedulingService._align_dt(period.start_datetime, period.start_datetime, tz_name=tz_name)
        p_end = ShiftSchedulingService._align_dt(period.end_datetime, period.start_datetime, tz_name=tz_name)
        return w_start < p_end and w_end > p_start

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
    ) -> Optional[Dict]:
        """Shared RPP availability roll-up excluding Retired units and upserting missing rows (SIX-11)."""
        p_dur = max(0.0, float(period.calculated_duration_hours or 0.0))
        if p_dur > 24.0 + 1e-6:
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
            for sa_row in (
                db.query(ShiftAssignment)
                .filter(
                    ShiftAssignment.site_id == site_id,
                    ShiftAssignment.period_id == period.period_id,
                    ShiftAssignment.equipment_unit_id.in_(unit_ids),
                    ShiftAssignment.status == "Assigned",
                )
                .all()
            ):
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
        )
        if exclude_assignment_id:
            dup_q = dup_q.filter(ShiftAssignment.assignment_id != exclude_assignment_id)
        if dup_q.first():
            errors.append(f"{person.full_name} is already assigned to another unit in this shift period.")

        cur_dur_h = max(0.0, float(period.calculated_duration_hours or 0.0))
        if not bool(period.is_working_period):
            errors.append(f"Period '{period.name}' is not a working period.")
        if bool(period.is_maintenance_window):
            errors.append(f"Period '{period.name}' is marked as a maintenance window.")
        if cur_dur_h > 24.0 + 1e-6:
            errors.append(
                f"Period '{period.name}' spans {cur_dur_h:.1f}h (>24h shift-scale limit) "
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
            # SHIFT-R1: Pass shift start/end datetimes (not Period ORM object!).
            if not self.has_valid_qualification(
                pqs,
                unit.required_qualification_id,
                period.start_datetime,
                period.end_datetime,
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
            on_duty, reason = self.evaluate_crew_shift(crew, template, period, anchor)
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

        if cur_dur_h <= 24.0 + 1e-6:
            existing_q = (
                db.query(ShiftAssignment, Period)
                .join(Period, Period.period_id == ShiftAssignment.period_id)
                .filter(
                    ShiftAssignment.site_id == site_id,
                    ShiftAssignment.personnel_id == person.personnel_id,
                    ShiftAssignment.period_id != period.period_id,
                )
            )
            if exclude_assignment_id:
                existing_q = existing_q.filter(ShiftAssignment.assignment_id != exclude_assignment_id)
            from .time_contract import to_site_local_naive, to_utc_aware

            tz_cache: Dict[str, str] = {}

            def _period_tz(p_obj: Period) -> str:
                cid = getattr(p_obj, "calendar_id", None) or ""
                if cid not in tz_cache:
                    tz_cache[cid] = (
                        resolve_site_timezone(db, site_id, calendar_id=cid) if cid else tz_name
                    )
                return tz_cache[cid]

            cur_s_utc = to_utc_aware(period.start_datetime, tz_name)
            cur_e_utc = to_utc_aware(period.end_datetime, tz_name)
            shift_periods: List[Period] = [period]
            for _ex_a, ex_p in existing_q.all():
                ex_dur_h = max(0.0, float(ex_p.calculated_duration_hours or 0.0))
                if ex_dur_h > 24.0 + 1e-6:
                    continue
                shift_periods.append(ex_p)
                if min_rest_h > 0:
                    ex_tz = _period_tz(ex_p)
                    ex_s_utc = to_utc_aware(ex_p.start_datetime, ex_tz)
                    ex_e_utc = to_utc_aware(ex_p.end_datetime, ex_tz)
                    if ex_e_utc <= cur_s_utc:
                        gap = (cur_s_utc - ex_e_utc).total_seconds() / 3600.0
                    elif cur_e_utc <= ex_s_utc:
                        gap = (ex_s_utc - cur_e_utc).total_seconds() / 3600.0
                    else:
                        gap = 0.0
                    if gap < min_rest_h - 1e-6:
                        errors.append(
                            f"Fatigue rest violation: only {gap:.1f}h rest vs required {min_rest_h:.1f}h."
                        )

            # SOL-F03 / SIX-12: Enforce EXACT same rules as CP-SAT using UTC instants for gaps
            # and site-local TZ dates for calendar-day spans.
            shift_periods.sort(key=lambda p: to_utc_aware(p.start_datetime, _period_tz(p)))
            consec_run = 1
            max_run = 1
            for i in range(1, len(shift_periods)):
                prev_e_utc = to_utc_aware(shift_periods[i - 1].end_datetime, _period_tz(shift_periods[i - 1]))
                cur_next_s_utc = to_utc_aware(shift_periods[i].start_datetime, _period_tz(shift_periods[i]))
                gap_h = (cur_next_s_utc - prev_e_utc).total_seconds() / 3600.0
                if gap_h <= 24.0 + 1e-6:
                    consec_run += 1
                    if consec_run > max_run:
                        max_run = consec_run
                else:
                    consec_run = 1
            span_max = 1
            for p_anchor in shift_periods:
                d_anchor = to_site_local_naive(to_utc_aware(p_anchor.start_datetime, _period_tz(p_anchor)), tz_name).date()
                in_span = sum(
                    1 for q in shift_periods
                    if 0 <= (
                        to_site_local_naive(to_utc_aware(q.start_datetime, _period_tz(q)), tz_name).date() - d_anchor
                    ).days <= max_consec_shifts
                )
                if in_span > span_max:
                    span_max = in_span
            distinct_dates = sorted({
                to_site_local_naive(to_utc_aware(p.start_datetime, _period_tz(p)), tz_name).date()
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
                    to_site_local_naive(to_utc_aware(p.start_datetime, _period_tz(p)), tz_name).date()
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
                    nd_anchor = to_site_local_naive(to_utc_aware(np_anchor.start_datetime, _period_tz(np_anchor)), tz_name).date()
                    n_in_span = sum(
                        1 for q in night_periods
                        if 0 <= (
                            to_site_local_naive(to_utc_aware(q.start_datetime, _period_tz(q)), tz_name).date() - nd_anchor
                        ).days <= max_consec_nights
                    )
                    if n_in_span > n_span_max:
                        n_span_max = n_in_span
                n_eff = max(n_max, n_span_max)
                if n_eff > max_consec_nights:
                    errors.append(
                        f"Fatigue consecutive-night violation: {n_eff} night shifts vs max {max_consec_nights}."
                    )

            # Rolling 7-day hours cap (DST-aware UTC elapsed hours across calendars)
            for anchor_p in shift_periods:
                a_utc = to_utc_aware(anchor_p.start_datetime, _period_tz(anchor_p))
                win_hrs = 0.0
                for q in shift_periods:
                    q_utc = to_utc_aware(q.start_datetime, _period_tz(q))
                    delta_h = (q_utc - a_utc).total_seconds() / 3600.0
                    if -1e-6 <= delta_h < 7 * 24.0 - 1e-6:
                        win_hrs += max(0.0, float(q.calculated_duration_hours or 0.0))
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
    ) -> Dict:
        """
        Solve personnel-to-equipment shift assignments with OR-Tools CP-SAT
        and optionally persist ShiftAssignment rows & roll up fleet availability
        into ResourcePeriodParameters.
        """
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
        from .time_contract import elapsed_hours_between, resolve_site_timezone

        solve_tz = resolve_site_timezone(
            db, site_id, calendar_id=(periods[0].calendar_id if periods else None)
        )
        anchor_date = date(2026, 1, 1)
        period_hours = [
            max(0.0, elapsed_hours_between(p.start_datetime, p.end_datetime, solve_tz))
            if (p.start_datetime is not None and p.end_datetime is not None)
            else max(0.0, p.calculated_duration_hours)
            for p in periods
        ]
        # SHIFT-R2: Never staff periods exceeding 24h (e.g. Monthly/Weekly) as single fatigue-exempt shifts!
        is_shift_scale = [h <= 24.0 + 1e-6 for h in period_hours]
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
                    if not self.has_valid_qualification(
                        quals_by_person.get(person.personnel_id, []),
                        unit.required_qualification_id,
                        period.start_datetime,
                        period.end_datetime,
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
                            crew, tpl, period, anchor_date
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

        # Precompute calendar-date groupings & raw contiguous windows for fatigue rules
        date_to_periods: Dict[date, List[int]] = defaultdict(list)
        night_date_to_periods: Dict[date, List[int]] = defaultdict(list)
        for t_idx, period in enumerate(periods):
            d = period.start_datetime.date()
            date_to_periods[d].append(t_idx)
            if _normalize_shift_token(period.group_shift) == "night":
                night_date_to_periods[d].append(t_idx)
        sorted_dates = sorted(date_to_periods.keys())
        sorted_night_dates = sorted(night_date_to_periods.keys())

        # Per-period shift-scale classification (SHIFT-01): a single >24h roll-up
        # period MUST NEVER disable rest/fatigue constraints for shift-scale periods!
        is_shift_period = [h <= 24.0 + 1e-6 for h in period_hours]

        # Rest conflict pairs: t1 < t2 where BOTH are shift-scale and gap < min_rest_hours (DST-aware)
        rest_conflict_pairs: List[Tuple[int, int]] = []
        if min_rest_hours > 0:
            for t1 in range(len(periods)):
                if not is_shift_period[t1]:
                    continue
                end1 = periods[t1].end_datetime
                for t2 in range(t1 + 1, len(periods)):
                    if not is_shift_period[t2]:
                        continue
                    gap_hours = elapsed_hours_between(end1, periods[t2].start_datetime, solve_tz)
                    if gap_hours < min_rest_hours - 1e-6:
                        rest_conflict_pairs.append((t1, t2))
                    else:
                        break

        # Build temporally contiguous runs of shift-scale periods (SHIFT-02, DST-aware)
        contiguous_shift_runs: List[List[int]] = []
        cur_run: List[int] = []
        for t_idx in range(len(periods)):
            if not is_shift_period[t_idx]:
                if cur_run:
                    contiguous_shift_runs.append(cur_run)
                    cur_run = []
                continue
            if not cur_run:
                cur_run.append(t_idx)
            else:
                prev_end = periods[cur_run[-1]].end_datetime
                gap_h = elapsed_hours_between(prev_end, periods[t_idx].start_datetime, solve_tz)
                if gap_h <= 24.0 + 1e-6:
                    cur_run.append(t_idx)
                else:
                    contiguous_shift_runs.append(cur_run)
                    cur_run = [t_idx]
        if cur_run:
            contiguous_shift_runs.append(cur_run)

        # Rolling 7-day windows over shift-scale periods only (DST-aware)
        seven_day_windows: List[List[int]] = []
        for t0 in range(len(periods)):
            if not is_shift_period[t0]:
                continue
            start0 = periods[t0].start_datetime
            win = [t0]
            for t in range(t0 + 1, len(periods)):
                if not is_shift_period[t]:
                    continue
                if elapsed_hours_between(start0, periods[t].start_datetime, solve_tz) < 7 * 24.0 - 1e-6:
                    win.append(t)
                else:
                    break
            if win:
                seven_day_windows.append(win)

        max_weekly_tenths = int(round(max_weekly_hours * 10))
        period_tenths = [int(round(h * 10)) for h in period_hours]

        for p_idx in range(len(personnel)):
            active_ts: List[int] = []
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

            # 1. Min rest hours between consecutive shifts (covers Day -> immediate Night flip)
            for t1, t2 in rest_conflict_pairs:
                if (p_idx, t1) in work and (p_idx, t2) in work:
                    model.Add(work[(p_idx, t1)] + work[(p_idx, t2)] <= 1)

            # 2a. Max consecutive shifts by contiguous calendar-day span (including bridged off-days — SIX-12)
            if len(sorted_dates) > 0:
                for d0 in sorted_dates:
                    day_slice = [d for d in sorted_dates if 0 <= (d - d0).days <= max_consec_shifts]
                    vars_win = [
                        work[(p_idx, t_idx)]
                        for d in day_slice
                        for t_idx in date_to_periods[d]
                        if (p_idx, t_idx) in work
                    ]
                    if len(vars_win) > max_consec_shifts:
                        model.Add(sum(vars_win) <= max_consec_shifts)

            # 2b. Cap contiguous shift bursts ONLY within temporally contiguous runs (SHIFT-02)
            for run in contiguous_shift_runs:
                if len(run) > max_consec_shifts:
                    win_len = max_consec_shifts + 1
                    for i in range(len(run) - win_len + 1):
                        vars_win = [
                            work[(p_idx, t_idx)]
                            for t_idx in run[i : i + win_len]
                            if (p_idx, t_idx) in work
                        ]
                        if len(vars_win) > max_consec_shifts:
                            model.Add(sum(vars_win) <= max_consec_shifts)

            # 3. Max consecutive night shifts (calendar-day span matching validator — SIX-12)
            if len(sorted_night_dates) > 0:
                for nd0 in sorted_night_dates:
                    night_slice = [d for d in sorted_night_dates if 0 <= (d - nd0).days <= max_consec_nights]
                    vars_n = [
                        work[(p_idx, t_idx)]
                        for d in night_slice
                        for t_idx in night_date_to_periods[d]
                        if (p_idx, t_idx) in work
                    ]
                    if len(vars_n) > max_consec_nights:
                        model.Add(sum(vars_n) <= max_consec_nights)

            # 4. Rolling 7-day hours cap (always enforced over shift-scale windows — SHIFT-01)
            for win in seven_day_windows:
                terms = [
                    period_tenths[t_idx] * work[(p_idx, t_idx)]
                    for t_idx in win
                    if (p_idx, t_idx) in work
                ]
                if terms:
                    model.Add(sum(terms) <= max_weekly_tenths)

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
            (
                db.query(ShiftAssignment)
                .filter(
                    ShiftAssignment.site_id == site_id,
                    ShiftAssignment.period_id.in_(shift_scale_period_ids),
                )
                .delete(synchronize_session=False)
            )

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
                    if persist:
                        info = self.recompute_resource_period_availability(
                            db=db,
                            site_id=site_id,
                            resource_id=res_id,
                            period=period,
                            note_prefix="Shift CP-SAT roll-up",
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
                            }
                        )

        if persist:
            db.commit()

        available_shifts = manned_unit_shifts + unmanned_unit_shifts
        coverage_pct = (
            round(100.0 * manned_unit_shifts / available_shifts, 1)
            if available_shifts > 0
            else 0.0
        )

        return {
            "status": status_name,
            "site_id": site_id,
            "calendar_id": calendar_id,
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
