"""
Canonical Coal Quality Field & Basis Helpers (Re-Audit #18, #23; Third Audit FLOW-06, FLOW-07).

Provides a single consistent lookup layer across CHPP circuit simulation,
material flow blending, stockpile accounting, and quality compliance so
canonical keys (`Ash_ADB`, `Ash_ARB`, `Ash_DB`, `Ash`, `CV_ARB`, `CV_ADB`,
`CV_DB`, `CV`, etc.) are never silently dropped, non-finite, or cross-basis
conflated.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, Optional, Tuple


ASH_KEYS: Tuple[str, ...] = ("ash", "ash_adb", "ash_arb", "ash_db", "ash_daf")
# FLOW-R6: Separate CV (net/unspecified) from GCV (gross) so they are never silently conflated!
CV_KEYS: Tuple[str, ...] = ("cv", "cv_arb", "cv_adb", "cv_db", "cv_daf")
GCV_KEYS: Tuple[str, ...] = ("gcv", "gcv_arb", "gcv_adb", "gcv_db")
MOISTURE_KEYS: Tuple[str, ...] = ("tm", "tm_arb", "moisture", "total_moisture", "im", "im_adb")
SULPHUR_KEYS: Tuple[str, ...] = ("sulphur", "sulfur", "ts", "ts_arb", "sulphur_adb", "sulphur_db")

_ANALYTE_GROUPS: Tuple[Tuple[str, ...], ...] = (ASH_KEYS, CV_KEYS, GCV_KEYS, MOISTURE_KEYS, SULPHUR_KEYS)


def is_finite_number(val: Any) -> bool:
    """Return True strictly for non-bool int/float values that are finite (not NaN/Inf)."""
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        return False
    return math.isfinite(float(val))


def detect_basis(field_name: str) -> Optional[str]:
    """Infer coal analytical basis suffix from a field name."""
    low = (field_name or "").strip().lower()
    for suffix, basis in (("_arb", "ARB"), ("_adb", "ADB"), ("_daf", "DAF"), ("_db", "DB")):
        if low.endswith(suffix):
            return basis
    return None


def _base_analyte(field_name: str) -> str:
    low = (field_name or "").strip().lower()
    for suffix in ("_arb", "_adb", "_daf", "_db"):
        if low.endswith(suffix):
            return low[: -len(suffix)]
    return low


def lookup_canonical_value(
    quality_vector: Optional[Dict[str, Any]],
    candidate_keys: Iterable[str],
    default: Optional[float] = None,
    required_basis: Optional[str] = None,
) -> Optional[float]:
    """Return the first finite numeric match across `candidate_keys` (case-insensitive).

    Rejects NaN/Inf values and checks for conflicting explicit analytical bases
    (FLOW-06, FLOW-07): if `required_basis` is provided, only keys matching that
    basis (or basis-unspecified keys) are eligible.
    """
    if not isinstance(quality_vector, dict) or not quality_vector:
        return default

    req_b = required_basis.upper() if required_basis else None
    lower_map: Dict[str, Any] = {str(k).strip().lower(): v for k, v in quality_vector.items()}

    # First pass: exact candidate key matching basis if required_basis is specified
    for key in candidate_keys:
        k_low = str(key).strip().lower()
        if k_low not in lower_map:
            continue
        k_basis = detect_basis(k_low)
        if req_b is not None and k_basis is not None and k_basis != req_b:
            continue
        val = lower_map[k_low]
        if is_finite_number(val):
            return float(val)
    return default


def resolve_quality_field_value(
    quality_vector: Optional[Dict[str, Any]],
    target_field: str,
) -> Tuple[Optional[float], Optional[str]]:
    """Resolve `target_field` against `quality_vector` with basis safety & finiteness checks.

    Returns `(value, error_reason)`:
    - `(float, None)` when resolved cleanly.
    - `(None, None)` when genuinely absent.
    - `(None, reason)` when value is non-finite or conflicting analytical bases exist.
    """
    if not isinstance(quality_vector, dict) or not quality_vector or not target_field:
        return None, None

    t_low = str(target_field).strip().lower()
    t_basis = detect_basis(t_low)
    t_base = _base_analyte(t_low)
    lower_map: Dict[str, Any] = {str(k).strip().lower(): v for k, v in quality_vector.items()}

    # 1. Exact key match (case-insensitive) — skip None so alias fallback works (FLOW-R6)!
    if t_low in lower_map and lower_map[t_low] is not None:
        raw = lower_map[t_low]
        if not is_finite_number(raw):
            return None, f"non_finite:{target_field}"
        # Still check for conflicting sibling aliases if target is basis-unqualified!
        if t_basis is None:
            exact_val = float(raw)
            group_keys_chk: Tuple[str, ...] = (t_low,)
            for grp in _ANALYTE_GROUPS:
                if t_low in grp or t_base in grp:
                    group_keys_chk = grp
                    break
            for k_low, sib in lower_map.items():
                if k_low == t_low or sib is None:
                    continue
                if k_low in group_keys_chk or _base_analyte(k_low) == t_base:
                    if not is_finite_number(sib):
                        return None, f"non_finite:{k_low}"
                    if abs(float(sib) - exact_val) > 1e-6:
                        return None, f"conflicting_values:{target_field}:{k_low}"
        return float(raw), None

    # 2. If target specifies an explicit basis (e.g. Ash_ADB), do NOT silently pull Ash_ARB!
    if t_basis is not None:
        return None, None

    # 3. Unqualified target (e.g. "Ash"): collect matching analyte family keys
    group_keys: Tuple[str, ...] = (t_low,)
    for grp in _ANALYTE_GROUPS:
        if t_low in grp or t_base in grp:
            group_keys = grp
            break

    matches: Dict[str, Tuple[Optional[str], float]] = {}
    for k_low, raw in lower_map.items():
        if raw is None:
            continue
        if k_low in group_keys or _base_analyte(k_low) == t_base:
            if not is_finite_number(raw):
                return None, f"non_finite:{k_low}"
            matches[k_low] = (detect_basis(k_low), float(raw))

    if not matches:
        return None, None
    bases = {b for b, _ in matches.values() if b is not None}
    if len(bases) > 1:
        return None, f"conflicting_bases:{target_field}:{sorted(bases)}"
    # Single consistent basis (or single key)
    return next(iter(matches.values()))[1], None


def _strict_lookup_group(
    quality_vector: Optional[Dict[str, Any]],
    target_field: str,
    candidate_keys: Tuple[str, ...],
    default: Optional[float] = None,
    required_basis: Optional[str] = None,
) -> Optional[float]:
    """Route canonical lookup through strict conflict-detecting resolver (FLOW-R6)."""
    if required_basis:
        return lookup_canonical_value(
            quality_vector, candidate_keys, default=default, required_basis=required_basis
        )
    val, err = resolve_quality_field_value(quality_vector, target_field)
    if err is not None:
        raise ValueError(f"QUALITY_ALIAS_CONFLICT: {err}")
    return val if val is not None else default


def lookup_ash(
    quality_vector: Optional[Dict[str, Any]],
    default: Optional[float] = None,
    required_basis: Optional[str] = None,
) -> Optional[float]:
    """Resolve Ash % across canonical coal basis keys (strict basis/conflict detection)."""
    return _strict_lookup_group(
        quality_vector, "Ash", ASH_KEYS, default=default, required_basis=required_basis
    )


def lookup_cv(
    quality_vector: Optional[Dict[str, Any]],
    default: Optional[float] = None,
    required_basis: Optional[str] = None,
) -> Optional[float]:
    """Resolve Calorific Value (MJ/kg) across canonical CV basis keys (separate from GCV)."""
    if not isinstance(quality_vector, dict) or not quality_vector:
        return default
    if required_basis:
        return lookup_canonical_value(
            quality_vector, CV_KEYS, default=default, required_basis=required_basis
        )
    val, err = resolve_quality_field_value(quality_vector, "CV")
    if err is not None:
        raise ValueError(f"QUALITY_ALIAS_CONFLICT: {err}")
    if val is not None:
        return val
    # Fall back to GCV only when no CV key exists at all.
    gval, gerr = resolve_quality_field_value(quality_vector, "GCV")
    if gerr is not None:
        raise ValueError(f"QUALITY_ALIAS_CONFLICT: {gerr}")
    return gval if gval is not None else default


def lookup_moisture(
    quality_vector: Optional[Dict[str, Any]],
    default: Optional[float] = None,
    required_basis: Optional[str] = None,
) -> Optional[float]:
    """Resolve Moisture % across canonical coal basis keys (strict basis/conflict detection)."""
    return _strict_lookup_group(
        quality_vector, "TM", MOISTURE_KEYS, default=default, required_basis=required_basis
    )
