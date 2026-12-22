"""Mine Budgeting, LOM Cashflow, NPV/IRR & Tornado Sensitivity Service."""

from __future__ import annotations

import csv
import datetime
import html
import io
import math
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from ..domain.models_budget import MineBudgetScenario
from ..domain.models_calendar import Calendar, Period
from ..domain.models_core import Site
from ..domain.models_flow import WashPlantConfig
from ..domain.models_reconciliation import ActualProductionRecord
from ..domain.models_resource import ActivityArea, MaterialType
from ..domain.models_scheduling import ScheduleVersion, Task
from ..domain.models_shift_scheduling import ShiftAssignment
from .report_branding import REPORT_BRAND_CSS, render_brand_footer, render_brand_header


DEFAULT_CAPEX = [
    {"item": "Box-Cut & Pre-Strip Infrastructure", "period_index": 0, "amount": 4500000.0},
    {"item": "CHPP Primary Module & Loadout Upgrade", "period_index": 1, "amount": 3200000.0},
    {"item": "Haul Road & Dewatering Pump Station", "period_index": 2, "amount": 1800000.0},
    {"item": "Sustaining Fleet Component Rebuild", "period_index": 4, "amount": 2100000.0},
]


def _compute_irr(cashflows: List[float], periods_per_year: float = 4.0) -> Optional[float]:
    """Compute annualized IRR (%) via robust bracketed bisection on free cashflow series."""
    if not cashflows or len(cashflows) < 2:
        return None
    has_pos = any(c > 0 for c in cashflows)
    has_neg = any(c < 0 for c in cashflows)
    if not (has_pos and has_neg):
        return None

    def npv_at(r_period: float) -> float:
        total = 0.0
        for idx, cf in enumerate(cashflows):
            denom = (1.0 + r_period) ** idx
            if denom <= 1e-12:
                return float("inf")
            total += cf / denom
        return total

    lo, hi = -0.75, 4.0
    f_lo, f_hi = npv_at(lo), npv_at(hi)
    if f_lo * f_hi > 0:
        return None

    for _ in range(60):
        mid = 0.5 * (lo + hi)
        f_mid = npv_at(mid)
        if abs(f_mid) < 1e-3:
            lo = hi = mid
            break
        if f_lo * f_mid <= 0:
            hi = mid
            f_hi = f_mid
        else:
            lo = mid
            f_lo = f_mid

    r_per = 0.5 * (lo + hi)
    annual = ((1.0 + r_per) ** max(1.0, float(periods_per_year)) - 1.0) * 100.0
    if not math.isfinite(annual):
        return None
    return round(annual, 2)


