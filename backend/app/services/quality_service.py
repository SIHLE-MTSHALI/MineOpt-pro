"""
Quality Service - Section 3 of Enterprise Specification

Comprehensive quality management service providing:
- Quality vector blending with multiple aggregation rules
- Basis conversion (ARB, ADB, DB, DAF)
- Constraint evaluation with penalty curves
- Quality tracking through flow stages
- Missing data policy enforcement
"""

from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, field
from ..domain import models_resource
import math

VALID_BASES = {"ARB", "ADB", "DB", "DAF"}
MOISTURE_FIELDS = {
    "tm",
    "im",
    "moisture",
    "total_moisture",
    "inherent_moisture",
    "moisture_arb",
    "moisture_adb",
}


# =============================================================================
# Data Classes
# =============================================================================

@dataclass
class BlendQualityResult:
    """Result of a quality blending calculation."""
    quality_vector: Dict[str, float]
    total_tonnes: float
    source_count: int
    warnings: List[str]
    field_coverage: Dict[str, float] = field(default_factory=dict)
    partial_fields: List[str] = field(default_factory=list)

    def __getitem__(self, key):
        # Legacy compatibility: allow result["CV"] and metadata keys
        if key in self.quality_vector:
            return self.quality_vector[key]
        if key == "quality_vector":
            return self.quality_vector
        if key == "total_tonnes":
            return self.total_tonnes
        if key == "source_count":
            return self.source_count
        if key == "warnings":
            return self.warnings
        if key == "field_coverage":
            return self.field_coverage
        if key == "partial_fields":
            return self.partial_fields
        raise KeyError(key)

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default

    def __contains__(self, key):
        return key in self.quality_vector or key in {
            "quality_vector",
            "total_tonnes",
            "source_count",
            "warnings",
        }


@dataclass
class ConstraintCheckResult:
    """Result of checking quality against constraints."""
    is_compliant: bool
    compliance_percent: float  # 0-100
    violations: List[str]
    penalties: Dict[str, float]
    total_penalty: float
    hard_constraint_violated: bool
    status: str = "pass"  # "pass" | "fail" | "unknown"
    missing_fields: List[str] = field(default_factory=list)
    checks_total: int = 0
    checks_passed: int = 0
    checks_unknown: int = 0

    def __getitem__(self, key):
        # Legacy compatibility for dict-style checks in tests
        mapping = {
            "is_compliant": self.is_compliant,
            "compliant": self.is_compliant,
            "compliance_percent": self.compliance_percent,
            "violations": self.violations,
            "penalties": self.penalties,
            "total_penalty": self.total_penalty,
            "hard_constraint_violated": self.hard_constraint_violated,
            "status": self.status,
            "missing_fields": self.missing_fields,
            "checks_total": self.checks_total,
            "checks_passed": self.checks_passed,
            "checks_unknown": self.checks_unknown,
        }
        if key in mapping:
            return mapping[key]
        raise KeyError(key)

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default

    def __contains__(self, key):
        return key in {
            "is_compliant",
            "compliant",
            "compliance_percent",
            "violations",
            "penalties",
            "total_penalty",
            "hard_constraint_violated",
            "status",
            "missing_fields",
            "checks_total",
            "checks_passed",
            "checks_unknown",
        }


@dataclass 
class QualityStageRecord:
    """Tracks quality at a specific stage in the flow."""
    stage: str  # insitu, rom, stockpile, feed, product, final
    reference_id: str  # area_id, parcel_id, node_id, etc.
    quality_vector: Dict[str, float]
    quantity_tonnes: float
    timestamp: str


# =============================================================================
# Main Service Class
# =============================================================================

