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
from .time_contract import actual_utc_instant, period_utc_bounds, resolve_site_timezone, to_site_local_naive


DEFAULT_CAPEX = [
    {"item": "Box-Cut & Pre-Strip Infrastructure", "period_index": 0, "amount": 4500000.0},
    {"item": "CHPP Primary Module & Loadout Upgrade", "period_index": 1, "amount": 3200000.0},
    {"item": "Haul Road & Dewatering Pump Station", "period_index": 2, "amount": 1800000.0},
    {"item": "Sustaining Fleet Component Rebuild", "period_index": 4, "amount": 2100000.0},
]


VALID_ACTUALS_SOURCE_TYPES = ("survey", "weighbridge", "plant_feed")


def _parse_strict_bool(value: Any) -> Optional[bool]:
    """Parse booleans strictly so strings like 'false' or '0' never evaluate truthy."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if math.isfinite(float(value)) and value in (0, 1):
            return bool(int(value))
        return None
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm in {"true", "1", "yes", "y"}:
            return True
        if norm in {"false", "0", "no", "n", ""}:
            return False
        return None
    return None


def _validate_scenario_parameters(sc: MineBudgetScenario) -> None:
    """Reject out-of-range or non-finite financial parameters instead of silently clamping."""
    def _check_finite(name: str, val: Any) -> float:
        if val is None:
            raise ValueError(f"INVALID_BUDGET_PARAMETER: {name} is required.")
        try:
            fval = float(val)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"INVALID_BUDGET_PARAMETER: {name} must be numeric.") from exc
        if not math.isfinite(fval):
            raise ValueError(f"INVALID_BUDGET_PARAMETER: {name} must be finite.")
        return fval

    chpp_yield = _check_finite("chpp_yield_pct", sc.chpp_yield_pct)
    if not (0.0 < chpp_yield <= 100.0):
        raise ValueError("INVALID_BUDGET_PARAMETER: chpp_yield_pct must be in (0, 100].")

    disc = _check_finite("discount_rate_pct", sc.discount_rate_pct)
    if not (0.0 <= disc <= 100.0):
        raise ValueError("INVALID_BUDGET_PARAMETER: discount_rate_pct must be in [0, 100].")

    tax = _check_finite("corporate_tax_pct", sc.corporate_tax_pct)
    if not (0.0 <= tax <= 100.0):
        raise ValueError("INVALID_BUDGET_PARAMETER: corporate_tax_pct must be in [0, 100].")

    roy = _check_finite("royalty_pct", sc.royalty_pct)
    if not (0.0 <= roy <= 100.0):
        raise ValueError("INVALID_BUDGET_PARAMETER: royalty_pct must be in [0, 100].")

    exp_split = _check_finite("export_split_pct", sc.export_split_pct)
    if not (0.0 <= exp_split <= 100.0):
        raise ValueError("INVALID_BUDGET_PARAMETER: export_split_pct must be in [0, 100].")

    ppy = _check_finite("periods_per_year", sc.periods_per_year)
    if ppy < 1.0:
        raise ValueError("INVALID_BUDGET_PARAMETER: periods_per_year must be >= 1.")


def _build_capex_and_depreciation_schedules(
    capex_items: Optional[List[Dict[str, Any]]],
    max_cal_idx: int,
    periods_per_year: float,
) -> Tuple[Dict[int, float], Dict[int, float], List[Dict[str, Any]], float, int, float]:
    """Validate CAPEX schedule, compute straight-line depreciation, and track tail basis beyond horizon (FIN-F03)."""
    default_life = max(1, int(round(max(1.0, float(periods_per_year)) * 5.0)))
    base_capex_by_idx: Dict[int, float] = {}
    base_depr_by_idx: Dict[int, float] = {}
    unallocated_items: List[Dict[str, Any]] = []
    unallocated_total = 0.0
    undepreciated_beyond_horizon = 0.0

    for row in capex_items or []:
        item_name = str(row.get("item") or "Unnamed CAPEX")
        try:
            p_idx = int(row.get("period_index", 0) or 0)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"INVALID_CAPEX_PERIOD: CAPEX item '{item_name}' has non-integer period_index."
            ) from exc
        if p_idx < 0:
            raise ValueError(
                f"INVALID_CAPEX_PERIOD: CAPEX item '{item_name}' has negative period_index {p_idx}."
            )
        try:
            amt = float(row.get("amount", 0.0) or 0.0)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"INVALID_CAPEX_PERIOD: CAPEX item '{item_name}' has non-numeric amount."
            ) from exc
        if not math.isfinite(amt) or amt < 0.0:
            raise ValueError(
                f"INVALID_CAPEX_PERIOD: CAPEX item '{item_name}' has negative or non-finite amount {amt}."
            )

        raw_life = row.get("useful_life_periods")
        if raw_life is not None:
            try:
                life = int(raw_life)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"INVALID_CAPEX_PERIOD: CAPEX item '{item_name}' has non-integer useful_life_periods."
                ) from exc
            if life < 1:
                raise ValueError(
                    f"INVALID_CAPEX_PERIOD: useful_life_periods must be >= 1 for '{item_name}'."
                )
        else:
            life = default_life

        if p_idx > max_cal_idx:
            unallocated_items.append({
                "item": item_name,
                "period_index": p_idx,
                "amount": round(amt, 2),
                "horizon_max_period_index": max_cal_idx,
            })
            unallocated_total += amt
            continue

        base_capex_by_idx[p_idx] = base_capex_by_idx.get(p_idx, 0.0) + amt
        annual_depr = amt / float(life)
        end_excl = min(max_cal_idx + 1, p_idx + life)
        for t in range(p_idx, end_excl):
            base_depr_by_idx[t] = base_depr_by_idx.get(t, 0.0) + annual_depr
        if p_idx + life > max_cal_idx + 1:
            rem_periods = (p_idx + life) - (max_cal_idx + 1)
            undepreciated_beyond_horizon += annual_depr * rem_periods

    return (
        base_capex_by_idx,
        base_depr_by_idx,
        unallocated_items,
        unallocated_total,
        default_life,
        undepreciated_beyond_horizon,
    )


def _compute_irr_detailed(
    cashflows: List[float],
    periods_per_year: float = 4.0,
    elapsed_years: Optional[List[float]] = None,
) -> Tuple[Optional[float], str]:
    """Compute annualized IRR / dated XIRR (%) and explicit convergence status (FIN-F04, FIN-7-07).

    Periodic mode solves the exact polynomial in y = 1/(1+r) via companion-matrix eigenvalues
    (``np.roots``) to recover closely spaced and multiple real roots that coarse grids miss.
    Dated mode augments the base grid with derivative-based local extremum bracketing before
    bisecting every sign change of NPV(r). When multiple roots exist in ``r > -1``, returns
    the smallest finite root in ascending order with status ``"multiple_roots"``.
    """
    if not cashflows or len(cashflows) < 2:
        return None, "no_sign_change"
    if not all(c is not None and math.isfinite(float(c)) for c in cashflows):
        return None, "non_finite_cashflows"
    has_pos = any(c > 0 for c in cashflows)
    has_neg = any(c < 0 for c in cashflows)
    if not (has_pos and has_neg):
        return None, "no_sign_change"

    grid = [
        -0.9999, -0.99, -0.95, -0.90, -0.75, -0.5, -0.3, -0.2, -0.15, -0.1,
        -0.05, 0.0, 0.05, 0.1, 0.2, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 50.0,
    ]

    dated_valid = (
        elapsed_years is not None
        and len(elapsed_years) == len(cashflows)
        and all(t is not None and math.isfinite(float(t)) for t in elapsed_years)
    )
    if dated_valid and elapsed_years is not None:
        t_min = min(float(t) for t in elapsed_years)
        t_max = max(float(t) for t in elapsed_years)
        if (t_max - t_min) <= 1e-9:
            return None, "degenerate_dates"
        use_dated = True
    else:
        use_dated = False

    # Aggregate net cashflows by exact timestamp / index and drop net-zero entries so
    # duplicate dates never cancel catastrophically and leading zeros never shift t0.
    raw_scale = sum(abs(float(c)) for c in cashflows)
    if raw_scale <= 0.0 or not math.isfinite(raw_scale):
        return None, "no_sign_change"
    nz_eps = 1e-12 * raw_scale
    if use_dated and elapsed_years is not None:
        net_by_t: Dict[float, float] = {}
        for cf, t_raw in zip(cashflows, elapsed_years):
            tk = float(t_raw)
            net_by_t[tk] = net_by_t.get(tk, 0.0) + float(cf)
        nz_items = sorted((t, c) for t, c in net_by_t.items() if abs(c) > nz_eps)
    else:
        nz_items = [(float(idx), float(c)) for idx, c in enumerate(cashflows) if abs(float(c)) > nz_eps]

    if len(nz_items) < 2:
        return None, "no_sign_change"
    if use_dated and (nz_items[-1][0] - nz_items[0][0]) <= 1e-9:
        return None, "degenerate_dates"
    if not (any(c > 0.0 for _, c in nz_items) and any(c < 0.0 for _, c in nz_items)):
        return None, "no_sign_change"

    # Anchor t0 at the earliest non-zero cashflow so exponents start at 0 and IRR is invariant
    t0 = nz_items[0][0]
    exps = [t - t0 for t, _ in nz_items]
    eff_cfs = [c for _, c in nz_items]
    cf_scale = sum(abs(c) for c in eff_cfs)
    tol = 1e-9 * cf_scale
    dominant_cf = eff_cfs[-1]

    def npv_fn(r_rate: float) -> float:
        total = 0.0
        base = 1.0 + r_rate
        if base <= 1e-12:
            return math.copysign(float("inf"), dominant_cf)
        for cf, t_yr in zip(eff_cfs, exps):
            if t_yr == 0.0:
                total += cf
                continue
            try:
                denom = base ** t_yr
            except OverflowError:
                if base >= 1.0:
                    continue  # cf / +inf == 0.0
                return math.copysign(float("inf"), dominant_cf)
            if not math.isfinite(denom):
                if base >= 1.0:
                    continue
                return math.copysign(float("inf"), dominant_cf)
            if denom == 0.0:
                return math.copysign(float("inf"), dominant_cf)
            total += cf / denom
        return total

    def dnpv_fn(r_rate: float) -> float:
        total = 0.0
        base = 1.0 + r_rate
        if base <= 1e-12:
            return float("nan")
        for cf, t_yr in zip(eff_cfs, exps):
            if t_yr <= 0.0:
                continue
            try:
                denom = base ** (t_yr + 1.0)
            except OverflowError:
                if base >= 1.0:
                    continue  # term / +inf == 0.0
                return math.copysign(float("inf"), -dominant_cf)
            if not math.isfinite(denom):
                if base >= 1.0:
                    continue
                return math.copysign(float("inf"), -dominant_cf)
            if denom == 0.0:
                return math.copysign(float("inf"), -dominant_cf)
            total -= cf * t_yr / denom
        return total

    def _to_annual_pct(r_rate: float) -> Optional[float]:
        if not math.isfinite(r_rate) or r_rate <= -0.999999:
            return None
        try:
            ann = (
                r_rate * 100.0
                if use_dated
                else (((1.0 + r_rate) ** max(1.0, float(periods_per_year)) - 1.0) * 100.0)
            )
        except OverflowError:
            return None
        if not math.isfinite(ann) or abs(ann) > 1e12:
            return None
        return round(ann, 2)

    found_roots: List[float] = []

    def _record_root(r_val: float) -> None:
        if r_val <= -0.999999 or not math.isfinite(r_val):
            return
        if all(abs(r_val - prev) > 1e-5 for prev in found_roots):
            found_roots.append(r_val)

    def _bisect(fn, a: float, b: float, fa: float, max_iter: int = 100) -> Optional[float]:
        lo, hi, f_lo = a, b, fa
        for _ in range(max_iter):
            mid = 0.5 * (lo + hi)
            f_mid = fn(mid)
            if not math.isfinite(f_mid):
                return None
            if abs(f_mid) <= tol or abs(hi - lo) <= 1e-11:
                return mid
            if f_lo * f_mid <= 0:
                hi = mid
            else:
                lo = mid
                f_lo = f_mid
        return 0.5 * (lo + hi)

    def _unscaled_abs_npv(r_rate: float) -> Optional[float]:
        base = 1.0 + r_rate
        if base <= 1e-12:
            return None
        total = 0.0
        for cf, t_yr in zip(eff_cfs, exps):
            if t_yr == 0.0:
                total += abs(cf)
                continue
            try:
                denom = base ** t_yr
            except OverflowError:
                if base >= 1.0:
                    continue
                return None
            if not math.isfinite(denom) or denom == 0.0:
                if base >= 1.0:
                    continue
                return None
            total += abs(cf) / denom
        return total if math.isfinite(total) else None

    # 1. Exact polynomial companion-matrix roots for periodic cashflows (y = 1 / (1 + r))
    if not use_dated:
        try:
            import numpy as np

            coeffs = [float(c) for c in reversed(cashflows)]
            while len(coeffs) > 1 and abs(coeffs[0]) == 0.0:
                coeffs.pop(0)
            if len(coeffs) >= 2:
                roots_y = np.roots(coeffs)
                for y in roots_y:
                    if abs(float(y.imag)) > 1e-6 * max(1.0, abs(float(y.real))):
                        continue
                    yr = float(y.real)
                    if yr <= 1e-12:
                        continue
                    r_cand = (1.0 / yr) - 1.0
                    if r_cand <= -0.999999 or not math.isfinite(r_cand):
                        continue
                    r_cur = r_cand
                    for _ in range(8):
                        fv = npv_fn(r_cur)
                        if not math.isfinite(fv) or abs(fv) <= tol:
                            break
                        dfv = dnpv_fn(r_cur)
                        if not math.isfinite(dfv) or abs(dfv) < 1e-15 * cf_scale:
                            break
                        r_next = r_cur - fv / dfv
                        if r_next <= -0.999999 or abs(r_next - r_cur) > 0.5 * max(1.0, abs(r_cur)):
                            break
                        r_cur = r_next
                    if math.isfinite(npv_fn(r_cur)):
                        u_abs_p = _unscaled_abs_npv(r_cur)
                        if u_abs_p is not None and u_abs_p > 0.0 and abs(npv_fn(r_cur)) <= 1e-9 * u_abs_p:
                            _record_root(r_cur)
        except Exception:
            pass

    # 2. Exact Rolle-Cascade exponential-polynomial root isolation (FIN-8-04 / FIN-7-07)
    # Transform x = ln(1 + r) so g(x) = sum(c_j * exp(-t_j * x)) is entire C^inf.
    # Each differentiation eliminates the smallest-exponent constant term (after shift),
    # strictly reducing term count m -> m-1 down to the closed-form 2-term base case.
    strict_tol = 1e-11 * cf_scale
    unresolved = False

    def _eval_exp_poly_norm(terms: List[tuple[float, float]], x: float) -> tuple[float, float, float]:
        """Return (scaled_value, scaled_abs_sum, max_log_term) using log-sum-exp shift (FIN-9-01)."""
        max_arg = max(-t_j * x for _c_j, t_j in terms)
        s = 0.0
        abs_sum = 0.0
        for c_j, t_j in terms:
            arg = (-t_j * x) - max_arg
            if arg > -745.0:
                mag = math.exp(arg)
                s += c_j * mag
                abs_sum += abs(c_j) * mag
        if not (math.isfinite(s) and math.isfinite(abs_sum)):
            return float("nan"), float("nan"), max_arg
        return s, abs_sum, max_arg

    def _bisect_exp_poly(terms: List[tuple[float, float]], lo: float, hi: float, f_lo: float) -> Optional[float]:
        for _ in range(100):
            mid = 0.5 * (lo + hi)
            if hi - lo <= 1e-12 * max(1.0, abs(mid)):
                return mid
            f_mid, abs_mid, _ = _eval_exp_poly_norm(terms, mid)
            if not math.isfinite(f_mid) or not math.isfinite(abs_mid):
                return None
            if abs(f_mid) <= 1e-15 * abs_mid:
                return mid
            if (f_lo < 0.0 and f_mid < 0.0) or (f_lo > 0.0 and f_mid > 0.0):
                lo = mid
                f_lo = f_mid
            else:
                hi = mid
        return 0.5 * (lo + hi)

    def _solve_rolle_cascade(raw_terms: List[tuple[float, float]], is_top_level: bool = False) -> List[float]:
        nonlocal unresolved
        terms = [(c, t) for c, t in raw_terms if abs(c) > 0.0]
        if len(terms) < 2:
            return []
        terms.sort(key=lambda item: item[1])
        t_min = terms[0][1]
        terms = [(c, t - t_min) for c, t in terms]
        # Scale coefficients to O(1) to prevent overflow in -c * t and underflow in c0 * c1
        c_max = max(abs(c) for c, _ in terms)
        if c_max <= 0.0 or not math.isfinite(c_max):
            unresolved = True
            return []
        terms = [(c / c_max, t) for c, t in terms]
        # Base case: 2 terms c0 + c1 * exp(-a1 * x) = 0
        if len(terms) == 2:
            (c0, _), (c1, a1) = terms[0], terms[1]
            if a1 <= 0.0 or (c0 > 0.0) == (c1 > 0.0):
                return []
            return [(math.log(abs(c1)) - math.log(abs(c0))) / a1]

        deriv_terms = [(-c * t, t) for c, t in terms[1:] if t > 0.0]
        d_max = max((abs(c) for c, _ in deriv_terms), default=0.0)
        if d_max <= 0.0 or not math.isfinite(d_max):
            unresolved = True
            return []
        deriv_terms = [(c / d_max, t) for c, t in deriv_terms]
        crit = sorted(_solve_rolle_cascade(deriv_terms, is_top_level=False))

        # Build bracketing endpoints spanning all monotone intervals (-inf, c1, ..., ck, +inf)
        x_lo = min((crit[0] - 1.0) if crit else -1.0, -1.0)
        target_neg_sign = terms[-1][0]  # dominant as x -> -inf
        step_lo = 1.0
        lo_ok = False
        for _ in range(30):
            fv, av, _ma = _eval_exp_poly_norm(terms, x_lo)
            if math.isfinite(fv) and math.isfinite(av) and ((fv > 0.0) == (target_neg_sign > 0.0)) and abs(fv) > 0.0:
                lo_ok = True
                break
            if x_lo <= -500.0:
                break
            x_lo = max(-500.0, x_lo - step_lo)
            step_lo *= 2.0

        x_hi = max((crit[-1] + 1.0) if crit else 1.0, 1.0)
        target_pos_sign = terms[0][0]  # dominant as x -> +inf (t=0)
        step_hi = 1.0
        hi_ok = False
        for _ in range(30):
            fv, av, _ma = _eval_exp_poly_norm(terms, x_hi)
            if math.isfinite(fv) and math.isfinite(av) and ((fv > 0.0) == (target_pos_sign > 0.0)) and abs(fv) > 0.0:
                hi_ok = True
                break
            if x_hi >= 500.0:
                break
            x_hi = min(500.0, x_hi + step_hi)
            step_hi *= 2.0

        if not (lo_ok and hi_ok):
            unresolved = True

        pts = [x_lo] + crit + [x_hi]
        roots_x: List[float] = []
        evals_x = [_eval_exp_poly_norm(terms, px) for px in pts]
        vals_x = [ev[0] for ev in evals_x]
        abs_x = [ev[1] for ev in evals_x]
        has_bracketed_root = [False] * len(pts)
        for idx in range(len(pts) - 1):
            a, b = pts[idx], pts[idx + 1]
            fa, fb = vals_x[idx], vals_x[idx + 1]
            if b <= a or not (math.isfinite(fa) and math.isfinite(fb)):
                continue
            if (fa < 0.0 and fb > 0.0) or (fa > 0.0 and fb < 0.0):
                has_bracketed_root[idx] = True
                has_bracketed_root[idx + 1] = True
                xr = _bisect_exp_poly(terms, a, b, fa)
                if xr is not None and all(abs(xr - prev) > 1e-9 for prev in roots_x):
                    roots_x.append(xr)
        # FIN-9-01: Never accept a scaled residual against unscaled sum(|c|).
        # At top level, if a critical point is near-zero:
        #   - if neighboring samples strictly change sign (odd-multiplicity root, e.g. triple root),
        #     accept the root!
        #   - if there is NO sign change across neighbors (even/tangent root or numerical noise),
        #     flag `unresolved` (never falsely claim `converged`).
        for idx, px in enumerate(pts):
            if not (math.isfinite(vals_x[idx]) and math.isfinite(abs_x[idx])):
                continue
            rel_tol = 1e-13 * abs_x[idx]
            if abs(vals_x[idx]) <= rel_tol:
                if is_top_level:
                    if not has_bracketed_root[idx]:
                        odd_sign_change = False
                        if 0 < idx < len(pts) - 1:
                            fl = vals_x[idx - 1]
                            fr = vals_x[idx + 1]
                            if (
                                math.isfinite(fl)
                                and math.isfinite(fr)
                                and ((fl < 0.0 and fr > 0.0) or (fl > 0.0 and fr < 0.0))
                            ):
                                odd_sign_change = True
                        if odd_sign_change:
                            if all(abs(px - prev) > 1e-9 for prev in roots_x):
                                roots_x.append(px)
                        else:
                            unresolved = True
                elif all(abs(px - prev) > 1e-9 for prev in roots_x):
                    roots_x.append(px)
        roots_x.sort()
        return roots_x

    if use_dated and len(eff_cfs) <= 36:
        try:
            top_terms = list(zip(eff_cfs, exps))
            rolle_xs = _solve_rolle_cascade(top_terms, is_top_level=True)
            for rx in rolle_xs:
                if -20.0 < rx < 50.0:
                    r_cand = math.expm1(rx)
                    if r_cand > -0.999999 and math.isfinite(r_cand):
                        s_val, s_abs, _ = _eval_exp_poly_norm(top_terms, rx)
                        rel_ok = math.isfinite(s_val) and abs(s_val) <= 1e-10 * max(1e-300, s_abs)
                        npv_val = npv_fn(r_cand)
                        u_abs = _unscaled_abs_npv(r_cand)
                        if u_abs is not None and u_abs > 0.0:
                            unscaled_ok = math.isfinite(npv_val) and abs(npv_val) <= 1e-9 * u_abs
                        else:
                            unscaled_ok = math.isfinite(s_val) and abs(s_val) <= 1e-11 * max(1e-300, s_abs)
                        if rel_ok and unscaled_ok:
                            _record_root(r_cand)
        except Exception:
            unresolved = True
    elif use_dated:
        # Large cashflow stream fallback: dense adaptive scan (mark unresolved if sign changes exceed grid resolution)
        d_grid_pts = sorted(set(
            grid
            + [round(-0.99 + 0.002 * i, 6) for i in range(1000) if -0.99 + 0.002 * i < 1.0]
            + [round(1.0 * (1.02 ** i), 6) for i in range(200) if 1.0 * (1.02 ** i) <= 50.0]
        ))
        extrema: List[float] = []
        d_vals = [dnpv_fn(g) for g in d_grid_pts]
        for i in range(len(d_grid_pts) - 1):
            da, db = d_vals[i], d_vals[i + 1]
            if math.isfinite(da) and math.isfinite(db) and da * db < 0:
                lo, hi, f_lo = d_grid_pts[i], d_grid_pts[i + 1], da
                for _ in range(80):
                    mid = 0.5 * (lo + hi)
                    f_mid = dnpv_fn(mid)
                    if not math.isfinite(f_mid) or abs(hi - lo) <= 1e-12:
                        break
                    if f_lo * f_mid <= 0:
                        hi = mid
                    else:
                        lo = mid
                        f_lo = f_mid
                ext_r = 0.5 * (lo + hi)
                extrema.append(ext_r)
                if math.isfinite(npv_fn(ext_r)) and abs(npv_fn(ext_r)) <= strict_tol:
                    _record_root(ext_r)
        bracket_pts = sorted(set(grid + extrema))
        vals = [npv_fn(g) for g in bracket_pts]
        for i in range(len(bracket_pts)):
            if math.isfinite(vals[i]) and abs(vals[i]) <= strict_tol:
                _record_root(bracket_pts[i])
        for i in range(len(bracket_pts) - 1):
            fa, fb = vals[i], vals[i + 1]
            if math.isfinite(fa) and math.isfinite(fb) and fa * fb < 0:
                root = _bisect(npv_fn, bracket_pts[i], bracket_pts[i + 1], fa)
                if root is not None:
                    _record_root(root)
        # Cannot guarantee all close roots isolated for >36-term dated streams (M3)
        sign_changes = sum(
            1 for i in range(len(eff_cfs) - 1) if eff_cfs[i] * eff_cfs[i + 1] < 0.0
        )
        if sign_changes > 1 and sign_changes > len(found_roots):
            unresolved = True

    if not use_dated:
        # 3. Periodic companion-matrix supplement via bracketed bisection
        bracket_pts = sorted(set(grid))
        vals = [npv_fn(g) for g in bracket_pts]
        for i in range(len(bracket_pts)):
            if math.isfinite(vals[i]) and abs(vals[i]) <= strict_tol:
                _record_root(bracket_pts[i])
        for i in range(len(bracket_pts) - 1):
            fa, fb = vals[i], vals[i + 1]
            if math.isfinite(fa) and math.isfinite(fb) and fa * fb < 0:
                root = _bisect(npv_fn, bracket_pts[i], bracket_pts[i + 1], fa)
                if root is not None:
                    _record_root(root)

    if not found_roots:
        return None, ("unresolved" if unresolved else "no_root_in_bracket")

    found_roots.sort()
    annual_roots = [_to_annual_pct(rv) for rv in found_roots]
    annual_roots = [a for a in annual_roots if a is not None]
    if not annual_roots:
        return None, ("unresolved" if unresolved else "no_root_in_bracket")
    if unresolved:
        return annual_roots[0], "unresolved"
    status = "multiple_roots" if len(annual_roots) > 1 else "converged"
    return annual_roots[0], status


def _compute_irr(
    cashflows: List[float],
    periods_per_year: float = 4.0,
    elapsed_years: Optional[List[float]] = None,
) -> Optional[float]:
    """Compute annualized IRR / dated XIRR (%) via robust multi-bracket bisection (FIN-F04)."""
    val, _status = _compute_irr_detailed(cashflows, periods_per_year=periods_per_year, elapsed_years=elapsed_years)
    return val


class BudgetService:
    """Service managing Mine Budget Scenarios, Cashflow Models, Sensitivity & Exports."""

    def __init__(self, db: Session):
        self.db = db

    def list_scenarios(self, site_id: str, auto_seed: bool = True) -> List[MineBudgetScenario]:
        rows = (
            self.db.query(MineBudgetScenario)
            .filter(MineBudgetScenario.site_id == site_id)
            .order_by(MineBudgetScenario.created_at.asc())
            .all()
        )
        if rows or not auto_seed:
            return rows

        # Auto-seed initial scenario using live site-scoped WashPlant yield efficiency factor if configured
        from ..domain.models_flow import FlowNetwork, FlowNode

        chpp = (
            self.db.query(WashPlantConfig)
            .join(FlowNode, WashPlantConfig.node_id == FlowNode.node_id)
            .join(FlowNetwork, FlowNode.network_id == FlowNetwork.network_id)
            .filter(FlowNetwork.site_id == site_id)
            .first()
        )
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
        try:
            self.db.flush()
            _validate_scenario_parameters(sc)
        except ValueError:
            self.db.rollback()
            raise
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
        try:
            _validate_scenario_parameters(sc)
        except ValueError:
            self.db.rollback()
            raise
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
        actuals_source_type: str = "survey",
        calendar_id: Optional[str] = None,
    ) -> Tuple[str, Optional[ScheduleVersion], List[Dict[str, Any]], Dict[str, Any]]:
        """Collect period-by-period coal tonnes, waste BCM/tonnes, and shift hours without fabricating volumes."""
        norm_source = (actuals_source_type or "survey").strip().lower()
        if norm_source not in VALID_ACTUALS_SOURCE_TYPES:
            raise ValueError(
                f"INVALID_BUDGET_PARAMETER: actuals_source_type must be one of {VALID_ACTUALS_SOURCE_TYPES}."
            )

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

        # FIN-01: Scope strictly to ONE calendar (tasks' own calendar if present, else site default)
        from .calendar_service import get_default_calendar
        from .reconciliation_service import is_comparable_mine_survey_record

        tasks: List[Task] = []
        if ver is not None:
            tasks = self.db.query(Task).filter(Task.schedule_version_id == ver.version_id).all()

        selected_cal_id: Optional[str] = None
        excluded_tasks_count = 0
        excluded_task_ids: List[str] = []
        excluded_task_tonnes = 0.0
        task_cal_map: Dict[str, str] = {}
        if tasks:
            task_pids = [t.period_id for t in tasks if t.period_id]
            if task_pids:
                for pid_row, cid_row in (
                    self.db.query(Period.period_id, Period.calendar_id)
                    .filter(Period.period_id.in_(task_pids))
                    .all()
                ):
                    if pid_row and cid_row:
                        task_cal_map[pid_row] = cid_row
        distinct_task_cals = sorted(set(task_cal_map.values()))
        if calendar_id:
            cal_obj = (
                self.db.query(Calendar)
                .filter(Calendar.calendar_id == calendar_id, Calendar.site_id == site_id)
                .first()
            )
            if cal_obj is None:
                raise ValueError(f"INVALID_CALENDAR: Calendar '{calendar_id}' not found for site '{site_id}'.")
            selected_cal_id = cal_obj.calendar_id
        elif len(distinct_task_cals) > 1:
            # CAL-08: Never silently pick modal calendar and drop tasks from other calendars!
            raise ValueError(
                f"MIXED_CALENDAR_SCHEDULE: Tasks span multiple calendars ({distinct_task_cals}). "
                "Re-schedule on a single calendar or pass calendar_id explicitly."
            )
        elif len(distinct_task_cals) == 1:
            selected_cal_id = distinct_task_cals[0]
        if selected_cal_id is None:
            def_cal = get_default_calendar(self.db, site_id)
            if def_cal is not None:
                selected_cal_id = def_cal.calendar_id

        periods: List[Period] = []
        if selected_cal_id is not None:
            periods = (
                self.db.query(Period)
                .filter(Period.calendar_id == selected_cal_id)
                .order_by(Period.start_datetime.asc())
                .all()
            )
        period_map = {p.period_id: p for p in periods}

        mat_map = {m.material_type_id: m for m in self.db.query(MaterialType).filter(MaterialType.site_id == site_id).all()}

        # Group shift assignments by period scoped to active schedule version & selected calendar (W43-R3-M2)
        shift_hours_by_period: Dict[str, float] = {}
        shift_excluded_other_cal_count = 0
        excluded_untagged_shift_count = 0
        shifts_scope = "none"
        assigns: List[ShiftAssignment] = []
        if period_map:
            sel_pids = set(period_map.keys())
            sa_q = self.db.query(ShiftAssignment).filter(ShiftAssignment.site_id == site_id)
            if ver is not None:
                ver_all = sa_q.filter(ShiftAssignment.schedule_version_id == ver.version_id).all()
                ver_in_cal = [a for a in ver_all if a.period_id in sel_pids]
                legacy_all = sa_q.filter(ShiftAssignment.schedule_version_id.is_(None)).all()
                legacy_in_cal = [a for a in legacy_all if a.period_id in sel_pids]
                if ver_in_cal:
                    assigns = ver_all
                    shifts_scope = "version_scoped"
                    excluded_untagged_shift_count = len(legacy_in_cal)
                elif legacy_in_cal:
                    assigns = legacy_all
                    shifts_scope = "legacy_site_level_untagged"
                elif ver_all:
                    assigns = ver_all
                    shifts_scope = "version_scoped"
                    excluded_untagged_shift_count = len(legacy_in_cal)
            else:
                legacy_all = sa_q.filter(ShiftAssignment.schedule_version_id.is_(None)).all()
                assigns = legacy_all
                shifts_scope = "legacy_site_level_untagged" if legacy_all else "none"
            for a in assigns:
                hrs = getattr(a, "planned_productive_hours", None)
                if hrs is not None and float(hrs) > 0.0:
                    if a.period_id in period_map:
                        shift_hours_by_period[a.period_id] = shift_hours_by_period.get(a.period_id, 0.0) + float(hrs)
                    else:
                        shift_excluded_other_cal_count += 1
        shift_hours_source = "shift_assignments" if shift_hours_by_period else "none"
        labor_modeled = False

        # Resolve effective site/calendar timezone BEFORE bucketing period_id=None actuals (FIN-7-01)
        cal_tz = resolve_site_timezone(self.db, site_id, calendar_id=selected_cal_id)

        # Actual production records filtered strictly to a single reporting basis & calendar (FIN-04 / CAL-F10)
        actuals = (
            self.db.query(ActualProductionRecord)
            .filter(ActualProductionRecord.site_id == site_id)
            .all()
        )
        actual_by_period: Dict[str, float] = {}
        actuals_included_count = 0
        actuals_excluded_count = 0
        actuals_excluded_other_cal_count = 0
        actuals_excluded_other_cal_tonnes = 0.0
        actuals_unassigned_period_count = 0
        for act in actuals:
            rec_source = (getattr(act, "source_type", None) or "").strip().lower()
            if rec_source != norm_source:
                actuals_excluded_count += 1
                continue
            if norm_source == "survey" and not is_comparable_mine_survey_record(act):
                actuals_excluded_count += 1
                continue
            if not act.period_id:
                # Date-match period_id=None actuals into [start_utc, end_utc) (DST fold-safe, FIN-8-01)
                matched_pid = None
                r_utc = actual_utc_instant(act, cal_tz)
                if r_utc is not None and periods:
                    for p_cand in periods:
                        ps_u, pe_u = period_utc_bounds(p_cand, cal_tz)
                        if ps_u is not None and pe_u is not None and ps_u <= r_utc < pe_u:
                            matched_pid = p_cand.period_id
                            break
                if matched_pid is not None:
                    actual_by_period[matched_pid] = actual_by_period.get(matched_pid, 0.0) + float(act.actual_tonnes or 0.0)
                    actuals_included_count += 1
                else:
                    actuals_unassigned_period_count += 1
                continue
            if act.period_id in period_map:
                actual_by_period[act.period_id] = actual_by_period.get(act.period_id, 0.0) + float(act.actual_tonnes or 0.0)
                actuals_included_count += 1
            else:
                actuals_excluded_other_cal_count += 1
                actuals_excluded_other_cal_tonnes += max(0.0, float(act.actual_tonnes or 0.0))

        if tasks and periods:
            from .calendar_service import elapsed_hours as _cal_elapsed_hours

            t0_dt = periods[0].start_datetime
            buckets: Dict[str, Dict[str, Any]] = {}
            for i, p in enumerate(periods):
                el_yrs: Optional[float] = None
                if p.start_datetime is not None and t0_dt is not None:
                    try:
                        el_yrs = max(0.0, _cal_elapsed_hours(t0_dt, p.start_datetime, cal_tz) / (365.25 * 24.0))
                    except ValueError:
                        el_yrs = max(0.0, (p.start_datetime - t0_dt).total_seconds() / (365.25 * 86400.0))
                dur_h = float(getattr(p, "duration_hours", None) or 0.0)
                if dur_h <= 0.0 and p.start_datetime is not None and p.end_datetime is not None:
                    try:
                        dur_h = max(0.0, _cal_elapsed_hours(p.start_datetime, p.end_datetime, cal_tz))
                    except ValueError:
                        dur_h = max(0.0, (p.end_datetime - p.start_datetime).total_seconds() / 3600.0)
                buckets[p.period_id] = {
                    "calendar_period_index": i,
                    "elapsed_years": el_yrs,
                    "duration_hours": dur_h,
                    "period_id": p.period_id,
                    "period_name": p.name,
                    "coal_tonnes": 0.0,
                    "waste_bcm": 0.0,
                    "waste_tonnes": 0.0,
                    "unknown_tonnes": 0.0,
                    "shift_hours": shift_hours_by_period.get(p.period_id, 0.0),
                    "actual_tonnes": actual_by_period.get(p.period_id, 0.0),
                }
            unknown_material_tonnes = 0.0
            from .material_classification import classify_material_tristate

            for t in tasks:
                pid = t.period_id
                if pid not in buckets:
                    excluded_tasks_count += 1
                    excluded_task_ids.append(str(t.task_id))
                    excluded_task_tonnes += max(0.0, float(t.planned_quantity or 0.0))
                    continue
                qty = float(t.planned_quantity or 0.0)
                if qty <= 0:
                    continue
                tags = t.kpi_tags if isinstance(t.kpi_tags, dict) else {}
                mat = mat_map.get(t.material_type_id) if t.material_type_id else None
                m_class = classify_material_tristate(tags, mat)
                if m_class == "coal":
                    buckets[pid]["coal_tonnes"] += qty
                elif m_class == "waste":
                    dens = float(getattr(mat, "default_density", None) or 2.30)
                    buckets[pid]["waste_tonnes"] += qty
                    buckets[pid]["waste_bcm"] += qty / max(0.5, dens)
                else:
                    # FIN-R3 / FIN-06: Do NOT silently classify unknown material as zero-revenue waste
                    buckets[pid]["unknown_tonnes"] += qty
                    unknown_material_tonnes += qty

            active_indices = [
                i for i, p in enumerate(periods)
                if (
                    buckets[p.period_id]["coal_tonnes"]
                    + buckets[p.period_id]["waste_bcm"]
                    + buckets[p.period_id]["unknown_tonnes"]
                ) > 0
            ]
            if active_indices:
                # Preserve ALL calendar periods from period 0 through last active period
                # (including leading pre-strip/idle periods) so discounting & CAPEX period_index align to real time.
                first_idx, last_idx = active_indices[0], active_indices[-1]
                ordered = [buckets[periods[i].period_id] for i in range(0, last_idx + 1)]
                zero_count = sum(
                    1
                    for b in ordered
                    if (b["coal_tonnes"] + b["waste_bcm"] + b["unknown_tonnes"]) <= 0
                )
                # FIN-02: Require positive modeled labor hours across active production periods
                active_buckets = [
                    b
                    for b in ordered
                    if (b["coal_tonnes"] + b["waste_bcm"] + b["unknown_tonnes"]) > 0
                ]
                active_with_labor = sum(1 for b in active_buckets if float(b["shift_hours"]) > 0.0)
                labor_modeled = bool(active_buckets) and (active_with_labor == len(active_buckets))
                provenance = {
                    "volume_source": "schedule_tasks",
                    "timing_basis": "calendar_schedule",
                    "calendar_id": selected_cal_id,
                    "schedule_version_id": ver.version_id,
                    "schedule_version_name": ver.name,
                    "shift_hours_source": shift_hours_source,
                    "shifts_scope": shifts_scope,
                    "excluded_untagged_shift_count": excluded_untagged_shift_count,
                    "labor_modeled": labor_modeled,
                    "active_periods_count": len(active_buckets),
                    "active_periods_with_labor": active_with_labor,
                    "unknown_material_tonnes": round(unknown_material_tonnes, 2),
                    "excluded_other_calendar_tasks_count": excluded_tasks_count,
                    "excluded_other_calendar_task_ids": excluded_task_ids,
                    "excluded_other_calendar_task_tonnes": round(excluded_task_tonnes, 2),
                    "actuals_source_type": norm_source,
                    "actuals_records_included": actuals_included_count,
                    "actuals_records_excluded_other_sources": actuals_excluded_count,
                    "actuals_excluded_other_calendar_count": actuals_excluded_other_cal_count,
                    "actuals_excluded_other_calendar_tonnes": round(actuals_excluded_other_cal_tonnes, 2),
                    "actuals_unassigned_period_count": actuals_unassigned_period_count,
                    "shift_assignments_excluded_other_calendar_count": shift_excluded_other_cal_count,
                    "period_count": len(ordered),
                    "leading_zero_volume_periods_preserved": first_idx,
                    "zero_volume_periods_preserved": zero_count,
                }
                return ("schedule_tasks", ver, ordered, provenance)

        # Fallback ONLY to real geological ActivityArea slice volumes (never fabricate synthetic tonnes!)
        from .material_classification import classify_material_tristate

        areas = self.db.query(ActivityArea).filter(ActivityArea.site_id == site_id).all()
        tot_coal = 0.0
        tot_waste_bcm = 0.0
        tot_waste_tonnes = 0.0
        tot_unknown_tonnes = 0.0
        for a in areas:
            for st in a.slice_states or []:
                ton = float(st.get("tonnes") or st.get("quantity") or 0.0)
                st_mat = mat_map.get(st.get("material_type_id")) if st.get("material_type_id") else None
                m_class = classify_material_tristate(st, st_mat)
                if m_class == "coal":
                    tot_coal += ton
                elif m_class == "waste":
                    dens = float(getattr(st_mat, "default_density", None) or 2.30)
                    raw_bcm = st.get("volume_bcm")
                    bcm = float(raw_bcm) if (raw_bcm is not None and float(raw_bcm) > 0.0) else (ton / max(0.5, dens))
                    w_ton = ton if ton > 0.0 else (bcm * dens)
                    tot_waste_bcm += bcm
                    tot_waste_tonnes += w_ton
                else:
                    # FIN-R5: Track unclassified ActivityArea slices explicitly as unknown, NOT waste!
                    tot_unknown_tonnes += max(0.0, ton)

        if tot_coal <= 0 and tot_waste_bcm <= 0 and tot_unknown_tonnes <= 0:
            raise ValueError(
                "INSUFFICIENT_PLAN_DATA: No scheduled tasks or activity area volumes exist for this site. "
                "Create a production schedule or geological activity areas before evaluating a budget."
            )

        n_q = max(4, min(12, len(periods) if len(periods) >= 4 else 8))
        out = []
        for idx in range(n_q):
            p_opt: Optional[Period] = periods[idx] if idx < len(periods) else None
            out.append({
                "calendar_period_index": idx,
                "period_id": p_opt.period_id if p_opt else f"Q{idx + 1}",
                "period_name": p_opt.name if p_opt else f"FY26 Q{(idx % 4) + 1} (Y{idx // 4 + 1})",
                "coal_tonnes": round(tot_coal / n_q, 1),
                "waste_bcm": round(tot_waste_bcm / n_q, 1),
                "waste_tonnes": round(tot_waste_tonnes / n_q, 1),
                "unknown_tonnes": round(tot_unknown_tonnes / n_q, 1),
                "shift_hours": shift_hours_by_period.get(p_opt.period_id, 0.0) if p_opt else 0.0,
                "actual_tonnes": actual_by_period.get(p_opt.period_id, 0.0) if p_opt else 0.0,
            })
        provenance = {
            "volume_source": "activity_areas",
            "timing_basis": "synthetic_uniform_levelized",
            "is_bankable": False,
            "unknown_material_tonnes": round(tot_unknown_tonnes, 2),
            "schedule_version_id": ver.version_id if ver else None,
            "schedule_version_name": ver.name if ver else None,
            "shift_hours_source": shift_hours_source,
            "shifts_scope": shifts_scope,
            "excluded_untagged_shift_count": excluded_untagged_shift_count,
            "labor_modeled": labor_modeled,
            "actuals_source_type": norm_source,
            "actuals_records_included": actuals_included_count,
            "actuals_records_excluded_other_sources": actuals_excluded_count,
            "period_count": len(out),
            "leading_zero_volume_periods_preserved": 0,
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
        actuals_source_type: str = "survey",
    ) -> Dict[str, Any]:
        _validate_scenario_parameters(sc)
        norm_source = (actuals_source_type or "survey").strip().lower()

        eff_export_price = float(sc.export_price_per_t) * price_mult
        eff_dom_price = float(sc.domestic_price_per_t) * price_mult
        exp_frac = float(sc.export_split_pct) / 100.0
        blended_price = exp_frac * eff_export_price + (1.0 - exp_frac) * eff_dom_price
        raw_eff_yield = (float(sc.chpp_yield_pct) / 100.0) * float(yield_mult)
        eff_yield = max(0.0, min(1.0, raw_eff_yield))
        yield_clamped = abs(eff_yield - raw_eff_yield) > 1e-12

        r_annual = float(sc.discount_rate_pct) / 100.0
        ppy = float(sc.periods_per_year)
        r_per = (1.0 + r_annual) ** (1.0 / ppy) - 1.0
        tax_rate = float(sc.corporate_tax_pct) / 100.0
        royalty_rate = float(sc.royalty_pct) / 100.0

        max_cal_idx = max((int(b.get("calendar_period_index", i)) for i, b in enumerate(buckets)), default=0)
        (
            base_capex_by_idx,
            base_depr_by_idx,
            unallocated_capex_items,
            unallocated_capex_total,
            default_life,
            undepreciated_beyond_horizon,
        ) = _build_capex_and_depreciation_schedules(sc.capex_items, max_cal_idx, ppy)

        period_rows: List[Dict[str, Any]] = []
        raw_periods: List[Dict[str, Any]] = []
        fcf_series: List[float] = []
        elapsed_yrs_series: List[float] = []
        cum_fcf = 0.0
        loss_carryforward = 0.0
        payback_period = None

        tot_rev = tot_opex = tot_capex = tot_depr = tot_ebitda = tot_tax = tot_fcf = tot_npv = 0.0
        tot_waste_opex = 0.0
        tot_rom_coal = tot_saleable = tot_waste_bcm = tot_waste_tonnes = 0.0
        tot_mining_cost = tot_db_cost = tot_haul_cost = tot_chpp_cost = tot_rehab_cost = tot_overhead_cost = tot_labor_cost = tot_royalty = 0.0

        durs = [float(b.get("duration_hours") or 0.0) for b in buckets if float(b.get("duration_hours") or 0.0) > 0.0]
        is_heterogeneous_durations = bool(durs) and (max(durs) / max(1e-6, min(durs)) > 1.25)
        ref_overhead_period_hours = 8766.0 / max(1.0, float(sc.periods_per_year or 4.0))

        for idx, b in enumerate(buckets):
            cal_idx = int(b.get("calendar_period_index", idx))
            coal_t = float(b["coal_tonnes"])
            waste_bcm = float(b["waste_bcm"])
            waste_tonnes = float(b["waste_tonnes"]) if b.get("waste_tonnes") is not None else (waste_bcm * 2.30)
            saleable_t = coal_t * eff_yield
            revenue = saleable_t * blended_price
            royalty = revenue * royalty_rate

            waste_mine = waste_bcm * float(sc.waste_mining_cost_per_bcm) * mining_cost_mult
            coal_mine = coal_t * float(sc.coal_mining_cost_per_t) * mining_cost_mult
            drill_blast = waste_bcm * float(sc.drill_blast_cost_per_bcm) * mining_cost_mult
            total_hauled_t = coal_t + waste_tonnes
            haulage = total_hauled_t * float(sc.avg_haul_distance_km) * float(sc.haulage_cost_per_t_km) * mining_cost_mult
            chpp = coal_t * float(sc.chpp_processing_cost_per_t) * mining_cost_mult
            rehab = waste_bcm * float(sc.rehab_closure_cost_per_bcm) * mining_cost_mult
            labor = float(b["shift_hours"]) * float(sc.labor_cost_per_shift_hour) * mining_cost_mult
            b_dur = float(b.get("duration_hours") or 0.0)
            if is_heterogeneous_durations and b_dur > 0.0:
                overhead = float(sc.fixed_overhead_per_period) * (b_dur / ref_overhead_period_hours)
            else:
                overhead = float(sc.fixed_overhead_per_period)

            non_roy_opex = waste_mine + coal_mine + drill_blast + haulage + chpp + rehab + labor + overhead
            opex = non_roy_opex + royalty
            ebitda = revenue - opex
            capex = base_capex_by_idx.get(cal_idx, 0.0) * capex_mult
            depreciation = base_depr_by_idx.get(cal_idx, 0.0) * capex_mult
            ebit = ebitda - depreciation

            if ebit < 0.0:
                loss_applied = 0.0
                loss_carryforward += -ebit
                taxable = 0.0
            else:
                loss_applied = min(ebit, loss_carryforward)
                loss_carryforward -= loss_applied
                taxable = ebit - loss_applied
            tax = taxable * tax_rate
            fcf = ebitda - tax - capex
            el_yrs = b.get("elapsed_years")
            if el_yrs is not None:
                disc_factor = (1.0 + r_annual) ** float(el_yrs)
            else:
                disc_factor = (1.0 + r_per) ** cal_idx
            pv = fcf / disc_factor
            cum_fcf += fcf
            if payback_period is None and cum_fcf >= 0 and cal_idx > 0:
                payback_period = b["period_name"]

            fcf_series.append(fcf)
            if el_yrs is not None:
                elapsed_yrs_series.append(float(el_yrs))
            raw_periods.append({
                "calendar_period_index": cal_idx,
                "elapsed_years": el_yrs,
                "revenue": revenue,
                "non_roy_opex": non_roy_opex,
                "capex": capex,
                "depreciation": depreciation,
            })

            tot_rev += revenue
            tot_opex += opex
            tot_capex += capex
            tot_depr += depreciation
            tot_ebitda += ebitda
            tot_tax += tax
            tot_fcf += fcf
            tot_npv += pv
            tot_rom_coal += coal_t
            tot_saleable += saleable_t
            tot_waste_bcm += waste_bcm
            tot_waste_tonnes += waste_tonnes
            tot_mining_cost += waste_mine + coal_mine
            tot_db_cost += drill_blast
            tot_haul_cost += haulage
            tot_waste_opex += (
                waste_mine
                + drill_blast
                + rehab
                + waste_tonnes * float(sc.avg_haul_distance_km) * float(sc.haulage_cost_per_t_km) * mining_cost_mult
            )
            tot_chpp_cost += chpp
            tot_rehab_cost += rehab
            tot_labor_cost += labor
            tot_overhead_cost += overhead
            tot_royalty += royalty

            if include_details:
                sr = round(waste_bcm / max(1.0, coal_t), 2) if coal_t > 0 else 0.0
                act_t = float(b.get("actual_tonnes") or 0.0)
                # FIN-04: Compare plant_feed actuals strictly against coal/feed tonnes (not coal+waste)
                plan_t = coal_t if norm_source == "plant_feed" else (coal_t + waste_tonnes)
                var_pct = round(((act_t - plan_t) / plan_t) * 100.0, 1) if (plan_t > 0 and act_t > 0) else None
                period_rows.append({
                    "period_index": cal_idx,
                    "calendar_period_index": cal_idx,
                    "period_id": b["period_id"],
                    "period_name": b["period_name"],
                    "rom_coal_tonnes": round(coal_t, 1),
                    "saleable_tonnes": round(saleable_t, 1),
                    "waste_bcm": round(waste_bcm, 1),
                    "waste_tonnes": round(waste_tonnes, 1),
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
                    "depreciation": round(depreciation, 2),
                    "ebitda": round(ebitda, 2),
                    "ebit": round(ebit, 2),
                    "loss_carryforward_applied": round(loss_applied, 2),
                    "loss_carryforward_closing": round(loss_carryforward, 2),
                    "taxable_income": round(taxable, 2),
                    "tax": round(tax, 2),
                    "free_cashflow": round(fcf, 2),
                    "cumulative_cashflow": round(cum_fcf, 2),
                    "discounted_pv": round(pv, 2),
                    "discount_factor": round(disc_factor, 6),
                    "unit_cost_per_saleable_t": round(opex / max(1.0, saleable_t), 2) if saleable_t > 0 else 0.0,
                    "actual_tonnes": round(act_t, 1),
                    "planned_total_tonnes": round(plan_t, 1),
                    "tonnage_variance_pct": var_pct,
                })

        irr_pct, irr_status = _compute_irr_detailed(
            fcf_series,
            periods_per_year=ppy,
            elapsed_years=elapsed_yrs_series if len(elapsed_yrs_series) == len(fcf_series) else None,
        )
        aisc = (tot_opex + tot_capex) / max(1.0, tot_saleable) if tot_saleable > 0 else 0.0
        # FIN-05: Never double-count royalty inside breakeven price!
        non_roy_aisc = (tot_opex - tot_royalty + tot_capex) / max(1.0, tot_saleable) if tot_saleable > 0 else 0.0
        breakeven_price = non_roy_aisc / max(0.5, 1.0 - royalty_rate)
        avg_waste_dens = (tot_waste_tonnes / tot_waste_bcm) if tot_waste_bcm > 0 else 2.30
        margin_before_waste = (tot_rev - (tot_opex - tot_waste_opex)) / max(1.0, tot_rom_coal)
        if tot_waste_bcm > 0:
            waste_unit_cost = max(0.5, tot_waste_opex / tot_waste_bcm)
        else:
            waste_unit_cost = max(
                0.5,
                (
                    float(sc.waste_mining_cost_per_bcm)
                    + float(sc.drill_blast_cost_per_bcm)
                    + float(sc.rehab_closure_cost_per_bcm)
                    + avg_waste_dens * float(sc.avg_haul_distance_km) * float(sc.haulage_cost_per_t_km)
                ) * mining_cost_mult,
            )
        breakeven_sr = max(0.0, margin_before_waste / waste_unit_cost)

        return {
            "kpis": {
                "blended_coal_price_per_t": round(blended_price, 2),
                "effective_yield_pct": round(eff_yield * 100.0, 2),
                "yield_clamped": yield_clamped,
                "total_rom_coal_tonnes": round(tot_rom_coal, 1),
                "total_saleable_tonnes": round(tot_saleable, 1),
                "total_waste_bcm": round(tot_waste_bcm, 1),
                "total_waste_tonnes": round(tot_waste_tonnes, 1),
                "overall_strip_ratio": round(tot_waste_bcm / max(1.0, tot_rom_coal), 2) if tot_rom_coal > 0 else 0.0,
                "lom_revenue": round(tot_rev, 2),
                "lom_opex": round(tot_opex, 2),
                "lom_capex": round(tot_capex, 2),
                "lom_depreciation": round(tot_depr, 2),
                "undepreciated_basis_beyond_horizon": round(undepreciated_beyond_horizon * capex_mult, 2),
                "depreciation_horizon_convention": "truncated_at_horizon_end",
                "excluded_out_of_horizon_capex": round(unallocated_capex_total * capex_mult, 2),
                "lom_ebitda": round(tot_ebitda, 2),
                "ebitda_margin_pct": round((tot_ebitda / max(1.0, tot_rev)) * 100.0, 2) if tot_rev > 0 else 0.0,
                "lom_tax": round(tot_tax, 2),
                "closing_tax_loss_carryforward": round(loss_carryforward, 2),
                "tax_methodology": "straight_line_depreciation_with_loss_carryforward",
                "default_depreciation_periods": default_life,
                "lom_free_cashflow": round(tot_fcf, 2),
                "npv": round(tot_npv, 2),
                "irr_pct": irr_pct,
                "irr_status": irr_status,
                "payback_period": payback_period or "Beyond Horizon",
                "aisc_per_saleable_t": round(aisc, 2),
                "all_in_lifecycle_cost_per_saleable_t": round(aisc, 2),
                "aisc_note": "Legacy all-in lifecycle cost (includes all opex and total CAPEX including growth CAPEX).",
                "non_royalty_cost_per_saleable_t": round(non_roy_aisc, 2),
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
            "unallocated_capex_items": unallocated_capex_items,
            "unallocated_capex_total": unallocated_capex_total,
            "undepreciated_basis_beyond_horizon": round(undepreciated_beyond_horizon * capex_mult, 2),
            "_raw_periods": raw_periods,
            "_base_capex_by_idx": base_capex_by_idx,
            "_base_depr_by_idx": base_depr_by_idx,
        }

    @staticmethod
    def _evaluate_bankability(
        data_source: str,
        provenance: Dict[str, Any],
        base: Dict[str, Any],
        sc: MineBudgetScenario,
    ) -> Tuple[bool, List[str]]:
        """Single shared bankability & warning evaluator for deterministic AND Monte Carlo runs (FIN-R2)."""
        warnings: List[str] = []
        if data_source == "activity_areas":
            warnings.append(
                "NON_BANKABLE_TIMING: No scheduled tasks found; ActivityArea volumes are spread uniformly "
                "across synthetic periods. Resulting NPV/IRR is illustrative only and non-bankable."
            )
        if not provenance.get("labor_modeled") and float(sc.labor_cost_per_shift_hour or 0.0) > 0:
            warnings.append(
                "UNSTAFFED_LABOR_ASSUMPTION: Active production periods lack positive ShiftAssignment hours; "
                "workforce labor cost may be understated. NPV is non-bankable until all active periods are staffed."
            )
        unk_t = float(provenance.get("unknown_material_tonnes") or 0.0)
        if unk_t > 0.0:
            warnings.append(
                f"UNKNOWN_MATERIAL_CLASSIFICATION: {unk_t:,.1f} t of scheduled material lacks explicit "
                "material type / is_coal classification and is excluded from coal/waste valuation."
            )
        excl_cnt = int(provenance.get("excluded_other_calendar_tasks_count") or 0)
        if excl_cnt > 0:
            warnings.append(
                f"EXCLUDED_OTHER_CALENDAR_TASKS: {excl_cnt} task(s) "
                f"({float(provenance.get('excluded_other_calendar_task_tonnes') or 0.0):,.1f} t) "
                "belong to a different calendar and were excluded from valuation."
            )
        excl_act_cnt = int(provenance.get("actuals_excluded_other_calendar_count") or 0)
        if excl_act_cnt > 0:
            warnings.append(
                f"EXCLUDED_OTHER_CALENDAR_ACTUALS: {excl_act_cnt} actual record(s) "
                f"({float(provenance.get('actuals_excluded_other_calendar_tonnes') or 0.0):,.1f} t) "
                "belong to a different calendar and were excluded from variance tracking."
            )
        excl_shift_cnt = int(provenance.get("shift_assignments_excluded_other_calendar_count") or 0)
        if excl_shift_cnt > 0:
            warnings.append(
                f"EXCLUDED_OTHER_CALENDAR_SHIFTS: {excl_shift_cnt} shift assignment(s) "
                "belong to a different calendar and were excluded from labor hours."
            )
        for item in base["unallocated_capex_items"]:
            warnings.append(
                f"OUT_OF_HORIZON_CAPEX: '{item['item']}' at period_index={item['period_index']} "
                f"({item['amount']:,.2f}) exceeds evaluated horizon max period_index={item['horizon_max_period_index']} "
                "and is excluded from cashflow/NPV."
            )
        undep_tail = float(base.get("undepreciated_basis_beyond_horizon") or 0.0)
        if undep_tail > 1e-2:
            warnings.append(
                f"DEPRECIATION_HORIZON_TAIL: {undep_tail:,.2f} of remaining CAPEX basis extends beyond "
                "the evaluated horizon (truncated_at_horizon_end; terminal tax shield not recognized)."
            )
        unassigned_act_cnt = int(provenance.get("actuals_unassigned_period_count") or 0)
        if unassigned_act_cnt > 0:
            warnings.append(
                f"UNASSIGNED_PERIOD_ACTUALS: {unassigned_act_cnt} actual record(s) have no matching "
                "period_id or enclosing calendar date and were excluded from variance tracking."
            )
        is_bankable = (
            data_source == "schedule_tasks"
            and bool(provenance.get("labor_modeled"))
            and unk_t <= 0.0
            and excl_cnt == 0
            and excl_act_cnt == 0
            and excl_shift_cnt == 0
            and unassigned_act_cnt == 0
            and len(base["unallocated_capex_items"]) == 0
        )
        return is_bankable, warnings

    def evaluate_scenario(
        self,
        scenario_id: str,
        actuals_source_type: str = "survey",
        calendar_id: Optional[str] = None,
        persist: bool = True,
    ) -> Dict[str, Any]:
        sc = self.get_scenario(scenario_id)
        if not sc:
            raise ValueError("Budget scenario not found")

        site = self.db.query(Site).filter(Site.site_id == sc.site_id).first()
        data_source, ver, buckets, provenance = self._gather_period_volumes(
            sc.site_id, sc.schedule_version_id,
            actuals_source_type=actuals_source_type,
            calendar_id=calendar_id,
        )
        base = self._run_cashflow_pass(buckets, sc, include_details=True, actuals_source_type=actuals_source_type)

        is_bankable, warnings = self._evaluate_bankability(data_source, provenance, base, sc)
        if is_bankable:
            valuation_basis = "schedule_driven"
            valuation_disclaimer = None
        else:
            from .observability import record_domain_event

            record_domain_event(
                "non_bankable_budget_valuation",
                site_id=sc.site_id,
                details={"scenario_id": sc.scenario_id, "data_source": data_source, "warning_count": len(warnings)},
                metric_name="non_bankable_valuation_total",
            )
            if data_source == "activity_areas":
                valuation_basis = "illustrative_levelized_non_bankable"
                valuation_disclaimer = (
                    "Illustrative non-bankable valuation: volumes are uniformly levelized from ActivityAreas "
                    "without an executable mining schedule."
                )
            else:
                valuation_basis = "schedule_driven_with_caveats"
                valuation_disclaimer = (
                    "Schedule-driven valuation with open caveats — review warnings before financial sign-off."
                )

        provenance["is_bankable"] = is_bankable
        provenance["valuation_basis"] = valuation_basis
        provenance["unallocated_capex_count"] = len(base["unallocated_capex_items"])
        provenance["unallocated_capex_total"] = round(base["unallocated_capex_total"], 2)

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
            low_kw: Dict[str, Any] = {param: 0.85}
            high_kw: Dict[str, Any] = {param: 1.15}
            m10_kw: Dict[str, Any] = {param: 0.90}
            p10_kw: Dict[str, Any] = {param: 1.10}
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
        kpis["labor_cost_modeled"] = bool(provenance.get("labor_modeled"))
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
            "is_bankable": is_bankable,
            "valuation_basis": valuation_basis,
            "valuation_disclaimer": valuation_disclaimer,
            "warnings": warnings,
            "unallocated_capex_items": base["unallocated_capex_items"],
            "provenance": provenance,
            "schedule_version_name": ver.name if ver else "Activity Area Volume Basis (Non-Bankable Levelized)",
            "discount_rate_pct": sc.discount_rate_pct,
            "kpis": kpis,
            "cost_breakdown": base["cost_breakdown"],
            "unit_cost_waterfall": unit_waterfall,
            "periods": base["periods"],
            "tornado_sensitivity": tornado,
            "capex_items": sc.capex_items or [],
            "evaluated_at": datetime.datetime.utcnow().isoformat() + "Z",
        }
        if persist:
            sc.last_eval_summary = {
                "npv": kpis["npv"],
                "irr_pct": kpis["irr_pct"],
                "lom_ebitda": kpis["lom_ebitda"],
                "aisc_per_saleable_t": kpis["aisc_per_saleable_t"],
                "is_bankable": is_bankable,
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
        actuals_source_type: str = "survey",
        calendar_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Vectorized correlated Monte Carlo NPV simulation matching deterministic tax/depreciation/loss-CF."""
        import numpy as np

        sc = self.get_scenario(scenario_id)
        if not sc:
            raise ValueError("Budget scenario not found")
        _validate_scenario_parameters(sc)

        try:
            n_sim = int(iterations)
        except (TypeError, ValueError) as exc:
            raise ValueError("INVALID_BUDGET_PARAMETER: iterations must be an integer.") from exc
        if not (1 <= n_sim <= 50000):
            raise ValueError("INVALID_BUDGET_PARAMETER: iterations must be between 1 and 50000.")

        for name, v in (
            ("price_vol_pct", price_vol_pct),
            ("opex_vol_pct", opex_vol_pct),
            ("yield_vol_pct", yield_vol_pct),
            ("capex_vol_pct", capex_vol_pct),
        ):
            fv = float(v)
            if not math.isfinite(fv) or fv < 0.0:
                raise ValueError(f"INVALID_BUDGET_PARAMETER: {name} must be finite and >= 0.")

        for name, rho in (
            ("price_opex_corr", price_opex_corr),
            ("price_yield_corr", price_yield_corr),
            ("opex_capex_corr", opex_capex_corr),
        ):
            fr = float(rho)
            if not math.isfinite(fr) or not (-0.99 <= fr <= 0.99):
                raise ValueError(f"INVALID_BUDGET_PARAMETER: {name} must be in [-0.99, 0.99].")

        data_source, _, buckets, provenance = self._gather_period_volumes(
            sc.site_id, sc.schedule_version_id,
            actuals_source_type=actuals_source_type,
            calendar_id=calendar_id,
        )
        base = self._run_cashflow_pass(buckets, sc, include_details=True)

        # FIN-R2: Reuse exact same bankability & warning gate as deterministic evaluate_scenario!
        is_bankable, warnings = self._evaluate_bankability(data_source, provenance, base, sc)
        provenance["is_bankable"] = is_bankable

        rng = np.random.default_rng(int(seed))
        p_vol = float(price_vol_pct) / 100.0
        o_vol = float(opex_vol_pct) / 100.0
        y_vol = float(yield_vol_pct) / 100.0
        c_vol = float(capex_vol_pct) / 100.0

        rho_po = float(price_opex_corr)
        rho_py = float(price_yield_corr)
        rho_oc = float(opex_capex_corr)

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
            # FIN-R7: Fail closed on non-PSD correlation matrices rather than silently repairing!
            raise ValueError(
                f"INVALID_CORRELATION_MATRIX: Correlation matrix is not positive definite "
                f"(min eigenvalue={float(eigvals.min()):.4f}). Adjust correlation inputs."
            )
        chol = np.linalg.cholesky(corr_mat)
        z = rng.standard_normal((n_sim, 4)) @ chol.T

        # FIN-03: Positive mean-preserving lognormal multipliers (zero silent negative clipping!)
        p_mults = np.exp(p_vol * z[:, 0] - 0.5 * p_vol * p_vol) if p_vol > 0.0 else np.ones(n_sim, dtype=float)
        o_mults = np.exp(o_vol * z[:, 1] - 0.5 * o_vol * o_vol) if o_vol > 0.0 else np.ones(n_sim, dtype=float)
        base_yield_frac = float(sc.chpp_yield_pct) / 100.0
        if y_vol > 0.0:
            y_raw_frac = base_yield_frac * np.exp(y_vol * z[:, 2] - 0.5 * y_vol * y_vol)
            y_clipped_frac = np.clip(y_raw_frac, 0.0, 1.0)
            yield_bounds_clipped_count = int(np.sum(np.abs(y_clipped_frac - y_raw_frac) > 1e-12))
            y_mults = y_clipped_frac / base_yield_frac
        else:
            yield_bounds_clipped_count = 0
            y_mults = np.ones(n_sim, dtype=float)
        c_mults = np.exp(c_vol * z[:, 3] - 0.5 * c_vol * c_vol) if c_vol > 0.0 else np.ones(n_sim, dtype=float)
        clip_counts = {"price": 0, "opex": 0, "capex": 0, "yield": yield_bounds_clipped_count}

        r_annual = float(sc.discount_rate_pct) / 100.0
        ppy = float(sc.periods_per_year)
        r_per = (1.0 + r_annual) ** (1.0 / ppy) - 1.0
        tax_rate = float(sc.corporate_tax_pct) / 100.0
        roy_rate = float(sc.royalty_pct) / 100.0

        # Exact vectorized straight-line depreciation + cumulative tax-loss carry-forward + elapsed-time discount
        npv_draws: Any = np.zeros(n_sim, dtype=float)
        loss_pool: Any = np.zeros(n_sim, dtype=float)
        for rp in base["_raw_periods"]:
            cal_idx = int(rp["calendar_period_index"])
            el_yrs = rp.get("elapsed_years")
            df = (1.0 + r_annual) ** float(el_yrs) if el_yrs is not None else (1.0 + r_per) ** cal_idx
            rev_vec = float(rp["revenue"]) * p_mults * y_mults
            roy_vec = rev_vec * roy_rate
            opex_vec = roy_vec + float(rp["non_roy_opex"]) * o_mults
            capex_vec = float(rp["capex"]) * c_mults
            depr_vec = float(rp["depreciation"]) * c_mults
            ebitda_vec = rev_vec - opex_vec
            ebit_vec = ebitda_vec - depr_vec
            new_loss = np.maximum(0.0, -ebit_vec)
            pos_ebit = np.maximum(0.0, ebit_vec)
            applied = np.minimum(pos_ebit, loss_pool)
            loss_pool = loss_pool - applied + new_loss
            taxable_vec = pos_ebit - applied
            tax_vec = taxable_vec * tax_rate
            fcf_vec = ebitda_vec - tax_vec - capex_vec
            npv_draws += fcf_vec / df

        p10, p50, p90 = (
            float(np.percentile(npv_draws, 10)),
            float(np.percentile(npv_draws, 50)),
            float(np.percentile(npv_draws, 90)),
        )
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
            "is_bankable": is_bankable,
            "warnings": warnings,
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
            "clip_counts": clip_counts,
            "correlations": {
                "price_opex_corr": rho_po,
                "price_yield_corr": rho_py,
                "opex_capex_corr": rho_oc,
            },
            "assumptions": {
                "distribution": "correlated_multivariate_lognormal_factors",
                "effective_iterations": n_sim,
                "price_sigma_pct": float(price_vol_pct),
                "opex_sigma_pct": float(opex_vol_pct),
                "yield_sigma_pct": float(yield_vol_pct),
                "capex_sigma_pct": float(capex_vol_pct),
                "physical_yield_bounds": [0.0, 1.0],
                "tax_methodology": "straight_line_depreciation_with_loss_carryforward",
            },
            "model_disclaimer": "Scenario sensitivity simulation — not a calibrated statistical risk measure.",
            "histogram": histogram,
        }

    def compare_scenarios(self, site_id: str, calendar_id: Optional[str] = None) -> Dict[str, Any]:
        """Evaluate and compare all saved budget scenarios for a site side-by-side."""
        rows = self.list_scenarios(site_id, auto_seed=False)
        compared = []
        for sc in rows:
            ev = self.evaluate_scenario(sc.scenario_id, calendar_id=calendar_id, persist=False)
            k = ev["kpis"]
            min_cum = min((p["cumulative_cashflow"] for p in ev["periods"]), default=0.0)
            compared.append({
                "scenario_id": sc.scenario_id,
                "name": sc.name,
                "status": sc.status,
                "is_bankable": ev["is_bankable"],
                "valuation_basis": ev["valuation_basis"],
                "warnings": ev["warnings"],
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
        # FIN-10: Partition bankable vs non-bankable so synthetic valuations never outrank bankable schedules
        bankable_list = sorted([r for r in compared if r["is_bankable"]], key=lambda r: r["npv"], reverse=True)
        non_bankable_list = sorted([r for r in compared if not r["is_bankable"]], key=lambda r: r["npv"], reverse=True)
        return {
            "site_id": site_id,
            "count": len(compared),
            "bankable_count": len(bankable_list),
            "non_bankable_count": len(non_bankable_list),
            "bankable_scenarios": bankable_list,
            "non_bankable_scenarios": non_bankable_list,
            "scenarios": bankable_list + non_bankable_list,
        }

    def export_csv(self, scenario_id: str, actuals_source_type: str = "survey", calendar_id: Optional[str] = None) -> str:
        from .csv_safety import sanitize_csv_cell

        rep = self.evaluate_scenario(
            scenario_id,
            actuals_source_type=actuals_source_type,
            calendar_id=calendar_id,
            persist=False,
        )
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["MineOpt Pro Mine Budget & LOM Cashflow Model"])
        if not rep["is_bankable"]:
            w.writerow([sanitize_csv_cell(rep.get("valuation_disclaimer") or "Non-bankable illustrative valuation — review warnings.")])
        for warn in rep.get("warnings") or []:
            w.writerow(["WARNING", sanitize_csv_cell(warn)])
        w.writerow(["Site", sanitize_csv_cell(rep["site_name"]), "Scenario", sanitize_csv_cell(rep["scenario_name"]), "Currency", sanitize_csv_cell(rep["currency"])])
        prov = rep.get("provenance") or {}
        k = rep["kpis"]
        w.writerow([
            "Volume Source", sanitize_csv_cell(prov.get("volume_source", rep.get("data_source", "unknown"))),
            "Valuation Basis", sanitize_csv_cell(rep["valuation_basis"]),
            "Is Bankable", rep["is_bankable"],
            "Shift Hours Source", sanitize_csv_cell(prov.get("shift_hours_source", "none")),
            "Tax Methodology", sanitize_csv_cell(k["tax_methodology"]),
            "Zero-Volume Periods Preserved", prov.get("zero_volume_periods_preserved", 0),
        ])
        w.writerow(["LOM Revenue", k["lom_revenue"], "LOM OPEX", k["lom_opex"], "LOM CAPEX", k["lom_capex"], "LOM Depreciation", k["lom_depreciation"]])
        w.writerow(["LOM EBITDA", k["lom_ebitda"], "NPV", k["npv"], "IRR (%)", k["irr_pct"] if k["irr_pct"] is not None else "N/A", "AISC ($/t)", k["aisc_per_saleable_t"], "Closing Tax Loss CF", k["closing_tax_loss_carryforward"]])
        w.writerow([])
        w.writerow(["Period Index", "Period", "ROM Coal (t)", "Saleable (t)", "Waste (BCM)", "Strip Ratio", "Revenue", "OPEX", "CAPEX", "Depreciation", "EBITDA", "Taxable Income", "Tax", "Free Cash Flow", "Cumulative FCF", "Unit Cost ($/t)"])
        for p in rep["periods"]:
            w.writerow([
                p["period_index"], sanitize_csv_cell(p["period_name"]), p["rom_coal_tonnes"], p["saleable_tonnes"], p["waste_bcm"],
                p["strip_ratio_bcm_t"], p["revenue"], p["opex"], p["capex"], p["depreciation"], p["ebitda"],
                p["taxable_income"], p["tax"], p["free_cashflow"], p["cumulative_cashflow"], p["unit_cost_per_saleable_t"],
            ])
        return buf.getvalue()

    def export_html(self, scenario_id: str, actuals_source_type: str = "survey", calendar_id: Optional[str] = None) -> str:
        rep = self.evaluate_scenario(
            scenario_id,
            actuals_source_type=actuals_source_type,
            calendar_id=calendar_id,
            persist=False,
        )
        k = rep["kpis"]
        cur = html.escape(rep["currency"])
        warnings_html = ""
        if rep.get("warnings") or not rep["is_bankable"]:
            items = "".join(f"<li>{html.escape(w)}</li>" for w in (rep.get("warnings") or []))
            ul_html = f'<ul style="margin:6px 0 0 18px;padding:0;">{items}</ul>' if items else ""
            banner_txt = html.escape(rep.get("valuation_disclaimer") or "Valuation carries open caveats.")
            warnings_html = (
                f"<div style='background:#FEF3C7;border:2px solid #D97706;padding:10px 14px;border-radius:4px;"
                f"margin-bottom:12px;font-size:11px;color:#78350F;'><strong>VALUATION NOTICE — {banner_txt}</strong>"
                f"{ul_html}</div>"
            )
        rows_html = "\n".join(
            f"<tr><td>{p['period_index']}</td><td>{html.escape(p['period_name'])}</td>"
            f"<td class='n'>{p['rom_coal_tonnes']:,.0f}</td>"
            f"<td class='n'>{p['saleable_tonnes']:,.0f}</td>"
            f"<td class='n'>{p['waste_bcm']:,.0f}</td>"
            f"<td class='n'>{p['strip_ratio_bcm_t']:.2f}</td>"
            f"<td class='n'>{p['revenue']:,.0f}</td>"
            f"<td class='n'>{p['opex']:,.0f}</td>"
            f"<td class='n'>{p['capex']:,.0f}</td>"
            f"<td class='n'>{p['depreciation']:,.0f}</td>"
            f"<td class='n'>{p['ebitda']:,.0f}</td>"
            f"<td class='n'>{p['tax']:,.0f}</td>"
            f"<td class='n'>{p['free_cashflow']:,.0f}</td></tr>"
            for p in rep["periods"]
        )
        header_html = render_brand_header(
            title=f"LOM Financial & Operating Budget Report — {rep['scenario_name']}",
            category="LOM Financial Valuation",
            meta_pairs=[[
                ("Site", rep["site_name"]),
                ("Scenario", rep["scenario_name"]),
                ("Source", rep["schedule_version_name"]),
                ("Basis", rep["valuation_basis"]),
            ]],
            doc_ref=f"Evaluated {rep['evaluated_at'][:10]}",
        )
        footer_html = render_brand_footer(f"Discount Rate {rep['discount_rate_pct']}% · Currency {rep['currency']} · Tax: Depreciation + Loss CF")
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
{warnings_html}
<div class="cards">
  <div class="card"><div class="lbl">LOM Revenue ({cur})</div><div class="val">{k['lom_revenue']/1e6:,.2f} M</div></div>
  <div class="card"><div class="lbl">LOM OPEX ({cur})</div><div class="val">{k['lom_opex']/1e6:,.2f} M</div></div>
  <div class="card"><div class="lbl">LOM EBITDA</div><div class="val">{k['lom_ebitda']/1e6:,.2f} M ({k['ebitda_margin_pct']}%)</div></div>
  <div class="card"><div class="lbl">NPV @ {rep['discount_rate_pct']}%</div><div class="val">{k['npv']/1e6:,.2f} M</div></div>
  <div class="card"><div class="lbl">Annual IRR / Payback</div><div class="val">{f"{k['irr_pct']}%" if k['irr_pct'] is not None else 'N/A'} · {html.escape(str(k['payback_period']))}</div></div>
  <div class="card"><div class="lbl">AISC / Breakeven</div><div class="val">{cur} {k['aisc_per_saleable_t']:.2f}/t · SR {k['breakeven_strip_ratio']}</div></div>
</div>
<table>
  <thead><tr><th>Idx</th><th>Period</th><th class='n'>ROM Coal (t)</th><th class='n'>Saleable (t)</th><th class='n'>Waste (BCM)</th><th class='n'>SR</th><th class='n'>Revenue</th><th class='n'>OPEX</th><th class='n'>CAPEX</th><th class='n'>Depr.</th><th class='n'>EBITDA</th><th class='n'>Tax</th><th class='n'>Free Cash Flow</th></tr></thead>
  <tbody>{rows_html}</tbody>
</table>
{footer_html}
</body></html>"""