class BudgetService:
    """Service managing Mine Budget Scenarios, Cashflow Models, Sensitivity & Exports."""

    def __init__(self, db: Session):
        self.db = db

    def list_scenarios(self, site_id: str) -> List[MineBudgetScenario]:
        rows = (
            self.db.query(MineBudgetScenario)
            .filter(MineBudgetScenario.site_id == site_id)
            .order_by(MineBudgetScenario.created_at.asc())
            .all()
        )
        if rows:
            return rows

        # Auto-seed initial scenario using live WashPlant yield efficiency factor if configured
        chpp = self.db.query(WashPlantConfig).first()
        y_factor = float(chpp.yield_adjustment_factor) if (chpp and chpp.yield_adjustment_factor) else 1.0
        init_yield = round(max(40.0, min(98.0, 86.5 * y_factor)), 2)
        ver = (
            self.db.query(ScheduleVersion)
            .filter(ScheduleVersion.site_id == site_id)
            .order_by(ScheduleVersion.created_at.desc())
            .first()
        )
        seed = MineBudgetScenario(
            site_id=site_id,
            name="Base Case LOM Budget",
            description="Schedule-driven LOM operating budget calibrated to CHPP yield & haulage cost assumptions.",
            schedule_version_id=ver.version_id if ver else None,
            chpp_yield_pct=init_yield,
            capex_items=list(DEFAULT_CAPEX),
        )
        self.db.add(seed)
        self.db.commit()
        self.db.refresh(seed)
        return [seed]

    def get_scenario(self, scenario_id: str) -> Optional[MineBudgetScenario]:
        return (
            self.db.query(MineBudgetScenario)
            .filter(MineBudgetScenario.scenario_id == scenario_id)
            .first()
        )

    def create_scenario(self, site_id: str, payload: Dict[str, Any]) -> MineBudgetScenario:
        data = dict(payload)
        data["site_id"] = site_id
        if not data.get("capex_items"):
            data["capex_items"] = list(DEFAULT_CAPEX)
        sc = MineBudgetScenario(**data)
        self.db.add(sc)
        self.db.commit()
        self.db.refresh(sc)
        return sc

    def update_scenario(self, scenario_id: str, patch: Dict[str, Any]) -> Optional[MineBudgetScenario]:
        sc = self.get_scenario(scenario_id)
        if not sc:
            return None
        for k, v in patch.items():
            if hasattr(sc, k) and k not in {"scenario_id", "site_id", "created_at"} and v is not None:
                setattr(sc, k, v)
        sc.updated_at = datetime.datetime.utcnow()
        self.db.commit()
        self.db.refresh(sc)
        return sc

    def delete_scenario(self, scenario_id: str) -> bool:
        sc = self.get_scenario(scenario_id)
        if not sc:
            return False
        self.db.delete(sc)
        self.db.commit()
        return True

    def _gather_period_volumes(
        self,
        site_id: str,
        schedule_version_id: Optional[str],
    ) -> Tuple[str, Optional[ScheduleVersion], List[Dict[str, Any]], Dict[str, Any]]:
        """Collect period-by-period coal tonnes, waste BCM, and shift hours without fabricating volumes."""
        ver = None
        if schedule_version_id:
            ver = (
                self.db.query(ScheduleVersion)
                .filter(
                    ScheduleVersion.version_id == schedule_version_id,
                    ScheduleVersion.site_id == site_id,
                )
                .first()
            )
            if ver is None:
                raise ValueError(
                    f"INSUFFICIENT_PLAN_DATA: Schedule version '{schedule_version_id}' not found for site '{site_id}'."
                )
        else:
            ver = (
                self.db.query(ScheduleVersion)
                .filter(ScheduleVersion.site_id == site_id)
                .order_by(ScheduleVersion.created_at.desc())
                .first()
            )

        cals = self.db.query(Calendar).filter(Calendar.site_id == site_id).all()
        cal_ids = [c.calendar_id for c in cals]
        periods: List[Period] = []
        if cal_ids:
            periods = (
                self.db.query(Period)
                .filter(Period.calendar_id.in_(cal_ids))
                .order_by(Period.start_datetime.asc())
                .all()
            )
        period_map = {p.period_id: p for p in periods}

        mat_map = {m.material_type_id: m for m in self.db.query(MaterialType).filter(MaterialType.site_id == site_id).all()}

        # Group shift assignments by period (no fabricated defaults when absent)
        shift_hours_by_period: Dict[str, float] = {}
        assigns: List[ShiftAssignment] = []
        if period_map:
            assigns = (
                self.db.query(ShiftAssignment)
                .filter(ShiftAssignment.site_id == site_id)
                .all()
            )
            for a in assigns:
                hrs = getattr(a, "planned_productive_hours", None)
                if hrs is not None and a.period_id:
                    shift_hours_by_period[a.period_id] = shift_hours_by_period.get(a.period_id, 0.0) + float(hrs)
        shift_hours_source = "shift_assignments" if shift_hours_by_period else "none"

        # Actual production records grouped by period
        actuals = (
            self.db.query(ActualProductionRecord)
            .filter(ActualProductionRecord.site_id == site_id)
            .all()
        )
        actual_by_period: Dict[str, float] = {}
        for act in actuals:
            if act.period_id:
                actual_by_period[act.period_id] = actual_by_period.get(act.period_id, 0.0) + float(act.actual_tonnes or 0.0)

        tasks: List[Task] = []
        if ver is not None:
            tasks = self.db.query(Task).filter(Task.schedule_version_id == ver.version_id).all()

        if tasks and periods:
            buckets: Dict[str, Dict[str, Any]] = {}
            for p in periods:
                buckets[p.period_id] = {
                    "period_id": p.period_id,
                    "period_name": p.name,
                    "coal_tonnes": 0.0,
                    "waste_bcm": 0.0,
                    "waste_tonnes": 0.0,
                    "shift_hours": shift_hours_by_period.get(p.period_id, 0.0),
                    "actual_tonnes": actual_by_period.get(p.period_id, 0.0),
                }
            for t in tasks:
                pid = t.period_id
                if pid not in buckets:
                    continue
                qty = float(t.planned_quantity or 0.0)
                if qty <= 0:
                    continue
                tags = t.kpi_tags or {}
                mat = mat_map.get(t.material_type_id) if t.material_type_id else None
                mat_group = (getattr(mat, "reporting_group", None) or getattr(mat, "category", None) or "").lower()
                is_coal = bool(tags.get("is_coal")) or mat_group in {"coal", "rom", "product"}
                if is_coal:
                    buckets[pid]["coal_tonnes"] += qty
                else:
                    dens = float(getattr(mat, "default_density", None) or 2.30)
                    buckets[pid]["waste_tonnes"] += qty
                    buckets[pid]["waste_bcm"] += qty / max(0.5, dens)

            active_indices = [
                i for i, p in enumerate(periods)
                if (buckets[p.period_id]["coal_tonnes"] + buckets[p.period_id]["waste_bcm"]) > 0
            ]
            if active_indices:
                # Preserve all calendar periods from first active period through last active period
                # (including zero-volume periods so discounting aligns with real time & CAPEX period_index)
                first_idx, last_idx = active_indices[0], active_indices[-1]
                ordered = [buckets[periods[i].period_id] for i in range(first_idx, last_idx + 1)]
                zero_count = sum(
                    1 for b in ordered if (b["coal_tonnes"] + b["waste_bcm"]) <= 0
                )
                provenance = {
                    "volume_source": "schedule_tasks",
                    "schedule_version_id": ver.version_id,
                    "schedule_version_name": ver.name,
                    "shift_hours_source": shift_hours_source,
                    "period_count": len(ordered),
                    "zero_volume_periods_preserved": zero_count,
                }
                return ("schedule_tasks", ver, ordered, provenance)

        # Fallback ONLY to real geological ActivityArea slice volumes (never fabricate synthetic tonnes!)
        areas = self.db.query(ActivityArea).filter(ActivityArea.site_id == site_id).all()
        tot_coal = 0.0
        tot_waste_bcm = 0.0
        for a in areas:
            for st in a.slice_states or []:
                ton = float(st.get("tonnes") or 0.0)
                if st.get("is_coal"):
                    tot_coal += ton
                else:
                    tot_waste_bcm += float(st.get("volume_bcm") or (ton / 2.30))

        if tot_coal <= 0 and tot_waste_bcm <= 0:
            raise ValueError(
                "INSUFFICIENT_PLAN_DATA: No scheduled tasks or activity area volumes exist for this site. "
                "Create a production schedule or geological activity areas before evaluating a budget."
            )

        n_q = max(4, min(12, len(periods) if len(periods) >= 4 else 8))
        out = []
        for idx in range(n_q):
            p = periods[idx] if idx < len(periods) else None
            out.append({
                "period_id": p.period_id if p else f"Q{idx + 1}",
                "period_name": p.name if p else f"FY26 Q{(idx % 4) + 1} (Y{idx // 4 + 1})",
                "coal_tonnes": round(tot_coal / n_q, 1),
                "waste_bcm": round(tot_waste_bcm / n_q, 1),
                "waste_tonnes": round((tot_waste_bcm / n_q) * 2.30, 1),
                "shift_hours": shift_hours_by_period.get(p.period_id, 0.0) if p else 0.0,
                "actual_tonnes": actual_by_period.get(p.period_id, 0.0) if p else 0.0,
            })
        provenance = {
            "volume_source": "activity_areas",
            "schedule_version_id": ver.version_id if ver else None,
            "schedule_version_name": ver.name if ver else None,
            "shift_hours_source": shift_hours_source,
            "period_count": len(out),
            "zero_volume_periods_preserved": 0,
        }
        return ("activity_areas", ver, out, provenance)

    def _run_cashflow_pass(
        self,
        buckets: List[Dict[str, Any]],
        sc: MineBudgetScenario,
        price_mult: float = 1.0,
        mining_cost_mult: float = 1.0,
        yield_mult: float = 1.0,
        capex_mult: float = 1.0,
        include_details: bool = True,
    ) -> Dict[str, Any]:
        eff_export_price = float(sc.export_price_per_t) * price_mult
        eff_dom_price = float(sc.domestic_price_per_t) * price_mult
        exp_frac = max(0.0, min(1.0, float(sc.export_split_pct) / 100.0))
        blended_price = exp_frac * eff_export_price + (1.0 - exp_frac) * eff_dom_price
        eff_yield = max(0.10, min(1.0, (float(sc.chpp_yield_pct) / 100.0) * yield_mult))

        capex_by_idx: Dict[int, float] = {}
        for row in sc.capex_items or []:
            p_idx = int(row.get("period_index", 0) or 0)
            amt = float(row.get("amount", 0.0) or 0.0) * capex_mult
            capex_by_idx[p_idx] = capex_by_idx.get(p_idx, 0.0) + amt

        r_annual = max(0.0, float(sc.discount_rate_pct) / 100.0)
        ppy = max(1.0, float(sc.periods_per_year))
        r_per = (1.0 + r_annual) ** (1.0 / ppy) - 1.0
        tax_rate = max(0.0, min(0.65, float(sc.corporate_tax_pct) / 100.0))
        royalty_rate = max(0.0, min(0.5, float(sc.royalty_pct) / 100.0))

        period_rows: List[Dict[str, Any]] = []
        fcf_series: List[float] = []
        cum_fcf = 0.0
        payback_period = None

        tot_rev = tot_opex = tot_capex = tot_ebitda = tot_tax = tot_fcf = tot_npv = 0.0
        tot_rom_coal = tot_saleable = tot_waste_bcm = 0.0
        tot_mining_cost = tot_db_cost = tot_haul_cost = tot_chpp_cost = tot_rehab_cost = tot_overhead_cost = tot_labor_cost = tot_royalty = 0.0

        for idx, b in enumerate(buckets):
            coal_t = float(b["coal_tonnes"])
            waste_bcm = float(b["waste_bcm"])
            saleable_t = coal_t * eff_yield
            revenue = saleable_t * blended_price
            royalty = revenue * royalty_rate

            waste_mine = waste_bcm * float(sc.waste_mining_cost_per_bcm) * mining_cost_mult
            coal_mine = coal_t * float(sc.coal_mining_cost_per_t) * mining_cost_mult
            drill_blast = waste_bcm * float(sc.drill_blast_cost_per_bcm) * mining_cost_mult
            total_hauled_t = coal_t + waste_bcm * 2.30
            haulage = total_hauled_t * float(sc.avg_haul_distance_km) * float(sc.haulage_cost_per_t_km) * mining_cost_mult
            chpp = coal_t * float(sc.chpp_processing_cost_per_t) * mining_cost_mult
            rehab = waste_bcm * float(sc.rehab_closure_cost_per_bcm) * mining_cost_mult
            labor = float(b["shift_hours"]) * float(sc.labor_cost_per_shift_hour) * mining_cost_mult
            overhead = float(sc.fixed_overhead_per_period)

            opex = waste_mine + coal_mine + drill_blast + haulage + chpp + rehab + labor + overhead + royalty
            ebitda = revenue - opex
            capex = capex_by_idx.get(idx, 0.0)
            taxable = max(0.0, ebitda - capex * 0.25)
            tax = taxable * tax_rate
            fcf = ebitda - tax - capex
            disc_factor = (1.0 + r_per) ** idx
            pv = fcf / disc_factor
            cum_fcf += fcf
            if payback_period is None and cum_fcf >= 0 and idx > 0:
                payback_period = b["period_name"]

            fcf_series.append(fcf)
            tot_rev += revenue
            tot_opex += opex
            tot_capex += capex
            tot_ebitda += ebitda
            tot_tax += tax
            tot_fcf += fcf
            tot_npv += pv
            tot_rom_coal += coal_t
            tot_saleable += saleable_t
            tot_waste_bcm += waste_bcm
            tot_mining_cost += waste_mine + coal_mine
            tot_db_cost += drill_blast
            tot_haul_cost += haulage
            tot_chpp_cost += chpp
            tot_rehab_cost += rehab
            tot_labor_cost += labor
            tot_overhead_cost += overhead
            tot_royalty += royalty

            if include_details:
                sr = round(waste_bcm / max(1.0, coal_t), 2) if coal_t > 0 else 0.0
                act_t = float(b.get("actual_tonnes") or 0.0)
                plan_t = coal_t + waste_bcm * 2.30
                var_pct = round(((act_t - plan_t) / plan_t) * 100.0, 1) if (plan_t > 0 and act_t > 0) else None
                period_rows.append({
                    "period_index": idx,
                    "period_id": b["period_id"],
                    "period_name": b["period_name"],
                    "rom_coal_tonnes": round(coal_t, 1),
                    "saleable_tonnes": round(saleable_t, 1),
                    "waste_bcm": round(waste_bcm, 1),
                    "strip_ratio_bcm_t": sr,
                    "revenue": round(revenue, 2),
                    "mining_cost": round(waste_mine + coal_mine, 2),
                    "drill_blast_cost": round(drill_blast, 2),
                    "haulage_cost": round(haulage, 2),
                    "chpp_cost": round(chpp, 2),
                    "labor_cost": round(labor, 2),
                    "rehab_overhead_royalty": round(rehab + overhead + royalty, 2),
                    "opex": round(opex, 2),
                    "capex": round(capex, 2),
                    "ebitda": round(ebitda, 2),
                    "tax": round(tax, 2),
                    "free_cashflow": round(fcf, 2),
                    "cumulative_cashflow": round(cum_fcf, 2),
                    "discounted_pv": round(pv, 2),
                    "unit_cost_per_saleable_t": round(opex / max(1.0, saleable_t), 2) if saleable_t > 0 else 0.0,
                    "actual_tonnes": round(act_t, 1),
                    "planned_total_tonnes": round(plan_t, 1),
                    "tonnage_variance_pct": var_pct,
                })

        irr_pct = _compute_irr(fcf_series, periods_per_year=ppy)
        aisc = (tot_opex + tot_capex) / max(1.0, tot_saleable) if tot_saleable > 0 else 0.0
        breakeven_price = aisc / max(0.5, 1.0 - royalty_rate)
        # Estimate max economic SR before margin turns zero at blended price & unit coal revenue
        margin_before_waste = (tot_rev - (tot_opex - tot_waste_bcm * (float(sc.waste_mining_cost_per_bcm) + float(sc.drill_blast_cost_per_bcm) + float(sc.rehab_closure_cost_per_bcm)))) / max(1.0, tot_rom_coal)
        waste_unit_cost = max(0.5, float(sc.waste_mining_cost_per_bcm) + float(sc.drill_blast_cost_per_bcm) + float(sc.rehab_closure_cost_per_bcm) + 2.30 * float(sc.avg_haul_distance_km) * float(sc.haulage_cost_per_t_km))
        breakeven_sr = max(0.0, margin_before_waste / waste_unit_cost)

        return {
            "kpis": {
                "blended_coal_price_per_t": round(blended_price, 2),
                "effective_yield_pct": round(eff_yield * 100.0, 2),
                "total_rom_coal_tonnes": round(tot_rom_coal, 1),
                "total_saleable_tonnes": round(tot_saleable, 1),
                "total_waste_bcm": round(tot_waste_bcm, 1),
                "overall_strip_ratio": round(tot_waste_bcm / max(1.0, tot_rom_coal), 2) if tot_rom_coal > 0 else 0.0,
                "lom_revenue": round(tot_rev, 2),
                "lom_opex": round(tot_opex, 2),
                "lom_capex": round(tot_capex, 2),
                "lom_ebitda": round(tot_ebitda, 2),
                "ebitda_margin_pct": round((tot_ebitda / max(1.0, tot_rev)) * 100.0, 2) if tot_rev > 0 else 0.0,
                "lom_tax": round(tot_tax, 2),
                "lom_free_cashflow": round(tot_fcf, 2),
                "npv": round(tot_npv, 2),
                "irr_pct": irr_pct,
                "payback_period": payback_period or "Beyond Horizon",
                "aisc_per_saleable_t": round(aisc, 2),
                "opex_per_saleable_t": round(tot_opex / max(1.0, tot_saleable), 2) if tot_saleable > 0 else 0.0,
                "breakeven_price_per_t": round(breakeven_price, 2),
                "breakeven_strip_ratio": round(breakeven_sr, 2),
            },
            "cost_breakdown": {
                "Mining (Load & Haul Coal/OB)": round(tot_mining_cost, 2),
                "Haulage Fleet": round(tot_haul_cost, 2),
                "Drill & Blast": round(tot_db_cost, 2),
                "CHPP Processing": round(tot_chpp_cost, 2),
                "Workforce & Shift Labor": round(tot_labor_cost, 2),
                "Royalties": round(tot_royalty, 2),
                "Fixed Overhead": round(tot_overhead_cost, 2),
                "Rehab & Closure": round(tot_rehab_cost, 2),
            },
            "periods": period_rows,
        }

    def evaluate_scenario(self, scenario_id: str) -> Dict[str, Any]:
        sc = self.get_scenario(scenario_id)
        if not sc:
            raise ValueError("Budget scenario not found")

        site = self.db.query(Site).filter(Site.site_id == sc.site_id).first()
        data_source, ver, buckets, provenance = self._gather_period_volumes(sc.site_id, sc.schedule_version_id)
        base = self._run_cashflow_pass(buckets, sc, include_details=True)

        # 4-Driver Tornado Sensitivity (-15%, -10%, +10%, +15%)
        drivers = [
            ("Coal Price", "price_mult", False),
            ("CHPP Yield", "yield_mult", False),
            ("Mining & Plant OPEX", "mining_cost_mult", True),
            ("Capital Expenditure", "capex_mult", True),
        ]
        tornado = []
        base_npv = base["kpis"]["npv"]
        for label, param, _ in drivers:
            low_kw = {param: 0.85}
            high_kw = {param: 1.15}
            m10_kw = {param: 0.90}
            p10_kw = {param: 1.10}
            npv_m15 = self._run_cashflow_pass(buckets, sc, include_details=False, **low_kw)["kpis"]["npv"]
            npv_m10 = self._run_cashflow_pass(buckets, sc, include_details=False, **m10_kw)["kpis"]["npv"]
            npv_p10 = self._run_cashflow_pass(buckets, sc, include_details=False, **p10_kw)["kpis"]["npv"]
            npv_p15 = self._run_cashflow_pass(buckets, sc, include_details=False, **high_kw)["kpis"]["npv"]
            spread = abs(npv_p15 - npv_m15)
            tornado.append({
                "driver": label,
                "base_npv": base_npv,
                "npv_minus_15_pct": npv_m15,
                "npv_minus_10_pct": npv_m10,
                "npv_plus_10_pct": npv_p10,
                "npv_plus_15_pct": npv_p15,
                "spread": round(spread, 2),
            })
        tornado.sort(key=lambda d: d["spread"], reverse=True)

        kpis = base["kpis"]
        cb = base["cost_breakdown"]
        sal_t = max(1.0, float(kpis["total_saleable_tonnes"]))
        p_t = float(kpis["blended_coal_price_per_t"])
        m_t = -round(float(cb["Mining (Load & Haul Coal/OB)"]) / sal_t, 2)
        h_t = -round(float(cb["Haulage Fleet"]) / sal_t, 2)
        db_t = -round(float(cb["Drill & Blast"]) / sal_t, 2)
        ch_t = -round(float(cb["CHPP Processing"]) / sal_t, 2)
        roy_t = -round(float(cb["Royalties"]) / sal_t, 2)
        oh_t = -round((float(cb["Workforce & Shift Labor"]) + float(cb["Fixed Overhead"]) + float(cb["Rehab & Closure"])) / sal_t, 2)
        cap_tax_t = -round((float(kpis["lom_capex"]) + float(kpis["lom_tax"])) / sal_t, 2)
        net_t = round(float(kpis["lom_free_cashflow"]) / sal_t, 2)
        unit_waterfall = [
            {"label": "Realized Price", "delta_per_t": round(p_t, 2), "cum_per_t": round(p_t, 2), "kind": "revenue"},
            {"label": "Mining", "delta_per_t": m_t, "cum_per_t": round(p_t + m_t, 2), "kind": "cost"},
            {"label": "Haulage", "delta_per_t": h_t, "cum_per_t": round(p_t + m_t + h_t, 2), "kind": "cost"},
            {"label": "Drill & Blast", "delta_per_t": db_t, "cum_per_t": round(p_t + m_t + h_t + db_t, 2), "kind": "cost"},
            {"label": "CHPP", "delta_per_t": ch_t, "cum_per_t": round(p_t + m_t + h_t + db_t + ch_t, 2), "kind": "cost"},
            {"label": "Royalties", "delta_per_t": roy_t, "cum_per_t": round(p_t + m_t + h_t + db_t + ch_t + roy_t, 2), "kind": "cost"},
            {"label": "Labor & OH", "delta_per_t": oh_t, "cum_per_t": round(p_t + m_t + h_t + db_t + ch_t + roy_t + oh_t, 2), "kind": "cost"},
            {"label": "CAPEX & Tax", "delta_per_t": cap_tax_t, "cum_per_t": net_t, "kind": "cost"},
            {"label": "Free Margin", "delta_per_t": net_t, "cum_per_t": net_t, "kind": "net"},
        ]

        summary = {
            "scenario_id": sc.scenario_id,
            "site_id": sc.site_id,
            "site_name": site.name if site else sc.site_id,
            "scenario_name": sc.name,
            "currency": sc.currency,
            "status": sc.status,
            "data_source": data_source,
            "provenance": provenance,
            "schedule_version_name": ver.name if ver else "Activity Area Volume Basis",
            "discount_rate_pct": sc.discount_rate_pct,
            "kpis": base["kpis"],
            "cost_breakdown": base["cost_breakdown"],
            "unit_cost_waterfall": unit_waterfall,
            "periods": base["periods"],
            "tornado_sensitivity": tornado,
            "capex_items": sc.capex_items or [],
            "evaluated_at": datetime.datetime.utcnow().isoformat() + "Z",
        }
        sc.last_eval_summary = {
            "npv": base["kpis"]["npv"],
            "irr_pct": base["kpis"]["irr_pct"],
            "lom_ebitda": base["kpis"]["lom_ebitda"],
            "aisc_per_saleable_t": base["kpis"]["aisc_per_saleable_t"],
        }
        self.db.commit()
        return summary

    def run_monte_carlo(
        self,
        scenario_id: str,
        iterations: int = 1000,
        price_vol_pct: float = 15.0,
        opex_vol_pct: float = 12.0,
        yield_vol_pct: float = 4.0,
        capex_vol_pct: float = 15.0,
        seed: int = 42,
        price_opex_corr: float = 0.25,
        price_yield_corr: float = 0.0,
        opex_capex_corr: float = 0.20,
    ) -> Dict[str, Any]:
        """Vectorized correlated Monte Carlo NPV scenario simulation with P10/P50/P90 & convergence SE."""
        import numpy as np

        sc = self.get_scenario(scenario_id)
        if not sc:
            raise ValueError("Budget scenario not found")
        _, _, buckets, provenance = self._gather_period_volumes(sc.site_id, sc.schedule_version_id)
        base = self._run_cashflow_pass(buckets, sc, include_details=True)

        n_sim = max(200, min(5000, int(iterations)))
        rng = np.random.default_rng(int(seed))

        p_vol = max(0.01, float(price_vol_pct) / 100.0)
        o_vol = max(0.01, float(opex_vol_pct) / 100.0)
        y_vol = max(0.005, float(yield_vol_pct) / 100.0)
        c_vol = max(0.01, float(capex_vol_pct) / 100.0)

        rho_po = max(-0.95, min(0.95, float(price_opex_corr)))
        rho_py = max(-0.95, min(0.95, float(price_yield_corr)))
        rho_oc = max(-0.95, min(0.95, float(opex_capex_corr)))

        # 4x4 factor correlation matrix: [price, opex, yield, capex]
        corr_mat = np.array(
            [
                [1.0, rho_po, rho_py, 0.0],
                [rho_po, 1.0, 0.0, rho_oc],
                [rho_py, 0.0, 1.0, 0.0],
                [0.0, rho_oc, 0.0, 1.0],
            ],
            dtype=float,
        )
        eigvals = np.linalg.eigvalsh(corr_mat)
        if eigvals.min() <= 1e-8:
            # Project to nearest positive-definite matrix cleanly
            vals, vecs = np.linalg.eigh(corr_mat)
            vals = np.maximum(vals, 1e-4)
            corr_mat = (vecs * vals) @ vecs.T
            d_inv = 1.0 / np.sqrt(np.diag(corr_mat))
            corr_mat = corr_mat * np.outer(d_inv, d_inv)
        chol = np.linalg.cholesky(corr_mat)
        z = rng.standard_normal((n_sim, 4)) @ chol.T

        # Normal factor multipliers centered at 1.0 with disclosed sigma
        p_mults = np.maximum(0.05, 1.0 + p_vol * z[:, 0])
        o_mults = np.maximum(0.05, 1.0 + o_vol * z[:, 1])
        base_yield_frac = max(0.01, min(1.0, float(sc.chpp_yield_pct) / 100.0))
        y_raw_frac = base_yield_frac * (1.0 + y_vol * z[:, 2])
        y_clipped_frac = np.clip(y_raw_frac, 0.01, 1.0)
        yield_bounds_clipped_count = int(np.sum(np.abs(y_clipped_frac - y_raw_frac) > 1e-12))
        y_mults = y_clipped_frac / base_yield_frac
        c_mults = np.maximum(0.05, 1.0 + c_vol * z[:, 3])

        # Precompute exact discounted revenue / OPEX / CAPEX / Tax components per period
        r_annual = max(0.0, float(sc.discount_rate_pct) / 100.0)
        ppy = max(1.0, float(sc.periods_per_year))
        r_per = (1.0 + r_annual) ** (1.0 / ppy) - 1.0
        tax_rate = max(0.0, min(0.65, float(sc.corporate_tax_pct) / 100.0))
        roy_rate = max(0.0, min(0.5, float(sc.royalty_pct) / 100.0))

        npv_draws = np.zeros(n_sim, dtype=float)
        for p in base["periods"]:
            idx = int(p["period_index"])
            df = (1.0 + r_per) ** idx
            rev_vec = float(p["revenue"]) * p_mults * y_mults
            roy_vec = rev_vec * roy_rate
            base_roy = float(p["revenue"]) * roy_rate
            non_roy_opex = max(0.0, float(p["opex"]) - base_roy)
            opex_vec = roy_vec + non_roy_opex * o_mults
            capex_vec = float(p["capex"]) * c_mults
            ebitda_vec = rev_vec - opex_vec
            tax_vec = np.maximum(0.0, ebitda_vec - capex_vec * 0.25) * tax_rate
            fcf_vec = ebitda_vec - tax_vec - capex_vec
            npv_draws += fcf_vec / df

        p10, p50, p90 = [float(x) for x in np.percentile(npv_draws, [10, 50, 90])]
        var5 = float(np.percentile(npv_draws, 5))
        prob_pos = float(np.mean(npv_draws > 0.0) * 100.0)
        std_npv = float(np.std(npv_draws))
        conv_se = std_npv / float(np.sqrt(n_sim))

        counts, edges = np.histogram(npv_draws, bins=18)
        cum = np.cumsum(counts) / max(1, n_sim) * 100.0
        histogram = []
        for i in range(len(counts)):
            histogram.append({
                "bin_low": round(float(edges[i]), 2),
                "bin_high": round(float(edges[i + 1]), 2),
                "bin_mid": round(float(0.5 * (edges[i] + edges[i + 1])), 2),
                "count": int(counts[i]),
                "cumulative_pct": round(float(cum[i]), 1),
            })

        return {
            "scenario_id": scenario_id,
            "scenario_name": sc.name,
            "seed": int(seed),
            "iterations": n_sim,
            "provenance": provenance,
            "base_npv": base["kpis"]["npv"],
            "mean_npv": round(float(np.mean(npv_draws)), 2),
            "std_npv": round(std_npv, 2),
            "convergence_se_npv": round(conv_se, 2),
            "p10_npv": round(p10, 2),
            "p50_npv": round(p50, 2),
            "p90_npv": round(p90, 2),
            "var_5_pct": round(var5, 2),
            "prob_positive_npv_pct": round(prob_pos, 1),
            "yield_bounds_clipped_count": yield_bounds_clipped_count,
            "correlations": {
                "price_opex_corr": rho_po,
                "price_yield_corr": rho_py,
                "opex_capex_corr": rho_oc,
            },
            "assumptions": {
                "distribution": "correlated_multivariate_normal_factors",
                "price_sigma_pct": price_vol_pct,
                "opex_sigma_pct": opex_vol_pct,
                "yield_sigma_pct": yield_vol_pct,
                "capex_sigma_pct": capex_vol_pct,
                "physical_yield_bounds": [0.01, 1.0],
            },
            "model_disclaimer": "Scenario sensitivity simulation — not a calibrated statistical risk measure.",
            "histogram": histogram,
        }

    def compare_scenarios(self, site_id: str) -> Dict[str, Any]:
        """Evaluate and compare all saved budget scenarios for a site side-by-side."""
        rows = self.list_scenarios(site_id)
        compared = []
        for sc in rows:
            ev = self.evaluate_scenario(sc.scenario_id)
            k = ev["kpis"]
            min_cum = min((p["cumulative_cashflow"] for p in ev["periods"]), default=0.0)
            compared.append({
                "scenario_id": sc.scenario_id,
                "name": sc.name,
                "status": sc.status,
                "npv": k["npv"],
                "irr_pct": k["irr_pct"],
                "lom_revenue": k["lom_revenue"],
                "lom_ebitda": k["lom_ebitda"],
                "ebitda_margin_pct": k["ebitda_margin_pct"],
                "aisc_per_saleable_t": k["aisc_per_saleable_t"],
                "breakeven_strip_ratio": k["breakeven_strip_ratio"],
                "payback_period": k["payback_period"],
                "peak_funding": round(abs(min(0.0, min_cum)), 2),
            })
        compared.sort(key=lambda r: r["npv"], reverse=True)
        return {"site_id": site_id, "count": len(compared), "scenarios": compared}

    def export_csv(self, scenario_id: str) -> str:
        from .csv_safety import sanitize_csv_cell

        rep = self.evaluate_scenario(scenario_id)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["MineOpt Pro Mine Budget & LOM Cashflow Model"])
        w.writerow(["Site", sanitize_csv_cell(rep["site_name"]), "Scenario", sanitize_csv_cell(rep["scenario_name"]), "Currency", sanitize_csv_cell(rep["currency"])])
        prov = rep.get("provenance") or {}
        w.writerow(["Volume Source", sanitize_csv_cell(prov.get("volume_source", rep.get("data_source", "unknown"))), "Shift Hours Source", sanitize_csv_cell(prov.get("shift_hours_source", "none")), "Zero-Volume Periods Preserved", prov.get("zero_volume_periods_preserved", 0)])
        k = rep["kpis"]
        w.writerow(["LOM Revenue", k["lom_revenue"], "LOM OPEX", k["lom_opex"], "LOM CAPEX", k["lom_capex"]])
        w.writerow(["LOM EBITDA", k["lom_ebitda"], "NPV", k["npv"], "IRR (%)", k["irr_pct"] if k["irr_pct"] is not None else "N/A", "AISC ($/t)", k["aisc_per_saleable_t"]])
        w.writerow([])
        w.writerow(["Period", "ROM Coal (t)", "Saleable (t)", "Waste (BCM)", "Strip Ratio", "Revenue", "OPEX", "CAPEX", "EBITDA", "Tax", "Free Cash Flow", "Cumulative FCF", "Unit Cost ($/t)"])
        for p in rep["periods"]:
            w.writerow([
                sanitize_csv_cell(p["period_name"]), p["rom_coal_tonnes"], p["saleable_tonnes"], p["waste_bcm"],
                p["strip_ratio_bcm_t"], p["revenue"], p["opex"], p["capex"], p["ebitda"],
                p["tax"], p["free_cashflow"], p["cumulative_cashflow"], p["unit_cost_per_saleable_t"],
            ])
        return buf.getvalue()

    def export_html(self, scenario_id: str) -> str:
        rep = self.evaluate_scenario(scenario_id)
        k = rep["kpis"]
        cur = html.escape(rep["currency"])
        rows_html = "\n".join(
            f"<tr><td>{html.escape(p['period_name'])}</td>"
            f"<td class='n'>{p['rom_coal_tonnes']:,.0f}</td>"
            f"<td class='n'>{p['saleable_tonnes']:,.0f}</td>"
            f"<td class='n'>{p['waste_bcm']:,.0f}</td>"
            f"<td class='n'>{p['strip_ratio_bcm_t']:.2f}</td>"
            f"<td class='n'>{p['revenue']:,.0f}</td>"
            f"<td class='n'>{p['opex']:,.0f}</td>"
            f"<td class='n'>{p['capex']:,.0f}</td>"
            f"<td class='n'>{p['ebitda']:,.0f}</td>"
            f"<td class='n'>{p['free_cashflow']:,.0f}</td></tr>"
            for p in rep["periods"]
        )
        header_html = render_brand_header(
            title=f"LOM Financial & Operating Budget Report — {rep['scenario_name']}",
            category="LOM Financial Valuation",
            meta_lines=[
                f"<strong>Site:</strong> {html.escape(rep['site_name'])} &middot; <strong>Scenario:</strong> {html.escape(rep['scenario_name'])} &middot; <strong>Source:</strong> {html.escape(rep['schedule_version_name'])}"
            ],
            doc_ref=f"Evaluated {rep['evaluated_at'][:10]}",
        )
        footer_html = render_brand_footer(f"Discount Rate {rep['discount_rate_pct']}% · Currency {cur}")
        return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Mine Budget Report — {html.escape(rep['scenario_name'])}</title>
