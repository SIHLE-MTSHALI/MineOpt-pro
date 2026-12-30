"""
3D Haulage Physics & Truck Fleet Sizing Service (Phase 4).

Computes realistic mine haulage cycles from 3D haul road polylines / ramps:
- Built-in rimpull-speed curves (CAT 777G, CAT 785D, CAT 793F, Komatsu 730E, Bell B40E)
- Segment-level 3D slope distance, gradient %, total resistance (grade% + rolling resistance%)
- Loaded uphill traction speed vs downhill retarder cap
- Equivalent Flat Haul (EFH), cycle time (min), t/h per truck, fuel burn, and $/t cost
- Schedule-coupled truck fleet sizing by shift/period
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple
from sqlalchemy.orm import Session

from ..domain.models_calendar import Calendar, Period
from ..domain.models_scheduling import ScheduleVersion, Task
from ..domain.models_surface import CADString


TRUCK_LIBRARY: Dict[str, Dict[str, Any]] = {
    "BELL_B40E": {
        "name": "Bell B40E Articulated",
        "payload_tonnes": 39.0,
        "empty_weight_tonnes": 30.8,
        "max_speed_kph": 51.0,
        "retarder_max_kph": 35.0,
        "hourly_cost": 165.0,
        "fuel_l_per_hr": 38.0,
        # Total resistance (%) -> max steady speed (km/h) [loaded]
        "rimpull_curve": [(2.0, 50.0), (5.0, 34.0), (8.0, 22.0), (10.0, 17.5), (12.0, 14.0), (15.0, 10.5)],
    },
    "CAT_777G": {
        "name": "CAT 777G (98t Rigid)",
        "payload_tonnes": 98.0,
        "empty_weight_tonnes": 66.0,
        "max_speed_kph": 67.0,
        "retarder_max_kph": 38.0,
        "hourly_cost": 265.0,
        "fuel_l_per_hr": 72.0,
        "rimpull_curve": [(2.0, 62.0), (5.0, 41.0), (8.0, 25.0), (10.0, 19.5), (12.0, 15.5), (15.0, 11.5)],
    },
    "CAT_785D": {
        "name": "CAT 785D (136t Rigid)",
        "payload_tonnes": 136.0,
        "empty_weight_tonnes": 102.0,
        "max_speed_kph": 54.8,
        "retarder_max_kph": 36.0,
        "hourly_cost": 360.0,
        "fuel_l_per_hr": 105.0,
        "rimpull_curve": [(2.0, 54.0), (5.0, 36.0), (8.0, 22.5), (10.0, 17.5), (12.0, 14.0), (15.0, 10.2)],
    },
    "CAT_793F": {
        "name": "CAT 793F (227t Ultra)",
        "payload_tonnes": 226.8,
        "empty_weight_tonnes": 159.0,
        "max_speed_kph": 60.0,
        "retarder_max_kph": 34.0,
        "hourly_cost": 540.0,
        "fuel_l_per_hr": 175.0,
        "rimpull_curve": [(2.0, 58.0), (5.0, 37.5), (8.0, 23.0), (10.0, 18.0), (12.0, 14.5), (15.0, 10.8)],
    },
    "KOMATSU_730E": {
        "name": "Komatsu 730E (186t Electric)",
        "payload_tonnes": 186.0,
        "empty_weight_tonnes": 138.0,
        "max_speed_kph": 55.7,
        "retarder_max_kph": 35.0,
        "hourly_cost": 465.0,
        "fuel_l_per_hr": 148.0,
        "rimpull_curve": [(2.0, 55.0), (5.0, 35.5), (8.0, 22.0), (10.0, 17.2), (12.0, 13.8), (15.0, 10.0)],
    },
}


class HaulageService:
    """Rimpull physics, 3D haul route cycle analysis & schedule truck sizing."""

    def __init__(self, db: Session):
        self.db = db

    @staticmethod
    def _interpolate_rimpull_speed(
        curve: List[Tuple[float, float]],
        total_res_pct: float,
        max_kph: float,
        retarder_kph: float,
        is_empty: bool,
    ) -> float:
        # Downhill braking limited by retarder
        if total_res_pct < -0.5:
            return min(max_kph, retarder_kph * (1.05 if is_empty else 0.92))
        eff_res = max(1.0, total_res_pct * (0.68 if is_empty else 1.0))
        pts = sorted(curve, key=lambda x: x[0])
        if eff_res <= pts[0][0]:
            return min(max_kph, pts[0][1])
        if eff_res >= pts[-1][0]:
            return max(4.0, pts[-1][1] * (pts[-1][0] / eff_res))
        for idx in range(len(pts) - 1):
            r0, s0 = pts[idx]
            r1, s1 = pts[idx + 1]
            if r0 <= eff_res <= r1:
                t = (eff_res - r0) / (r1 - r0)
                return min(max_kph, s0 + t * (s1 - s0))
        return max_kph * 0.6

    def evaluate_haul_route(
        self,
        vertices_3d: List[List[float]],
        truck_model: str = "CAT_785D",
        rolling_resistance_pct: float = 3.0,
        fixed_load_min: float = 3.5,
        fixed_spot_turn_dump_min: float = 2.5,
        efficiency_factor: float = 0.88,
    ) -> Dict[str, Any]:
        """Compute full round-trip truck cycle physics across a 3D haul polyline."""
        if len(vertices_3d) < 2:
            raise ValueError("Haul route requires at least 2 3D vertices")

        model_key = (truck_model or "").strip().upper()
        if model_key not in TRUCK_LIBRARY:
            raise ValueError(
                f"Unknown truck model '{truck_model}'. Available models: {sorted(TRUCK_LIBRARY.keys())}"
            )
        from .spatial_validation import validate_vertices_bounded
        validate_vertices_bounded(vertices_3d, label="haul vertex")
        for idx, pt in enumerate(vertices_3d):
            if len(pt) < 2:
                raise ValueError(f"Haul vertex {idx + 1} must have at least X and Y coordinates")
            for coord in pt[:3]:
                self._parse_finite(coord, f"Haul vertex {idx + 1} coordinate")
        for name_p, val_p in (
            ("rolling_resistance_pct", rolling_resistance_pct),
            ("fixed_load_min", fixed_load_min),
            ("fixed_spot_turn_dump_min", fixed_spot_turn_dump_min),
            ("efficiency_factor", efficiency_factor),
        ):
            self._parse_finite(val_p, name_p)
        if not (0.1 <= float(efficiency_factor) <= 1.0):
            raise ValueError(f"efficiency_factor must be in [0.1, 1.0], got {efficiency_factor}")
        if float(rolling_resistance_pct) < 0.0:
            raise ValueError(f"rolling_resistance_pct cannot be negative, got {rolling_resistance_pct}")
        if float(fixed_load_min) < 0.0:
            raise ValueError(f"fixed_load_min cannot be negative, got {fixed_load_min}")
        if float(fixed_spot_turn_dump_min) < 0.0:
            raise ValueError(f"fixed_spot_turn_dump_min cannot be negative, got {fixed_spot_turn_dump_min}")
        spec = TRUCK_LIBRARY[model_key]
        curve = spec["rimpull_curve"]
        max_kph = spec["max_speed_kph"]
        ret_kph = spec["retarder_max_kph"]

        segments = []
        total_3d_m = 0.0
        total_horiz_m = 0.0
        loaded_min = 0.0
        empty_min = 0.0
        efh_weighted_m = 0.0

        for idx in range(len(vertices_3d) - 1):
            p0 = vertices_3d[idx]
            p1 = vertices_3d[idx + 1]
            dx = float(p1[0]) - float(p0[0])
            dy = float(p1[1]) - float(p0[1])
            dz = (float(p1[2]) if len(p1) > 2 else 0.0) - (float(p0[2]) if len(p0) > 2 else 0.0)
            horiz = math.hypot(dx, dy)
            dist = math.hypot(horiz, dz)
            if dist < 0.01:
                continue

            if horiz < 0.01 and abs(dz) > 0.01:
                raise ValueError(f"Haul segment {idx + 1} is vertical (horizontal distance {horiz:.3f}m, dz {dz:.2f}m).")
            grade_pct = (dz / horiz) * 100.0 if horiz >= 0.01 else 0.0
            if abs(grade_pct) > 35.0:
                raise ValueError(f"Haul segment {idx + 1} grade ({grade_pct:.1f}%) exceeds physical limit (±35%).")
            loaded_res = grade_pct + rolling_resistance_pct
            empty_res = (-grade_pct) + rolling_resistance_pct

            spd_loaded = self._interpolate_rimpull_speed(curve, loaded_res, max_kph, ret_kph, is_empty=False)
            spd_empty = self._interpolate_rimpull_speed(curve, empty_res, max_kph, ret_kph, is_empty=True)

            t_load_seg = (dist / 1000.0) / max(spd_loaded, 2.0) * 60.0
            t_empty_seg = (dist / 1000.0) / max(spd_empty, 2.0) * 60.0

            total_3d_m += dist
            total_horiz_m += horiz
            loaded_min += t_load_seg
            empty_min += t_empty_seg

            # Equivalent Flat Haul adjusts uphill ramp factor (~2.5x per 10% ramp rise)
            efh_mult = 1.0 + max(0.0, grade_pct) * 0.15
            efh_weighted_m += dist * efh_mult

            segments.append(
                {
                    "segment": idx + 1,
                    "length_m": round(dist, 1),
                    "grade_pct": round(grade_pct, 2),
                    "total_resistance_pct": round(loaded_res, 2),
                    "loaded_kph": round(spd_loaded, 1),
                    "empty_kph": round(spd_empty, 1),
                    "loaded_min": round(t_load_seg, 2),
                    "empty_min": round(t_empty_seg, 2),
                }
            )

        if total_3d_m < 0.01:
            raise ValueError("Haul route has zero total length (all vertices coincide).")
        fixed_min = float(fixed_load_min) + float(fixed_spot_turn_dump_min)
        raw_cycle = fixed_min + loaded_min + empty_min
        eff_cycle = raw_cycle / float(efficiency_factor)
        cycles_per_hr = 60.0 / max(eff_cycle, 0.5)
        payload = float(spec["payload_tonnes"])
        prod_tph = cycles_per_hr * payload
        cost_per_tonne = float(spec["hourly_cost"]) / max(prod_tph, 1.0)
        fuel_l_per_tonne = float(spec["fuel_l_per_hr"]) / max(prod_tph, 1.0)

        return {
            "truck_model": model_key,
            "truck_name": spec["name"],
            "payload_tonnes": payload,
            "one_way_distance_m": round(total_3d_m, 1),
            "horizontal_distance_m": round(total_horiz_m, 1),
            "equivalent_flat_haul_m": round(efh_weighted_m, 1),
            "loaded_travel_min": round(loaded_min, 2),
            "empty_return_min": round(empty_min, 2),
            "fixed_time_min": round(fixed_min, 2),
            "cycle_time_min": round(eff_cycle, 2),
            "truck_productivity_tph": round(prod_tph, 1),
            "haul_cost_per_tonne": round(cost_per_tonne, 3),
            "fuel_liters_per_tonne": round(fuel_l_per_tonne, 3),
            "segments": segments,
        }

    @staticmethod
    def _parse_finite(val: Any, label: str) -> float:
        if isinstance(val, bool):
            raise ValueError(f"{label} must be numeric, not boolean")
        try:
            fv = float(val)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"{label} must be a finite number") from exc
        if not math.isfinite(fv):
            raise ValueError(f"{label} must be finite, got {val!r}")
        return fv

    def size_site_truck_fleet(
        self,
        site_id: str,
        schedule_version_id: Optional[str] = None,
        truck_model: str = "CAT_785D",
        rolling_resistance_pct: float = 3.0,
        shift_hours: float = 11.5,
        availability: float = 0.85,
        utilization: float = 0.82,
        calendar_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Compute period-by-period truck requirements across a scheduled version."""
        for _lbl, _val in (
            ("shift_hours", shift_hours),
            ("availability", availability),
            ("utilization", utilization),
            ("rolling_resistance_pct", rolling_resistance_pct),
        ):
            self._parse_finite(_val, _lbl)
        if float(shift_hours) <= 0.0 or float(shift_hours) > 24.0:
            raise ValueError(f"shift_hours must be in (0, 24], got {shift_hours}")
        if float(availability) <= 0.0 or float(availability) > 1.0:
            raise ValueError(f"availability must be in (0, 1], got {availability}")
        if float(utilization) <= 0.0 or float(utilization) > 1.0:
            raise ValueError(f"utilization must be in (0, 1], got {utilization}")

        haul_strings = (
            self.db.query(CADString)
            .filter(
                CADString.site_id == site_id,
                CADString.string_type.in_(["haul_road", "ramp"]),
            )
            .order_by(CADString.created_at.asc(), CADString.string_id.asc())
            .all()
        )
        route_pts = None
        route_name = "Standard Pit-to-ROM (1.8km @ 8%)"
        is_synthetic_fallback = False
        for hs in haul_strings:
            verts = hs.vertices
            if len(verts) >= 2:
                route_pts = [list(v) for v in verts]
                route_name = hs.name
                break
        if not route_pts:
            # Default representative pit ramp + flat haul profile when no road string exists yet
            route_pts = [[0, 0, 0], [300, 0, 24], [1800, 0, 24]]
            is_synthetic_fallback = True

        route_metrics = self.evaluate_haul_route(
            route_pts,
            truck_model=truck_model,
            rolling_resistance_pct=rolling_resistance_pct,
        )
        tph_per_truck = route_metrics["truck_productivity_tph"]
        eff_shift_hrs = float(shift_hours) * float(availability) * float(utilization)
        if not math.isfinite(eff_shift_hrs) or eff_shift_hrs <= 0.0:
            raise ValueError("effective_hours_per_shift must be finite and positive")
        tonnes_per_truck_shift = tph_per_truck * eff_shift_hrs

        # Load scheduled tasks by period with strict site ownership checks (SOL-7-04)
        sv = None
        if schedule_version_id:
            sv = (
                self.db.query(ScheduleVersion)
                .filter(
                    ScheduleVersion.version_id == schedule_version_id,
                    ScheduleVersion.site_id == site_id,
                )
                .first()
            )
            if sv is None:
                raise ValueError(
                    f"Schedule version '{schedule_version_id}' not found for site '{site_id}'"
                )
        else:
            sv = (
                self.db.query(ScheduleVersion)
                .filter(ScheduleVersion.site_id == site_id)
                .order_by(ScheduleVersion.created_at.desc())
                .first()
            )

        period_rows: List[Dict[str, Any]] = []
        infeasible_periods: List[str] = []
        excluded_other_calendar_tonnes = 0.0
        unassigned_period_tonnes = 0.0
        unmet_haul_cost = 0.0
        if sv:
            from .calendar_service import get_default_calendar

            tasks = (
                self.db.query(Task)
                .filter(Task.schedule_version_id == sv.version_id)
                .all()
            )
            resolved_cal = None
            if calendar_id:
                resolved_cal = (
                    self.db.query(Calendar)
                    .filter(Calendar.calendar_id == calendar_id, Calendar.site_id == site_id)
                    .first()
                )
                if resolved_cal is None:
                    raise ValueError(
                        f"Calendar '{calendar_id}' not found for site '{site_id}'"
                    )
            if resolved_cal is None:
                task_pids = {t.period_id for t in tasks if t.period_id}
                if task_pids:
                    task_cals = (
                        self.db.query(Calendar)
                        .join(Period, Period.calendar_id == Calendar.calendar_id)
                        .filter(
                            Calendar.site_id == site_id,
                            Period.period_id.in_(list(task_pids)),
                        )
                        .distinct()
                        .all()
                    )
                    if len(task_cals) == 1:
                        resolved_cal = task_cals[0]
                    elif len(task_cals) > 1:
                        raise ValueError(
                            "MIXED_CALENDAR_SCHEDULE: Schedule tasks span multiple calendars; "
                            "pass an explicit calendar_id."
                        )
            if resolved_cal is None:
                resolved_cal = get_default_calendar(self.db, site_id)
            periods = (
                self.db.query(Period)
                .filter(Period.calendar_id == resolved_cal.calendar_id)
                .order_by(Period.start_datetime.asc(), Period.period_id.asc())
                .all()
                if resolved_cal is not None
                else []
            )
            valid_pids = {p.period_id for p in periods}
            by_pid: Dict[str, float] = {}
            for t in tasks:
                t_qty = float(t.planned_quantity or 0.0)
                if not math.isfinite(t_qty) or t_qty <= 0.0:
                    continue
                if not t.period_id:
                    unassigned_period_tonnes += t_qty
                elif t.period_id not in valid_pids:
                    excluded_other_calendar_tonnes += t_qty
                else:
                    by_pid[t.period_id] = by_pid.get(t.period_id, 0.0) + t_qty

            for p in periods:
                qty = by_pid.get(p.period_id, 0.0)
                if qty <= 0 and len(periods) > 14:
                    continue

                is_off = (
                    (not bool(p.is_working_period))
                    or bool(p.is_maintenance_window)
                    or (p.working_hours is not None and float(p.working_hours) <= 0.0)
                )
                if is_off:
                    p_dur = 0.0
                else:
                    raw_eff = p.effective_working_hours
                    p_dur = float(raw_eff) if (raw_eff is not None and float(raw_eff) > 0.0) else 0.0

                if not math.isfinite(p_dur) or p_dur < 0.0:
                    p_dur = 0.0

                if p_dur <= 0.0:
                    infeasible = qty > 0.0
                    if infeasible:
                        infeasible_periods.append(p.period_id)
                        unmet_haul_cost += qty * route_metrics["haul_cost_per_tonne"]
                    period_rows.append(
                        {
                            "period_id": p.period_id,
                            "period_name": p.name,
                            "scheduled_tonnes": round(qty, 1),
                            "effective_hours": 0.0,
                            "capacity_tonnes_per_truck": 0.0,
                            "required_trucks": 0,
                            "exact_trucks": None,
                            "haul_cost": 0.0,
                            "infeasible": infeasible,
                            "unmet_tonnes": round(qty, 1) if infeasible else 0.0,
                            "warning": (
                                "Non-working/zero-hour period has zero haulage capacity"
                                if infeasible
                                else None
                            ),
                        }
                    )
                    continue

                shifts_in_period = p_dur / float(shift_hours)
                cap_per_truck_period = tonnes_per_truck_shift * shifts_in_period
                if cap_per_truck_period <= 0.0 or not math.isfinite(cap_per_truck_period):
                    infeasible = qty > 0.0
                    if infeasible:
                        infeasible_periods.append(p.period_id)
                        unmet_haul_cost += qty * route_metrics["haul_cost_per_tonne"]
                    req_trucks = 0
                    exact_trucks = None
                    row_cost = 0.0
                else:
                    infeasible = False
                    exact_trucks = round(qty / cap_per_truck_period, 2)
                    req_trucks = math.ceil(qty / cap_per_truck_period) if qty > 0 else 0
                    row_cost = round(qty * route_metrics["haul_cost_per_tonne"], 2)
                period_rows.append(
                    {
                        "period_id": p.period_id,
                        "period_name": p.name,
                        "scheduled_tonnes": round(qty, 1),
                        "effective_hours": round(p_dur, 2),
                        "capacity_tonnes_per_truck": round(cap_per_truck_period, 1),
                        "required_trucks": req_trucks,
                        "exact_trucks": exact_trucks,
                        "haul_cost": row_cost,
                        "infeasible": infeasible,
                        "unmet_tonnes": round(qty, 1) if infeasible else 0.0,
                        "warning": None,
                    }
                )

        active_feasible_rows = [r for r in period_rows if not r["infeasible"] and r["scheduled_tonnes"] > 0]
        all_active_infeasible = bool(infeasible_periods) and not active_feasible_rows
        peak_trucks = None if all_active_infeasible else max((r["required_trucks"] for r in period_rows), default=0)
        total_cost = sum(r["haul_cost"] for r in period_rows)
        is_feasible = (
            len(infeasible_periods) == 0
            and excluded_other_calendar_tonnes <= 0.0
            and unassigned_period_tonnes <= 0.0
        )
        return {
            "route_name": route_name,
            "is_synthetic_fallback": is_synthetic_fallback,
            "route_metrics": route_metrics,
            "effective_hours_per_shift": round(eff_shift_hrs, 2),
            "tonnes_per_truck_shift": round(tonnes_per_truck_shift, 1),
            "peak_trucks_required": peak_trucks,
            "total_haulage_cost": round(total_cost, 2),
            "unmet_haul_cost": round(unmet_haul_cost, 2),
            "excluded_other_calendar_tonnes": round(excluded_other_calendar_tonnes, 1),
            "unassigned_period_tonnes": round(unassigned_period_tonnes, 1),
            "feasible": is_feasible,
            "infeasible_periods": infeasible_periods,
            "periods": period_rows,
        }
