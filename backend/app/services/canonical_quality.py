"""
Canonical Coal Quality Field & Basis Helpers (Re-Audit #18, #23).

Provides a single consistent lookup layer across CHPP circuit simulation,
material flow blending, stockpile accounting, and quality compliance so
canonical keys (`Ash_ADB`, `Ash_ARB`, `Ash_DB`, `Ash`, `CV_ARB`, `CV_ADB`,
`CV_DB`, `CV`, etc.) are never silently dropped or conflated.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, Optional, Tuple


ASH_KEYS: Tuple[str, ...] = ("ash", "ash_adb", "ash_arb", "ash_db", "ash_daf")
CV_KEYS: Tuple[str, ...] = ("cv", "cv_arb", "cv_adb", "cv_db", "cv_daf", "gcv", "gcv_arb", "gcv_adb")
MOISTURE_KEYS: Tuple[str, ...] = ("tm", "tm_arb", "moisture", "total_moisture", "im", "im_adb")
SULPHUR_KEYS: Tuple[str, ...] = ("sulphur", "sulfur", "ts", "ts_arb", "sulphur_adb", "sulphur_db")


def lookup_canonical_value(
    quality_vector: Optional[Dict[str, Any]],
    candidate_keys: Iterable[str],
    default: Optional[float] = None,
) -> Optional[float]:
    """Return the first finite numeric match across `candidate_keys` (case-insensitive)."""
    if not isinstance(quality_vector, dict) or not quality_vector:
        return default

    lower_map: Dict[str, Any] = {str(k).strip().lower(): v for k, v in quality_vector.items()}
    for key in candidate_keys:
        if key in lower_map:
            val = lower_map[key]
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                fval = float(val)
                if fval == fval:  # reject NaN
                    return fval
    return default


def lookup_ash(
    quality_vector: Optional[Dict[str, Any]], default: Optional[float] = None
) -> Optional[float]:
    """Resolve Ash % across canonical coal basis keys."""
    return lookup_canonical_value(quality_vector, ASH_KEYS, default=default)


def lookup_cv(
    quality_vector: Optional[Dict[str, Any]], default: Optional[float] = None
) -> Optional[float]:
    """Resolve Calorific Value (MJ/kg) across canonical coal basis keys."""
    return lookup_canonical_value(quality_vector, CV_KEYS, default=default)


def lookup_moisture(
    quality_vector: Optional[Dict[str, Any]], default: Optional[float] = None
) -> Optional[float]:
    """Resolve Moisture % across canonical coal basis keys."""
    return lookup_canonical_value(quality_vector, MOISTURE_KEYS, default=default)


def detect_basis(field_name: str) -> Optional[str]:
    """Infer coal analytical basis suffix from a field name."""
    low = (field_name or "").strip().lower()
    for suffix, basis in (("_arb", "ARB"), ("_adb", "ADB"), ("_daf", "DAF"), ("_db", "DB")):
        if low.endswith(suffix):
            return basis
    return None