<style>
  @page {{ size: A4 landscape; margin: 14mm; }}
  {REPORT_BRAND_CSS}
  .cards {{ display: grid; grid-template-columns: repeat(6, 1fr); gap: 8px; margin-bottom: 14px; }}
  .card {{ border: 1px solid #CBD5E1; border-radius: 4px; padding: 8px 10px; background: #F8FAFC; }}
  .card .lbl {{ font-size: 9px; font-weight: 700; text-transform: uppercase; color: #475569; letter-spacing: 0.04em; }}
  .card .val {{ font-size: 13.5px; font-weight: 800; margin-top: 2px; color: #0F172A; font-variant-numeric: tabular-nums; }}
</style></head><body>
{header_html}
<div class="cards">
  <div class="card"><div class="lbl">LOM Revenue ({cur})</div><div class="val">{k['lom_revenue']/1e6:,.2f} M</div></div>
  <div class="card"><div class="lbl">LOM OPEX ({cur})</div><div class="val">{k['lom_opex']/1e6:,.2f} M</div></div>
  <div class="card"><div class="lbl">LOM EBITDA</div><div class="val">{k['lom_ebitda']/1e6:,.2f} M ({k['ebitda_margin_pct']}%)</div></div>
  <div class="card"><div class="lbl">NPV @ {rep['discount_rate_pct']}%</div><div class="val">{k['npv']/1e6:,.2f} M</div></div>
  <div class="card"><div class="lbl">Annual IRR / Payback</div><div class="val">{k['irr_pct'] or 'N/A'}% · {html.escape(str(k['payback_period']))}</div></div>
  <div class="card"><div class="lbl">AISC / Breakeven</div><div class="val">{cur} {k['aisc_per_saleable_t']:.2f}/t · SR {k['breakeven_strip_ratio']}</div></div>
</div>
<table>
  <thead><tr><th>Period</th><th class='n'>ROM Coal (t)</th><th class='n'>Saleable (t)</th><th class='n'>Waste (BCM)</th><th class='n'>SR</th><th class='n'>Revenue</th><th class='n'>OPEX</th><th class='n'>CAPEX</th><th class='n'>EBITDA</th><th class='n'>Free Cash Flow</th></tr></thead>
  <tbody>{rows_html}</tbody>
</table>
{footer_html}
</body></html>"""
