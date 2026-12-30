"""
Unified OR-Tools MILP Production Scheduler — Milestone 5 (Pillar 2).

Replaces legacy fragmented greedy/incomplete scheduling heuristics with a unified
Google OR-Tools MILP formulation enforcing:
- Exact mass conservation across multi-period partial slice mining
- Vertical bench/slice sequencing (slice k -> slice k+1) & explicit PrecedenceRule DAGs
- Shift-manned ResourcePeriodParameters capacity roll-up (from Milestone 4 CP-SAT)
- Chronological Period.start_datetime ordering & horizon slicing
- Soft HorizonTarget tonnage alignment & objective-weighted coal/waste valuation
- Multi-worker safe persistence of Task rows, DecisionExplanation records, and version diagnostics
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple
import uuid

from ortools.linear_solver import pywraplp
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from ..domain.models_budget import MineBudgetScenario
from ..domain.models_calendar import Calendar, Period
from ..domain.models_planning_horizon import HorizonTarget, PlanningHorizon
from ..domain.models_precedence import PrecedenceRule
from ..domain.models_resource import (
    Activity,
    ActivityArea,
    MaterialType,
    Resource,
    ResourcePeriodParameters,
)
from ..domain.models_schedule_results import DecisionExplanation, ObjectiveProfile
from ..domain.models_scheduling import ScheduleVersion, Task


MINING_RESOURCE_TYPES = {
    "excavator",
    "shovel",
    "dragline",
    "loader",
    "dozer",
    "mining",
    "fleet",
    "miner",
}


@dataclass
class ProductionScheduleConfig:
    """Configuration for a unified OR-Tools production scheduling run."""

    site_id: str
    schedule_version_id: str
    horizon_start_period_id: Optional[str] = None
    horizon_end_period_id: Optional[str] = None
    calendar_id: Optional[str] = None
    planning_horizon_id: Optional[str] = None
    objective_profile_id: Optional[str] = None
    mode: str = "fast"  # "fast" | "full"
    time_limit_seconds: Optional[float] = None
    coal_value_per_tonne: Optional[float] = None
    waste_value_per_tonne: Optional[float] = None
    discount_rate_per_period: Optional[float] = None
    enforce_full_extraction: bool = False


@dataclass
class ProductionScheduleResult:
    """Outcome summary returned by ProductionOptimizer.optimize()."""

    success: bool
    solver_status: str
    schedule_version_id: str
    tasks_created: int = 0
    flows_created: int = 0
    total_tonnes: float = 0.0
    coal_tonnes: float = 0.0
    waste_tonnes: float = 0.0
    total_cost: float = 0.0
    total_benefit: float = 0.0
    total_penalty: float = 0.0
    opening_tonnes: float = 0.0
    scheduled_tonnes: float = 0.0
    unmined_closing_tonnes: float = 0.0
    solver_objective_value: float = 0.0
    mass_conservation_verified: bool = False
    valuation_source: str = "default_fallback"
    explanation_count: int = 0
    resolved_calendar_id: Optional[str] = None
    resolved_horizon_start_period_id: Optional[str] = None
    resolved_horizon_end_period_id: Optional[str] = None
    diagnostics: List[str] = field(default_factory=list)


@dataclass
class _SliceItem:
    idx: int
    area_id: str
    area_name: str
    activity_id: Optional[str]
    slice_index: int
    tonnes: float
    material_type_id: Optional[str]
    quality_vector: Dict[str, Any]
    priority: int
    is_coal: bool


class ProductionOptimizer:
    """Google OR-Tools MILP production scheduler."""

    @staticmethod
    def _create_solver(has_binaries: bool) -> Tuple[Any, str]:
        candidates = ("SCIP", "CBC", "GLOP") if has_binaries else ("GLOP", "CBC", "SCIP")
        for name in candidates:
            solver = pywraplp.Solver.CreateSolver(name)
            if solver is not None:
                return solver, name
        raise RuntimeError("No compatible Google OR-Tools solver backend available")

    @staticmethod
    def _extract_slice_tonnes(sl: Dict[str, Any]) -> float:
        for key in ("tonnes", "quantity", "quantity_tonnes", "remaining_tonnes"):
            val = sl.get(key)
            if val is not None:
                try:
                    return max(0.0, float(val))
                except (TypeError, ValueError):
                    pass
        return 0.0

    @staticmethod
    def _infer_is_coal(
        sl: Dict[str, Any],
        material_types: Dict[str, MaterialType],
        quality_vector: Dict[str, Any],
    ) -> bool:
        from .material_classification import parse_strict_bool

        explicit_flag = sl.get("is_coal")
        if explicit_flag is not None:
            parsed = parse_strict_bool(explicit_flag)
            if parsed is not None:
                return parsed

        mat_id = sl.get("material_type_id")
        if mat_id and mat_id in material_types:
            cat = (material_types[mat_id].category or "").strip().lower()
            name = (material_types[mat_id].name or "").strip().lower()
            if any(k in cat or k in name for k in ("coal", "ore", "rom", "seam", "product")):
                return True
            if any(k in cat or k in name for k in ("waste", "overburden", "interburden", "topsoil")):
                return False

        mat_str = str(sl.get("material_type") or sl.get("material") or mat_id or "").lower()
        if any(k in mat_str for k in ("coal", "ore", "rom", "seam")):
            return True
        if any(k in mat_str for k in ("waste", "overburden", "interburden")):
            return False

        # Fallback: infer from quality vector if calorific/ash hints coal seam
        if isinstance(quality_vector, dict):
            cv = quality_vector.get("cv") or quality_vector.get("CV") or quality_vector.get("cv_arb")
            ash = quality_vector.get("ash") or quality_vector.get("Ash") or quality_vector.get("ash_adb")
            if cv is not None and float(cv) > 5.0:
                return True
            if ash is not None and float(ash) < 55.0:
                return True
        return False

    def optimize(
        self,
        db: Session,
        config: ProductionScheduleConfig,
        commit: bool = True,
        cancel_check: Optional[Callable[[], bool]] = None,
        solver_register_hook: Optional[Callable[[Any], None]] = None,
    ) -> ProductionScheduleResult:
        """Build and solve the multi-period OR-Tools MILP production schedule."""
        version = (
            db.query(ScheduleVersion)
            .filter(ScheduleVersion.version_id == config.schedule_version_id)
            .first()
        )
        if not version:
            raise ValueError(f"ScheduleVersion '{config.schedule_version_id}' not found")
        if (version.status or "").strip().lower() in {"published", "archived"}:
            raise ValueError(
                f"Cannot optimize a {version.status} schedule version; fork a Draft instead."
            )

        # 1. Resolve SINGLE selected site calendar (CAL-07: never union all site calendars!)
        from .calendar_service import get_default_calendar

        if config.calendar_id:
            selected_cal = (
                db.query(Calendar)
                .filter(
                    Calendar.calendar_id == config.calendar_id,
                    Calendar.site_id == config.site_id,
                )
                .first()
            )
            if selected_cal is None:
                return ProductionScheduleResult(
                    success=False,
                    solver_status="INVALID_CALENDAR",
                    schedule_version_id=config.schedule_version_id,
                    diagnostics=[
                        f"Calendar '{config.calendar_id}' not found for site '{config.site_id}'."
                    ],
                )
        else:
            selected_cal = get_default_calendar(db, config.site_id)
            if selected_cal is None:
                return ProductionScheduleResult(
                    success=False,
                    solver_status="NO_CALENDAR",
                    schedule_version_id=config.schedule_version_id,
                    diagnostics=["No calendar configured for site."],
                )

        all_periods: List[Period] = (
            db.query(Period)
            .filter(Period.calendar_id == selected_cal.calendar_id)
            .order_by(Period.start_datetime.asc())
            .all()
        )
        if not all_periods:
            return ProductionScheduleResult(
                success=False,
                solver_status="NO_PERIODS",
                schedule_version_id=config.schedule_version_id,
                diagnostics=["Site calendar contains no scheduling periods."],
            )

        period_by_id = {p.period_id: p for p in all_periods}
        periods = list(all_periods)
        start_dt = None
        end_dt = None
        if config.horizon_start_period_id:
            if config.horizon_start_period_id not in period_by_id:
                return ProductionScheduleResult(
                    success=False,
                    solver_status="INVALID_HORIZON_BOUND",
                    schedule_version_id=config.schedule_version_id,
                    diagnostics=[
                        f"Start period '{config.horizon_start_period_id}' does not belong to calendar '{selected_cal.name}'."
                    ],
                )
            start_dt = period_by_id[config.horizon_start_period_id].start_datetime
            periods = [p for p in periods if p.start_datetime >= start_dt]
        if config.horizon_end_period_id:
            if config.horizon_end_period_id not in period_by_id:
                return ProductionScheduleResult(
                    success=False,
                    solver_status="INVALID_HORIZON_BOUND",
                    schedule_version_id=config.schedule_version_id,
                    diagnostics=[
                        f"End period '{config.horizon_end_period_id}' does not belong to calendar '{selected_cal.name}'."
                    ],
                )
            end_dt = period_by_id[config.horizon_end_period_id].start_datetime
            periods = [p for p in periods if p.start_datetime <= end_dt]

        if start_dt is not None and end_dt is not None and start_dt > end_dt:
            return ProductionScheduleResult(
                success=False,
                solver_status="INVALID_HORIZON_BOUND",
                schedule_version_id=config.schedule_version_id,
                diagnostics=["horizon_start_period_id must be on or before horizon_end_period_id."],
            )

        if not periods:
            return ProductionScheduleResult(
                success=False,
                solver_status="EMPTY_HORIZON",
                schedule_version_id=config.schedule_version_id,
                diagnostics=["No periods fall within the specified horizon bounds."],
            )

        # 2. Load mining resources & effective ResourcePeriodParameters capacities
        all_resources: List[Resource] = (
            db.query(Resource)
            .filter(Resource.site_id == config.site_id)
            .order_by(Resource.name.asc())
            .all()
        )
        mining_resources = [
            r
            for r in all_resources
            if (r.resource_type or "").strip().lower() in MINING_RESOURCE_TYPES
            and (r.base_rate or 0.0) > 0.0
        ]
        if not mining_resources:
            mining_resources = [r for r in all_resources if (r.base_rate or 0.0) > 0.0]

        if not mining_resources:
            return ProductionScheduleResult(
                success=False,
                solver_status="NO_RESOURCES",
                schedule_version_id=config.schedule_version_id,
                diagnostics=["No active mining resources with positive base_rate."],
            )

        period_ids = [p.period_id for p in periods]
        res_ids = [r.resource_id for r in mining_resources]
        rp_rows = (
            db.query(ResourcePeriodParameters)
            .filter(
                ResourcePeriodParameters.resource_id.in_(res_ids),
                ResourcePeriodParameters.period_id.in_(period_ids),
            )
            .all()
        )
        rp_map: Dict[Tuple[str, str], ResourcePeriodParameters] = {
            (rp.resource_id, rp.period_id): rp for rp in rp_rows
        }

        cap: Dict[Tuple[int, int], float] = {}
        shift_constrained_notes: List[Dict[str, Any]] = []
        for r_idx, res in enumerate(mining_resources):
            base_rate = float(res.base_rate or 0.0)
            for t_idx, period in enumerate(periods):
                if not period.is_working_period or period.is_maintenance_window:
                    cap[(r_idx, t_idx)] = 0.0
                    continue
                p_hrs = max(0.0, float(period.effective_working_hours or 0.0))
                rp = rp_map.get((res.resource_id, period.period_id))
                avail = float(rp.availability_fraction) if rp and rp.availability_fraction is not None else 1.0
                util = float(rp.utilisation_fraction) if rp and rp.utilisation_fraction is not None else 1.0
                eff = float(rp.efficiency_fraction) if rp and rp.efficiency_fraction is not None else 1.0
                rf = float(rp.rate_factor) if rp and rp.rate_factor is not None else 1.0
                eff_cap = max(0.0, base_rate * p_hrs * avail * util * eff * rf)
                cap[(r_idx, t_idx)] = eff_cap
                if rp is not None and avail < 0.999:
                    shift_constrained_notes.append(
                        {
                            "constraint": f"Shift-manned availability ({res.name} @ {period.name})",
                            "availability_fraction": round(avail, 4),
                            "effective_capacity_tonnes": round(eff_cap, 2),
                            "notes": rp.notes,
                        }
                    )

        # 3. Load non-locked ActivityAreas & expand slice_states
        areas: List[ActivityArea] = (
            db.query(ActivityArea)
            .filter(
                ActivityArea.site_id == config.site_id,
                ActivityArea.is_locked.is_(False),
            )
            .order_by(ActivityArea.priority.desc(), ActivityArea.name.asc())
            .all()
        )
        material_types: Dict[str, MaterialType] = {
            m.material_type_id: m
            for m in db.query(MaterialType)
            .filter(MaterialType.site_id == config.site_id)
            .all()
        }
        default_activity = (
            db.query(Activity)
            .filter(Activity.site_id == config.site_id)
            .first()
        )

        slices: List[_SliceItem] = []
        area_slice_indices: Dict[str, List[int]] = defaultdict(list)

        for area in areas:
            raw_slices = area.slice_states if isinstance(area.slice_states, list) else []
            sorted_raw = sorted(
                enumerate(raw_slices),
                key=lambda item: int(
                    item[1].get("slice_index", item[1].get("index", item[0]))
                    if isinstance(item[1], dict)
                    else item[0]
                ),
            )
            for pos, sl in sorted_raw:
                if not isinstance(sl, dict):
                    continue
                if str(sl.get("status", "")).lower() in {"complete", "completed", "mined"}:
                    continue
                tonnes = self._extract_slice_tonnes(sl)
                if tonnes <= 1e-6:
                    continue
                qvec = sl.get("quality_vector") or sl.get("quality") or {}
                if not isinstance(qvec, dict):
                    qvec = {}
                sl_idx = int(sl.get("slice_index", sl.get("index", pos)))
                is_coal = self._infer_is_coal(sl, material_types, qvec)
                mat_id = sl.get("material_type_id")
                if mat_id not in material_types:
                    mat_id = None
                global_idx = len(slices)
                slices.append(
                    _SliceItem(
                        idx=global_idx,
                        area_id=area.area_id,
                        area_name=area.name,
                        activity_id=area.activity_id or (default_activity.activity_id if default_activity else None),
                        slice_index=sl_idx,
                        tonnes=tonnes,
                        material_type_id=mat_id,
                        quality_vector=qvec,
                        priority=int(area.priority or 0),
                        is_coal=is_coal,
                    )
                )
                area_slice_indices[area.area_id].append(global_idx)

        # Resolve valuation deck (explicit config -> latest BudgetScenario -> labeled fallback)
        valuation_source = "default_fallback"
        coal_val = 50.0
        waste_val = 0.0  # Waste has zero revenue by default (Re-Audit C-03)
        waste_credit_note: Optional[str] = None
        discount_rate = (
            float(config.discount_rate_per_period)
            if config.discount_rate_per_period is not None
            else 0.015
        )
        if config.coal_value_per_tonne is not None or config.waste_value_per_tonne is not None:
            coal_val = float(config.coal_value_per_tonne if config.coal_value_per_tonne is not None else 50.0)
            waste_val = float(config.waste_value_per_tonne if config.waste_value_per_tonne is not None else 0.0)
            if waste_val > 0.0:
                waste_credit_note = (
                    f"Explicit positive waste credit (${waste_val:.2f}/t) provided via config; "
                    "verify documented revenue stream."
                )
            valuation_source = "explicit_config"
        else:
            budget_sc = (
                db.query(MineBudgetScenario)
                .filter(MineBudgetScenario.site_id == config.site_id)
                .order_by(MineBudgetScenario.updated_at.desc(), MineBudgetScenario.created_at.desc())
                .first()
            )
            if budget_sc is not None:
                exp_frac = max(0.0, min(1.0, float(budget_sc.export_split_pct or 0.0) / 100.0))
                blended_p = (
                    exp_frac * float(budget_sc.export_price_per_t or 0.0)
                    + (1.0 - exp_frac) * float(budget_sc.domestic_price_per_t or 0.0)
                )
                raw_y = budget_sc.chpp_yield_pct
                eff_y = max(0.0, min(1.0, (float(raw_y) if raw_y is not None else 100.0) / 100.0))
                coal_val = blended_p * eff_y - float(budget_sc.chpp_processing_cost_per_t or 0.0)
                # Waste is a cost, never a positive revenue reward (Re-Audit C-03)
                waste_val = 0.0
                ppy = max(1.0, float(budget_sc.periods_per_year or 4.0))
                if config.discount_rate_per_period is None:
                    discount_rate = max(
                        0.0,
                        (1.0 + float(budget_sc.discount_rate_pct or 0.0) / 100.0) ** (1.0 / ppy) - 1.0,
                    )
                valuation_source = f"budget_scenario:{budget_sc.scenario_id}"

        priority_weight = 0.5
        shortfall_penalty_rate = 80.0
        excess_penalty_rate = 20.0
        if config.objective_profile_id:
            obj_profile = (
                db.query(ObjectiveProfile)
                .filter(ObjectiveProfile.profile_id == config.objective_profile_id)
                .first()
            )
            if obj_profile is not None:
                w = obj_profile.weights or {}
                ps = obj_profile.penalty_scales or {}
                if isinstance(w.get("maximize_value"), (int, float)):
                    priority_weight = max(0.0, float(w["maximize_value"]) / 100.0)
                if isinstance(ps.get("demand_shortfall"), (int, float)):
                    shortfall_penalty_rate = max(1.0, float(ps["demand_shortfall"]))
                if isinstance(ps.get("capacity_excess"), (int, float)):
                    excess_penalty_rate = max(1.0, float(ps["capacity_excess"]))

        opening_tonnes = round(sum(s.tonnes for s in slices), 4)

        # 3b. Account for Pinned tasks (validate, lock capacity & deduct slice tonnage)
        all_version_tasks: List[Task] = (
            db.query(Task)
            .filter(Task.schedule_version_id == config.schedule_version_id)
            .all()
        )
        pinned_tasks = [
            t for t in all_version_tasks if (t.status or "").strip().lower() == "pinned"
        ]
        res_idx_by_id = {r.resource_id: idx for idx, r in enumerate(mining_resources)}
        period_idx_by_id = {p.period_id: idx for idx, p in enumerate(periods)}
        res_cost_by_id = {r.resource_id: float(r.cost_per_tonne or 0.0) for r in all_resources}

        pinned_count = len(pinned_tasks)
        pinned_total_tonnes = 0.0
        pinned_coal_tonnes = 0.0
        pinned_waste_tonnes = 0.0
        pinned_cost = 0.0
        pinned_benefit = 0.0
        pinned_by_period_total: Dict[int, float] = defaultdict(float)
        pinned_by_period_coal: Dict[int, float] = defaultdict(float)
        pinned_slice_periods: List[Tuple[str, int, int, float]] = []  # (area_id, slice_index, t_idx, qty)
        pinned_area_period_qty: Dict[Tuple[str, int], float] = defaultdict(float)

        for pt in pinned_tasks:
            qty = max(0.0, float(pt.planned_quantity or 0.0))
            if qty <= 1e-6:
                continue
            if not pt.period_id or pt.period_id not in period_idx_by_id:
                return ProductionScheduleResult(
                    success=False,
                    solver_status="INVALID_PIN",
                    schedule_version_id=config.schedule_version_id,
                    opening_tonnes=opening_tonnes,
                    unmined_closing_tonnes=opening_tonnes,
                    valuation_source=valuation_source,
                    diagnostics=[
                        f"Pinned task '{pt.task_id}' references period '{pt.period_id}' outside the scheduling horizon."
                    ],
                )
            if not pt.activity_area_id or pt.activity_area_id not in area_slice_indices:
                return ProductionScheduleResult(
                    success=False,
                    solver_status="INVALID_PIN",
                    schedule_version_id=config.schedule_version_id,
                    opening_tonnes=opening_tonnes,
                    unmined_closing_tonnes=opening_tonnes,
                    valuation_source=valuation_source,
                    diagnostics=[
                        f"Pinned task '{pt.task_id}' references unresolvable activity area '{pt.activity_area_id}'."
                    ],
                )
            if not pt.resource_id or pt.resource_id not in res_idx_by_id:
                return ProductionScheduleResult(
                    success=False,
                    solver_status="INVALID_PIN",
                    schedule_version_id=config.schedule_version_id,
                    opening_tonnes=opening_tonnes,
                    unmined_closing_tonnes=opening_tonnes,
                    valuation_source=valuation_source,
                    diagnostics=[
                        f"Pinned task '{pt.task_id}' requires a valid mining resource_id (got '{pt.resource_id}')."
                    ],
                )

            r_idx = res_idx_by_id[pt.resource_id]
            t_idx = period_idx_by_id[pt.period_id]
            avail_cap = cap.get((r_idx, t_idx), 0.0)
            if qty > avail_cap + 1e-4:
                return ProductionScheduleResult(
                    success=False,
                    solver_status="INVALID_PIN",
                    schedule_version_id=config.schedule_version_id,
                    opening_tonnes=opening_tonnes,
                    unmined_closing_tonnes=opening_tonnes,
                    valuation_source=valuation_source,
                    diagnostics=[
                        f"Pinned task '{pt.task_id}' ({qty:.2f}t) exceeds remaining resource capacity ({avail_cap:.2f}t) in period '{periods[t_idx].name}'."
                    ],
                )
            cap[(r_idx, t_idx)] = max(0.0, avail_cap - qty)

            from .material_classification import parse_strict_bool

            tags = pt.kpi_tags if isinstance(pt.kpi_tags, dict) else {}
            raw_tag_is_coal = tags.get("is_coal")
            parsed_tag_is_coal = parse_strict_bool(raw_tag_is_coal) if raw_tag_is_coal is not None else None
            rem = qty
            cand_indices = list(area_slice_indices[pt.activity_area_id])
            pref_sl = tags.get("slice_index")
            if pref_sl is not None:
                cand_indices.sort(
                    key=lambda s_i: 0 if slices[s_i].slice_index == pref_sl else 1
                )
            pt_coal = 0.0
            pt_waste = 0.0
            for s_i in cand_indices:
                if rem <= 1e-6:
                    break
                avail_sl = slices[s_i].tonnes
                if avail_sl <= 1e-6:
                    continue
                take = min(avail_sl, rem)
                slices[s_i].tonnes = max(0.0, avail_sl - take)
                rem -= take
                is_coal_sl = parsed_tag_is_coal if parsed_tag_is_coal is not None else slices[s_i].is_coal
                if is_coal_sl:
                    pt_coal += take
                else:
                    pt_waste += take
                pinned_slice_periods.append((pt.activity_area_id, slices[s_i].slice_index, t_idx, take))
                pinned_area_period_qty[(pt.activity_area_id, t_idx)] += take

            if rem > 1e-4:
                return ProductionScheduleResult(
                    success=False,
                    solver_status="INVALID_PIN",
                    schedule_version_id=config.schedule_version_id,
                    opening_tonnes=opening_tonnes,
                    unmined_closing_tonnes=opening_tonnes,
                    valuation_source=valuation_source,
                    diagnostics=[
                        f"Pinned task '{pt.task_id}' ({qty:.2f}t) exceeds available tonnage in area '{pt.activity_area_id}' by {rem:.2f}t."
                    ],
                )

            pinned_total_tonnes += qty
            pinned_coal_tonnes += pt_coal
            pinned_waste_tonnes += pt_waste
            unit_c = res_cost_by_id.get(pt.resource_id or "", 0.0)
            pinned_cost += qty * unit_c
            pinned_benefit += pt_coal * coal_val + pt_waste * waste_val
            pinned_by_period_total[t_idx] += qty
            pinned_by_period_coal[t_idx] += pt_coal

        # Snapshot pre-pin totals & vertical slice ordering BEFORE deleting fully-pinned slices (PROD-03)
        orig_slice_tonnes: Dict[Tuple[str, int], float] = {
            (s_it.area_id, s_it.slice_index): float(s_it.tonnes)
            + sum(q for aid, s_idx_p, _t_p, q in pinned_slice_periods if aid == s_it.area_id and s_idx_p == s_it.slice_index)
            for s_it in slices
        }
        orig_area_slice_order: Dict[str, List[int]] = {}
        for aid, s_list in area_slice_indices.items():
            orig_area_slice_order[aid] = [slices[s_i].slice_index for s_i in s_list]
        orig_area_total: Dict[str, float] = defaultdict(float)
        for (aid, _si), tot_q in orig_slice_tonnes.items():
            orig_area_total[aid] += tot_q
        pinned_by_slice_period: Dict[Tuple[str, int, int], float] = defaultdict(float)
        for aid, s_idx_p, t_p, q in pinned_slice_periods:
            pinned_by_slice_period[(aid, s_idx_p, t_p)] += q

        if pinned_tasks:
            remaining_slices: List[_SliceItem] = []
            area_slice_indices = defaultdict(list)
            for s_item in slices:
                if s_item.tonnes <= 1e-6:
                    continue
                s_item.idx = len(remaining_slices)
                remaining_slices.append(s_item)
                area_slice_indices[s_item.area_id].append(s_item.idx)
            slices = remaining_slices

        # 4. Load active PrecedenceRules & HorizonTargets BEFORE PINNED_ONLY return (PROD-R1, PROD-R2, PROD-R4)
        all_prec_rules: List[PrecedenceRule] = (
            db.query(PrecedenceRule)
            .filter(
                PrecedenceRule.site_id == config.site_id,
                PrecedenceRule.is_active.is_(True),
            )
            .all()
        )
        prec_rules = [
            pr for pr in all_prec_rules
            if pr.predecessor_area_id is not None
            and pr.successor_area_id is not None
            and pr.predecessor_area_id != pr.successor_area_id
        ]
        self_area_prec_rules = [
            pr for pr in all_prec_rules
            if pr.predecessor_area_id is not None
            and pr.successor_area_id is not None
            and pr.predecessor_area_id == pr.successor_area_id
        ]
        unsupported_prec_rules = [
            pr for pr in all_prec_rules
            if pr.predecessor_area_id is None or pr.successor_area_id is None
        ]

        # Validate pinned tasks against BOTH explicit area-to-area precedence rules
        # AND original vertical slice order (PROD-03, PROD-R1) — even when zero unpinned slices remain!
        if pinned_area_period_qty and prec_rules:
            for pr in prec_rules:
                pred_id = pr.predecessor_area_id
                succ_id = pr.successor_area_id
                lag = max(0, int(pr.lag_periods or 0))
                if (pr.rule_type or "").strip().lower() != "start_start":
                    lag = max(1, lag)
                raw_min_pct = pr.min_completion_pct
                min_frac = max(0.01, min(1.0, (float(raw_min_pct) if raw_min_pct is not None else 100.0) / 100.0))
                succ_pin_periods = [t_i for (aid, t_i), q_p in pinned_area_period_qty.items() if aid == succ_id and q_p > 1e-6]
                if not succ_pin_periods:
                    continue
                pred_orig_tot = orig_area_total.get(pred_id, 0.0)
                pred_rem_unpinned = sum(slices[s_i].tonnes for s_i in area_slice_indices.get(pred_id, []))
                for t_succ in succ_pin_periods:
                    req_t = t_succ - lag
                    if req_t < 0 and pred_orig_tot > 1e-6:
                        return ProductionScheduleResult(
                            success=False,
                            solver_status="INVALID_PIN",
                            schedule_version_id=config.schedule_version_id,
                            opening_tonnes=opening_tonnes,
                            unmined_closing_tonnes=opening_tonnes,
                            valuation_source=valuation_source,
                            diagnostics=[
                                f"Pinned task in successor area '{succ_id}' at period '{periods[t_succ].name}' "
                                f"violates PrecedenceRule '{pr.name}' (lag={lag})."
                            ],
                        )
                    pred_pinned_by_req = sum(
                        q_p for (aid, t_i), q_p in pinned_area_period_qty.items()
                        if aid == pred_id and t_i <= req_t
                    )
                    pred_pinned_after_req = sum(
                        q_p for (aid, t_i), q_p in pinned_area_period_qty.items()
                        if aid == pred_id and t_i > req_t
                    )
                    max_possible_by_req = max(0.0, pred_orig_tot - pred_pinned_after_req)
                    if pred_orig_tot > 1e-6 and (
                        (pred_rem_unpinned <= 1e-6 and pred_pinned_by_req + 1e-4 < min_frac * pred_orig_tot)
                        or (max_possible_by_req + 1e-4 < min_frac * pred_orig_tot)
                    ):
                        return ProductionScheduleResult(
                            success=False,
                            solver_status="INVALID_PIN",
                            schedule_version_id=config.schedule_version_id,
                            opening_tonnes=opening_tonnes,
                            unmined_closing_tonnes=opening_tonnes,
                            valuation_source=valuation_source,
                            diagnostics=[
                                f"Pinned task in successor area '{succ_id}' at period '{periods[t_succ].name}' "
                                f"violates PrecedenceRule '{pr.name}': predecessor can complete at most "
                                f"{(pred_pinned_by_req if pred_rem_unpinned <= 1e-6 else max_possible_by_req):.1f}t "
                                f"of required {min_frac * pred_orig_tot:.1f}t by period end."
                            ],
                        )

        # Validate pinned successor slices against original vertical slice order (PROD-03, PROD-R1).
        if pinned_by_slice_period:
            for aid, sl_order in orig_area_slice_order.items():
                for pos in range(len(sl_order) - 1):
                    prev_si = sl_order[pos]
                    next_si = sl_order[pos + 1]
                    succ_ts = [t_p for (a_p, si_p, t_p), q in pinned_by_slice_period.items() if a_p == aid and si_p == next_si and q > 1e-6]
                    if not succ_ts:
                        continue
                    prev_orig = orig_slice_tonnes.get((aid, prev_si), 0.0)
                    prev_rem = sum(s.tonnes for s in slices if s.area_id == aid and s.slice_index == prev_si)
                    for t_succ in succ_ts:
                        req_t = t_succ - 1
                        if req_t < 0 and prev_orig > 1e-6:
                            return ProductionScheduleResult(
                                success=False,
                                solver_status="INVALID_PIN",
                                schedule_version_id=config.schedule_version_id,
                                opening_tonnes=opening_tonnes,
                                unmined_closing_tonnes=opening_tonnes,
                                valuation_source=valuation_source,
                                diagnostics=[
                                    f"Pinned task on slice {next_si} of area '{aid}' in period '{periods[t_succ].name}' "
                                    f"violates vertical precedence (slice {prev_si} cannot finish before period 0)."
                                ],
                            )
                        prev_pin_by_req = sum(
                            q for (a_p, si_p, t_p), q in pinned_by_slice_period.items()
                            if a_p == aid and si_p == prev_si and t_p <= req_t
                        )
                        prev_pin_after_req = sum(
                            q for (a_p, si_p, t_p), q in pinned_by_slice_period.items()
                            if a_p == aid and si_p == prev_si and t_p > req_t
                        )
                        if prev_orig > 1e-6 and (
                            (prev_rem <= 1e-6 and prev_pin_by_req + 1e-4 < prev_orig)
                            or (prev_orig - prev_pin_after_req + 1e-4 < prev_orig)
                        ):
                            return ProductionScheduleResult(
                                success=False,
                                solver_status="INVALID_PIN",
                                schedule_version_id=config.schedule_version_id,
                                opening_tonnes=opening_tonnes,
                                unmined_closing_tonnes=opening_tonnes,
                                valuation_source=valuation_source,
                                diagnostics=[
                                    f"Pinned task on slice {next_si} of area '{aid}' violates vertical precedence: "
                                    f"predecessor slice {prev_si} cannot finish {prev_orig:.1f}t before period '{periods[t_succ].name}'."
                                ],
                            )

        # PROD-R4: Site-check explicit planning_horizon_id; PROD-R2: check overlap ambiguity BEFORE PINNED_ONLY!
        if config.planning_horizon_id:
            hz = (
                db.query(PlanningHorizon)
                .filter(
                    PlanningHorizon.horizon_id == config.planning_horizon_id,
                    PlanningHorizon.site_id == config.site_id,
                )
                .first()
            )
            if hz is None:
                return ProductionScheduleResult(
                    success=False,
                    solver_status="INVALID_PLANNING_HORIZON",
                    schedule_version_id=config.schedule_version_id,
                    opening_tonnes=opening_tonnes,
                    unmined_closing_tonnes=opening_tonnes,
                    valuation_source=valuation_source,
                    diagnostics=[
                        f"PlanningHorizon '{config.planning_horizon_id}' not found for site '{config.site_id}'."
                    ],
                )
            horizon_ids = [hz.horizon_id]
        else:
            horizon_ids = [
                h.horizon_id
                for h in db.query(PlanningHorizon)
                .filter(PlanningHorizon.site_id == config.site_id)
                .all()
            ]
        target_by_period: Dict[str, HorizonTarget] = {}
        if horizon_ids:
            all_hts = (
                db.query(HorizonTarget)
                .filter(
                    HorizonTarget.horizon_id.in_(horizon_ids),
                    HorizonTarget.period_id.in_(period_ids),
                )
                .all()
            )
            seen_per_hz: Dict[str, List[str]] = defaultdict(list)
            seen_hz_period_count: Dict[Tuple[str, str], int] = defaultdict(int)
            for ht in all_hts:
                if ht.period_id:
                    seen_per_hz[ht.period_id].append(ht.horizon_id)
                    seen_hz_period_count[(ht.horizon_id, ht.period_id)] += 1
            dups_same_hz = sorted(
                f"{hid}@{pid}" for (hid, pid), cnt in seen_hz_period_count.items() if cnt > 1
            )
            if dups_same_hz:
                return ProductionScheduleResult(
                    success=False,
                    solver_status="DUPLICATE_HORIZON_TARGET",
                    schedule_version_id=config.schedule_version_id,
                    opening_tonnes=opening_tonnes,
                    unmined_closing_tonnes=opening_tonnes,
                    valuation_source=valuation_source,
                    diagnostics=[
                        f"Duplicate HorizonTarget rows within the same horizon for {dups_same_hz}."
                    ],
                )
            overlaps = {pid: hzs for pid, hzs in seen_per_hz.items() if len(set(hzs)) > 1}
            if overlaps and not config.planning_horizon_id:
                return ProductionScheduleResult(
                    success=False,
                    solver_status="AMBIGUOUS_HORIZON_TARGETS",
                    schedule_version_id=config.schedule_version_id,
                    opening_tonnes=opening_tonnes,
                    unmined_closing_tonnes=opening_tonnes,
                    valuation_source=valuation_source,
                    diagnostics=[
                        f"Overlapping PlanningHorizon targets for period(s) {sorted(overlaps.keys())}; "
                        "specify planning_horizon_id explicitly."
                    ],
                )
            for ht in all_hts:
                if ht.period_id:
                    target_by_period[ht.period_id] = ht

        if not slices:
            if pinned_tasks:
                db.query(DecisionExplanation).filter(
                    DecisionExplanation.schedule_version_id == config.schedule_version_id
                ).delete(synchronize_session=False)
                sr_pin = round(pinned_waste_tonnes / pinned_coal_tonnes, 3) if pinned_coal_tonnes > 0 else None
                # Evaluate validated HorizonTargets in PINNED_ONLY mode (PROD-04, PROD-R2)
                pin_penalty = 0.0
                pin_pen_breakdown: List[Dict[str, Any]] = []
                for t_idx_p, per_p in enumerate(periods):
                    ht_p = target_by_period.get(per_p.period_id)
                    if ht_p is None:
                        continue
                    use_total_p = ht_p.target_total_tonnes is not None
                    t_val_p = ht_p.target_total_tonnes if use_total_p else ht_p.target_ore_tonnes
                    if t_val_p is None or float(t_val_p) < 0:
                        continue
                    actual_p = pinned_by_period_total.get(t_idx_p, 0.0) if use_total_p else pinned_by_period_coal.get(t_idx_p, 0.0)
                    diff_p = actual_p - float(t_val_p)
                    if diff_p < -1e-2:
                        pen_p = round((-diff_p) * shortfall_penalty_rate, 2)
                        pin_penalty += pen_p
                        pin_pen_breakdown.append({"objective": f"Shortfall ({per_p.name})", "deviation_tonnes": round(diff_p, 2), "penalty": pen_p})
                    elif diff_p > 1e-2:
                        pen_p = round(diff_p * excess_penalty_rate, 2)
                        pin_penalty += pen_p
                        pin_pen_breakdown.append({"objective": f"Excess ({per_p.name})", "deviation_tonnes": round(diff_p, 2), "penalty": pen_p})
                pin_mass_ok = abs(opening_tonnes - pinned_total_tonnes) <= 1e-2
                msg = (
                    f"Retained {pinned_count} pinned task(s) ({pinned_total_tonnes:,.1f} t total); "
                    "no remaining unscheduled slices."
                )
                db.add(
                    DecisionExplanation(
                        explanation_id=str(uuid.uuid4()),
                        schedule_version_id=config.schedule_version_id,
                        period_id=periods[0].period_id,
                        decision_type="ResourceAssignment",
                        summary_text=msg,
                        binding_constraints=[],
                        penalty_breakdown=pin_pen_breakdown,
                        total_penalty=round(pin_penalty, 2),
                        sensitivity_notes=f"{pinned_count} pinned tasks preserved.",
                    )
                )
                version.run_diagnostics_summary = {
                    "solver": "PINNED_ONLY",
                    "status": "OPTIMAL",
                    "tasks_created": pinned_count,
                    "pinned_tasks_preserved": pinned_count,
                    "total_tonnes": round(pinned_total_tonnes, 2),
                    "coal_tonnes": round(pinned_coal_tonnes, 2),
                    "waste_tonnes": round(pinned_waste_tonnes, 2),
                    "stripping_ratio": sr_pin,
                    "total_penalty": round(pin_penalty, 2),
                    "mass_conservation_verified": pin_mass_ok,
                    "valuation_source": valuation_source,
                    "warnings": [],
                }
                if cancel_check is not None and cancel_check():
                    db.rollback()
                    return ProductionScheduleResult(
                        success=False,
                        solver_status="CANCELLED",
                        schedule_version_id=config.schedule_version_id,
                        resolved_calendar_id=selected_cal.calendar_id,
                        resolved_horizon_start_period_id=periods[0].period_id,
                        resolved_horizon_end_period_id=periods[-1].period_id,
                        diagnostics=["Optimization cancelled before commit."],
                    )
                # Re-check version status right before flush/commit in PINNED_ONLY path too (JOB-9-03)
                sv_pin_q = db.query(ScheduleVersion.status).filter(
                    ScheduleVersion.version_id == config.schedule_version_id
                )
                if db.get_bind() is not None and db.get_bind().dialect.name == "postgresql":
                    sv_pin_q = sv_pin_q.with_for_update()
                fresh_pin_status = sv_pin_q.scalar()
                if fresh_pin_status is None or str(fresh_pin_status).strip().lower() in {"published", "archived"}:
                    db.rollback()
                    raise PermissionError(
                        f"Cannot commit optimization results into {fresh_pin_status} schedule version."
                    )
                if commit:
                    db.commit()
                else:
                    db.flush()
                return ProductionScheduleResult(
                    success=True,
                    solver_status="PINNED_ONLY",
                    schedule_version_id=config.schedule_version_id,
                    tasks_created=pinned_count,
                    flows_created=0,
                    total_tonnes=round(pinned_total_tonnes, 2),
                    coal_tonnes=round(pinned_coal_tonnes, 2),
                    waste_tonnes=round(pinned_waste_tonnes, 2),
                    total_cost=round(pinned_cost, 2),
                    total_benefit=round(pinned_benefit, 2),
                    total_penalty=round(pin_penalty, 2),
                    opening_tonnes=round(opening_tonnes, 2),
                    unmined_closing_tonnes=round(max(0.0, opening_tonnes - pinned_total_tonnes), 2),
                    mass_conservation_verified=pin_mass_ok,
                    valuation_source=valuation_source,
                    explanation_count=1,
                    resolved_calendar_id=selected_cal.calendar_id,
                    resolved_horizon_start_period_id=periods[0].period_id,
                    resolved_horizon_end_period_id=periods[-1].period_id,
                    diagnostics=[msg],
                )
            return ProductionScheduleResult(
                success=False,
                solver_status="NO_MINING_SLICES",
                schedule_version_id=config.schedule_version_id,
                diagnostics=["No unlocked ActivityArea slices with positive tonnes found."],
            )

        # Collect applicable precedence links (H-08: walk ORIGINAL slice order so fully-pinned
        # predecessor slices are NEVER skipped!)
        rem_slice_by_key: Dict[Tuple[str, int], int] = {
            (s_it.area_id, s_it.slice_index): s_it.idx for s_it in slices
        }
        vertical_pairs: List[Tuple[int, int]] = []
        pinned_pred_to_unpinned_succ: List[Tuple[int, int]] = []  # (t_done_prev, next_rem_idx)
        for aid, sl_order in orig_area_slice_order.items():
            for pos in range(len(sl_order) - 1):
                prev_si = sl_order[pos]
                next_si = sl_order[pos + 1]
                prev_rem_idx = rem_slice_by_key.get((aid, prev_si))
                next_rem_idx = rem_slice_by_key.get((aid, next_si))
                if next_rem_idx is None:
                    continue
                if prev_rem_idx is not None:
                    vertical_pairs.append((prev_rem_idx, next_rem_idx))
                else:
                    # Fully-pinned predecessor: next slice may ONLY start strictly AFTER prev finishes!
                    prev_pin_ts = [
                        t_p
                        for (a_p, si_p, t_p), q in pinned_by_slice_period.items()
                        if a_p == aid and si_p == prev_si and q > 1e-6
                    ]
                    if prev_pin_ts:
                        pinned_pred_to_unpinned_succ.append((max(prev_pin_ts), next_rem_idx))

        valid_prec_rules = [
            pr
            for pr in prec_rules
            if pr.predecessor_area_id in orig_area_total
            and pr.successor_area_id in orig_area_total
            and pr.predecessor_area_id != pr.successor_area_id
        ]

        # 5. Construct OR-Tools MILP
        has_binaries = bool(vertical_pairs or valid_prec_rules or pinned_by_slice_period)
        solver, solver_name = self._create_solver(has_binaries=has_binaries)
        time_limit = config.time_limit_seconds
        if time_limit is None:
            time_limit = 5.0 if config.mode == "fast" else 30.0
        solver.SetTimeLimit(int(max(1.0, float(time_limit)) * 1000))

        num_periods = len(periods)
        num_res = len(mining_resources)

        x: Dict[Tuple[int, int, int], Any] = {}
        for s_item in slices:
            for r_idx in range(num_res):
                for t_idx in range(num_periods):
                    c = cap[(r_idx, t_idx)]
                    if c > 1e-6:
                        ub = min(s_item.tonnes, c)
                        x[(s_item.idx, r_idx, t_idx)] = solver.NumVar(
                            0.0, ub, f"x_s{s_item.idx}_r{r_idx}_t{t_idx}"
                        )

        # Constraint A: Slice mass conservation (with zero-capacity feasibility check — Re-Audit #24)
        unschedulable_tonnes = 0.0
        for s_item in slices:
            vars_s = [
                x[(s_item.idx, r_idx, t_idx)]
                for r_idx in range(num_res)
                for t_idx in range(num_periods)
                if (s_item.idx, r_idx, t_idx) in x
            ]
            if vars_s:
                if config.enforce_full_extraction:
                    solver.Add(sum(vars_s) == s_item.tonnes)
                else:
                    solver.Add(sum(vars_s) <= s_item.tonnes)
            elif s_item.tonnes > 1e-6:
                if config.enforce_full_extraction:
                    from .observability import record_domain_event

                    record_domain_event(
                        "solver_infeasible_no_capacity",
                        site_id=getattr(config, "site_id", None),
                        details={"schedule_version_id": config.schedule_version_id, "slice": f"{s_item.area_name}#{s_item.slice_index}"},
                        metric_name="solver_infeasible_total",
                    )
                    return ProductionScheduleResult(
                        success=False,
                        solver_status="INFEASIBLE_NO_CAPACITY",
                        schedule_version_id=config.schedule_version_id,
                        opening_tonnes=opening_tonnes,
                        unmined_closing_tonnes=opening_tonnes,
                        mass_conservation_verified=False,
                        valuation_source=valuation_source,
                        diagnostics=[
                            f"Slice '{s_item.area_name}#{s_item.slice_index}' ({s_item.tonnes:.2f}t) "
                            "has zero available resource capacity across the horizon."
                        ],
                    )
                unschedulable_tonnes += s_item.tonnes

        # Constraint B: Resource-period capacity limits (using shift-manned effective hours)
        res_period_vars: Dict[Tuple[int, int], List[Any]] = defaultdict(list)
        for (s_idx, r_idx, t_idx), var in x.items():
            res_period_vars[(r_idx, t_idx)].append(var)
        for (r_idx, t_idx), vars_rt in res_period_vars.items():
            solver.Add(sum(vars_rt) <= cap[(r_idx, t_idx)])

        # Constraint C: Vertical slice sequencing (including pinned successors against unpinned predecessors!)
        done_slice_var: Dict[Tuple[int, int], Any] = {}
        predecessor_slice_ids = {p for p, _ in vertical_pairs}
        # Also include any unpinned slice whose immediate vertical successor is pinned.
        pinned_vert_reqs: List[Tuple[int, int]] = []
        if pinned_by_slice_period:
            for aid, sl_order in orig_area_slice_order.items():
                for pos in range(len(sl_order) - 1):
                    prev_si = sl_order[pos]
                    next_si = sl_order[pos + 1]
                    succ_ts = [t_p for (a_p, si_p, t_p), q in pinned_by_slice_period.items() if a_p == aid and si_p == next_si and q > 1e-6]
                    if not succ_ts:
                        continue
                    for s_i in area_slice_indices.get(aid, []):
                        if slices[s_i].slice_index == prev_si:
                            predecessor_slice_ids.add(s_i)
                            for t_s in succ_ts:
                                if t_s - 1 >= 0:
                                    pinned_vert_reqs.append((s_i, t_s - 1))

        for s_prev_idx in predecessor_slice_ids:
            s_prev = slices[s_prev_idx]
            target_prev = orig_slice_tonnes.get((s_prev.area_id, s_prev.slice_index), s_prev.tonnes)
            cum_expr: Any = 0.0
            for t_idx in range(num_periods):
                if pinned_by_slice_period:
                    cum_expr = cum_expr + pinned_by_slice_period.get((s_prev.area_id, s_prev.slice_index, t_idx), 0.0)
                vars_t = [
                    x[(s_prev_idx, r_idx, t_idx)]
                    for r_idx in range(num_res)
                    if (s_prev_idx, r_idx, t_idx) in x
                ]
                if vars_t:
                    cum_expr = cum_expr + sum(vars_t)
                d_var = solver.BoolVar(f"done_s{s_prev_idx}_t{t_idx}")
                done_slice_var[(s_prev_idx, t_idx)] = d_var
                solver.Add(cum_expr >= target_prev * d_var)

        for s_prev_idx, req_tp in pinned_vert_reqs:
            solver.Add(done_slice_var[(s_prev_idx, req_tp)] == 1)

        for s_prev_idx, s_next_idx in vertical_pairs:
            s_next = slices[s_next_idx]
            for t_idx in range(num_periods):
                vars_next_t = [
                    x[(s_next_idx, r_idx, t_idx)]
                    for r_idx in range(num_res)
                    if (s_next_idx, r_idx, t_idx) in x
                ]
                if vars_next_t:
                    # Strict prior-period finish-to-start (no same-period loophole — PROD-03)
                    if t_idx == 0:
                        solver.Add(sum(vars_next_t) == 0)
                    else:
                        solver.Add(
                            sum(vars_next_t) <= s_next.tonnes * done_slice_var[(s_prev_idx, t_idx - 1)]
                        )

        # H-08: Enforce strict prior-period start after fully-pinned predecessor slices!
        for t_done_prev, s_next_idx in pinned_pred_to_unpinned_succ:
            for t_idx in range(min(num_periods, t_done_prev + 1)):
                vars_next_t = [
                    x[(s_next_idx, r_idx, t_idx)]
                    for r_idx in range(num_res)
                    if (s_next_idx, r_idx, t_idx) in x
                ]
                if vars_next_t:
                    solver.Add(sum(vars_next_t) == 0)

        # Constraint D: Explicit PrecedenceRule constraints (includes pinned tonnages & fully-pinned predecessors — PROD-03)
        area_done_var: Dict[Tuple[str, float, int], Any] = {}
        for pr in valid_prec_rules:
            pred_id = pr.predecessor_area_id
            succ_id = pr.successor_area_id
            raw_min_pct = pr.min_completion_pct
            min_frac = max(0.01, min(1.0, (float(raw_min_pct) if raw_min_pct is not None else 100.0) / 100.0))
            lag = max(0, int(pr.lag_periods or 0))
            if (pr.rule_type or "").strip().lower() != "start_start":
                lag = max(1, lag)
            key_prefix = (pred_id, round(min_frac, 4))

            if (key_prefix[0], key_prefix[1], 0) not in area_done_var:
                pred_slices = area_slice_indices.get(pred_id, [])
                pred_total = orig_area_total.get(pred_id, sum(slices[s_i].tonnes for s_i in pred_slices))
                cum_pred: Any = 0.0
                for t_idx in range(num_periods):
                    cum_pred = cum_pred + pinned_area_period_qty.get((pred_id, t_idx), 0.0)
                    vars_pt = [
                        x[(s_i, r_idx, t_idx)]
                        for s_i in pred_slices
                        for r_idx in range(num_res)
                        if (s_i, r_idx, t_idx) in x
                    ]
                    if vars_pt:
                        cum_pred = cum_pred + sum(vars_pt)
                    ad_var = solver.BoolVar(f"adone_{pred_id[:8]}_{int(min_frac*100)}_t{t_idx}")
                    area_done_var[(pred_id, round(min_frac, 4), t_idx)] = ad_var
                    solver.Add(cum_pred >= min_frac * pred_total * ad_var)

            # Enforce predecessor completion before BOTH unpinned AND pinned successor tasks.
            succ_pin_ts = {
                t_i for (aid, t_i), q_p in pinned_area_period_qty.items()
                if aid == succ_id and q_p > 1e-6
            }
            for t_succ_pin in succ_pin_ts:
                req_tp = t_succ_pin - lag
                if req_tp >= 0:
                    solver.Add(area_done_var[(pred_id, round(min_frac, 4), req_tp)] == 1)

            for s_succ_idx in area_slice_indices.get(succ_id, []):
                s_succ = slices[s_succ_idx]
                for t_idx in range(num_periods):
                    vars_st = [
                        x[(s_succ_idx, r_idx, t_idx)]
                        for r_idx in range(num_res)
                        if (s_succ_idx, r_idx, t_idx) in x
                    ]
                    if not vars_st:
                        continue
                    req_t = t_idx - lag
                    if req_t < 0:
                        solver.Add(sum(vars_st) == 0)
                    else:
                        solver.Add(
                            sum(vars_st)
                            <= s_succ.tonnes * area_done_var[(pred_id, round(min_frac, 4), req_t)]
                        )

        # Constraint E: Soft HorizonTarget tonnage tracking INCLUDING pinned excess (PROD-04, PROD-06)
        shortfall_vars: Dict[int, Any] = {}
        excess_vars: Dict[int, Any] = {}
        target_penalties = 0.0
        for t_idx, period in enumerate(periods):
            ht = target_by_period.get(period.period_id)
            if ht is None:
                continue
            use_total = ht.target_total_tonnes is not None
            target_val = ht.target_total_tonnes if use_total else ht.target_ore_tonnes
            if target_val is None or float(target_val) < 0:
                continue
            pinned_contrib = (
                pinned_by_period_total.get(t_idx, 0.0)
                if use_total
                else pinned_by_period_coal.get(t_idx, 0.0)
            )
            relevant_slices = (
                [s.idx for s in slices]
                if use_total
                else [s.idx for s in slices if s.is_coal]
            )
            vars_t = [
                x[(s_i, r_idx, t_idx)]
                for s_i in relevant_slices
                for r_idx in range(num_res)
                if (s_i, r_idx, t_idx) in x
            ]
            t_target_f = float(target_val)
            sf = solver.NumVar(0.0, max(0.0, t_target_f), f"shortfall_t{t_idx}")
            ex = solver.NumVar(0.0, 1e9, f"excess_t{t_idx}")
            shortfall_vars[t_idx] = sf
            excess_vars[t_idx] = ex
            solver.Add(pinned_contrib + (sum(vars_t) if vars_t else 0.0) + sf - ex == t_target_f)
            target_penalties = target_penalties + shortfall_penalty_rate * sf + excess_penalty_rate * ex

        # Objective: maximize discounted net cashflow - target deviation penalties (PROD-01, PROD-02)
        # Use elapsed-time exponents on variable/hybrid calendars so a 1-day period is not discounted
        # identically to a 1-year period.
        p_durs = [max(0.0, float(p.calculated_duration_hours or 0.0)) for p in periods]
        pos_durs = [d for d in p_durs if d > 1e-6]
        use_elapsed_discount = (
            len(pos_durs) > 1 and (max(pos_durs) / min(pos_durs)) > 1.2
        )
        base_dur_h = (sum(pos_durs) / len(pos_durs)) if pos_durs else 24.0
        t0_dt = periods[0].start_datetime
        period_exponents: List[float] = []
        for idx_p, per_p in enumerate(periods):
            if use_elapsed_discount and per_p.start_datetime is not None and t0_dt is not None:
                elapsed_h = max(0.0, (per_p.start_datetime - t0_dt).total_seconds() / 3600.0)
                period_exponents.append(elapsed_h / max(base_dur_h, 1.0))
            else:
                period_exponents.append(float(idx_p))

        obj = solver.Objective()
        res_cost_by_idx = [float(r.cost_per_tonne or 0.0) for r in mining_resources]
        for (s_idx, r_idx, t_idx), var in x.items():
            s_item = slices[s_idx]
            base_val = coal_val if s_item.is_coal else waste_val
            # Zero monetary priority bonus on waste! Coal priority is a small tie-breaker only.
            priority_bonus = (min(max(s_item.priority, 0), 20) * priority_weight) if s_item.is_coal else 0.0
            discount = 1.0 / ((1.0 + max(0.0, discount_rate)) ** period_exponents[t_idx])
            net_coeff = (base_val - res_cost_by_idx[r_idx] + priority_bonus) * discount
            obj.SetCoefficient(var, net_coeff)
        for sf in shortfall_vars.values():
            obj.SetCoefficient(sf, -shortfall_penalty_rate)
        for ex in excess_vars.values():
            obj.SetCoefficient(ex, -excess_penalty_rate)
        obj.SetMaximization()

        if solver_register_hook is not None:
            solver_register_hook(solver)
        try:
            status_code = solver.Solve()
        finally:
            if solver_register_hook is not None:
                solver_register_hook(None)
        status_map = {
            pywraplp.Solver.OPTIMAL: "OPTIMAL",
            pywraplp.Solver.FEASIBLE: "FEASIBLE",
            pywraplp.Solver.INFEASIBLE: "INFEASIBLE",
            pywraplp.Solver.UNBOUNDED: "UNBOUNDED",
            pywraplp.Solver.ABNORMAL: "ABNORMAL",
            pywraplp.Solver.NOT_SOLVED: "NOT_SOLVED",
        }
        status_name = status_map.get(status_code, "UNKNOWN")
        solved_ok = status_code in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE)

        if not solved_ok:
            from .observability import record_domain_event

            record_domain_event(
                "production_solver_infeasible",
                site_id=config.site_id,
                details={"schedule_version_id": config.schedule_version_id, "status": status_name},
                metric_name="solver_infeasible_total",
            )
            return ProductionScheduleResult(
                success=False,
                solver_status=f"{solver_name}:{status_name}",
                schedule_version_id=config.schedule_version_id,
                opening_tonnes=opening_tonnes,
                unmined_closing_tonnes=opening_tonnes,
                valuation_source=valuation_source,
                diagnostics=[f"OR-Tools {solver_name} returned {status_name}"],
            )

        solver_objective_value = round(float(obj.Value()), 2)

        # 6. Clear existing unpinned tasks & explanations and persist optimized plan
        db.query(Task).filter(
            Task.schedule_version_id == config.schedule_version_id,
            or_(Task.status.is_(None), func.lower(Task.status) != "pinned"),
        ).delete(synchronize_session=False)
        db.query(DecisionExplanation).filter(
            DecisionExplanation.schedule_version_id == config.schedule_version_id
        ).delete(synchronize_session=False)

        tasks_created = 0
        total_tonnes = pinned_total_tonnes
        coal_tonnes = pinned_coal_tonnes
        waste_tonnes = pinned_waste_tonnes
        total_cost = pinned_cost
        total_benefit = pinned_benefit
        total_penalty = 0.0
        explanations_added = 0
        binding_constraints: List[Dict[str, Any]] = []

        usage_rt: Dict[Tuple[int, int], float] = defaultdict(float)

        for (s_idx, r_idx, t_idx), var in sorted(
            x.items(), key=lambda item: (item[0][2], item[0][1], item[0][0])
        ):
            qty = float(var.solution_value())
            if qty <= 1e-4:
                continue

            qty_round = round(qty, 4)
            s_item = slices[s_idx]
            res = mining_resources[r_idx]
            period = periods[t_idx]
            eff_cap = cap[(r_idx, t_idx)]
            usage_rt[(r_idx, t_idx)] += qty_round

            rate_factor = (
                round(rp_map[(res.resource_id, period.period_id)].rate_factor or 1.0, 4)
                if (res.resource_id, period.period_id) in rp_map
                else 1.0
            )
            unit_cost = float(res.cost_per_tonne or 0.0)
            unit_val = coal_val if s_item.is_coal else waste_val

            total_tonnes += qty_round
            if s_item.is_coal:
                coal_tonnes += qty_round
            else:
                waste_tonnes += qty_round
            total_cost += qty_round * unit_cost
            total_benefit += qty_round * unit_val

            db.add(
                Task(
                    task_id=str(uuid.uuid4()),
                    schedule_version_id=config.schedule_version_id,
                    resource_id=res.resource_id,
                    activity_id=s_item.activity_id,
                    period_id=period.period_id,
                    activity_area_id=s_item.area_id,
                    start_datetime=period.start_datetime,
                    end_datetime=period.end_datetime,
                    planned_quantity=qty_round,
                    material_type_id=s_item.material_type_id,
                    task_type="Mining",
                    status="Scheduled",
                    rate_factor_applied=rate_factor,
                    expected_quality_vector=s_item.quality_vector,
                    kpi_tags={
                        "slice_index": s_item.slice_index,
                        "is_coal": s_item.is_coal,
                        "area_name": s_item.area_name,
                        "solver": f"ortools-{solver_name.lower()}",
                        "capacity_tonnes": round(eff_cap, 2),
                    },
                )
            )
            tasks_created += 1

        # Record binding capacity constraints & target shortfalls into DecisionExplanation
        for (r_idx, t_idx), used in usage_rt.items():
            limit = cap[(r_idx, t_idx)]
            if limit > 0 and used >= 0.98 * limit:
                binding_constraints.append(
                    {
                        "constraint": "Resource Period Capacity",
                        "resource": mining_resources[r_idx].name,
                        "period": periods[t_idx].name,
                        "used_tonnes": round(used, 2),
                        "limit_tonnes": round(limit, 2),
                        "status": "binding",
                    }
                )

        target_deviations: List[Dict[str, Any]] = []
        for t_idx, sf_var in shortfall_vars.items():
            sf_val = float(sf_var.solution_value())
            if sf_val > 1e-2:
                pen = round(sf_val * shortfall_penalty_rate, 2)
                total_penalty += pen
                target_deviations.append(
                    {
                        "objective": f"HorizonTarget Shortfall ({periods[t_idx].name})",
                        "deviation_tonnes": round(-sf_val, 2),
                        "penalty": pen,
                    }
                )
        for t_idx, ex_var in excess_vars.items():
            ex_val = float(ex_var.solution_value())
            if ex_val > 1e-2:
                pen = round(ex_val * excess_penalty_rate, 2)
                total_penalty += pen
                target_deviations.append(
                    {
                        "objective": f"HorizonTarget Excess ({periods[t_idx].name})",
                        "deviation_tonnes": round(ex_val, 2),
                        "penalty": pen,
                    }
                )

        # Independent per-slice mass conservation verification (Re-Audit #24)
        assigned_by_slice: Dict[int, float] = defaultdict(float)
        for (s_idx, _r_idx, _t_idx), var in x.items():
            qty = float(var.solution_value())
            if qty > 1e-4:
                assigned_by_slice[s_idx] += round(qty, 4)

        all_slices_valid = True
        per_slice_residual = 0.0
        for s_item in slices:
            assigned_s = assigned_by_slice.get(s_item.idx, 0.0)
            if assigned_s > s_item.tonnes + 1e-2 or assigned_s < -1e-4:
                all_slices_valid = False
            if config.enforce_full_extraction and abs(assigned_s - s_item.tonnes) > 1e-2:
                all_slices_valid = False
            per_slice_residual += max(0.0, s_item.tonnes - assigned_s)

        unmined_closing_tonnes = round(per_slice_residual, 4)
        global_valid = abs(opening_tonnes - (total_tonnes + unmined_closing_tonnes)) <= 1e-2
        mass_conservation_verified = bool(all_slices_valid and global_valid)

        stripping_ratio = (
            round(waste_tonnes / coal_tonnes, 3) if coal_tonnes > 0 else None
        )
        summary_msg = (
            f"OR-Tools {solver_name} ({status_name}): scheduled {total_tonnes:,.1f} t "
            f"({coal_tonnes:,.1f} t coal, {waste_tonnes:,.1f} t waste) across "
            f"{tasks_created} tasks and {len(periods)} periods."
        )
        db.add(
            DecisionExplanation(
                explanation_id=str(uuid.uuid4()),
                schedule_version_id=config.schedule_version_id,
                period_id=periods[0].period_id,
                decision_type="ResourceAssignment",
                summary_text=summary_msg,
                binding_constraints=binding_constraints[:25] + shift_constrained_notes[:15],
                penalty_breakdown=target_deviations,
                total_penalty=round(total_penalty, 2),
                sensitivity_notes=(
                    f"Precedence links enforced: {len(vertical_pairs)} vertical, "
                    f"{len(valid_prec_rules)} explicit rules. Valuation source: {valuation_source}."
                ),
            )
        )
        explanations_added += 1

        diagnostics_list = [summary_msg]
        if valuation_source == "default_fallback":
            from .observability import record_domain_event

            record_domain_event(
                "solver_default_fallback_valuation",
                site_id=getattr(config, "site_id", None),
                details={"schedule_version_id": config.schedule_version_id},
                metric_name="solver_fallback_total",
            )
            diagnostics_list.append(
                f"Default fallback valuation applied (coal ${coal_val:.2f}/t, waste ${waste_val:.2f}/t); configure a BudgetScenario for site-specific economics."
            )
        if waste_credit_note:
            diagnostics_list.append(waste_credit_note)
        if unsupported_prec_rules:
            diagnostics_list.append(
                f"{len(unsupported_prec_rules)} active activity-only PrecedenceRule(s) were not enforced (area IDs required)."
            )
        if self_area_prec_rules:
            diagnostics_list.append(
                f"{len(self_area_prec_rules)} self-referencing PrecedenceRule(s) (same predecessor and successor area) were ignored."
            )
        if unschedulable_tonnes > 1e-2:
            diagnostics_list.append(
                f"{unschedulable_tonnes:,.1f} t across slice(s) had zero available resource capacity."
            )
        if unmined_closing_tonnes > 1e-2:
            diagnostics_list.append(
                f"Unmined closing inventory: {unmined_closing_tonnes:,.1f} t of {opening_tonnes:,.1f} t opening tonnes remain unscheduled."
            )
        if binding_constraints:
            diagnostics_list.append(
                f"{len(binding_constraints)} binding capacity constraint(s) reached >=98% utilization."
            )
        if shift_constrained_notes:
            diagnostics_list.append(
                f"{len(shift_constrained_notes)} resource-period slot(s) constrained by shift availability (<100%)."
            )
        if target_deviations:
            diagnostics_list.append(
                f"{len(target_deviations)} horizon target period deviation(s) incurred penalty totaling ${total_penalty:,.2f}."
            )

        version.run_diagnostics_summary = {
            "solver": f"OR-Tools {solver_name}",
            "status": status_name,
            "tasks_created": tasks_created,
            "pinned_tasks_preserved": pinned_count,
            "opening_tonnes": round(opening_tonnes, 2),
            "total_tonnes": round(total_tonnes, 2),
            "unmined_closing_tonnes": round(unmined_closing_tonnes, 2),
            "mass_conservation_verified": mass_conservation_verified,
            "valuation_source": valuation_source,
            "coal_value_per_tonne": round(coal_val, 2),
            "waste_value_per_tonne": round(waste_val, 2),
            "solver_objective_value": solver_objective_value,
            "coal_tonnes": round(coal_tonnes, 2),
            "waste_tonnes": round(waste_tonnes, 2),
            "stripping_ratio": stripping_ratio,
            "binding_constraints_count": len(binding_constraints),
            "shift_constrained_slots": len(shift_constrained_notes),
            "warnings": diagnostics_list[1:],
        }

        if cancel_check is not None and cancel_check():
            db.rollback()
            return ProductionScheduleResult(
                success=False,
                solver_status="CANCELLED",
                schedule_version_id=config.schedule_version_id,
                resolved_calendar_id=selected_cal.calendar_id,
                resolved_horizon_start_period_id=periods[0].period_id,
                resolved_horizon_end_period_id=periods[-1].period_id,
                diagnostics=["Optimization cancelled before commit."],
            )
        # Re-check version status right before flush/commit (JOB-9-03)
        sv_f_q = db.query(ScheduleVersion.status).filter(
            ScheduleVersion.version_id == config.schedule_version_id
        )
        if db.get_bind() is not None and db.get_bind().dialect.name == "postgresql":
            sv_f_q = sv_f_q.with_for_update()
        fresh_status = sv_f_q.scalar()
        if fresh_status is None or str(fresh_status).strip().lower() in {"published", "archived"}:
            db.rollback()
            raise PermissionError(
                f"Cannot commit optimization results into {fresh_status} schedule version."
            )
        if commit:
            db.commit()
        else:
            db.flush()

        return ProductionScheduleResult(
            success=True,
            solver_status=f"{solver_name}:{status_name}",
            schedule_version_id=config.schedule_version_id,
            tasks_created=tasks_created,
            flows_created=0,
            total_tonnes=round(total_tonnes, 2),
            coal_tonnes=round(coal_tonnes, 2),
            waste_tonnes=round(waste_tonnes, 2),
            total_cost=round(total_cost, 2),
            total_benefit=round(total_benefit, 2),
            total_penalty=round(total_penalty, 2),
            opening_tonnes=round(opening_tonnes, 2),
            scheduled_tonnes=round(total_tonnes, 2),
            unmined_closing_tonnes=round(unmined_closing_tonnes, 2),
            solver_objective_value=solver_objective_value,
            mass_conservation_verified=mass_conservation_verified,
            valuation_source=valuation_source,
            explanation_count=explanations_added,
            resolved_calendar_id=selected_cal.calendar_id,
            resolved_horizon_start_period_id=periods[0].period_id,
            resolved_horizon_end_period_id=periods[-1].period_id,
            diagnostics=diagnostics_list,
        )


production_optimizer = ProductionOptimizer()
