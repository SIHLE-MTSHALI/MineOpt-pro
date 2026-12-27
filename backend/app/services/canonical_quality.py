"""
Canonical Coal Quality Field & Basis Helpers (Re-Audit #18, #23; Third Audit FLOW-06/07;
Fourth Audit FLOW-R6; Fifth Audit FLOW-R6).

Provides a single consistent lookup layer across CHPP circuit simulation,
material flow blending, stockpile accounting, and quality compliance so
canonical keys (`Ash_ADB`, `Ash_ARB`, `Ash_DB`, `Ash`, `CV_ARB`, `CV_ADB`,
`CV_DB`, `CV`, etc.) are never silently dropped, non-finite, case-collided,
or cross-basis conflated.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, Optional, Tuple


ASH_KEYS: Tuple[str, ...] = ("ash", "ash_adb", "ash_arb", "ash_db", "ash_daf")
# Separate CV (net/unspecified) from GCV (gross) and TM (total moisture) from IM (inherent moisture).
CV_KEYS: Tuple[str, ...] = ("cv", "cv_arb", "cv_adb", "cv_db", "cv_daf")
GCV_KEYS: Tuple[str, ...] = ("gcv", "gcv_arb", "gcv_adb", "gcv_db")
TM_KEYS: Tuple[str, ...] = ("tm", "tm_arb", "moisture", "total_moisture")
IM_KEYS: Tuple[str, ...] = ("im", "im_adb", "inherent_moisture")
MOISTURE_KEYS: Tuple[str, ...] = TM_KEYS  # Backward-compatible alias for Total Moisture only.
SULPHUR_KEYS: Tuple[str, ...] = (
    "sulphur",
    "sulfur",
    "ts",
    "ts_arb",
    "ts_adb",
    "ts_db",
    "sulphur_arb",
    "sulphur_adb",
    "sulphur_db",
    "sulfur_arb",
    "sulfur_adb",
    "sulfur_db",
)

_ANALYTE_GROUPS: Tuple[Tuple[str, ...], ...] = (
    ASH_KEYS,
    CV_KEYS,
    GCV_KEYS,
    TM_KEYS,
    IM_KEYS,
    SULPHUR_KEYS,
)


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


def _normalize_quality_map(quality_vector: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[str]]:
    """Normalize keys via strip().lower() while rejecting ANY duplicate normalized key."""
    lower_map: Dict[str, Any] = {}
    for raw_k, raw_v in quality_vector.items():
        k_low = str(raw_k).strip().lower()
        if k_low in lower_map:
            return {}, f"duplicate_key:{k_low}"
        lower_map[k_low] = raw_v
    return lower_map, None


def _group_for_key(key_low: str) -> Tuple[str, ...]:
    base = _base_analyte(key_low)
    for grp in _ANALYTE_GROUPS:
        if key_low in grp:
            return grp
    for grp in _ANALYTE_GROUPS:
        if base in grp:
            return grp
    return (key_low,)


def lookup_canonical_value(
    quality_vector: Optional[Dict[str, Any]],
    candidate_keys: Iterable[str],
    default: Optional[float] = None,
    required_basis: Optional[str] = None,
) -> Optional[float]:
    """Return a finite canonical match across `candidate_keys` (preferring explicit basis match)."""
    if not isinstance(quality_vector, dict) or not quality_vector:
        return default

    req_b = required_basis.upper() if required_basis else None
    lower_map, norm_err = _normalize_quality_map(quality_vector)
    if norm_err is not None:
        return default

    keys_list = [str(k).strip().lower() for k in candidate_keys]
    if req_b is not None:
        # First pass: exact explicit basis match (e.g., Ash_ADB before unqualified Ash)
        for k_low in keys_list:
            if k_low not in lower_map or detect_basis(k_low) != req_b:
                continue
            val = lower_map[k_low]
            if is_finite_number(val):
                return float(val)
        # Second pass: unqualified key only when no explicit matching-basis key exists
        for k_low in keys_list:
            if k_low not in lower_map or detect_basis(k_low) is not None:
                continue
            val = lower_map[k_low]
            if is_finite_number(val):
                return float(val)
        return default

    for k_low in keys_list:
        if k_low not in lower_map:
            continue
        val = lower_map[k_low]
        if is_finite_number(val):
            return float(val)
    return default


def resolve_quality_field_value(
    quality_vector: Optional[Dict[str, Any]],
    target_field: str,
) -> Tuple[Optional[float], Optional[str]]:
    """Resolve `target_field` against `quality_vector` with strict basis & conflict safety.

    Returns `(value, error_reason)`:
    - `(float, None)` when resolved cleanly.
    - `(None, None)` when genuinely absent.
    - `(None, reason)` when duplicate keys, non-finite values, conflicting bases,
      or disagreeing synonym values exist.
    """
    if not isinstance(quality_vector, dict) or not quality_vector or not target_field:
        return None, None

    t_low = str(target_field).strip().lower()
    t_basis = detect_basis(t_low)
    t_base = _base_analyte(t_low)
    group_keys = _group_for_key(t_low)

    lower_map, norm_err = _normalize_quality_map(quality_vector)
    if norm_err is not None:
        return None, norm_err

    # 1. Exact key match (case-insensitive) — skip None so synonym fallback works.
    if t_low in lower_map and lower_map[t_low] is not None:
        raw = lower_map[t_low]
        if not is_finite_number(raw):
            return None, f"non_finite:{target_field}"
        exact_val = float(raw)

        # Check all non-null sibling keys in the same analyte group.
        sibling_bases = set()
        if t_basis is not None:
            sibling_bases.add(t_basis)
        for k_low, sib in lower_map.items():
            if k_low == t_low or sib is None:
                continue
            if k_low in group_keys or _base_analyte(k_low) == t_base:
                if not is_finite_number(sib):
                    return None, f"non_finite:{k_low}"
                k_basis = detect_basis(k_low)
                if t_basis is None:
                    # FLOW-R6: Unqualified target conflicts if ANY explicit basis differs or multiple bases coexist.
                    if k_basis is not None:
                        sibling_bases.add(k_basis)
                        return None, f"conflicting_bases:{target_field}:{k_low}"
                    if abs(float(sib) - exact_val) > 1e-6:
                        return None, f"conflicting_values:{target_field}:{k_low}"
                else:
                    # Explicit-basis target: reject conflicting synonym on SAME basis!
                    if k_basis == t_basis and abs(float(sib) - exact_val) > 1e-6:
                        return None, f"conflicting_values:{target_field}:{k_low}"
        return exact_val, None

    # 2. Explicit-basis target: allow same-basis synonyms (e.g. Sulphur_ARB -> TS_ARB), NEVER cross-basis!
    if t_basis is not None:
        same_basis_matches: Dict[str, float] = {}
        for k_low, raw in lower_map.items():
            if raw is None:
                continue
            if (k_low in group_keys or _base_analyte(k_low) == t_base) and detect_basis(k_low) == t_basis:
                if not is_finite_number(raw):
                    return None, f"non_finite:{k_low}"
                same_basis_matches[k_low] = float(raw)
        if not same_basis_matches:
            return None, None
        vals = list(same_basis_matches.values())
        if any(abs(v - vals[0]) > 1e-6 for v in vals[1:]):
            return None, f"conflicting_values:{target_field}:{sorted(same_basis_matches.keys())}"
        return vals[0], None

    # 3. Unqualified target (e.g. "Ash", "Sulphur", "TM"): collect matching analyte family keys.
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
    # Reject disagreeing sibling synonyms even when len(bases) <= 1!
    vals = [v for _, v in matches.values()]
    if any(abs(v - vals[0]) > 1e-6 for v in vals[1:]):
        return None, f"conflicting_values:{target_field}:{sorted(matches.keys())}"
    return vals[0], None


def _strict_lookup_group(
    quality_vector: Optional[Dict[str, Any]],
    target_field: str,
    candidate_keys: Tuple[str, ...],
    default: Optional[float] = None,
    required_basis: Optional[str] = None,
) -> Optional[float]:
    """Route canonical lookup through strict conflict-detecting resolver (FLOW-R6)."""
    if not isinstance(quality_vector, dict) or not quality_vector:
        return default
    if required_basis:
        # Resolve exact basis target first (strictly checks same-basis synonym conflicts).
        req_b = required_basis.strip().upper()
        val, err = resolve_quality_field_value(quality_vector, f"{target_field}_{req_b}")
        if err is not None:
            raise ValueError(f"QUALITY_ALIAS_CONFLICT: {err}")
        if val is not None:
            return val
        # Fall back ONLY to exact unqualified key (never accept a sole different-basis key).
        lower_map, norm_err = _normalize_quality_map(quality_vector)
        if norm_err is not None:
            raise ValueError(f"QUALITY_ALIAS_CONFLICT: {norm_err}")
        unqual_k = target_field.strip().lower()
        if unqual_k in lower_map and lower_map[unqual_k] is not None:
            raw_u = lower_map[unqual_k]
            if not is_finite_number(raw_u):
                raise ValueError(f"QUALITY_ALIAS_CONFLICT: non_finite:{target_field}")
            return float(raw_u)
        return default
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
    """Resolve Calorific Value (MJ/kg) strictly within CV keys (never silently conflates GCV)."""
    return _strict_lookup_group(
        quality_vector, "CV", CV_KEYS, default=default, required_basis=required_basis
    )


def lookup_gcv(
    quality_vector: Optional[Dict[str, Any]],
    default: Optional[float] = None,
    required_basis: Optional[str] = None,
) -> Optional[float]:
    """Resolve Gross Calorific Value (MJ/kg) strictly within GCV keys."""
    return _strict_lookup_group(
        quality_vector, "GCV", GCV_KEYS, default=default, required_basis=required_basis
    )


def lookup_moisture(
    quality_vector: Optional[Dict[str, Any]],
    default: Optional[float] = None,
    required_basis: Optional[str] = None,
) -> Optional[float]:
    """Resolve Total Moisture (TM) strictly within TM keys (never conflates IM)."""
    return _strict_lookup_group(
        quality_vector, "TM", TM_KEYS, default=default, required_basis=required_basis
    )


def resolve_coverage_field_value(
    field_coverage: Optional[Dict[str, Any]],
    target_field: str,
) -> Tuple[Optional[float], Optional[str]]:
    """Resolve assay coverage fraction via the same canonical basis-aware key map as values (SIX-21)."""
    if not isinstance(field_coverage, dict) or not field_coverage or not target_field:
        return None, None
    val, err = resolve_quality_field_value(field_coverage, target_field)
    if err is not None:
        return None, err
    if val is None:
        return None, None
    if not is_finite_number(val) or not (0.0 <= float(val) <= 1.0):
        return None, f"invalid_coverage:{target_field}={val!r}"
    return float(val), None
