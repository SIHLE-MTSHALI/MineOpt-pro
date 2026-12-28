"""
Multi-Stage CHPP (Coal Handling & Preparation Plant) Circuit Simulator (Phase 6).

Models industrial size-fraction washing circuits:
- Coarse Dense Medium Cyclone / Bath (e.g., 50x16 mm)
- Fine Spirals / Teetered Bed Separator (e.g., 16x0.5 mm)
- Ultrafine Flotation (<0.5 mm)
- Raw Coal Bypass stream

Enforces exact dry mass conservation (product_dry + reject_dry == feed_dry),
applies Tromp Ep imperfection / organic efficiency across float-sink washability
data (when available), blends dry product streams with stage moistures, and computes
as-received yield, Ash %, CV (MJ/kg), Total Moisture %, and Reject tonnage.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Dict, List, Optional

from .canonical_quality import lookup_ash, lookup_cv


@dataclass
class CircuitStageInput:
    stage_name: str
    stream_type: str = "dmc"  # dmc | spirals | flotation | bypass
    feed_fraction: float = 0.25
    cutpoint_rd: Optional[float] = 1.50
    tromp_ep: float = 0.035
    product_moisture_pct: float = 8.5
    bypass_ash_pct: Optional[float] = None
    bypass_cv_mj_kg: Optional[float] = None


DEFAULT_CIRCUIT_STAGES: List[Dict[str, Any]] = [
    {
        "stage_name": "Coarse DMC (50x16mm)",
        "stream_type": "dmc",
        "feed_fraction": 0.48,
        "cutpoint_rd": 1.50,
        "tromp_ep": 0.025,
        "product_moisture_pct": 7.0,
    },
    {
        "stage_name": "Middlings / Spirals (16x0.5mm)",
        "stream_type": "spirals",
        "feed_fraction": 0.30,
        "cutpoint_rd": 1.62,
        "tromp_ep": 0.060,
        "product_moisture_pct": 10.5,
    },
    {
        "stage_name": "Ultrafine Flotation (<0.5mm)",
        "stream_type": "flotation",
        "feed_fraction": 0.12,
        "cutpoint_rd": 1.45,
        "tromp_ep": 0.085,
        "product_moisture_pct": 18.0,
    },
    {
        "stage_name": "Raw Coal Bypass",
        "stream_type": "bypass",
        "feed_fraction": 0.10,
        "cutpoint_rd": None,
        "tromp_ep": 0.0,
        "product_moisture_pct": 6.5,
    },
]


def _tromp_partition_to_product(rd_slice: float, cutpoint: float, ep: float) -> float:
    """Logistic Tromp partition coefficient to clean coal (float)."""
    ep_eff = max(0.005, float(ep))
    exponent = max(-40.0, min(40.0, (1.09861228867 / ep_eff) * (rd_slice - cutpoint)))
    return 1.0 / (1.0 + math.exp(exponent))


def _washability_at_cutpoint(
    wash_rows: Optional[List[Dict[str, Any]]],
    feed_ash: float,
    feed_cv: float,
    cutpoint_rd: float,
    ep: float,
    stream_type: str,
) -> Dict[str, Any]:
    """Compute stage dry yield, product ash, reject ash, and product CV using canonical keys."""
    feasibility_warnings: List[str] = []
    if wash_rows and len(wash_rows) >= 2:
        sorted_rows = sorted(wash_rows, key=lambda r: float(r["rd_cutpoint"]))
        has_any_ash = any(
            lookup_ash(r.get("product_quality")) is not None
            or lookup_ash(r.get("reject_quality")) is not None
            for r in sorted_rows
        )
        has_any_cv = any(
            lookup_cv(r.get("product_quality")) is not None
            or lookup_cv(r.get("reject_quality")) is not None
            for r in sorted_rows
        )
        if not has_any_ash:
            feasibility_warnings.append(
                "Wash table rows missing recognizable Ash field; using feed-ash fallback for stage quality."
            )
        if not has_any_cv:
            feasibility_warnings.append(
                "Wash table rows missing recognizable CV field; using feed-CV fallback for stage quality."
            )

        prev_cum = 0.0
        total_yield = 0.0
        weighted_ash = 0.0
        weighted_cv = 0.0
        first_pq = sorted_rows[0].get("product_quality") or {}
        prev_prod_ash = lookup_ash(first_pq, default=feed_ash * 0.5)
        prev_prod_cv = lookup_cv(first_pq, default=feed_cv * 1.1)

        for i, row in enumerate(sorted_rows):
            cum_y = max(prev_cum, min(1.0, float(row.get("cumulative_yield", 0.0))))
            inc_y = max(0.0, cum_y - prev_cum)
            rd = float(row["rd_cutpoint"])
            mid_rd = rd if i == 0 else 0.5 * (float(sorted_rows[i - 1]["rd_cutpoint"]) + rd)
            pq = row.get("product_quality") or {}
            cur_cum_ash = lookup_ash(pq, default=feed_ash * 0.7)
            cur_cum_cv = lookup_cv(pq, default=feed_cv * 1.05)
            if inc_y > 1e-6:
                inc_ash = max(
                    0.0,
                    min(100.0, (cur_cum_ash * cum_y - prev_prod_ash * prev_cum) / inc_y),
                )
                inc_cv = max(
                    0.0,
                    min(40.0, (cur_cum_cv * cum_y - prev_prod_cv * prev_cum) / inc_y),
                )
            else:
                inc_ash = cur_cum_ash
                inc_cv = cur_cum_cv

            p_clean = _tromp_partition_to_product(mid_rd, cutpoint_rd, ep)
            mass_clean = inc_y * p_clean
            total_yield += mass_clean
            weighted_ash += mass_clean * inc_ash
            weighted_cv += mass_clean * inc_cv

            prev_cum = cum_y
            prev_prod_ash = cur_cum_ash
            prev_prod_cv = cur_cum_cv

        tail_mass = max(0.0, 1.0 - prev_cum)
        if tail_mass > 1e-6:
            tail_rd = float(sorted_rows[-1]["rd_cutpoint"]) + 0.25
            p_clean_tail = _tromp_partition_to_product(tail_rd, cutpoint_rd, ep)
            mass_clean_tail = tail_mass * p_clean_tail
            rq_last = sorted_rows[-1].get("reject_quality") or {}
            tail_ash = lookup_ash(rq_last, default=min(85.0, feed_ash * 2.2))
            tail_cv = lookup_cv(rq_last, default=max(0.0, feed_cv * (1.0 - min(0.95, tail_ash / 100.0))))
            total_yield += mass_clean_tail
            weighted_ash += mass_clean_tail * tail_ash
            weighted_cv += mass_clean_tail * tail_cv

        if total_yield <= 1e-6 or total_yield >= 1.0 - 1e-6:
            feasibility_warnings.append(
                f"Cutpoint RD {cutpoint_rd:.2f} yields degenerate dry recovery {total_yield:.4f}."
            )
            total_yield = max(1e-4, min(1.0 - 1e-4, total_yield))
        prod_ash = weighted_ash / total_yield
        prod_cv = weighted_cv / total_yield
        is_synthetic_fallback = False
    else:
        # Unmeasured empirical fallback curve when no lab float-sink table is linked
        is_synthetic_fallback = True
        rd_norm = max(1.25, min(2.0, float(cutpoint_rd)))
        stream_penalty = {"dmc": 0.0, "spirals": 0.035, "flotation": 0.06}.get(
            stream_type.lower(), 0.02
        )
        ep_loss = max(0.0, (ep - 0.02) * 0.45)
        raw_yield = 0.52 + 0.50 * (1.0 - math.exp(-3.4 * (rd_norm - 1.22)))
        total_yield = max(0.15, min(0.96, raw_yield - stream_penalty - ep_loss))
        ash_reduction = max(0.28, min(0.85, 0.34 + 0.58 * (rd_norm - 1.25)))
        prod_ash = max(0.0, min(feed_ash * 1.05, feed_ash * ash_reduction + ep * 22.0))
        ash_delta = max(0.0, feed_ash - prod_ash)
        prod_cv = min(36.0, feed_cv + ash_delta * 0.36)

    reject_yield = max(1e-6, 1.0 - total_yield)
    # Exact analyte conservation across feed = product + reject (flag non-physical results)
    reject_ash = (feed_ash - total_yield * prod_ash) / reject_yield
    reject_cv = (feed_cv - total_yield * prod_cv) / reject_yield
    is_physically_valid = True
    if reject_ash < -1e-4 or reject_ash > 100.0 + 1e-4:
        is_physically_valid = False
        feasibility_warnings.append(
            f"Non-physical reject ash ({reject_ash:.2f}%) from feed ash {feed_ash:.2f}%, "
            f"product ash {prod_ash:.2f}% at yield {total_yield:.2%}."
        )
    if reject_cv < -1e-4 or reject_cv > 40.0 + 1e-4:
        is_physically_valid = False
        feasibility_warnings.append(
            f"Non-physical reject CV ({reject_cv:.2f} MJ/kg) from feed CV {feed_cv:.2f} MJ/kg, "
            f"product CV {prod_cv:.2f} MJ/kg at yield {total_yield:.2%}."
        )
    return {
        "yield_fraction": total_yield,
        "product_ash": prod_ash,
        "product_cv": prod_cv,
        "reject_ash": reject_ash,
        "reject_cv": reject_cv,
        "is_synthetic_fallback": is_synthetic_fallback,
        "is_physically_valid": is_physically_valid,
        "feasibility_warnings": feasibility_warnings,
    }


DEFAULT_REF_FEED_ASH = 24.0


def evaluate_default_chpp_fallback(
    feed_ash: float,
    feed_cv: float,
    feed_moisture_pct: float = 8.0,
    yield_adjustment: float = 1.0,
    stages: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Single shared fallback CHPP model used by BOTH simulate_chpp_circuit and MaterialFlowOptimizer (SIX-22)."""
    try:
        y_adj = float(yield_adjustment)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"yield_adjustment must be a finite positive number (got {yield_adjustment!r})") from exc
    if isinstance(yield_adjustment, bool) or not math.isfinite(y_adj) or y_adj <= 0.0:
        raise ValueError(f"yield_adjustment must be a finite positive number (got {yield_adjustment!r})")
    res = simulate_chpp_circuit(
        feed_tonnes=1000.0,
        feed_ash=feed_ash,
        feed_cv=feed_cv,
        feed_moisture_pct=feed_moisture_pct,
        wash_rows=None,
        stages=stages,
    )
    raw_dry_y = (float(res["overall_dry_yield_pct"]) / 100.0) * y_adj
    dry_y = max(0.0, min(1.0, raw_dry_y))
    prod_q = {
        "Ash": round(float(res["blended_product_ash_pct"]), 4),
        "CV": round(float(res["blended_product_cv_mj_kg"]), 4),
    }
    rej_dry_frac = max(1e-6, 1.0 - dry_y)
    rej_ash = (float(feed_ash) - dry_y * prod_q["Ash"]) / rej_dry_frac
    rej_cv = (float(feed_cv) - dry_y * prod_q["CV"]) / rej_dry_frac
    is_valid = bool(res.get("is_physically_valid", True))
    warnings = list(res.get("feasibility_warnings") or [])
    if not math.isfinite(raw_dry_y) or raw_dry_y <= 0.0 or raw_dry_y > 1.0:
        is_valid = False
        warnings.append(f"Adjusted fallback yield {raw_dry_y:.4f} outside (0, 1].")
    if rej_ash < -1e-4 or rej_ash > 100.0 + 1e-4:
        is_valid = False
        warnings.append(f"Fallback reject ash {rej_ash:.2f}% outside [0, 100].")
    if rej_cv < -1e-4 or rej_cv > 40.0 + 1e-4:
        is_valid = False
        warnings.append(f"Fallback reject CV {rej_cv:.2f} MJ/kg outside [0, 40].")
    rej_q = {
        "Ash": round(max(0.0, min(100.0, rej_ash)), 4),
        "CV": round(max(0.0, min(40.0, rej_cv)), 4),
    }
    return {
        "yield_frac": round(dry_y, 6),
        "prod_q": prod_q,
        "rej_q": rej_q,
        "is_valid": is_valid,
        "warnings": warnings,
        "simulation": res,
    }


