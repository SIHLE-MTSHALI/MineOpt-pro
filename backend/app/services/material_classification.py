"""Shared strict coal/waste classification and boolean parsing helpers.

Prevents truthiness bugs such as ``bool("false") is True`` across production
optimization, material flow optimization, budgeting, and compliance reporting.
"""

from __future__ import annotations

from typing import Any, Optional, Tuple


_COAL_CATEGORY_TOKENS = {"coal", "rom", "rom_coal", "ore", "product", "thermal", "coking"}
_WASTE_CATEGORY_TOKENS = {"waste", "overburden", "ob", "interburden", "ib", "reject", "spoil", "topsoil"}
_TRUE_STRINGS = {"true", "1", "yes", "y", "t"}
_FALSE_STRINGS = {"false", "0", "no", "n", "f", ""}


def parse_strict_bool(val: Any) -> Optional[bool]:
    """Parse boolean strictly without Python truthiness traps.

    Returns ``True``, ``False``, or ``None`` when value is absent/unrecognized.
    """
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        if val == 1:
            return True
        if val == 0:
            return False
        return None
    if isinstance(val, str):
        norm = val.strip().lower()
        if norm in _TRUE_STRINGS:
            return True
        if norm in _FALSE_STRINGS:
            return False
        return None
    return None


def classify_task_is_coal(
    kpi_tags: Optional[dict],
    material_category: Optional[str] = None,
    material_name: Optional[str] = None,
) -> Tuple[Optional[bool], str]:
    """Classify a task/slice as coal (True), waste (False), or unknown (None).

    Returns ``(is_coal, source)`` where ``source`` is one of:
    ``"kpi_tag"``, ``"material_category"``, ``"material_name"``, or ``"unclassified"``.
    """
    tags = kpi_tags if isinstance(kpi_tags, dict) else {}
    if "is_coal" in tags and tags.get("is_coal") is not None:
        parsed = parse_strict_bool(tags.get("is_coal"))
        if parsed is not None:
            return parsed, "kpi_tag"

    if material_category:
        cat = str(material_category).strip().lower()
        if cat in _COAL_CATEGORY_TOKENS or "coal" in cat or "ore" in cat:
            return True, "material_category"
        if cat in _WASTE_CATEGORY_TOKENS or "waste" in cat or "overburden" in cat:
            return False, "material_category"

    if material_name:
        nm = str(material_name).strip().lower()
        if "coal" in nm or "rom" in nm or "seam" in nm:
            return True, "material_name"
        if "waste" in nm or "overburden" in nm or "interburden" in nm or "spoil" in nm or "ob" == nm:
            return False, "material_name"

    return None, "unclassified"


def classify_material_tristate(
    kpi_tags: Optional[dict],
    material_type: Any = None,
) -> str:
    """Shared tri-state classifier returning ``"coal"``, ``"waste"``, or ``"unknown"`` (FIN-R3 / FIN-R5).

    Accepts either an ORM ``MaterialType`` object or ``None``. Used identically by
    ``BudgetService`` (Tasks and ActivityAreas) and ``ComplianceReportService`` so
    valuation and statutory reports never disagree or silently classify unknown material as waste.
    """
    mat_cat = None
    mat_name = None
    if material_type is not None:
        mat_cat = (
            getattr(material_type, "reporting_group", None)
            or getattr(material_type, "category", None)
        )
        mat_name = getattr(material_type, "name", None)
    is_coal, _src = classify_task_is_coal(
        kpi_tags=kpi_tags,
        material_category=mat_cat,
        material_name=mat_name,
    )
    if is_coal is True:
        return "coal"
    if is_coal is False:
        return "waste"
    return "unknown"