class QualityService:
    """
    Comprehensive quality management for coal mine scheduling.
    
    Supports:
    - Weighted average blending
    - Multiple aggregation rules per field
    - Basis conversion (ARB/ADB/DB/DAF)
    - Penalty curve evaluation
    - Hard/soft constraint handling
    """

    def __init__(self, db=None):
        # Optional dependency for compatibility with legacy callers/tests.
        self.db = db

    @staticmethod
    def _normalize_sources(sources: List[Dict]) -> List[Dict]:
        """
        Normalize legacy source shape:
        - tonnes -> quantity_tonnes
        - quality -> quality_vector
        """
        normalized = []
        for src in sources or []:
            if not isinstance(src, dict):
                continue
            normalized.append({
                **src,
                "quantity_tonnes": src.get("quantity_tonnes", src.get("tonnes", 0.0)),
                "quality_vector": src.get("quality_vector", src.get("quality", {})),
            })
        return normalized
    
    # -------------------------------------------------------------------------
    # Validation
    # -------------------------------------------------------------------------
    
    @staticmethod
    def validate_quality_vector(
        quality_vector: Dict[str, float], 
        fields: List[models_resource.QualityField]
    ) -> List[str]:
        """
        Validates that a quality vector matches the site's defined fields.
        Enforces missing_data_policy per field.
        
        Returns a list of warnings/errors.
        """
        errors = []
        for field in fields:
            if field.name not in quality_vector:
                if field.missing_data_policy == "Error":
                    errors.append(f"Missing required quality field: {field.name}")
                elif field.missing_data_policy == "Warning":
                    errors.append(f"Warning: Missing quality field: {field.name}")
                # "Ignore" produces no message
        return errors
    
    @staticmethod
    def apply_missing_data_defaults(
        quality_vector: Dict[str, float],
        fields: List[models_resource.QualityField]
    ) -> Dict[str, float]:
        """
        Apply default values for missing fields based on policy.
        """
        result = quality_vector.copy()
        for field in fields:
            if field.name not in result:
                policy = getattr(field, 'missing_data_policy', 'Ignore')
                if policy in ['UseDefault', 'Warning']:
                    default = getattr(field, 'default_value', None)
                    if default is not None:
                        result[field.name] = default
        return result
    
    # -------------------------------------------------------------------------
    # Basis Conversion
    # -------------------------------------------------------------------------
    
    @staticmethod
    def convert_basis(
        value: float,
        start_basis: str,
        target_basis: str,
        moisture_arb: Optional[float] = None,
        moisture_adb: Optional[float] = None,
        moisture_inherent: Optional[float] = None,
        ash_adb: Optional[float] = None,
        ash_db: Optional[float] = None,
    ) -> float:
        """
        Converts an analyte value between coal quality bases (ARB, ADB, DB, DAF).

        Fails closed with ValueError on unknown bases, missing required moisture/ash
        inputs, or non-physical values (< 0 or >= 100%).
        """
        sb = (start_basis or "").strip().upper()
        tb = (target_basis or "").strip().upper()
        if sb not in VALID_BASES:
            raise ValueError(f"Unsupported source basis '{start_basis}'. Must be one of {sorted(VALID_BASES)}.")
        if tb not in VALID_BASES:
            raise ValueError(f"Unsupported target basis '{target_basis}'. Must be one of {sorted(VALID_BASES)}.")
        if not math.isfinite(float(value)):
            raise ValueError("Value to convert must be finite.")

        if sb == tb:
            return float(value)

        # Resolve moisture_adb alias
        if moisture_adb is None and moisture_inherent is not None:
            moisture_adb = moisture_inherent

        for name, val in (
            ("moisture_arb", moisture_arb),
            ("moisture_adb", moisture_adb),
            ("ash_adb", ash_adb),
            ("ash_db", ash_db),
        ):
            if val is not None:
                fval = float(val)
                if not math.isfinite(fval) or fval < 0.0 or fval >= 100.0:
                    raise ValueError(f"{name} must be finite and in [0, 100), got {val}.")

        pair = {sb, tb}
        if "ARB" in pair:
            if moisture_arb is None or moisture_adb is None:
                raise ValueError(
                    f"Basis conversion {sb}->{tb} requires explicit moisture_arb and moisture_adb (or moisture_inherent)."
                )
        if ("ADB" in pair and "DB" in pair) or ("ADB" in pair and "DAF" in pair) or ("DB" in pair and "DAF" in pair):
            if sb in {"ADB", "ARB"} or tb in {"ADB", "ARB"}:
                if moisture_adb is None:
                    raise ValueError(
                        f"Basis conversion {sb}->{tb} requires explicit moisture_adb (or moisture_inherent)."
                    )

        resolved_ash_db = ash_db
        if "DAF" in pair:
            if resolved_ash_db is None:
                if ash_adb is None or moisture_adb is None:
                    raise ValueError(
                        f"Basis conversion {sb}->{tb} requires explicit ash_db (or both ash_adb and moisture_adb)."
                    )
                resolved_ash_db = float(ash_adb) * 100.0 / (100.0 - float(moisture_adb))
            if not math.isfinite(float(resolved_ash_db)) or float(resolved_ash_db) < 0.0 or float(resolved_ash_db) >= 100.0:
                raise ValueError(f"Derived ash_db must be in [0, 100), got {resolved_ash_db}.")

        # Direct steps via ADB <-> DB <-> DAF
        def _to_db(v: float, basis: str) -> float:
            if basis == "DB":
                return v
            if basis == "ADB":
                return v * 100.0 / (100.0 - float(moisture_adb))
            if basis == "ARB":
                adb_v = v * (100.0 - float(moisture_adb)) / (100.0 - float(moisture_arb))
                return adb_v * 100.0 / (100.0 - float(moisture_adb))
            if basis == "DAF":
                return v * (100.0 - float(resolved_ash_db)) / 100.0
            raise ValueError(f"Unsupported basis '{basis}'")

        def _from_db(db_v: float, basis: str) -> float:
            if basis == "DB":
                return db_v
            if basis == "ADB":
                return db_v * (100.0 - float(moisture_adb)) / 100.0
            if basis == "ARB":
                adb_v = db_v * (100.0 - float(moisture_adb)) / 100.0
                return adb_v * (100.0 - float(moisture_arb)) / (100.0 - float(moisture_adb))
            if basis == "DAF":
                return db_v * 100.0 / (100.0 - float(resolved_ash_db))
            raise ValueError(f"Unsupported basis '{basis}'")

        db_val = _to_db(float(value), sb)
        return round(_from_db(db_val, tb), 4)

    @staticmethod
    def convert_quality_vector_basis(
        quality_vector: Dict[str, float],
        fields: List[models_resource.QualityField],
        target_basis: str,
        moisture_arb: Optional[float] = None,
        moisture_adb: Optional[float] = None,
        ash_adb: Optional[float] = None,
        ash_db: Optional[float] = None,
    ) -> Dict[str, float]:
        """
        Convert non-moisture analyte fields in a quality vector to target_basis.
        Never applies solid-ratio conversion to moisture fields.
        """
        tb = (target_basis or "").strip().upper()
        if tb not in VALID_BASES:
            raise ValueError(f"Unsupported target basis '{target_basis}'. Must be one of {sorted(VALID_BASES)}.")

        result = {}
        for field in fields:
            field_name = field.name
            if field_name not in quality_vector:
                continue
            if field_name.lower() in MOISTURE_FIELDS:
                # Moisture is a basis parameter itself; never scale it by solid ratio.
                result[field_name] = quality_vector[field_name]
                continue
            source_basis = getattr(field, 'unit_basis', None) or getattr(field, 'basis', None)
            if source_basis and source_basis.strip().upper() != tb:
                result[field_name] = QualityService.convert_basis(
                    quality_vector[field_name],
                    source_basis,
                    tb,
                    moisture_arb=moisture_arb,
                    moisture_adb=moisture_adb,
                    ash_adb=ash_adb,
                    ash_db=ash_db,
                )
            else:
                result[field_name] = quality_vector[field_name]
        return result
    
    # -------------------------------------------------------------------------
    # Blending
    # -------------------------------------------------------------------------
    
    @staticmethod
    def calculate_blend_quality(
        sources: List[Dict],  # Each has {quality_vector, quantity_tonnes}
        fields: Optional[List[models_resource.QualityField]] = None
    ) -> BlendQualityResult:
        """
        Calculates blended quality from multiple sources.
        
        Supports aggregation rules per field:
        - WeightedAverage: Mass-weighted average (default)
        - Sum: Sum of all values
        - Min: Minimum value
        - Max: Maximum value
        
        Args:
            sources: List of dicts with 'quality_vector' and 'quantity_tonnes'
            fields: Optional field definitions with aggregation rules
            
        Returns:
            BlendQualityResult with combined quality vector
        """
        warnings = []
        sources = QualityService._normalize_sources(sources)
        
        if not sources:
            return BlendQualityResult(
                quality_vector={},
                total_tonnes=0.0,
                source_count=0,
                warnings=["No sources provided for blending"]
            )
        
        # Build field aggregation rules map & separate derived formula fields (Wave 50)
        field_rules = {}
        derived_defs = []
        if fields:
            for f in fields:
                rule = getattr(f, 'aggregation_rule', 'WeightedAverage')
                field_rules[f.name] = rule
                ftype = str(getattr(f, 'field_type', 'base') or 'base').strip().lower()
                fexpr = getattr(f, 'formula_expression', None)
                if ftype == 'derived' and fexpr:
                    derived_defs.append((f.name, str(fexpr)))
        derived_name_set = {name.lower() for name, _expr in derived_defs}
        
        # Collect all base field names present
        all_fields = set()
        for src in sources:
            qv = src.get('quality_vector', {})
            if qv:
                all_fields.update(qv.keys())
        
        # Calculate blended value and assay coverage fraction for each field (Re-Audit #20)
        result = {}
        field_coverage: Dict[str, float] = {}
        partial_fields: List[str] = []
        total_tonnes = sum(s.get('quantity_tonnes', 0) for s in sources)
        
        for field_name in all_fields:
            if field_name.lower() in derived_name_set:
                # Linear-then-ratio: never linearly average derived ratio/modulus fields
                continue
            rule = field_rules.get(field_name, 'WeightedAverage')
            bad_nonfinite = False
            measured_tonnes = 0.0
            for s in sources:
                qv = s.get('quality_vector', {})
                tonnes = float(s.get('quantity_tonnes', 0) or 0)
                if field_name in qv and qv.get(field_name) is not None and tonnes > 0:
                    val_raw = qv.get(field_name)
                    if isinstance(val_raw, (int, float)) and not isinstance(val_raw, bool) and math.isfinite(float(val_raw)):
                        measured_tonnes += tonnes
                    else:
                        bad_nonfinite = True
            if bad_nonfinite:
                warnings.append(
                    f"Non-finite value detected for '{field_name}'; excluded from blend calculation."
                )
            cov = (measured_tonnes / total_tonnes) if total_tonnes > 0 else 0.0
            field_coverage[field_name] = round(cov, 4)
            if total_tonnes > 0 and cov < 1.0 - 1e-6:
                partial_fields.append(field_name)
                warnings.append(
                    f"Partial assay coverage: '{field_name}' measured on {cov * 100.0:.1f}% of blend tonnage."
                )
            
            if rule == 'WeightedAverage':
                weighted_sum = 0.0
                weight_total = 0.0
                for src in sources:
                    qv = src.get('quality_vector', {})
                    tonnes = float(src.get('quantity_tonnes', 0) or 0)
                    raw = qv.get(field_name)
                    if field_name in qv and raw is not None and tonnes > 0:
                        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(float(raw)):
                            weighted_sum += float(raw) * tonnes
                            weight_total += tonnes
                if weight_total > 0:
                    result[field_name] = round(weighted_sum / weight_total, 4)
                
            elif rule == 'Sum':
                result[field_name] = sum(
                    float(s.get('quality_vector', {}).get(field_name, 0))
                    for s in sources
                    if isinstance(s.get('quality_vector', {}).get(field_name), (int, float))
                    and not isinstance(s.get('quality_vector', {}).get(field_name), bool)
                    and math.isfinite(float(s.get('quality_vector', {}).get(field_name)))
                )
                
            elif rule == 'Min':
                values = [
                    float(s.get('quality_vector', {}).get(field_name))
                    for s in sources
                    if field_name in s.get('quality_vector', {})
                    and isinstance(s.get('quality_vector', {}).get(field_name), (int, float))
                    and not isinstance(s.get('quality_vector', {}).get(field_name), bool)
                    and math.isfinite(float(s.get('quality_vector', {}).get(field_name)))
                ]
                if values:
                    result[field_name] = min(values)
                
            elif rule == 'Max':
                values = [
                    float(s.get('quality_vector', {}).get(field_name))
                    for s in sources
                    if field_name in s.get('quality_vector', {})
                    and isinstance(s.get('quality_vector', {}).get(field_name), (int, float))
                    and not isinstance(s.get('quality_vector', {}).get(field_name), bool)
                    and math.isfinite(float(s.get('quality_vector', {}).get(field_name)))
                ]
                if values:
                    result[field_name] = max(values)
                
            else:
                # Default to weighted average
                weighted_sum = 0.0
                weight_total = 0.0
                for src in sources:
                    qv = src.get('quality_vector', {})
                    tonnes = float(src.get('quantity_tonnes', 0) or 0)
                    raw = qv.get(field_name)
                    if field_name in qv and raw is not None and tonnes > 0:
                        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(float(raw)):
                            weighted_sum += float(raw) * tonnes
                            weight_total += tonnes
                if weight_total > 0:
                    result[field_name] = round(weighted_sum / weight_total, 4)

        # Evaluate derived formula fields in topological order (linear-then-ratio, Wave 50)
        if derived_defs:
            from .formula_evaluator import evaluate_formula, topological_sort_derived_fields
            prec_map = {
                f.name.lower(): int(getattr(f, 'display_precision', 4) if getattr(f, 'display_precision', None) is not None else 4)
                for f in (fields or [])
            }
            try:
                ordered_derived = topological_sort_derived_fields(derived_defs)
            except ValueError as exc:
                warnings.append(f"Derived quality formula error: {exc}")
                ordered_derived = []
            cov_lower = {k.lower(): v for k, v in field_coverage.items()}
            for dname, dexpr, dvars in ordered_derived:
                try:
                    dval = evaluate_formula(dexpr, result)
                except ValueError as exc:
                    warnings.append(f"Invalid derived formula for '{dname}': {exc}")
                    continue
                if dval is not None and math.isfinite(dval):
                    nd = max(0, min(6, prec_map.get(dname.lower(), 4)))
                    result[dname] = round(dval, nd)
                    if dvars:
                        dcov = min((cov_lower.get(v, 0.0) for v in dvars), default=0.0)
                    else:
                        dcov = 1.0 if total_tonnes > 0 else 0.0
                    field_coverage[dname] = round(dcov, 4)
                    cov_lower[dname.lower()] = field_coverage[dname]
                    if total_tonnes > 0 and dcov < 1.0 - 1e-6:
                        partial_fields.append(dname)
                else:
                    warnings.append(
                        f"Derived field '{dname}' could not be evaluated from blended base qualities (missing operand or zero divisor)."
                    )
        
        return BlendQualityResult(
            quality_vector=result,
            total_tonnes=total_tonnes,
            source_count=len(sources),
            warnings=warnings,
            field_coverage=field_coverage,
            partial_fields=partial_fields,
        )

    def check_spec_compliance(
        self,
        quality_vector: Dict[str, float],
        specs: List[Dict],
        field_coverage: Optional[Dict[str, float]] = None,
        allow_unassessed: bool = False,
    ) -> Dict[str, object]:
        """
        Legacy compatibility wrapper used by older tests/callers.
        """
        constraints = []
        for spec in specs or []:
            field_name = spec.get("field") or spec.get("quality_field_id")
            if not field_name:
                continue
            constraint = {
                "field": field_name,
                "hard_constraint": spec.get("hard_constraint", False),
                "penalty_weight": spec.get("penalty_weight", 1.0),
            }
            min_val = spec.get("min_value")
            max_val = spec.get("max_value")
            target = spec.get("target_value", spec.get("value"))
            if min_val is not None and max_val is not None:
                constraint.update({"type": "Range", "min_value": min_val, "max_value": max_val})
            elif min_val is not None:
                constraint.update({"type": "Min", "min_value": min_val})
            elif max_val is not None:
                constraint.update({"type": "Max", "max_value": max_val})
            elif target is not None:
                constraint.update({"type": "Target", "target_value": target})
            else:
                continue
            constraints.append(constraint)

        result = self.evaluate_constraints(
            quality_vector,
            constraints,
            field_coverage=field_coverage,
            allow_unassessed=allow_unassessed,
        )
        return {
            "compliant": result.is_compliant,
            "violations": result.violations,
            "penalties": result.penalties,
            "total_penalty": result.total_penalty,
            "compliance_percent": result.compliance_percent,
            "hard_constraint_violated": result.hard_constraint_violated,
            "status": result.status,
            "missing_fields": result.missing_fields,
        }
    
    @staticmethod
    def calculate_incremental_blend_with_coverage(
        existing_quality: Dict[str, float],
        existing_tonnes: float,
        additional_quality: Dict[str, float],
        additional_tonnes: float,
        existing_coverage: Optional[Dict[str, float]] = None,
    ) -> Tuple[Dict[str, float], Dict[str, float]]:
        """Incremental blend returning `(blended_quality, field_coverage)` (FLOW-02, FLOW-05, FLOW-07)."""
        existing_quality = existing_quality or {}
        additional_quality = additional_quality or {}
        if isinstance(existing_tonnes, bool) or isinstance(additional_tonnes, bool):
            raise ValueError("Tonnes cannot be boolean")
        try:
            ex_t_raw = float(existing_tonnes or 0.0)
            add_t_raw = float(additional_tonnes or 0.0)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Tonnes must be finite numbers") from exc
        if not math.isfinite(ex_t_raw) or not math.isfinite(add_t_raw) or ex_t_raw < 0.0 or add_t_raw < 0.0:
            raise ValueError("Tonnes must be finite and non-negative")
        total_t = ex_t_raw + add_t_raw
        if not math.isfinite(total_t):
            raise ValueError("Total tonnes overflowed to a non-finite value")
        if total_t <= 0.0:
            return {}, {}

        all_fields = set(existing_quality.keys()) | set(additional_quality.keys())
        if existing_coverage:
            all_fields.update(existing_coverage.keys())

        result: Dict[str, float] = {}
        coverage: Dict[str, float] = {}
        for field in all_fields:
            weighted_sum = 0.0
            measured_weight = 0.0

            ex_t = ex_t_raw
            ex_val = existing_quality.get(field)
            if ex_t > 0 and isinstance(ex_val, (int, float)) and not isinstance(ex_val, bool):
                try:
                    ex_f = float(ex_val)
                except (TypeError, ValueError, OverflowError) as exc:
                    raise ValueError(f"Non-finite existing quality value for '{field}'") from exc
                if not math.isfinite(ex_f):
                    raise ValueError(f"Non-finite existing quality value for '{field}'")
                # FLOW-7-01: Never fabricate 1.0 coverage when existing_coverage is missing or omits field.
                if existing_coverage is not None and field in existing_coverage:
                    raw_c = existing_coverage[field]
                    try:
                        raw_cf = float(raw_c) if (not isinstance(raw_c, bool) and isinstance(raw_c, (int, float))) else float("nan")
                    except (TypeError, ValueError, OverflowError):
                        raw_cf = float("nan")
                    ex_cov = max(0.0, min(1.0, raw_cf)) if math.isfinite(raw_cf) else 0.0
                else:
                    ex_cov = 0.0
                eff_ex_t = ex_t * ex_cov
                weighted_sum += ex_f * eff_ex_t
                measured_weight += eff_ex_t

            add_t = add_t_raw
            add_val = additional_quality.get(field)
            if add_t > 0 and isinstance(add_val, (int, float)) and not isinstance(add_val, bool):
                try:
                    add_f = float(add_val)
                except (TypeError, ValueError, OverflowError) as exc:
                    raise ValueError(f"Non-finite additional quality value for '{field}'") from exc
                if not math.isfinite(add_f):
                    raise ValueError(f"Non-finite additional quality value for '{field}'")
                weighted_sum += add_f * add_t
                measured_weight += add_t

            if measured_weight > 0:
                result[field] = round(weighted_sum / measured_weight, 4)
            coverage[field] = round(min(1.0, measured_weight / total_t), 4)
        return result, coverage

    @staticmethod
    def calculate_incremental_blend(
        existing_quality: Dict[str, float],
        existing_tonnes: float,
        additional_quality: Dict[str, float],
        additional_tonnes: float
    ) -> Dict[str, float]:
        """
        Calculate resulting quality when adding material to existing inventory.
        Uses complete-case finite weighting per analyte (never substitutes 0.0 for missing values).
        """
        ex_cov = {
            k: 1.0
            for k, v in (existing_quality or {}).items()
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))
        }
        blended, _ = QualityService.calculate_incremental_blend_with_coverage(
            existing_quality,
            existing_tonnes,
            additional_quality,
            additional_tonnes,
            existing_coverage=ex_cov,
        )
        return blended
    
    # -------------------------------------------------------------------------
    # Constraint Evaluation
    # -------------------------------------------------------------------------
    
    @staticmethod
    def evaluate_constraints(
        quality_vector: Dict[str, Optional[float]],
        constraints: List[Dict],  # List of constraint definitions
        tolerance: float = 0.0,
        field_coverage: Optional[Dict[str, float]] = None,
        allow_unassessed: bool = False,
    ) -> ConstraintCheckResult:
        """
        Evaluate quality against a set of constraints.
        
        Constraint format:
        {
            "field": "CV_ARB",
            "type": "Min" | "Max" | "Target" | "Range",
            "value": 23.0,  # For Min/Max/Target
            "min_value": 22.0,  # For Range
            "max_value": 25.0,  # For Range
            "penalty_weight": 1.0,
            "penalty_type": "Linear" | "Quadratic" | "Step",
            "hard_constraint": false
        }
        """
        violations = []
        missing_fields = []
        penalties = {}
        total_penalty = 0.0
        hard_violated = False
        checks_passed = 0
        checks_unknown = 0
        checks_failed = 0
        total_checks = 0
        
        from .canonical_quality import (
            is_finite_number,
            resolve_coverage_field_value,
            resolve_quality_field_value,
        )

        tol_val = float(tolerance) if is_finite_number(tolerance) and float(tolerance) >= 0.0 else 0.0
        for constraint in constraints:
            field_name = constraint.get('field') or constraint.get('quality_field_id')
            if not field_name:
                continue

            total_checks += 1
            is_hard = constraint.get('hard_constraint', False)

            resolved_val, res_err = resolve_quality_field_value(quality_vector, field_name)
            if res_err is not None:
                checks_unknown += 1
                missing_fields.append(field_name)
                violations.append(f"{field_name}: invalid/conflicting analyte ({res_err})")
                if is_hard:
                    hard_violated = True
                continue
            if resolved_val is None:
                checks_unknown += 1
                missing_fields.append(field_name)
                violations.append(f"{field_name}: missing measurement (unknown)")
                if is_hard:
                    hard_violated = True
                continue

            # FLOW-R5 / SIX-21: Resolve coverage via canonical basis-aware alias map; fail closed on
            # missing, partial, non-finite, out-of-range, or conflicting-basis coverage.
            cov_val, cov_err = resolve_coverage_field_value(field_coverage, field_name)
            if cov_err is not None:
                checks_unknown += 1
                missing_fields.append(field_name)
                violations.append(f"{field_name}: invalid field_coverage ({cov_err})")
                if is_hard:
                    hard_violated = True
                continue
            if cov_val is not None:
                if cov_val < 1.0 - 1e-6:
                    checks_unknown += 1
                    missing_fields.append(field_name)
                    violations.append(
                        f"{field_name}: partial_assay_coverage ({cov_val * 100.0:.1f}% measured; cannot confirm compliance)"
                    )
                    if is_hard:
                        hard_violated = True
                    continue
            elif not allow_unassessed:
                checks_unknown += 1
                missing_fields.append(field_name)
                violations.append(f"{field_name}: unassessed_coverage (field_coverage missing)")
                if is_hard:
                    hard_violated = True
                continue

            actual = float(resolved_val)
            tolerance = tol_val
            constraint_type = constraint.get('type') or constraint.get('objective_type', 'Range')
            penalty_weight = constraint.get('penalty_weight', 1.0)
            penalty_type = constraint.get('penalty_type', 'Linear')
            
            violation = None
            deviation = 0.0
            
            # Check constraint based on type
            if constraint_type == 'Min':
                min_val = constraint.get('value') if constraint.get('value') is not None else constraint.get('min_value', 0)
                if actual < min_val - tolerance:
                    deviation = min_val - actual
                    violation = f"{field_name}: {actual:.2f} < min {min_val:.2f}"
                else:
                    checks_passed += 1
                    
            elif constraint_type == 'Max':
                max_val = constraint.get('value') if constraint.get('value') is not None else constraint.get('max_value', 0)
                if actual > max_val + tolerance:
                    deviation = actual - max_val
                    violation = f"{field_name}: {actual:.2f} > max {max_val:.2f}"
                else:
                    checks_passed += 1
                    
            elif constraint_type == 'Target':
                target = constraint.get('value') if constraint.get('value') is not None else constraint.get('target_value', 0)
                deviation = abs(actual - target)
                if deviation > tolerance:
                    violation = f"{field_name}: {actual:.2f} != target {target:.2f}"
                else:
                    checks_passed += 1
                    
            elif constraint_type == 'Range':
                min_val = constraint.get('min_value', float('-inf'))
                max_val = constraint.get('max_value', float('inf'))
                if actual < min_val - tolerance:
                    deviation = min_val - actual
                    violation = f"{field_name}: {actual:.2f} < min {min_val:.2f}"
                elif actual > max_val + tolerance:
                    deviation = actual - max_val
                    violation = f"{field_name}: {actual:.2f} > max {max_val:.2f}"
                else:
                    checks_passed += 1
            
            # Calculate penalty if violated
            if deviation > 0:
                checks_failed += 1
                penalty = QualityService._calculate_penalty(
                    deviation, penalty_weight, penalty_type, constraint
                )
                penalties[field_name] = penalty
                total_penalty += penalty
                
                if violation:
                    violations.append(violation)
                    if is_hard:
                        hard_violated = True
        
        compliance_percent = (checks_passed / total_checks * 100) if total_checks > 0 else 100.0
        is_compliant = (len(violations) == 0 and not hard_violated and checks_unknown == 0)
        if checks_failed > 0 or hard_violated:
            status = "fail"
        elif checks_unknown > 0:
            status = "unknown"
        else:
            status = "pass"
        
        return ConstraintCheckResult(
            is_compliant=is_compliant,
            compliance_percent=round(compliance_percent, 1),
            violations=violations,
            penalties=penalties,
            total_penalty=total_penalty,
            hard_constraint_violated=hard_violated,
            status=status,
            missing_fields=missing_fields,
            checks_total=total_checks,
            checks_passed=checks_passed,
            checks_unknown=checks_unknown,
        )
    
    @staticmethod
    def _calculate_penalty(
        deviation: float,
        weight: float,
        penalty_type: str,
        constraint: Dict
    ) -> float:
        """
        Calculate penalty cost for a quality deviation.
        
        Penalty Types:
        - Linear: penalty = weight × deviation
        - Quadratic: penalty = weight × deviation²
        - Step: penalty = step_value if deviation > 0
        - Exponential: penalty = weight × (e^deviation - 1)
        """
        if penalty_type == 'Quadratic':
            coefficient = constraint.get('coefficient', 1.0)
            return weight * coefficient * (deviation ** 2)
            
        elif penalty_type == 'Step':
            step_value = constraint.get('step_value', weight)
            return step_value if deviation > 0 else 0.0
            
        elif penalty_type == 'Exponential':
            return weight * (math.exp(deviation) - 1)
            
        else:  # Linear (default)
            return weight * deviation
    
    # -------------------------------------------------------------------------
    # Quality Tracking
    # -------------------------------------------------------------------------
    
    @staticmethod
    def create_stage_record(
        stage: str,
        reference_id: str,
        quality_vector: Dict[str, float],
        quantity_tonnes: float,
        timestamp: str = None
    ) -> QualityStageRecord:
        """
        Create a quality tracking record for a specific stage.
        
        Stages:
        - insitu: Block model in-situ quality
        - rom: Run-of-mine material from mining
        - stockpile: Current stockpile inventory quality
        - feed: Plant feed blend quality
        - product: Post-wash product quality
        - final: Final product stockpile quality
        """
        import datetime
        if timestamp is None:
            timestamp = datetime.datetime.utcnow().isoformat()
            
        return QualityStageRecord(
            stage=stage,
            reference_id=reference_id,
            quality_vector=quality_vector,
            quantity_tonnes=quantity_tonnes,
            timestamp=timestamp
        )
    
    @staticmethod
    def track_quality_through_flow(
        stages: List[QualityStageRecord]
    ) -> Dict[str, Dict]:
        """
        Summarize quality changes through flow stages.
        Returns stage-by-stage quality comparison.
        """
        summary = {}
        for record in stages:
            summary[record.stage] = {
                'reference_id': record.reference_id,
                'quality': record.quality_vector,
                'tonnes': record.quantity_tonnes,
                'timestamp': record.timestamp
            }
        return summary