def adjust_wash_for_feed_quality_checked(
    yield_frac: float,
    prod_q: Dict[str, float],
    rej_q: Dict[str, float],
    feed_q: Dict[str, float],
    ref_feed_ash: float,
) -> tuple[float, Dict[str, float], Dict[str, float], bool, List[str]]:
    """Calibrated feed-quality adjustment returning `(y, prod_q, rej_q, is_valid, violations)` (SIX-04)."""
    violations: List[str] = []
    is_valid = True
    try:
        if isinstance(yield_frac, bool):
            raise TypeError("boolean yield_frac")
        base_y = float(yield_frac)
    except (TypeError, ValueError, OverflowError):
        return 0.0, dict(prod_q), dict(rej_q), False, [f"Invalid non-numeric yield_frac={yield_frac!r}."]
    if not math.isfinite(base_y) or base_y <= 0.0 or base_y > 1.0:
        return base_y, dict(prod_q), dict(rej_q), False, [
            f"Physically impossible yield_frac={base_y} (must be finite and in (0, 1])."
        ]

    try:
        raw_p_ash_chk = lookup_ash(prod_q)
        raw_r_ash_chk = lookup_ash(rej_q)
        raw_p_cv_chk = lookup_cv(prod_q)
        raw_r_cv_chk = lookup_cv(rej_q)
    except ValueError as exc:
        return base_y, dict(prod_q), dict(rej_q), False, [str(exc)]
    for label, val, lo, hi in (
        ("product Ash", raw_p_ash_chk, 0.0, 100.0),
        ("reject Ash", raw_r_ash_chk, 0.0, 100.0),
        ("product CV", raw_p_cv_chk, 0.0, 40.0),
        ("reject CV", raw_r_cv_chk, 0.0, 40.0),
    ):
        if val is not None and (not math.isfinite(val) or val < lo or val > hi):
            is_valid = False
            violations.append(f"{label} ({val}) outside physical bounds [{lo}, {hi}].")

    try:
        feed_ash = lookup_ash(feed_q)
    except ValueError as exc:
        return base_y, dict(prod_q), dict(rej_q), False, violations + [str(exc)]
    try:
        feed_cv_raw = lookup_cv(feed_q)
    except ValueError as exc:
        return base_y, dict(prod_q), dict(rej_q), False, violations + [str(exc)]

    try:
        if isinstance(ref_feed_ash, bool):
            raise TypeError("boolean ref_feed_ash")
        ref_ash_f = float(ref_feed_ash)
    except (TypeError, ValueError, OverflowError):
        return 0.0, dict(prod_q), dict(rej_q), False, [f"Invalid non-numeric ref_feed_ash={ref_feed_ash!r}."]
    if not math.isfinite(ref_ash_f) or ref_ash_f < 0.0 or ref_ash_f > 100.0:
        return base_y, dict(prod_q), dict(rej_q), False, [
            f"Physically impossible ref_feed_ash={ref_feed_ash} (must be finite and in [0, 100])."
        ]
    ref_feed_ash = ref_ash_f

    if feed_ash is None or feed_cv_raw is None:
        return base_y, dict(prod_q), dict(rej_q), False, violations + [
            "Unverified operating point: feed quality metadata (both Ash and CV required) is incomplete."
        ]

    delta_ash = (feed_ash - ref_feed_ash) if feed_ash is not None else 0.0
    if feed_ash is not None and abs(delta_ash) >= 1e-6:
        raw_y = base_y - 0.01 * delta_ash
        eff_yield = max(0.05, min(0.99, raw_y))
        if abs(eff_yield - raw_y) > 1e-6:
            is_valid = False
            violations.append(f"Adjusted yield {raw_y:.4f} required clamping to [{0.05}, {0.99}].")
    else:
        eff_yield = base_y

    try:
        base_prod_ash = lookup_ash(prod_q, default=min(feed_ash, 12.0) if feed_ash is not None else 12.0)
    except ValueError as exc:
        return base_y, dict(prod_q), dict(rej_q), False, violations + [str(exc)]
    rej_frac = max(1e-6, 1.0 - eff_yield)
    prod_q_out = dict(prod_q)
    rej_q_out = dict(rej_q)

    ash_shift = 0.0
    if feed_ash is not None and base_prod_ash is not None:
        if abs(delta_ash) >= 1e-6:
            raw_prod_ash = base_prod_ash + 0.15 * delta_ash
            eff_prod_ash = max(1.0, min(feed_ash, raw_prod_ash))
            if abs(eff_prod_ash - raw_prod_ash) > 1e-6:
                is_valid = False
                violations.append(f"Product ash {raw_prod_ash:.2f}% required clamping.")
            ash_shift = eff_prod_ash - base_prod_ash
            raw_rej_ash = (feed_ash - eff_yield * eff_prod_ash) / rej_frac
            if raw_rej_ash < -1e-4 or raw_rej_ash > 100.0 + 1e-4:
                is_valid = False
                violations.append(f"Non-physical reject ash {raw_rej_ash:.2f}% violates dry ash conservation.")
            eff_rej_ash = max(0.0, min(100.0, raw_rej_ash))

            p_ash_key = "Ash" if "Ash" in prod_q_out else next((k for k in prod_q_out if k.lower() == "ash"), next((k for k in prod_q_out if k.lower().startswith("ash")), "Ash"))
            prod_q_out[p_ash_key] = round(eff_prod_ash, 4)
            r_ash_key = "Ash" if "Ash" in rej_q_out else next((k for k in rej_q_out if k.lower() == "ash"), next((k for k in rej_q_out if k.lower().startswith("ash")), "Ash"))
            rej_q_out[r_ash_key] = round(eff_rej_ash, 4)
        else:
            # SIX-04: Even when feed_ash == ref_feed_ash, verify declared product/reject ash conservation!
            if raw_r_ash_chk is not None:
                bal_ash = eff_yield * base_prod_ash + (1.0 - eff_yield) * raw_r_ash_chk
                if abs(bal_ash - feed_ash) > 0.5:
                    is_valid = False
                    violations.append(
                        f"Ash conservation mismatch: blend {bal_ash:.2f}% != feed {feed_ash:.2f}% "
                        f"(yield={eff_yield:.4f}, prod_ash={base_prod_ash:.2f}%, rej_ash={raw_r_ash_chk:.2f}%)."
                    )
            if eff_yield < 1.0 - 1e-6:
                implied_rej_ash = (feed_ash - eff_yield * base_prod_ash) / rej_frac
                if implied_rej_ash < -1e-4 or implied_rej_ash > 100.0 + 1e-4:
                    is_valid = False
                    violations.append(f"Non-physical implied reject ash {implied_rej_ash:.2f}% violates dry ash conservation.")

    # Always adjust & validate CV whenever feed_cv is provided OR ash shifted
    try:
        base_prod_cv = lookup_cv(prod_q)
        base_rej_cv = lookup_cv(rej_q)
    except ValueError as exc:
        return eff_yield, prod_q_out, rej_q_out, False, violations + [str(exc)]
    if base_prod_cv is not None and (abs(ash_shift) >= 1e-6 or feed_cv_raw is not None):
        raw_p_cv = base_prod_cv - 0.30 * ash_shift
        eff_prod_cv = max(4.0, min(36.0, raw_p_cv))
        if abs(eff_prod_cv - raw_p_cv) > 1e-6:
            is_valid = False
            violations.append(f"Product CV {raw_p_cv:.2f} MJ/kg required clamping.")
        p_cv_key = "CV" if "CV" in prod_q_out else next((k for k in prod_q_out if k.lower() == "cv"), next((k for k in prod_q_out if k.lower().startswith("cv")), "CV"))
        prod_q_out[p_cv_key] = round(eff_prod_cv, 4)

        ref_feed_cv = feed_cv_raw
        if ref_feed_cv is None and base_rej_cv is not None:
            ref_feed_cv = base_y * base_prod_cv + (1.0 - base_y) * base_rej_cv
        if ref_feed_cv is not None and eff_yield < 1.0 - 1e-6:
            raw_rej_cv = (ref_feed_cv - eff_yield * eff_prod_cv) / rej_frac
            if raw_rej_cv < -1e-4 or raw_rej_cv > 36.0 + 1e-4:
                is_valid = False
                violations.append(
                    f"Non-physical reject CV {raw_rej_cv:.2f} MJ/kg violates energy conservation "
                    f"(feed_cv={ref_feed_cv:.2f}, prod_cv={eff_prod_cv:.2f}, yield={eff_yield:.4f})."
                )
            elif abs(ash_shift) < 1e-6 and base_rej_cv is not None and abs(raw_rej_cv - base_rej_cv) > 0.5:
                bal_cv = eff_yield * eff_prod_cv + (1.0 - eff_yield) * base_rej_cv
                if abs(bal_cv - ref_feed_cv) > 0.5:
                    is_valid = False
                    violations.append(
                        f"CV energy balance mismatch: blend {bal_cv:.2f} != feed {ref_feed_cv:.2f} MJ/kg."
                    )
            eff_rej_cv = max(0.0, min(36.0, raw_rej_cv))
            r_cv_key = "CV" if "CV" in rej_q_out else next((k for k in rej_q_out if k.lower() == "cv"), next((k for k in rej_q_out if k.lower().startswith("cv")), "CV"))
            rej_q_out[r_cv_key] = round(eff_rej_cv, 4)

    return eff_yield, prod_q_out, rej_q_out, is_valid, violations


