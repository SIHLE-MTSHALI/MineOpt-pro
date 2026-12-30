"""Shared strict coal/waste classification and boolean parsing helpers.

Prevents truthiness bugs such as ``bool("false") is True`` across production
optimization, material flow optimization, budgeting, and compliance reporting.
"""

from __future__ import annotations

from typing import Any, Optional, Tuple


_COAL_CATEGORY_TOKENS = {"coal", "rom", "rom_coal", "ore", "product", "thermal", "coking"}
_COMMODITY_ORE_TOKENS = {
    "iron", "iron_ore", "hematite", "magnetite", "bif", "goethite", "lump", "fines",
    "bauxite", "alumina", "laterite", "gibbsite", "boehmite",
    "manganese", "mn", "braunite", "hausmannite", "pyrolusite",
    "chromite", "chrome", "cr2o3", "reef", "chromitite",
    "phosphate", "p2o5", "apatite", "phosphorite",
    "limestone", "calcite", "carbonate", "cement", "chalk",
    "gypsum", "potash", "evaporite", "sylvite", "carnallite",
}
_WASTE_CATEGORY_TOKENS = {"waste", "overburden", "ob", "interburden", "ib", "reject", "spoil", "topsoil", "tailings", "pyroxenite", "marl"}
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


def _resolve_ore_tokens(commodity_profile: Optional[str]) -> set:
    if not commodity_profile:
        return set(_COAL_CATEGORY_TOKENS) | set(_COMMODITY_ORE_TOKENS)
    try:
        from .commodity_profiles import get_ore_tokens
        tokens = set(get_ore_tokens(commodity_profile))
        tokens.add("ore")
        tokens.add("rom")
        tokens.add("product")
        return tokens
    except Exception:
        return set(_COAL_CATEGORY_TOKENS) | set(_COMMODITY_ORE_TOKENS)


def classify_task_is_ore(
    kpi_tags: Optional[dict],
    material_category: Optional[str] = None,
    material_name: Optional[str] = None,
    commodity_profile: Optional[str] = None,
) -> Tuple[Optional[bool], str]:
    """Classify a task/slice as ore/economic mineral (True), waste (False), or unknown (None).

    Respects both ``is_ore`` and legacy ``is_coal`` KPI tags and uses project-specific
    commodity tokens when ``commodity_profile`` is provided.
    """
    tags = kpi_tags if isinstance(kpi_tags, dict) else {}
    for key in ("is_ore", "is_coal"):
        if key in tags and tags.get(key) is not None:
            parsed = parse_strict_bool(tags.get(key))
            if parsed is not None:
                return parsed, "kpi_tag"

    ore_tokens = _resolve_ore_tokens(commodity_profile)

    if material_category:
        cat = str(material_category).strip().lower()
        if cat in ore_tokens or "coal" in cat or "ore" in cat:
            return True, "material_category"
        if cat in _WASTE_CATEGORY_TOKENS or "waste" in cat or "overburden" in cat or "tailings" in cat:
            return False, "material_category"

    if material_name:
        nm = str(material_name).strip().lower()
        if "waste" in nm or "overburden" in nm or "interburden" in nm or "spoil" in nm or "tailings" in nm or nm == "ob":
            return False, "material_name"
        if any(tok in nm for tok in ("coal", "rom", "seam", "ore")):
            return True, "material_name"
        if any(tok in nm for tok in ore_tokens if len(tok) >= 4):
            return True, "material_name"

    return None, "unclassified"


def classify_task_is_coal(
    kpi_tags: Optional[dict],
    material_category: Optional[str] = None,
    material_name: Optional[str] = None,
    commodity_profile: Optional[str] = None,
) -> Tuple[Optional[bool], str]:
    """Backward-compatible wrapper delegating to ``classify_task_is_ore``."""
    return classify_task_is_ore(
        kpi_tags=kpi_tags,
        material_category=material_category,
        material_name=material_name,
        commodity_profile=commodity_profile,
    )


def classify_ore_tristate(
    kpi_tags: Optional[dict],
    material_type: Any = None,
    commodity_profile: Optional[str] = None,
) -> str:
    """Commodity-aware tri-state classifier returning ``"ore"``, ``"waste"``, or ``"unknown"``."""
    mat_cat = None
    mat_name = None
    if material_type is not None:
        mat_cat = (
            getattr(material_type, "reporting_group", None)
            or getattr(material_type, "category", None)
        )
        mat_name = getattr(material_type, "name", None)
    is_ore, _src = classify_task_is_ore(
        kpi_tags=kpi_tags,
        material_category=mat_cat,
        material_name=mat_name,
        commodity_profile=commodity_profile,
    )
    if is_ore is True:
        return "ore"
    if is_ore is False:
        return "waste"
    return "unknown"


def classify_material_tristate(
    kpi_tags: Optional[dict],
    material_type: Any = None,
    commodity_profile: Optional[str] = None,
) -> str:
    """Shared tri-state classifier returning ``"coal"``, ``"waste"``, or ``"unknown"`` (FIN-R3 / FIN-R5)."""
    state = classify_ore_tristate(
        kpi_tags=kpi_tags,
        material_type=material_type,
        commodity_profile=commodity_profile,
    )
    if state == "ore":
        return "coal"
    return state