# =============================================================================
# Default Quality Field Definitions
# =============================================================================

THERMAL_COAL_QUALITY_FIELDS = [
    {
        "name": "CV_ARB",
        "display_name": "Calorific Value (ARB)",
        "unit": "MJ/kg",
        "unit_basis": "ARB",
        "aggregation_rule": "WeightedAverage",
        "display_precision": 2,
        "typical_min": 18.0,
        "typical_max": 28.0
    },
    {
        "name": "CV_ADB",
        "display_name": "Calorific Value (ADB)",
        "unit": "MJ/kg",
        "unit_basis": "ADB",
        "aggregation_rule": "WeightedAverage",
        "display_precision": 2,
        "typical_min": 20.0,
        "typical_max": 30.0
    },
    {
        "name": "Ash_ADB",
        "display_name": "Ash Content (ADB)",
        "unit": "%",
        "unit_basis": "ADB",
        "aggregation_rule": "WeightedAverage",
        "display_precision": 2,
        "typical_min": 8.0,
        "typical_max": 25.0
    },
    {
        "name": "TM",
        "display_name": "Total Moisture",
        "unit": "%",
        "unit_basis": "ARB",
        "aggregation_rule": "WeightedAverage",
        "display_precision": 2,
        "typical_min": 5.0,
        "typical_max": 20.0
    },
    {
        "name": "IM",
        "display_name": "Inherent Moisture",
        "unit": "%",
        "unit_basis": "ADB",
        "aggregation_rule": "WeightedAverage",
        "display_precision": 2,
        "typical_min": 2.0,
        "typical_max": 8.0
    },
    {
        "name": "Sulphur_ADB",
        "display_name": "Sulphur (ADB)",
        "unit": "%",
        "unit_basis": "ADB",
        "aggregation_rule": "WeightedAverage",
        "display_precision": 3,
        "typical_min": 0.3,
        "typical_max": 2.0
    },
    {
        "name": "VM_ADB",
        "display_name": "Volatile Matter (ADB)",
        "unit": "%",
        "unit_basis": "ADB",
        "aggregation_rule": "WeightedAverage",
        "display_precision": 2,
        "typical_min": 20.0,
        "typical_max": 40.0
    },
    {
        "name": "FC_ADB",
        "display_name": "Fixed Carbon (ADB)",
        "unit": "%",
        "unit_basis": "ADB",
        "aggregation_rule": "WeightedAverage",
        "display_precision": 2,
        "typical_min": 40.0,
        "typical_max": 65.0
    },
    {
        "name": "HGI",
        "display_name": "Hardgrove Grindability Index",
        "unit": "",
        "unit_basis": None,
        "aggregation_rule": "WeightedAverage",
        "display_precision": 0,
        "typical_min": 40,
        "typical_max": 80
    },
    {
        "name": "Size_Plus50mm",
        "display_name": "Size +50mm",
        "unit": "%",
        "unit_basis": None,
        "aggregation_rule": "WeightedAverage",
        "display_precision": 1,
        "typical_min": 0,
        "typical_max": 30
    },
    {
        "name": "Size_Minus2mm",
        "display_name": "Size -2mm (Fines)",
        "unit": "%",
        "unit_basis": None,
        "aggregation_rule": "WeightedAverage",
        "display_precision": 1,
        "typical_min": 5,
        "typical_max": 25
    }
]


# Singleton instance
quality_service = QualityService()