def adjust_wash_for_feed_quality(
    yield_frac: float,
    prod_q: Dict[str, float],
    rej_q: Dict[str, float],
    feed_q: Dict[str, float],
    ref_feed_ash: float,
) -> tuple[float, Dict[str, float], Dict[str, float]]:
    """Shared calibrated feed-quality adjustment for CHPP & MILP optimizer (3-tuple wrapper)."""
    ey, pq, rq, _ok, _viols = adjust_wash_for_feed_quality_checked(
        yield_frac, prod_q, rej_q, feed_q, ref_feed_ash
    )
    return ey, pq, rq


def simulate_chpp_circuit(
    feed_tonnes: float,
    feed_ash: float = 24.0,
    feed_cv: float = 21.5,
    feed_moisture_pct: float = 8.0,
    wash_rows: Optional[List[Dict[str, Any]]] = None,
    stages: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Simulate a multi-stage CHPP size-fraction & bypass circuit with strict dry mass balance."""
    for _lbl, _val in (
        ("feed_tonnes", feed_tonnes),
        ("feed_ash", feed_ash),
        ("feed_cv", feed_cv),
        ("feed_moisture_pct", feed_moisture_pct),
    ):
        try:
            _fv = float(_val)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"{_lbl} must be a finite number") from exc
        if isinstance(_val, bool) or not math.isfinite(_fv):
            raise ValueError(f"{_lbl} must be finite (got {_val!r})")
    if feed_tonnes <= 0:
        raise ValueError("feed_tonnes must be positive")
    if not (0.0 <= feed_ash <= 100.0):
        raise ValueError(f"feed_ash must be between 0 and 100 (got {feed_ash})")
    if not (0.0 < feed_cv <= 40.0):
        raise ValueError(f"feed_cv must be between 0 and 40 MJ/kg (got {feed_cv})")
    if not (0.0 <= feed_moisture_pct < 80.0):
        raise ValueError(f"feed_moisture_pct must be between 0 and 80 (got {feed_moisture_pct})")

    def _parse_stage_num(raw_val: Any, lbl: str, default: Optional[float] = None, allow_none: bool = False) -> Optional[float]:
        if raw_val is None:
            if allow_none:
                return None
            if default is not None:
                return default
            raise ValueError(f"Stage {lbl} is required")
        if isinstance(raw_val, bool):
            raise ValueError(f"Stage {lbl} must be numeric, not boolean (got {raw_val!r})")
        try:
            fv = float(raw_val)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"Stage {lbl} must be a finite number (got {raw_val!r})") from exc
        if not math.isfinite(fv):
            raise ValueError(f"Stage {lbl} must be finite (got {raw_val!r})")
        return fv

    raw_stages = stages if stages else DEFAULT_CIRCUIT_STAGES
    parsed: List[CircuitStageInput] = []
    for item in raw_stages:
        frac = _parse_stage_num(item.get("feed_fraction", 0.0), "feed_fraction", default=0.0)
        if frac < 0:
            raise ValueError("Stage feed_fraction must be finite and non-negative")
        raw_pm = item.get("product_moisture_pct", 8.5)
        p_moist = _parse_stage_num(0.0 if raw_pm is None else raw_pm, "product_moisture_pct", default=0.0)
        if not (0.0 <= p_moist < 60.0):
            raise ValueError(f"Stage product_moisture_pct must be finite and in [0, 60) (got {p_moist})")
        raw_ep = item.get("tromp_ep", 0.035)
        ep_val = _parse_stage_num(0.0 if raw_ep is None else raw_ep, "tromp_ep", default=0.0)
        if ep_val < 0.0:
            raise ValueError(f"Stage tromp_ep must be finite and non-negative (got {ep_val})")
        cut_val = _parse_stage_num(item.get("cutpoint_rd"), "cutpoint_rd", allow_none=True)
        if cut_val is not None and not (1.0 < cut_val < 3.0):
            raise ValueError(f"Stage cutpoint_rd must be finite and in (1.0, 3.0) (got {cut_val})")
        bp_ash_f = _parse_stage_num(item.get("bypass_ash_pct"), "bypass_ash_pct", allow_none=True)
        if bp_ash_f is not None and not (0.0 <= bp_ash_f <= 100.0):
            raise ValueError(f"Stage bypass_ash_pct must be finite and in [0, 100] (got {bp_ash_f})")
        bp_cv_f = _parse_stage_num(item.get("bypass_cv_mj_kg"), "bypass_cv_mj_kg", allow_none=True)
        if bp_cv_f is not None and not (0.0 <= bp_cv_f <= 40.0):
            raise ValueError(f"Stage bypass_cv_mj_kg must be finite and in [0, 40] (got {bp_cv_f})")
        parsed.append(
            CircuitStageInput(
                stage_name=str(item.get("stage_name") or "Stage"),
                stream_type=str(item.get("stream_type") or "dmc").lower(),
                feed_fraction=frac,
                cutpoint_rd=cut_val,
                tromp_ep=ep_val,
                product_moisture_pct=p_moist,
                bypass_ash_pct=bp_ash_f,
                bypass_cv_mj_kg=bp_cv_f,
            )
        )

    total_frac = sum(s.feed_fraction for s in parsed)
    if not math.isfinite(total_frac) or total_frac <= 1e-6:
        raise ValueError("Sum of stage feed_fraction values must be finite and positive")

    feed_dry_tonnes = feed_tonnes * max(0.01, 1.0 - feed_moisture_pct / 100.0)

    stage_results: List[Dict[str, Any]] = []
    total_prod_dry = 0.0
    total_rej_dry = 0.0
    total_prod_ar = 0.0
    weighted_ash_num = 0.0
    weighted_cv_num = 0.0
    weighted_moist_num = 0.0
    total_rej_ash_mass = 0.0
    total_rej_energy = 0.0
    any_synthetic_fallback = False
    is_physically_valid = True
    feasibility_warnings: List[str] = []

    ref_ash_samples: List[float] = []
    if wash_rows and len(wash_rows) >= 2:
        for wr in wash_rows:
            raw_cy = wr.get("cumulative_yield", 0.0)
            if isinstance(raw_cy, bool):
                raise ValueError("wash_rows cumulative_yield must be numeric, not boolean")
            try:
                cy_f = float(raw_cy)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"wash_rows cumulative_yield must be finite (got {raw_cy!r})") from exc
            if not math.isfinite(cy_f):
                raise ValueError(f"wash_rows cumulative_yield must be finite (got {raw_cy!r})")
            cy_r = max(0.0, min(1.0, cy_f))
            pa_r = lookup_ash(wr.get("product_quality"))
            ra_r = lookup_ash(wr.get("reject_quality"))
            if pa_r is not None and ra_r is not None:
                ref_ash_samples.append(cy_r * pa_r + (1.0 - cy_r) * ra_r)
    # FLOW-R7: Unify fallback reference ash (24.0%) with MaterialFlowOptimizer.
    implied_ref_ash = (
        sum(ref_ash_samples) / len(ref_ash_samples) if ref_ash_samples else DEFAULT_REF_FEED_ASH
    )

    for st in parsed:
        norm_frac = st.feed_fraction / total_frac
        st_feed_ar = feed_tonnes * norm_frac
        st_feed_dry = feed_dry_tonnes * norm_frac

        if st.stream_type == "bypass":
            y_frac = 1.0
            p_ash = float(st.bypass_ash_pct if st.bypass_ash_pct is not None else feed_ash)
            p_cv = float(st.bypass_cv_mj_kg if st.bypass_cv_mj_kg is not None else feed_cv)
            r_ash = 0.0
            r_cv = 0.0
            st_synthetic = False
        else:
            cut_rd = float(st.cutpoint_rd if st.cutpoint_rd is not None else 1.50)
            res = _washability_at_cutpoint(
                wash_rows=wash_rows,
                feed_ash=feed_ash,
                feed_cv=feed_cv,
                cutpoint_rd=cut_rd,
                ep=st.tromp_ep,
                stream_type=st.stream_type,
            )
            y_frac = res["yield_fraction"]
            p_ash = res["product_ash"]
            p_cv = res["product_cv"]
            r_ash = res["reject_ash"]
            r_cv = res["reject_cv"]
            if wash_rows and abs(feed_ash - implied_ref_ash) >= 1e-6:
                y_frac, adj_pq, adj_rq, adj_ok, adj_viols = adjust_wash_for_feed_quality_checked(
                    y_frac,
                    {"Ash": p_ash, "CV": p_cv},
                    {"Ash": r_ash, "CV": r_cv},
                    {"Ash": feed_ash, "CV": feed_cv},
                    implied_ref_ash,
                )
                p_ash = float(adj_pq.get("Ash", p_ash))
                p_cv = float(adj_pq.get("CV", p_cv))
                r_ash = float(adj_rq.get("Ash", r_ash))
                r_cv = float(adj_rq.get("CV", r_cv))
                if not adj_ok:
                    is_physically_valid = False
                for av in adj_viols:
                    if av not in feasibility_warnings:
                        feasibility_warnings.append(av)
            st_synthetic = bool(res.get("is_synthetic_fallback"))
            if st_synthetic:
                any_synthetic_fallback = True
            if not res.get("is_physically_valid", True):
                is_physically_valid = False
            for fw in res.get("feasibility_warnings", []):
                if fw not in feasibility_warnings:
                    feasibility_warnings.append(fw)

        prod_dry = st_feed_dry * y_frac
        rej_dry = max(0.0, st_feed_dry - prod_dry)
        moist_frac = max(0.0, min(0.45, st.product_moisture_pct / 100.0))
        prod_ar = prod_dry / max(0.05, 1.0 - moist_frac)

        total_prod_dry += prod_dry
        total_rej_dry += rej_dry
        total_prod_ar += prod_ar
        weighted_ash_num += prod_dry * p_ash
        weighted_cv_num += prod_dry * p_cv
        weighted_moist_num += prod_ar * st.product_moisture_pct
        total_rej_ash_mass += rej_dry * r_ash
        total_rej_energy += rej_dry * r_cv

        stage_results.append(
            {
                "stage_name": st.stage_name,
                "stream_type": st.stream_type,
                "feed_share_pct": round(norm_frac * 100.0, 2),
                "feed_tonnes_ar": round(st_feed_ar, 2),
                "feed_tonnes_dry": round(st_feed_dry, 2),
                "cutpoint_rd": st.cutpoint_rd,
                "tromp_ep": st.tromp_ep,
                "yield_dry_pct": round(y_frac * 100.0, 2),
                "product_tonnes_dry": round(prod_dry, 2),
                "product_tonnes_ar": round(prod_ar, 2),
                "reject_tonnes_dry": round(rej_dry, 2),
                "product_ash_pct": round(p_ash, 2),
                "product_cv_mj_kg": round(p_cv, 2),
                "product_moisture_pct": round(st.product_moisture_pct, 2),
                "reject_ash_pct": round(r_ash, 2),
                "reject_cv_mj_kg": round(r_cv, 2),
                "is_synthetic_fallback": st_synthetic,
            }
        )

    blended_ash = weighted_ash_num / max(1e-6, total_prod_dry)
    blended_cv = weighted_cv_num / max(1e-6, total_prod_dry)
    blended_moist = weighted_moist_num / max(1e-6, total_prod_ar)
    dry_yield_pct = (total_prod_dry / max(1e-6, feed_dry_tonnes)) * 100.0
    ar_yield_pct = (total_prod_ar / max(1e-6, feed_tonnes)) * 100.0
    mass_balance_error = abs((total_prod_dry + total_rej_dry) - feed_dry_tonnes)
    feed_ash_mass = feed_dry_tonnes * feed_ash / 100.0
    out_ash_mass = (weighted_ash_num + total_rej_ash_mass) / 100.0
    ash_mass_residual = abs(out_ash_mass - feed_ash_mass)
    feed_energy_gj = feed_dry_tonnes * feed_cv
    out_energy_gj = weighted_cv_num + total_rej_energy
    energy_residual_gj = abs(out_energy_gj - feed_energy_gj)
    # Gate physical validity on total analyte balance (including bypass overrides — FLOW-04)
    if ash_mass_residual > max(1e-2, 0.005 * feed_ash_mass):
        is_physically_valid = False
        feasibility_warnings.append(
            f"Ash mass balance residual ({ash_mass_residual:.3f} t) exceeds tolerance; "
            "check bypass or wash table ash values."
        )
    if energy_residual_gj > max(1e-1, 0.005 * feed_energy_gj):
        is_physically_valid = False
        feasibility_warnings.append(
            f"Energy balance residual ({energy_residual_gj:.3f} GJ) exceeds tolerance; "
            "check bypass or wash table CV values."
        )

    payload = {
        "feed_tonnes_ar": round(feed_tonnes, 2),
        "feed_tonnes_dry": round(feed_dry_tonnes, 2),
        "feed_ash_pct": round(feed_ash, 2),
        "feed_cv_mj_kg": round(feed_cv, 2),
        "feed_moisture_pct": round(feed_moisture_pct, 2),
        "product_tonnes_dry": round(total_prod_dry, 2),
        "product_tonnes_ar": round(total_prod_ar, 2),
        "reject_tonnes_dry": round(total_rej_dry, 2),
        "overall_dry_yield_pct": round(dry_yield_pct, 2),
        "overall_ar_yield_pct": round(ar_yield_pct, 2),
        "blended_product_ash_pct": round(blended_ash, 2),
        "blended_product_cv_mj_kg": round(blended_cv, 2),
        "blended_product_moisture_pct": round(blended_moist, 2),
        "dry_mass_balance_error_tonnes": round(mass_balance_error, 6),
        "is_synthetic_fallback": any_synthetic_fallback,
        "reference_feed_ash_pct": round(implied_ref_ash, 4),
        "is_physically_valid": is_physically_valid,
        "feasibility_warnings": feasibility_warnings,
        "analyte_mass_balance": {
            "dry_mass_residual_t": round(mass_balance_error, 6),
            "ash_mass_residual_t": round(ash_mass_residual, 6),
            "energy_residual_gj": round(energy_residual_gj, 6),
        },
        "stages": stage_results,
    }
    if any_synthetic_fallback:
        payload["model_warning"] = (
            "Empirical fallback formula used (no lab float-sink washability table provided); "
            "not valid for compliance decisions."
        )
    return payload
