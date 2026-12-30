"""Multi-commodity stratified deposit profiles & living project terminology registry.

Supports 8 industry-accurate stratified commodity presets plus ``custom_stratified``.
The default ``coal`` profile strictly preserves exact coal terminology (``Coal``,
``Seam``, ``CHPP``, ``SANS 10320``, ``Wash Plant``).
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, List, Optional
import uuid

from sqlalchemy.orm import Session

from ..domain.models_core import Site
from ..domain.models_resource import MaterialType, QualityField
from .formula_evaluator import topological_sort_derived_fields


COMMODITY_PROFILES: Dict[str, Dict[str, Any]] = {
    "coal": {
        "id": "coal",
        "label": "Coal (Thermal / Coking)",
        "description": "Multi-seam thermal and coking coal with moisture-basis conversion, washability curves, and SANS 10320 reporting.",
        "supports_moisture_basis": True,
        "supports_washability": True,
        "default_density": 1.45,
        "default_quality_basis_preferences": {"CV": "ARB", "Ash": "ADB"},
        "terminology": {
            "ore_label": "Coal",
            "ore_plural": "Coal",
            "waste_label": "Waste",
            "interburden_label": "Interburden",
            "unit_label": "Seam",
            "unit_plural": "Seams",
            "plant_label": "CHPP",
            "plant_full_label": "Coal Handling & Preparation Plant (CHPP)",
            "process_verb": "Washing",
            "feed_label": "ROM Coal",
            "product_label": "Product Coal",
            "reject_label": "Rejects",
            "key_grade_label": "CV (MJ/kg)",
            "key_grade_field": "CV_ARB",
            "reporting_standard": "SANS 10320",
            "compliance_standards": ["SAMREC (2016)", "SANS 10320", "JORC (2012)"],
            "strip_ratio_label": "Strip Ratio (bcm/t)",
        },
        "material_tokens": [
            "coal", "rom", "rom_coal", "thermal", "coking", "seam", "anthracite", "lignite",
        ],
        "default_materials": [
            {"name": "ROM Coal", "category": "ROM", "reporting_group": "Coal", "default_density": 1.45},
            {"name": "Overburden Waste", "category": "Waste", "reporting_group": "Waste", "default_density": 2.35},
            {"name": "Interburden", "category": "Interburden", "reporting_group": "Waste", "default_density": 2.40},
        ],
        "quality_fields": [
            {"name": "CV_ARB", "description": "Calorific Value (As-Received)", "units": "MJ/kg", "basis": "ARB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Min", "field_type": "base", "is_key_grade": True, "display_precision": 2, "display_order": 10},
            {"name": "Ash_ADB", "description": "Ash Content (Air-Dried)", "units": "%", "basis": "ADB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 20},
            {"name": "TS_ADB", "description": "Total Sulphur (Air-Dried)", "units": "%", "basis": "ADB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 30},
            {"name": "TM_ARB", "description": "Total Moisture (As-Received)", "units": "%", "basis": "ARB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 40},
            {"name": "IM_ADB", "description": "Inherent Moisture (Air-Dried)", "units": "%", "basis": "ADB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 50},
            {"name": "VM_ADB", "description": "Volatile Matter (Air-Dried)", "units": "%", "basis": "ADB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Target", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 60},
            {"name": "RD", "description": "Relative Density (In-Situ)", "units": "t/m3", "basis": "ADB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Target", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 70},
            {"name": "HGI", "description": "Hardgrove Grindability Index", "units": "idx", "basis": "ADB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Min", "field_type": "base", "is_key_grade": False, "display_precision": 0, "display_order": 80},
            {"name": "FC_ADB", "description": "Fixed Carbon (Derived by Difference)", "units": "%", "basis": "ADB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Min", "field_type": "derived", "formula_expression": "max(0, 100 - Ash_ADB - VM_ADB - IM_ADB)", "is_key_grade": False, "display_precision": 2, "display_order": 90},
        ],
    },
    "iron_ore": {
        "id": "iron_ore",
        "label": "Iron Ore (Stratiform BIF / Hematite)",
        "description": "Bedded iron formations tracking Fe, deleterious SiO2/Al2O3/P/S, LOI, and derived gangue ratios.",
        "supports_moisture_basis": False,
        "supports_washability": False,
        "default_density": 3.85,
        "default_quality_basis_preferences": {"Fe": "DB", "SiO2": "DB"},
        "terminology": {
            "ore_label": "Iron Ore",
            "ore_plural": "Iron Ore",
            "waste_label": "Waste",
            "interburden_label": "Internal Waste",
            "unit_label": "Band",
            "unit_plural": "Bands",
            "plant_label": "Beneficiation Plant",
            "plant_full_label": "Iron Ore Beneficiation & Screening Plant",
            "process_verb": "Beneficiation",
            "feed_label": "ROM Iron Ore",
            "product_label": "Lump / Fines Product",
            "reject_label": "Tailings",
            "key_grade_label": "Fe (%)",
            "key_grade_field": "Fe",
            "reporting_standard": "SAMREC (2016) / JORC (2012)",
            "compliance_standards": ["SAMREC (2016)", "JORC (2012)"],
            "strip_ratio_label": "Strip Ratio (t/t)",
        },
        "material_tokens": ["iron", "iron_ore", "hematite", "magnetite", "bif", "goethite", "lump", "fines", "ore"],
        "default_materials": [
            {"name": "High-Grade Hematite", "category": "ROM", "reporting_group": "Ore", "default_density": 4.10},
            {"name": "BIF Waste", "category": "Waste", "reporting_group": "Waste", "default_density": 2.95},
        ],
        "quality_fields": [
            {"name": "Fe", "description": "Total Iron", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Min", "field_type": "base", "is_key_grade": True, "display_precision": 2, "display_order": 10},
            {"name": "SiO2", "description": "Silica", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 20},
            {"name": "Al2O3", "description": "Alumina", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 30},
            {"name": "P", "description": "Phosphorus", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 3, "display_order": 40},
            {"name": "S", "description": "Sulphur", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 3, "display_order": 50},
            {"name": "Mn", "description": "Manganese", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 60},
            {"name": "LOI", "description": "Loss on Ignition", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 70},
            {"name": "Moisture", "description": "Free Moisture", "units": "%", "basis": "ARB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 80},
            {"name": "Gangue_Total", "description": "Total Gangue (SiO2 + Al2O3)", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "derived", "formula_expression": "SiO2 + Al2O3", "is_key_grade": False, "display_precision": 2, "display_order": 90},
            {"name": "Si_Al_Ratio", "description": "Silica-to-Alumina Ratio", "units": "ratio", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Target", "field_type": "derived", "formula_expression": "SiO2 / Al2O3", "is_key_grade": False, "display_precision": 2, "display_order": 100},
        ],
    },
    "bauxite": {
        "id": "bauxite",
        "label": "Bauxite (Lateritic Blanket)",
        "description": "Flat-lying lateritic bauxite horizons tracking Al2O3, reactive silica, derived A/S ratio, and available alumina.",
        "supports_moisture_basis": False,
        "supports_washability": False,
        "default_density": 2.35,
        "default_quality_basis_preferences": {"Al2O3": "DB", "SiO2": "DB"},
        "terminology": {
            "ore_label": "Bauxite",
            "ore_plural": "Bauxite",
            "waste_label": "Overburden",
            "interburden_label": "Clay Parting",
            "unit_label": "Horizon",
            "unit_plural": "Horizons",
            "plant_label": "Beneficiation Plant",
            "plant_full_label": "Bauxite Screening & Washing Plant",
            "process_verb": "Beneficiation",
            "feed_label": "ROM Bauxite",
            "product_label": "DSO / Washed Bauxite",
            "reject_label": "Tailings",
            "key_grade_label": "Al2O3 (%)",
            "key_grade_field": "Al2O3",
            "reporting_standard": "SAMREC (2016) / JORC (2012)",
            "compliance_standards": ["SAMREC (2016)", "JORC (2012)"],
            "strip_ratio_label": "Strip Ratio (bcm/t)",
        },
        "material_tokens": ["bauxite", "alumina", "laterite", "gibbsite", "boehmite", "ore"],
        "default_materials": [
            {"name": "ROM Bauxite", "category": "ROM", "reporting_group": "Ore", "default_density": 2.35},
            {"name": "Topsoil / Overburden", "category": "Waste", "reporting_group": "Waste", "default_density": 1.95},
        ],
        "quality_fields": [
            {"name": "Al2O3", "description": "Total Alumina", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Min", "field_type": "base", "is_key_grade": True, "display_precision": 2, "display_order": 10},
            {"name": "SiO2", "description": "Total Silica", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 20},
            {"name": "RSiO2", "description": "Reactive Silica", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 30},
            {"name": "Fe2O3", "description": "Iron Oxide", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 40},
            {"name": "TiO2", "description": "Titania", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 50},
            {"name": "LOI", "description": "Loss on Ignition", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Target", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 60},
            {"name": "Moisture", "description": "Total Moisture", "units": "%", "basis": "ARB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 70},
            {"name": "A_S_Ratio", "description": "Alumina-to-Silica Ratio (A/S)", "units": "ratio", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Min", "field_type": "derived", "formula_expression": "Al2O3 / SiO2", "is_key_grade": False, "display_precision": 2, "display_order": 80},
            {"name": "Av_Al2O3", "description": "Available Alumina (Approx.)", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Min", "field_type": "derived", "formula_expression": "Al2O3 - 1.1 * RSiO2", "is_key_grade": False, "display_precision": 2, "display_order": 90},
        ],
    },
    "manganese": {
        "id": "manganese",
        "label": "Manganese (Stratiform Sedimentary)",
        "description": "Bedded manganese deposits tracking Mn, Fe, P, SiO2, basicity oxides, and derived Mn:Fe ratio.",
        "supports_moisture_basis": False,
        "supports_washability": False,
        "default_density": 3.60,
        "default_quality_basis_preferences": {"Mn": "DB", "Fe": "DB"},
        "terminology": {
            "ore_label": "Manganese Ore",
            "ore_plural": "Manganese Ore",
            "waste_label": "Waste",
            "interburden_label": "Interburden",
            "unit_label": "Bed",
            "unit_plural": "Beds",
            "plant_label": "DMS / Sinter Plant",
            "plant_full_label": "Manganese Crushing, DMS & Sinter Plant",
            "process_verb": "Beneficiation",
            "feed_label": "ROM Manganese",
            "product_label": "Mn Lump / Fines",
            "reject_label": "Tailings",
            "key_grade_label": "Mn (%)",
            "key_grade_field": "Mn",
            "reporting_standard": "SAMREC (2016) / JORC (2012)",
            "compliance_standards": ["SAMREC (2016)", "JORC (2012)"],
            "strip_ratio_label": "Strip Ratio (bcm/t)",
        },
        "material_tokens": ["manganese", "mn", "braunite", "hausmannite", "pyrolusite", "ore"],
        "default_materials": [
            {"name": "ROM Manganese", "category": "ROM", "reporting_group": "Ore", "default_density": 3.60},
            {"name": "Dolomite / Kalahari Waste", "category": "Waste", "reporting_group": "Waste", "default_density": 2.65},
        ],
        "quality_fields": [
            {"name": "Mn", "description": "Manganese Grade", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Min", "field_type": "base", "is_key_grade": True, "display_precision": 2, "display_order": 10},
            {"name": "Fe", "description": "Iron Grade", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 20},
            {"name": "SiO2", "description": "Silica", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 30},
            {"name": "Al2O3", "description": "Alumina", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 40},
            {"name": "P", "description": "Phosphorus", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 3, "display_order": 50},
            {"name": "CaO", "description": "Calcium Oxide", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Target", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 60},
            {"name": "MgO", "description": "Magnesium Oxide", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 70},
            {"name": "S", "description": "Sulphur", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 3, "display_order": 80},
            {"name": "Moisture", "description": "Total Moisture", "units": "%", "basis": "ARB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 90},
            {"name": "Mn_Fe_Ratio", "description": "Manganese-to-Iron Ratio (Mn:Fe)", "units": "ratio", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Min", "field_type": "derived", "formula_expression": "Mn / Fe", "is_key_grade": False, "display_precision": 2, "display_order": 100},
        ],
    },
    "chromite": {
        "id": "chromite",
        "label": "Chromite (Stratiform Reefs)",
        "description": "Layered chromitite reef packages tracking Cr2O3, FeO, SiO2, Al2O3, MgO, and stoichiometric Cr:Fe ratio.",
        "supports_moisture_basis": False,
        "supports_washability": False,
        "default_density": 4.10,
        "default_quality_basis_preferences": {"Cr2O3": "DB", "FeO": "DB"},
        "terminology": {
            "ore_label": "Chromite Ore",
            "ore_plural": "Chromite Ore",
            "waste_label": "Waste",
            "interburden_label": "Parting / Pyroxenite",
            "unit_label": "Reef",
            "unit_plural": "Reefs",
            "plant_label": "Concentrator",
            "plant_full_label": "DMS & Spiral Concentrator Plant",
            "process_verb": "Concentration",
            "feed_label": "ROM Chromite",
            "product_label": "Chrome Concentrate",
            "reject_label": "Tailings",
            "key_grade_label": "Cr2O3 (%)",
            "key_grade_field": "Cr2O3",
            "reporting_standard": "SAMREC (2016) / JORC (2012)",
            "compliance_standards": ["SAMREC (2016)", "JORC (2012)"],
            "strip_ratio_label": "Strip Ratio (bcm/t)",
        },
        "material_tokens": ["chromite", "chrome", "cr2o3", "reef", "lg6", "mg1", "mg2", "ug2", "ore"],
        "default_materials": [
            {"name": "ROM Chromitite", "category": "ROM", "reporting_group": "Ore", "default_density": 4.10},
            {"name": "Pyroxenite Waste", "category": "Waste", "reporting_group": "Waste", "default_density": 3.25},
        ],
        "quality_fields": [
            {"name": "Cr2O3", "description": "Chromic Oxide", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Min", "field_type": "base", "is_key_grade": True, "display_precision": 2, "display_order": 10},
            {"name": "FeO", "description": "Ferrous Oxide", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 20},
            {"name": "SiO2", "description": "Silica", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 30},
            {"name": "Al2O3", "description": "Alumina", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Target", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 40},
            {"name": "MgO", "description": "Magnesium Oxide", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Target", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 50},
            {"name": "CaO", "description": "Calcium Oxide", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 60},
            {"name": "P", "description": "Phosphorus", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 3, "display_order": 70},
            {"name": "S", "description": "Sulphur", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 3, "display_order": 80},
            {"name": "Cr_Fe_Ratio", "description": "Chromium-to-Iron Ratio (Cr:Fe)", "units": "ratio", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Min", "field_type": "derived", "formula_expression": "(Cr2O3 * 0.6842) / (FeO * 0.7773)", "is_key_grade": False, "display_precision": 2, "display_order": 90},
        ],
    },
    "phosphate": {
        "id": "phosphate",
        "label": "Phosphate (Sedimentary Bedded)",
        "description": "Bedded phosphate rock tracking P2O5, CaO, MgO, sesquioxides, halides, and derived MER & CaO:P2O5 ratios.",
        "supports_moisture_basis": False,
        "supports_washability": False,
        "default_density": 2.65,
        "default_quality_basis_preferences": {"P2O5": "DB", "CaO": "DB"},
        "terminology": {
            "ore_label": "Phosphate Rock",
            "ore_plural": "Phosphate Rock",
            "waste_label": "Overburden",
            "interburden_label": "Interburden",
            "unit_label": "Bed",
            "unit_plural": "Beds",
            "plant_label": "Flotation Plant",
            "plant_full_label": "Phosphate Beneficiation & Flotation Plant",
            "process_verb": "Beneficiation",
            "feed_label": "ROM Phosphate",
            "product_label": "Phosphate Concentrate",
            "reject_label": "Tailings",
            "key_grade_label": "P2O5 (%)",
            "key_grade_field": "P2O5",
            "reporting_standard": "SAMREC (2016) / JORC (2012)",
            "compliance_standards": ["SAMREC (2016)", "JORC (2012)"],
            "strip_ratio_label": "Strip Ratio (bcm/t)",
        },
        "material_tokens": ["phosphate", "p2o5", "apatite", "phosphorite", "ore"],
        "default_materials": [
            {"name": "ROM Phosphate", "category": "ROM", "reporting_group": "Ore", "default_density": 2.65},
            {"name": "Marl / Overburden", "category": "Waste", "reporting_group": "Waste", "default_density": 2.25},
        ],
        "quality_fields": [
            {"name": "P2O5", "description": "Phosphorus Pentoxide", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Min", "field_type": "base", "is_key_grade": True, "display_precision": 2, "display_order": 10},
            {"name": "CaO", "description": "Calcium Oxide", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Target", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 20},
            {"name": "MgO", "description": "Magnesium Oxide", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 30},
            {"name": "SiO2", "description": "Silica", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 40},
            {"name": "Fe2O3", "description": "Iron Oxide", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 50},
            {"name": "Al2O3", "description": "Alumina", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 60},
            {"name": "F", "description": "Fluorine", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 70},
            {"name": "Cl", "description": "Chlorine", "units": "ppm", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 0, "display_order": 80},
            {"name": "CO2", "description": "Carbon Dioxide", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 90},
            {"name": "MER", "description": "Minor Element Ratio", "units": "ratio", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "derived", "formula_expression": "(Fe2O3 + Al2O3 + MgO) / P2O5", "is_key_grade": False, "display_precision": 3, "display_order": 100},
            {"name": "CaO_P2O5_Ratio", "description": "CaO-to-P2O5 Ratio", "units": "ratio", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "derived", "formula_expression": "CaO / P2O5", "is_key_grade": False, "display_precision": 2, "display_order": 110},
        ],
    },
    "limestone": {
        "id": "limestone",
        "label": "Limestone & Cement (Quarry Beds)",
        "description": "Carbonate quarry beds with raw-mix moduli LSF, Silica Modulus (SiM), and Alumina Modulus (AM).",
        "supports_moisture_basis": False,
        "supports_washability": False,
        "default_density": 2.60,
        "default_quality_basis_preferences": {"CaO": "DB", "SiO2": "DB"},
        "terminology": {
            "ore_label": "Limestone",
            "ore_plural": "Limestone",
            "waste_label": "Overburden",
            "interburden_label": "Shale Parting",
            "unit_label": "Bed",
            "unit_plural": "Beds",
            "plant_label": "Crushing & Blending Plant",
            "plant_full_label": "Quarry Crushing & Raw-Mix Blending Plant",
            "process_verb": "Crushing & Blending",
            "feed_label": "ROM Limestone",
            "product_label": "Raw-Mix Feed",
            "reject_label": "Scalpings / Waste",
            "key_grade_label": "CaO (%)",
            "key_grade_field": "CaO",
            "reporting_standard": "SAMREC (2016) / JORC (2012)",
            "compliance_standards": ["SAMREC (2016)", "JORC (2012)"],
            "strip_ratio_label": "Strip Ratio (bcm/t)",
        },
        "material_tokens": ["limestone", "calcite", "carbonate", "cement", "chalk", "dolomite", "ore"],
        "default_materials": [
            {"name": "High-Grade Limestone", "category": "ROM", "reporting_group": "Ore", "default_density": 2.60},
            {"name": "Clay / Overburden", "category": "Waste", "reporting_group": "Waste", "default_density": 2.10},
        ],
        "quality_fields": [
            {"name": "CaO", "description": "Calcium Oxide", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Target", "field_type": "base", "is_key_grade": True, "display_precision": 2, "display_order": 10},
            {"name": "SiO2", "description": "Silica", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Target", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 20},
            {"name": "Al2O3", "description": "Alumina", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Target", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 30},
            {"name": "Fe2O3", "description": "Iron Oxide", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Target", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 40},
            {"name": "MgO", "description": "Magnesium Oxide", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 50},
            {"name": "SO3", "description": "Sulphur Trioxide", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 60},
            {"name": "K2O", "description": "Potassium Oxide", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 70},
            {"name": "Na2O", "description": "Sodium Oxide", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 80},
            {"name": "LOI", "description": "Loss on Ignition", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Target", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 90},
            {"name": "Moisture", "description": "Total Moisture", "units": "%", "basis": "ARB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 100},
            {"name": "LSF", "description": "Lime Saturation Factor", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Target", "field_type": "derived", "formula_expression": "(100 * CaO) / (2.8 * SiO2 + 1.18 * Al2O3 + 0.65 * Fe2O3)", "is_key_grade": False, "display_precision": 1, "display_order": 110},
            {"name": "SiM", "description": "Silica Modulus", "units": "ratio", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Target", "field_type": "derived", "formula_expression": "SiO2 / (Al2O3 + Fe2O3)", "is_key_grade": False, "display_precision": 2, "display_order": 120},
            {"name": "AM", "description": "Alumina Modulus", "units": "ratio", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Target", "field_type": "derived", "formula_expression": "Al2O3 / Fe2O3", "is_key_grade": False, "display_precision": 2, "display_order": 130},
        ],
    },
    "gypsum_potash": {
        "id": "gypsum_potash",
        "label": "Gypsum / Potash (Evaporite Beds)",
        "description": "Flat-lying evaporite sequences tracking CaSO4·2H2O, K2O, NaCl, MgO, insolubles, and purity index.",
        "supports_moisture_basis": False,
        "supports_washability": False,
        "default_density": 2.30,
        "default_quality_basis_preferences": {"CaSO4_2H2O": "DB", "K2O": "DB"},
        "terminology": {
            "ore_label": "Evaporite Ore",
            "ore_plural": "Evaporite Ore",
            "waste_label": "Overburden",
            "interburden_label": "Anhydrite / Clay",
            "unit_label": "Bed",
            "unit_plural": "Beds",
            "plant_label": "Refining Plant",
            "plant_full_label": "Evaporite Crushing & Refining Plant",
            "process_verb": "Refining",
            "feed_label": "ROM Evaporite",
            "product_label": "Refined Product",
            "reject_label": "Tailings",
            "key_grade_label": "Purity (%)",
            "key_grade_field": "CaSO4_2H2O",
            "reporting_standard": "SAMREC (2016) / JORC (2012)",
            "compliance_standards": ["SAMREC (2016)", "JORC (2012)"],
            "strip_ratio_label": "Strip Ratio (bcm/t)",
        },
        "material_tokens": ["gypsum", "potash", "evaporite", "sylvite", "carnallite", "halite", "ore"],
        "default_materials": [
            {"name": "ROM Gypsum / Potash", "category": "ROM", "reporting_group": "Ore", "default_density": 2.30},
            {"name": "Overburden Clay", "category": "Waste", "reporting_group": "Waste", "default_density": 2.15},
        ],
        "quality_fields": [
            {"name": "CaSO4_2H2O", "description": "Gypsum Purity (CaSO4·2H2O)", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Min", "field_type": "base", "is_key_grade": True, "display_precision": 2, "display_order": 10},
            {"name": "K2O", "description": "Potash (K2O)", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Min", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 20},
            {"name": "NaCl", "description": "Halite (NaCl)", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 30},
            {"name": "MgO", "description": "Magnesium Oxide", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 40},
            {"name": "Insolubles", "description": "Acid Insolubles", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 50},
            {"name": "Moisture", "description": "Free Moisture", "units": "%", "basis": "ARB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 60},
            {"name": "Purity_Index", "description": "Derived Purity Index", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Min", "field_type": "derived", "formula_expression": "max(0, 100 - Insolubles - Moisture)", "is_key_grade": False, "display_precision": 2, "display_order": 70},
        ],
    },
    "custom_stratified": {
        "id": "custom_stratified",
        "label": "Custom Stratified Deposit",
        "description": "Flexible neutral template for any layered open-cast deposit with user-defined materials, grades, formulas, and terminology.",
        "supports_moisture_basis": False,
        "supports_washability": False,
        "default_density": 2.50,
        "default_quality_basis_preferences": {"Grade": "DB"},
        "terminology": {
            "ore_label": "Ore",
            "ore_plural": "Ore",
            "waste_label": "Waste",
            "interburden_label": "Interburden",
            "unit_label": "Layer",
            "unit_plural": "Layers",
            "plant_label": "Processing Plant",
            "plant_full_label": "Ore Processing & Beneficiation Plant",
            "process_verb": "Processing",
            "feed_label": "ROM Ore",
            "product_label": "Product",
            "reject_label": "Tailings",
            "key_grade_label": "Grade (%)",
            "key_grade_field": "Grade",
            "reporting_standard": "SAMREC (2016) / JORC (2012)",
            "compliance_standards": ["SAMREC (2016)", "JORC (2012)"],
            "strip_ratio_label": "Strip Ratio (bcm/t)",
        },
        "material_tokens": ["ore", "rom", "product", "layer", "horizon", "bed", "band", "reef", "mineral"],
        "default_materials": [
            {"name": "ROM Ore", "category": "ROM", "reporting_group": "Ore", "default_density": 2.50},
            {"name": "Overburden Waste", "category": "Waste", "reporting_group": "Waste", "default_density": 2.40},
        ],
        "quality_fields": [
            {"name": "Grade", "description": "Primary Pay Grade", "units": "%", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Min", "field_type": "base", "is_key_grade": True, "display_precision": 2, "display_order": 10},
            {"name": "Moisture", "description": "Moisture Content", "units": "%", "basis": "ARB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Max", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 20},
            {"name": "Density", "description": "In-Situ Density", "units": "t/m3", "basis": "DB", "aggregation_rule": "WeightedAverage", "constraint_direction_default": "Target", "field_type": "base", "is_key_grade": False, "display_precision": 2, "display_order": 30},
        ],
    },
}


VALID_COMMODITY_PROFILE_IDS = frozenset(COMMODITY_PROFILES.keys())


def is_valid_commodity_profile(profile_id: Optional[str]) -> bool:
    return bool(profile_id and str(profile_id).strip().lower() in VALID_COMMODITY_PROFILE_IDS)


def get_commodity_profile(profile_id: Optional[str]) -> Dict[str, Any]:
    key = (profile_id or "coal").strip().lower()
    if key not in COMMODITY_PROFILES:
        raise ValueError(
            f"Unsupported commodity_profile '{profile_id}'. "
            f"Allowed: {', '.join(sorted(COMMODITY_PROFILES.keys()))}"
        )
    return deepcopy(COMMODITY_PROFILES[key])


def list_commodity_profiles() -> List[Dict[str, Any]]:
    return [deepcopy(p) for p in COMMODITY_PROFILES.values()]


def get_ore_tokens(profile_id: Optional[str]) -> frozenset[str]:
    if not profile_id:
        # Union across all profiles keeps untagged legacy callers working across commodities
        tokens: set[str] = set()
        for prof in COMMODITY_PROFILES.values():
            tokens.update(prof.get("material_tokens", []))
        return frozenset(tokens)
    prof = get_commodity_profile(profile_id)
    return frozenset(prof.get("material_tokens", []))


def resolve_site_terminology(site: Any) -> Dict[str, Any]:
    """Return resolved terminology glossary for a ``Site`` ORM object or dict."""
    if isinstance(site, dict):
        profile_id = site.get("commodity_profile") or "coal"
        overrides = site.get("terminology_overrides") or {}
    elif site is None:
        profile_id = "coal"
        overrides = {}
    else:
        profile_id = getattr(site, "commodity_profile", None) or "coal"
        overrides = getattr(site, "terminology_overrides", None) or {}

    try:
        prof = get_commodity_profile(profile_id)
    except ValueError:
        prof = get_commodity_profile("coal")

    terms = deepcopy(prof["terminology"])
    if isinstance(overrides, dict):
        for k, v in overrides.items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                terms[k] = v.strip()
    terms["commodity_profile"] = prof["id"]
    terms["profile_label"] = prof["label"]
    terms["supports_moisture_basis"] = prof["supports_moisture_basis"]
    terms["supports_washability"] = prof["supports_washability"]
    return terms


def seed_profile_quality_fields(db: Session, site: Site) -> List[str]:
    """Idempotently seed all base & derived QualityField rows for ``site.commodity_profile``."""
    prof = get_commodity_profile(getattr(site, "commodity_profile", None) or "coal")
    # Pre-validate derived formulas in topological order
    derived_pairs = [
        (f["name"], f["formula_expression"])
        for f in prof["quality_fields"]
        if f.get("field_type") == "derived" and f.get("formula_expression")
    ]
    if derived_pairs:
        topological_sort_derived_fields(derived_pairs)

    existing_names = {
        (row.name or "").strip().lower()
        for row in db.query(QualityField).filter(QualityField.site_id == site.site_id).all()
    }
    created: List[str] = []
    for fdef in prof["quality_fields"]:
        fname = fdef["name"]
        if fname.lower() in existing_names:
            continue
        db.add(
            QualityField(
                quality_field_id=str(uuid.uuid4()),
                site_id=site.site_id,
                name=fname,
                description=fdef.get("description"),
                units=fdef.get("units"),
                basis=fdef.get("basis"),
                aggregation_rule=fdef.get("aggregation_rule", "WeightedAverage"),
                missing_data_policy=fdef.get("missing_data_policy", "Warning"),
                constraint_direction_default=fdef.get("constraint_direction_default"),
                field_type=fdef.get("field_type", "base"),
                formula_expression=fdef.get("formula_expression"),
                is_key_grade=bool(fdef.get("is_key_grade", False)),
                display_precision=int(fdef.get("display_precision", 2)),
                display_order=int(fdef.get("display_order", 0)),
            )
        )
        existing_names.add(fname.lower())
        created.append(fname)
    if created:
        db.flush()
    return created


def seed_profile_material_types(db: Session, site: Site) -> List[str]:
    """Idempotently seed starter MaterialType rows for ``site.commodity_profile``."""
    prof = get_commodity_profile(getattr(site, "commodity_profile", None) or "coal")
    existing_names = {
        (row.name or "").strip().lower()
        for row in db.query(MaterialType).filter(MaterialType.site_id == site.site_id).all()
    }
    created: List[str] = []
    for mdef in prof.get("default_materials", []):
        mname = mdef["name"]
        if mname.lower() in existing_names:
            continue
        db.add(
            MaterialType(
                material_type_id=str(uuid.uuid4()),
                site_id=site.site_id,
                name=mname,
                category=mdef.get("category"),
                reporting_group=mdef.get("reporting_group"),
                default_density=mdef.get("default_density", prof.get("default_density", 2.5)),
            )
        )
        existing_names.add(mname.lower())
        created.append(mname)
    if created:
        db.flush()
    return created
