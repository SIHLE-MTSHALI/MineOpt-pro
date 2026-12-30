"""Generalized multi-commodity processing circuit simulation engine (Wave 51).

Implements four physics modes with strict finite input validation, exact mass
conservation, elemental balance closure, and post-separation re-evaluation of
derived ``QualityField`` formulas (e.g. ``Cr_Fe_Ratio``, ``LSF``, ``SiM``, ``AM``,
``Mn_Fe_Ratio``, ``A_S_Ratio``, ``MER``):
1. ``gravity_dms_tromp`` — Whiten/Tromp partition curve over density fractions
   (supports ``invert_partition=True`` for heavy-mineral sink product recovery).
2. ``grade_recovery_curve`` — Piecewise-linear mass-pull & recovery curve.
3. ``size_fraction_split`` — Multi-stream screening / lump-fines split.
4. ``direct_shipping_blend`` — DSO crushing & blending with dust loss / moisture delta.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence

from ..domain.models_processing import VALID_CIRCUIT_TYPES
from .formula_evaluator import evaluate_formula, topological_sort_derived_fields


def _require_finite_num(val: Any, label: str, *, min_val: Optional[float] = None, max_val: Optional[float] = None) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{label} must be a real number")
    fv = float(val)
    if not math.isfinite(fv):
        raise ValueError(f"{label} must be finite")
    if min_val is not None and fv < min_val:
        raise ValueError(f"{label} must be >= {min_val}")
    if max_val is not None and fv > max_val:
        raise ValueError(f"{label} must be <= {max_val}")
    return fv


def _clean_quality_dict(raw: Optional[Mapping[str, Any]]) -> Dict[str, float]:
    out: Dict[str, float] = {}
    if not isinstance(raw, Mapping):
        return out
    for k, v in raw.items():
        if v is None or isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        fv = float(v)
        if not math.isfinite(fv):
            raise ValueError(f"Quality '{k}' must be finite")
        out[str(k)] = fv
    return out


def _apply_derived_formulas(
    qvec: Dict[str, float],
    site_quality_fields: Optional[Sequence[Any]],
) -> Dict[str, float]:
    if not site_quality_fields:
        return qvec
    derived_defs = [
        (f.name, str(f.formula_expression))
        for f in site_quality_fields
        if str(getattr(f, "field_type", "base") or "base").strip().lower() == "derived"
        and getattr(f, "formula_expression", None)
    ]
    if not derived_defs:
        return qvec
    prec_map = {
        f.name.lower(): int(getattr(f, "display_precision", 4) if getattr(f, "display_precision", None) is not None else 4)
        for f in site_quality_fields
    }
    ordered = topological_sort_derived_fields(derived_defs)
    out = dict(qvec)
    # Remove stale pre-computed derived entries so ratios are ALWAYS recomputed from stream base assays
    for dname, _dexpr, _dvars in ordered:
        out.pop(dname, None)
    for dname, dexpr, _dvars in ordered:
        val = evaluate_formula(dexpr, out)
        if val is not None and math.isfinite(val):
            nd = max(0, min(6, prec_map.get(dname.lower(), 4)))
            out[dname] = round(val, nd)
    return out


def _tromp_partition_to_float(rd: float, cutpoint_rd: float, ep: float) -> float:
    """Whiten/Tromp sigmoid returning fraction reporting to FLOAT (low-density) stream."""
    exponent = 1.0986122886681098 * (rd - cutpoint_rd) / ep
    if exponent > 60.0:
        return 0.0
    if exponent < -60.0:
        return 1.0
    return 1.0 / (1.0 + math.exp(exponent))


def _simulate_gravity_dms_tromp(
    feed_tonnes: float,
    feed_quality: Dict[str, float],
    params: Dict[str, Any],
) -> Dict[str, Any]:
    cutpoint_rd = _require_finite_num(params.get("cutpoint_rd", 1.50), "cutpoint_rd", min_val=0.5, max_val=8.0)
    ep = _require_finite_num(params.get("ep_imperfection", 0.03), "ep_imperfection", min_val=1e-4, max_val=2.0)
    invert = bool(params.get("invert_partition", False))
    fractions = params.get("fractions") or []
    if not isinstance(fractions, list) or not fractions:
        raise ValueError("gravity_dms_tromp requires a non-empty 'fractions' list of {rd, mass_pct, quality}")

    total_pct = 0.0
    parsed_fracs = []
    for idx, frac in enumerate(fractions):
        if not isinstance(frac, Mapping):
            raise ValueError(f"fractions[{idx}] must be an object")
        rd = _require_finite_num(frac.get("rd"), f"fractions[{idx}].rd", min_val=0.5, max_val=10.0)
        mp = _require_finite_num(frac.get("mass_pct"), f"fractions[{idx}].mass_pct", min_val=0.0, max_val=100.0)
        fq = _clean_quality_dict(frac.get("quality") or {})
        total_pct += mp
        parsed_fracs.append((rd, mp, fq))

    if total_pct <= 0.0:
        raise ValueError("Sum of density fraction mass_pct must be > 0")
    if abs(total_pct - 100.0) > 1.0:
        raise ValueError(f"Sum of density fraction mass_pct ({total_pct:.2f}%) must be close to 100%")

    prod_t = 0.0
    rej_t = 0.0
    prod_num: Dict[str, float] = {}
    prod_wt: Dict[str, float] = {}
    rej_num: Dict[str, float] = {}
    rej_wt: Dict[str, float] = {}
    feed_num: Dict[str, float] = {}
    feed_wt: Dict[str, float] = {}
    partition_rows: List[Dict[str, Any]] = []

    for rd, mp, fq in parsed_fracs:
        ft = feed_tonnes * (mp / total_pct)
        p_float = _tromp_partition_to_float(rd, cutpoint_rd, ep)
        p_prod = (1.0 - p_float) if invert else p_float
        t_p = ft * p_prod
        t_r = ft - t_p
        prod_t += t_p
        rej_t += t_r
        for k, v in fq.items():
            feed_num[k] = feed_num.get(k, 0.0) + ft * v
            feed_wt[k] = feed_wt.get(k, 0.0) + ft
            prod_num[k] = prod_num.get(k, 0.0) + t_p * v
            prod_wt[k] = prod_wt.get(k, 0.0) + t_p
            rej_num[k] = rej_num.get(k, 0.0) + t_r * v
            rej_wt[k] = rej_wt.get(k, 0.0) + t_r
        partition_rows.append({
            "rd": round(rd, 3),
            "feed_tonnes": round(ft, 3),
            "product_partition_pct": round(p_prod * 100.0, 2),
            "product_tonnes": round(t_p, 3),
            "reject_tonnes": round(t_r, 3),
        })

    reconciled_feed_q = {k: round(feed_num[k] / feed_wt[k], 4) for k in feed_num if feed_wt[k] > 0}
    reconciled_feed_q = {**feed_quality, **reconciled_feed_q}
    prod_q = {k: round(prod_num[k] / prod_wt[k], 4) for k in prod_num if prod_wt[k] > 0}
    rej_q = {k: round(rej_num[k] / rej_wt[k], 4) for k in rej_num if rej_wt[k] > 0}
    yield_pct = (prod_t / feed_tonnes * 100.0) if feed_tonnes > 0 else 0.0

    return {
        "feed_quality_effective": reconciled_feed_q,
        "product_tonnes": round(prod_t, 3),
        "reject_tonnes": round(rej_t, 3),
        "yield_pct": round(yield_pct, 3),
        "product_quality": prod_q,
        "reject_quality": rej_q,
        "streams": [
            {"name": "Product" + (" (Sink)" if invert else " (Float)"), "tonnes": round(prod_t, 3), "mass_pct": round(yield_pct, 3), "quality": prod_q},
            {"name": "Reject" + (" (Float)" if invert else " (Sink)"), "tonnes": round(rej_t, 3), "mass_pct": round(100.0 - yield_pct, 3), "quality": rej_q},
        ],
        "diagnostics": {
            "cutpoint_rd": cutpoint_rd,
            "ep_imperfection": ep,
            "invert_partition": invert,
            "partition_table": partition_rows,
        },
    }


def _simulate_grade_recovery_curve(
    feed_tonnes: float,
    feed_quality: Dict[str, float],
    params: Dict[str, Any],
) -> Dict[str, Any]:
    key_field = str(params.get("key_grade_field") or "").strip()
    if not key_field:
        raise ValueError("grade_recovery_curve requires 'key_grade_field'")
    feed_grade = feed_quality.get(key_field)

    curve = params.get("curve") or []
    if isinstance(curve, list) and curve:
        pts = sorted(
            [
                (
                    _require_finite_num(p.get("feed_grade"), f"curve[{i}].feed_grade", min_val=0.0),
                    _require_finite_num(p.get("mass_pull_pct"), f"curve[{i}].mass_pull_pct", min_val=0.01, max_val=100.0),
                    _require_finite_num(p.get("recovery_pct"), f"curve[{i}].recovery_pct", min_val=0.0, max_val=100.0),
                )
                for i, p in enumerate(curve)
            ],
            key=lambda x: x[0],
        )
        fg = float(feed_grade) if feed_grade is not None else pts[0][0]
        if fg <= pts[0][0]:
            mass_pull_pct, recovery_pct = pts[0][1], pts[0][2]
        elif fg >= pts[-1][0]:
            mass_pull_pct, recovery_pct = pts[-1][1], pts[-1][2]
        else:
            mass_pull_pct, recovery_pct = pts[-1][1], pts[-1][2]
            for (g0, m0, r0), (g1, m1, r1) in zip(pts, pts[1:]):
                if g0 <= fg <= g1:
                    t = (fg - g0) / (g1 - g0) if g1 > g0 else 0.0
                    mass_pull_pct = m0 + t * (m1 - m0)
                    recovery_pct = r0 + t * (r1 - r0)
                    break
    else:
        mass_pull_pct = _require_finite_num(params.get("mass_pull_pct", 50.0), "mass_pull_pct", min_val=0.01, max_val=100.0)
        recovery_pct = _require_finite_num(params.get("recovery_pct", 80.0), "recovery_pct", min_val=0.0, max_val=100.0)

    pull_frac = mass_pull_pct / 100.0
    rec_frac = recovery_pct / 100.0
    prod_t = feed_tonnes * pull_frac
    rej_t = max(0.0, feed_tonnes - prod_t)

    gangue_factors = params.get("gangue_recovery_pct") or {}
    prod_q: Dict[str, float] = {}
    rej_q: Dict[str, float] = {}
    for k, fg_val in feed_quality.items():
        if k == key_field:
            rec_k = rec_frac
        elif isinstance(gangue_factors, Mapping) and k in gangue_factors:
            rec_k = _require_finite_num(gangue_factors[k], f"gangue_recovery_pct[{k}]", min_val=0.0, max_val=100.0) / 100.0
        else:
            # Conservative pass-through unless gangue split is specified
            rec_k = pull_frac
        prod_q[k] = round((fg_val * rec_k) / pull_frac, 4) if pull_frac > 0 else 0.0
        if rej_t > 1e-9:
            rej_q[k] = round((feed_tonnes * fg_val - prod_t * ((fg_val * rec_k) / pull_frac)) / rej_t, 4)
        else:
            rej_q[k] = 0.0

    return {
        "feed_quality_effective": dict(feed_quality),
        "product_tonnes": round(prod_t, 3),
        "reject_tonnes": round(rej_t, 3),
        "yield_pct": round(mass_pull_pct, 3),
        "product_quality": prod_q,
        "reject_quality": rej_q,
        "streams": [
            {"name": "Concentrate", "tonnes": round(prod_t, 3), "mass_pct": round(mass_pull_pct, 3), "quality": prod_q},
            {"name": "Tailings", "tonnes": round(rej_t, 3), "mass_pct": round(100.0 - mass_pull_pct, 3), "quality": rej_q},
        ],
        "diagnostics": {
            "key_grade_field": key_field,
            "mass_pull_pct": round(mass_pull_pct, 3),
            "recovery_pct": round(recovery_pct, 3),
        },
    }


def _simulate_size_fraction_split(
    feed_tonnes: float,
    feed_quality: Dict[str, float],
    params: Dict[str, Any],
) -> Dict[str, Any]:
    raw_streams = params.get("streams") or []
    if not isinstance(raw_streams, list) or not raw_streams:
        raise ValueError("size_fraction_split requires a non-empty 'streams' list")

    total_pct = 0.0
    parsed = []
    for idx, st in enumerate(raw_streams):
        if not isinstance(st, Mapping):
            raise ValueError(f"streams[{idx}] must be an object")
        sname = str(st.get("name") or f"Stream_{idx + 1}").strip()
        mp = _require_finite_num(st.get("mass_pct"), f"streams[{idx}].mass_pct", min_val=0.0, max_val=100.0)
        is_reject = bool(st.get("is_reject", False))
        gfac = st.get("grade_factors") or {}
        if not isinstance(gfac, Mapping):
            raise ValueError(f"streams[{idx}].grade_factors must be an object")
        total_pct += mp
        parsed.append((sname, mp, is_reject, gfac))

    if total_pct <= 0.0:
        raise ValueError("Sum of stream mass_pct must be > 0")
    if abs(total_pct - 100.0) > 1.0:
        raise ValueError(f"Sum of stream mass_pct ({total_pct:.2f}%) must be close to 100%")

    out_streams: List[Dict[str, Any]] = []
    prod_t = 0.0
    rej_t = 0.0
    prod_num: Dict[str, float] = {}
    rej_num: Dict[str, float] = {}

    # Exact mass balance: assign rounding residual to last stream
    assigned_t = 0.0
    for idx, (sname, mp, is_reject, gfac) in enumerate(parsed):
        frac = mp / total_pct
        st_t = (feed_tonnes - assigned_t) if idx == len(parsed) - 1 else (feed_tonnes * frac)
        assigned_t += st_t
        st_q: Dict[str, float] = {}
        for k, fv in feed_quality.items():
            mult = _require_finite_num(gfac.get(k, 1.0), f"{sname}.grade_factors[{k}]", min_val=0.0, max_val=100.0)
            st_q[k] = round(fv * mult, 4)
        if is_reject:
            rej_t += st_t
            for k, v in st_q.items():
                rej_num[k] = rej_num.get(k, 0.0) + st_t * v
        else:
            prod_t += st_t
            for k, v in st_q.items():
                prod_num[k] = prod_num.get(k, 0.0) + st_t * v
        out_streams.append({
            "name": sname,
            "tonnes": round(st_t, 3),
            "mass_pct": round((st_t / feed_tonnes * 100.0) if feed_tonnes > 0 else 0.0, 3),
            "is_reject": is_reject,
            "quality": st_q,
        })

    prod_q = {k: round(v / prod_t, 4) for k, v in prod_num.items()} if prod_t > 0 else {}
    rej_q = {k: round(v / rej_t, 4) for k, v in rej_num.items()} if rej_t > 0 else {}
    yield_pct = (prod_t / feed_tonnes * 100.0) if feed_tonnes > 0 else 0.0

    return {
        "feed_quality_effective": dict(feed_quality),
        "product_tonnes": round(prod_t, 3),
        "reject_tonnes": round(rej_t, 3),
        "yield_pct": round(yield_pct, 3),
        "product_quality": prod_q,
        "reject_quality": rej_q,
        "streams": out_streams,
        "diagnostics": {"stream_count": len(out_streams)},
    }


def _simulate_direct_shipping_blend(
    feed_tonnes: float,
    feed_quality: Dict[str, float],
    params: Dict[str, Any],
) -> Dict[str, Any]:
    dust_loss_pct = _require_finite_num(params.get("dust_loss_pct", 0.0), "dust_loss_pct", min_val=0.0, max_val=25.0)
    moisture_delta = _require_finite_num(params.get("moisture_delta_pct", 0.0), "moisture_delta_pct", min_val=-20.0, max_val=20.0)
    prod_t = feed_tonnes * (1.0 - dust_loss_pct / 100.0)
    rej_t = feed_tonnes - prod_t
    prod_q = dict(feed_quality)
    for mkey in ("Moisture", "TM_ARB", "IM_ADB"):
        if mkey in prod_q:
            prod_q[mkey] = round(max(0.0, min(99.0, prod_q[mkey] + moisture_delta)), 4)
    rej_q = dict(feed_quality) if rej_t > 0 else {}
    yield_pct = 100.0 - dust_loss_pct

    return {
        "feed_quality_effective": dict(feed_quality),
        "product_tonnes": round(prod_t, 3),
        "reject_tonnes": round(rej_t, 3),
        "yield_pct": round(yield_pct, 3),
        "product_quality": prod_q,
        "reject_quality": rej_q,
        "streams": [
            {"name": "DSO Product", "tonnes": round(prod_t, 3), "mass_pct": round(yield_pct, 3), "quality": prod_q},
            {"name": "Dust / Handling Loss", "tonnes": round(rej_t, 3), "mass_pct": round(dust_loss_pct, 3), "quality": rej_q},
        ],
        "diagnostics": {"dust_loss_pct": dust_loss_pct, "moisture_delta_pct": moisture_delta},
    }


def simulate_circuit(
    circuit_type: str,
    feed_tonnes: float,
    feed_quality: Optional[Mapping[str, Any]] = None,
    parameters: Optional[Mapping[str, Any]] = None,
    site_quality_fields: Optional[Sequence[Any]] = None,
) -> Dict[str, Any]:
    """Run generalized processing circuit physics with exact mass balance & derived formulas."""
    ctype = str(circuit_type or "").strip().lower()
    if ctype not in VALID_CIRCUIT_TYPES:
        raise ValueError(
            f"Unsupported circuit_type '{circuit_type}'. Expected one of: {', '.join(VALID_CIRCUIT_TYPES)}"
        )
    ft = _require_finite_num(feed_tonnes, "feed_tonnes", min_val=0.0)
    fq = _clean_quality_dict(feed_quality)
    params = dict(parameters or {})

    if ctype == "gravity_dms_tromp":
        out = _simulate_gravity_dms_tromp(ft, fq, params)
    elif ctype == "grade_recovery_curve":
        out = _simulate_grade_recovery_curve(ft, fq, params)
    elif ctype == "size_fraction_split":
        out = _simulate_size_fraction_split(ft, fq, params)
    else:
        out = _simulate_direct_shipping_blend(ft, fq, params)

    # Re-evaluate derived QualityField formulas post-separation (linear-then-ratio)
    out["product_quality"] = _apply_derived_formulas(out["product_quality"], site_quality_fields)
    if out.get("reject_quality"):
        out["reject_quality"] = _apply_derived_formulas(out["reject_quality"], site_quality_fields)
    for st in out.get("streams", []):
        st["quality"] = _apply_derived_formulas(st.get("quality") or {}, site_quality_fields)

    mass_delta = abs((out["product_tonnes"] + out["reject_tonnes"]) - ft)
    out["circuit_type"] = ctype
    out["feed_tonnes"] = round(ft, 3)
    out["mass_balance_error_t"] = round(mass_delta, 6)
    return out
