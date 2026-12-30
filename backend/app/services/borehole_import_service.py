"""
Borehole Import Service - Phase 2 Borehole Data Workflows

Service for importing borehole data from various file formats:
- Multi-table CSV (separate collar/survey/assay CSV files)
- Stratigraphic borehole interval formats
- Surpac-compatible CSV exports
- Geological logging database CSV/TXT exports
- Generic CSV

Features:
- Parse and validate borehole data
- Calculate 3D traces from surveys
- Generate quality vectors from assays
- Support batch imports
"""

from dataclasses import dataclass, field
from typing import List, Dict, Optional, Any, Tuple
from datetime import datetime
import math
import uuid
from sqlalchemy.orm import Session

from .tabular_parser import get_tabular_parser, TabularParseResult, BoreholeBoreholePurpose
from ..domain.models_borehole import (
    BoreholeCollar, BoreholeSurvey, BoreholeInterval, 
    BoreholeAssay, Borehole3DTrace
)


@dataclass
class ImportValidationError:
    """An error found during import validation."""
    hole_id: str
    field: str
    message: str
    row_number: Optional[int] = None
    severity: str = "error"  # error, warning


@dataclass
class ValidationError(ImportValidationError):
    """Backward-compatible alias for legacy tests/imports."""
    pass


@dataclass
class BoreholeImportResult:
    """Result of a borehole import operation."""
    success: bool
    collars_imported: int = 0
    surveys_imported: int = 0
    intervals_imported: int = 0
    assays_imported: int = 0
    traces_calculated: int = 0
    errors: List[ImportValidationError] = field(default_factory=list)
    warnings: List[ImportValidationError] = field(default_factory=list)
    collar_ids: List[str] = field(default_factory=list)


@dataclass
class CollarRecord:
    """Parsed collar record before database insertion."""
    hole_id: str
    easting: float
    northing: float
    elevation: float
    total_depth: Optional[float] = None
    azimuth: float = 0.0
    dip: float = -90.0
    hole_type: str = "Exploration"
    row_number: int = 0


@dataclass
class SurveyRecord:
    """Parsed survey record before database insertion."""
    hole_id: str
    depth: float
    azimuth: float
    dip: float
    row_number: int = 0


@dataclass
class IntervalRecord:
    """Parsed interval/assay record before database insertion."""
    hole_id: str
    from_depth: float
    to_depth: float
    seam_name: Optional[str] = None
    lithology_code: Optional[str] = None
    quality_values: Dict[str, float] = field(default_factory=dict)
    seam: Optional[str] = None
    quality_data: Dict[str, float] = field(default_factory=dict)
    row_number: int = 0

    def __post_init__(self):
        # Keep backward compatibility with older field names used in tests/tools.
        if self.seam is not None and self.seam_name is None:
            self.seam_name = self.seam
        if self.seam_name is not None and self.seam is None:
            self.seam = self.seam_name

        if self.quality_data and not self.quality_values:
            self.quality_values = dict(self.quality_data)
        elif self.quality_values and not self.quality_data:
            self.quality_data = dict(self.quality_values)

    @property
    def thickness(self) -> float:
        """Interval thickness in depth units."""
        return self.to_depth - self.from_depth


class BoreholeImportService:
    """
    Service for importing borehole data from multiple formats.
    
    Supports:
    - Loading collar, survey, and assay data from separate files
    - Validating relationships between data
    - Calculating 3D traces from deviation surveys
    - Persisting to database
    """
    
    def __init__(self, db: Session):
        self.db = db
        self.parser = get_tabular_parser()
    
    # =========================================================================
    # PARSING METHODS
    # =========================================================================
    
    def parse_collar_file(
        self,
        content: bytes,
        filename: str,
        column_mappings: Optional[Dict[str, str]] = None,
        return_errors: bool = False
    ):
        """
        Parse a collar file and extract records.
        
        Args:
            content: File content as bytes
            filename: Original filename
            column_mappings: Optional custom column mappings
            
        Returns:
            Tuple of (records, errors)
        """
        result = self.parser.parse_bytes(content, filename)
        
        if not result.success:
            empty_errors = [ImportValidationError(
                hole_id="",
                field="",
                message=f"Failed to parse file: {result.errors[0] if result.errors else 'Unknown error'}"
            )]
            return ([], empty_errors) if return_errors else []
        
        # Build mappings
        mappings = self._build_collar_mappings(result, column_mappings)
        
        # Extract records
        records = []
        errors = []
        
        for row in result.rows:
            try:
                record = self._parse_collar_row(row.values, mappings, row.row_number)
                if record:
                    records.append(record)
            except Exception as e:
                errors.append(ImportValidationError(
                    hole_id=row.values.get(mappings.get("HoleID", "HoleID"), "Unknown"),
                    field="parse",
                    message=str(e),
                    row_number=row.row_number
                ))
        
        return (records, errors) if return_errors else records
    
    def parse_survey_file(
        self,
        content: bytes,
        filename: str,
        column_mappings: Optional[Dict[str, str]] = None,
        return_errors: bool = False
    ):
        """Parse a survey file and extract records."""
        result = self.parser.parse_bytes(content, filename)
        
        if not result.success:
            empty_errors = [ImportValidationError(
                hole_id="",
                field="",
                message=f"Failed to parse file: {result.errors[0] if result.errors else 'Unknown error'}"
            )]
            return ([], empty_errors) if return_errors else []
        
        mappings = self._build_survey_mappings(result, column_mappings)
        
        records = []
        errors = []
        
        for row in result.rows:
            try:
                record = self._parse_survey_row(row.values, mappings, row.row_number)
                if record:
                    records.append(record)
            except Exception as e:
                errors.append(ImportValidationError(
                    hole_id=row.values.get(mappings.get("HoleID", "HoleID"), "Unknown"),
                    field="parse",
                    message=str(e),
                    row_number=row.row_number
                ))
        
        return (records, errors) if return_errors else records
    
    def parse_assay_file(
        self,
        content: bytes,
        filename: str,
        column_mappings: Optional[Dict[str, str]] = None,
        quality_columns: Optional[List[str]] = None,
        return_errors: bool = False
    ):
        """
        Parse an assay file and extract records.
        
        Args:
            quality_columns: List of column names that contain quality values
        """
        result = self.parser.parse_bytes(content, filename)
        
        if not result.success:
            empty_errors = [ImportValidationError(
                hole_id="",
                field="",
                message=f"Failed to parse file: {result.errors[0] if result.errors else 'Unknown error'}"
            )]
            return ([], empty_errors) if return_errors else []
        
        mappings = self._build_assay_mappings(result, column_mappings)
        
        # Detect quality columns if not specified
        if quality_columns is None:
            quality_columns = self._detect_quality_columns(result)
        
        records = []
        errors = []
        
        for row in result.rows:
            try:
                record = self._parse_assay_row(
                    row.values, mappings, quality_columns, row.row_number
                )
                if record:
                    records.append(record)
            except Exception as e:
                errors.append(ImportValidationError(
                    hole_id=row.values.get(mappings.get("HoleID", "HoleID"), "Unknown"),
                    field="parse",
                    message=str(e),
                    row_number=row.row_number
                ))
        
        return (records, errors) if return_errors else records
    
    @staticmethod
    def _apply_alias_fallbacks(
        mappings: Dict[str, str],
        columns: List[Any],
        aliases: Dict[str, tuple],
    ) -> Dict[str, str]:
        by_lower = {c.name.strip().lower(): c.name for c in columns}
        for target, keys in aliases.items():
            if target in mappings:
                continue
            for k in keys:
                if k in by_lower:
                    mappings[target] = by_lower[k]
                    break
        return mappings

    def _build_collar_mappings(
        self, 
        result: TabularParseResult,
        custom: Optional[Dict[str, str]]
    ) -> Dict[str, str]:
        """Build column mappings for collar file."""
        mappings = {}
        
        # Start with suggested mappings (first exact match wins; never let HOLE_TYPE overwrite HOLE_ID)
        for col in result.columns:
            if col.suggested_mapping:
                if col.suggested_mapping == "HoleID" and "type" in col.name.lower():
                    mappings.setdefault("HoleType", col.name)
                    continue
                mappings.setdefault(col.suggested_mapping, col.name)
        
        # Override with custom mappings
        if custom:
            for target, source in custom.items():
                mappings[target] = source
        
        self._apply_alias_fallbacks(
            mappings,
            result.columns,
            {
                "HoleID": ("holeid", "hole_id", "bhid", "dhid", "id"),
                "Easting": ("easting", "east", "x"),
                "Northing": ("northing", "north", "y"),
                "Elevation": ("elevation", "elev", "rl", "z", "collar_rl"),
                "TotalDepth": ("total_depth", "totaldepth", "eoh", "max_depth", "depth"),
                "Azimuth": ("azimuth", "azi", "brg"),
                "Dip": ("dip", "inclination"),
                "HoleType": ("hole_type", "holetype", "type"),
            },
        )
        # Ensure required fields have substring fallbacks
        for field_name in ["HoleID", "Easting", "Northing", "Elevation"]:
            if field_name not in mappings:
                for col in result.columns:
                    if field_name.upper() in col.name.upper():
                        mappings[field_name] = col.name
                        break
        
        return mappings
    
    def _build_survey_mappings(
        self,
        result: TabularParseResult,
        custom: Optional[Dict[str, str]]
    ) -> Dict[str, str]:
        """Build column mappings for survey file."""
        mappings = {}
        
        for col in result.columns:
            if col.suggested_mapping:
                mappings[col.suggested_mapping] = col.name
        
        if custom:
            for target, source in custom.items():
                mappings[target] = source

        self._apply_alias_fallbacks(
            mappings,
            result.columns,
            {
                "HoleID": ("holeid", "hole_id", "bhid", "dhid"),
                "Depth": ("depth", "at", "md"),
                "Azimuth": ("azimuth", "azi", "brg"),
                "Dip": ("dip", "inclination"),
            },
        )
        return mappings
    
    def _build_assay_mappings(
        self,
        result: TabularParseResult,
        custom: Optional[Dict[str, str]]
    ) -> Dict[str, str]:
        """Build column mappings for assay file."""
        mappings = {}
        
        for col in result.columns:
            if col.suggested_mapping:
                mappings[col.suggested_mapping] = col.name
        
        if custom:
            for target, source in custom.items():
                mappings[target] = source

        self._apply_alias_fallbacks(
            mappings,
            result.columns,
            {
                "HoleID": ("holeid", "hole_id", "bhid", "dhid"),
                "From": ("from", "from_depth", "depth_from", "top"),
                "To": ("to", "to_depth", "depth_to", "bottom"),
                "Seam": ("seam", "seam_name", "horizon", "unit"),
                "Lithology": ("lithology", "lith", "rock_type", "lith_code"),
            },
        )
        return mappings
    
    def _detect_quality_columns(self, result: TabularParseResult) -> List[str]:
        """Detect unlimited multi-commodity numeric assay/quality columns (Wave 50)."""
        quality_keywords = [
            # Coal
            "CV", "ASH", "MOISTURE", "SULPHUR", "SULFUR", "VM", "FC", "RD", "YIELD",
            "TS", "IM", "TM", "HGI", "PHOSPHORUS", "SODIUM", "GCV", "NCV",
            # Stratified metals & industrial minerals
            "FE", "SIO2", "AL2O3", "CR2O3", "FEO", "FE2O3", "MN", "P2O5", "CAO",
            "MGO", "TIO2", "LOI", "RSIO2", "SO3", "K2O", "NA2O", "NACL", "CASO4",
            "INSOL", "CO2", "LSF", "SIM", "AM", "MER", "GRADE", "PURITY", "SG",
        ]
        skip_exact = {
            "HOLEID", "HOLE_ID", "BHID", "DHID", "FROM", "FROM_DEPTH", "DEPTH_FROM",
            "TO", "TO_DEPTH", "DEPTH_TO", "SEAM", "SEAM_NAME", "HORIZON", "UNIT",
            "LITHOLOGY", "LITH", "ROCK_TYPE", "LITH_CODE", "SAMPLE", "SAMPLE_ID",
            "SAMPLEID", "RECOVERY", "CORE_RECOVERY", "LENGTH", "THICKNESS", "INTERVAL",
            "EASTING", "NORTHING", "ELEVATION", "RL", "X", "Y", "Z", "TOP", "BOTTOM",
            "ROW", "ROW_NUMBER", "ID", "NOTES", "COMMENT", "COMMENTS",
        }

        quality_cols: List[str] = []
        from .tabular_parser import ColumnType
        for col in result.columns:
            col_upper = col.name.strip().upper()
            if col_upper in skip_exact:
                continue
            if any(keyword == col_upper or (len(keyword) >= 3 and keyword in col_upper) for keyword in quality_keywords):
                if col.inferred_type in (ColumnType.FLOAT, ColumnType.INTEGER):
                    quality_cols.append(col.name)
                continue
            # Also accept any arbitrary numeric assay column (no artificial 0..100 ceiling)
            if col.inferred_type == ColumnType.FLOAT:
                quality_cols.append(col.name)
            elif col.inferred_type == ColumnType.INTEGER and col_upper in {"P", "S", "F", "CL"}:
                quality_cols.append(col.name)

        return quality_cols
    
    def _parse_collar_row(
        self, 
        values: Dict[str, str],
        mappings: Dict[str, str],
        row_number: int
    ) -> Optional[CollarRecord]:
        """Parse a single collar row."""
        hole_id = values.get(mappings.get("HoleID", "HoleID"), "").strip()
        if not hole_id:
            return None
        
        from .spatial_validation import validate_coord_finite_bounded

        easting = validate_coord_finite_bounded(
            values.get(mappings.get("Easting", "Easting"), 0),
            label=f"Row {row_number} ({hole_id}) easting",
        )
        northing = validate_coord_finite_bounded(
            values.get(mappings.get("Northing", "Northing"), 0),
            label=f"Row {row_number} ({hole_id}) northing",
        )
        elevation = validate_coord_finite_bounded(
            values.get(mappings.get("Elevation", "Elevation"), 0),
            label=f"Row {row_number} ({hole_id}) elevation",
        )
        
        total_depth = None
        depth_str = values.get(mappings.get("TotalDepth", "TotalDepth"), "")
        if depth_str is not None and str(depth_str).strip() != "":
            from .spatial_validation import validate_finite_positive
            total_depth = validate_finite_positive(
                depth_str,
                label=f"Row {row_number} ({hole_id}) total_depth",
            )
        
        azimuth = 0.0
        az_str = values.get(mappings.get("Azimuth", "Azimuth"), "")
        if az_str is not None and str(az_str).strip() != "":
            az_val = float(az_str)
            if not math.isfinite(az_val):
                raise ValueError(f"Row {row_number} ({hole_id}): azimuth must be finite")
            azimuth = az_val % 360.0
        
        dip = -90.0
        dip_str = values.get(mappings.get("Dip", "Dip"), "")
        if dip_str is not None and str(dip_str).strip() != "":
            dip_val = float(dip_str)
            if not math.isfinite(dip_val) or not (-90.0 <= dip_val <= 90.0):
                raise ValueError(f"Row {row_number} ({hole_id}): dip must be finite and in [-90, 90]")
            dip = dip_val
        
        return CollarRecord(
            hole_id=hole_id,
            easting=easting,
            northing=northing,
            elevation=elevation,
            total_depth=total_depth,
            azimuth=azimuth,
            dip=dip,
            row_number=row_number
        )
    
    def _parse_survey_row(
        self,
        values: Dict[str, str],
        mappings: Dict[str, str],
        row_number: int
    ) -> Optional[SurveyRecord]:
        """Parse a single survey row."""
        hole_id = values.get(mappings.get("HoleID", "HoleID"), "").strip()
        if not hole_id:
            return None
        
        depth = float(values.get(mappings.get("Depth", "Depth"), 0))
        azimuth = float(values.get(mappings.get("Azimuth", "Azimuth"), 0))
        dip = float(values.get(mappings.get("Dip", "Dip"), -90))
        if not (math.isfinite(depth) and math.isfinite(azimuth) and math.isfinite(dip)):
            raise ValueError(f"Row {row_number} ({hole_id}): survey values must be finite")
        if depth < 0.0:
            raise ValueError(f"Row {row_number} ({hole_id}): survey depth must be >= 0")
        if not (-90.0 <= dip <= 90.0):
            raise ValueError(f"Row {row_number} ({hole_id}): survey dip must be in [-90, 90]")
        azimuth = azimuth % 360.0
        
        return SurveyRecord(
            hole_id=hole_id,
            depth=depth,
            azimuth=azimuth,
            dip=dip,
            row_number=row_number
        )
    
    def _parse_assay_row(
        self,
        values: Dict[str, str],
        mappings: Dict[str, str],
        quality_columns: List[str],
        row_number: int
    ) -> Optional[IntervalRecord]:
        """Parse a single assay row."""
        hole_id = values.get(mappings.get("HoleID", "HoleID"), "").strip()
        if not hole_id:
            return None
        
        from_depth = float(values.get(mappings.get("From", "From"), 0))
        to_depth = float(values.get(mappings.get("To", "To"), 0))
        if not (math.isfinite(from_depth) and math.isfinite(to_depth)):
            raise ValueError(f"Row {row_number} ({hole_id}): assay from/to depths must be finite")
        if from_depth < 0.0 or to_depth < from_depth:
            raise ValueError(f"Row {row_number} ({hole_id}): invalid assay interval {from_depth}-{to_depth}")
        
        seam_name = values.get(mappings.get("Seam", "Seam"), "").strip() or None
        lithology = values.get(mappings.get("Lithology", "Lithology"), "").strip() or None
        
        # Extract quality values (reject non-finite NaN/Inf strings — M-7)
        quality_values = {}
        for col in quality_columns:
            val_str = values.get(col, "")
            if val_str is not None and str(val_str).strip() != "":
                try:
                    fv = float(val_str)
                except ValueError:
                    continue
                if not math.isfinite(fv):
                    raise ValueError(f"Row {row_number} ({hole_id}): quality column '{col}' must be finite (got '{val_str}')")
                quality_values[col] = fv
        
        return IntervalRecord(
            hole_id=hole_id,
            from_depth=from_depth,
            to_depth=to_depth,
            seam_name=seam_name,
            lithology_code=lithology,
            quality_values=quality_values,
            row_number=row_number
        )
    
    # =========================================================================
    # VALIDATION METHODS
    # =========================================================================
    
    def validate_records(
        self,
        collars: List[CollarRecord],
        surveys: List[SurveyRecord],
        intervals: List[IntervalRecord]
    ) -> List[ImportValidationError]:
        """
        Validate relationships between collar, survey, and interval data.
        """
        errors = []
        
        # Build lookup of collar IDs
        collar_ids = {c.hole_id for c in collars}
        collar_depths = {c.hole_id: c.total_depth for c in collars}
        
        # Validate surveys reference existing collars
        for survey in surveys:
            if survey.hole_id not in collar_ids:
                errors.append(ImportValidationError(
                    hole_id=survey.hole_id,
                    field="HoleID",
                    message=f"Survey references unknown hole ID",
                    row_number=survey.row_number,
                    severity="error"
                ))
            else:
                # Check survey depth doesn't exceed total depth
                total = collar_depths.get(survey.hole_id)
                if total and survey.depth > total:
                    errors.append(ImportValidationError(
                        hole_id=survey.hole_id,
                        field="Depth",
                        message=f"Survey depth {survey.depth}m exceeds total depth {total}m",
                        row_number=survey.row_number,
                        severity="warning"
                    ))
        
        # Validate intervals reference existing collars
        for interval in intervals:
            if interval.hole_id not in collar_ids:
                errors.append(ImportValidationError(
                    hole_id=interval.hole_id,
                    field="HoleID",
                    message=f"Interval references unknown hole ID",
                    row_number=interval.row_number,
                    severity="error"
                ))
            else:
                # Check interval doesn't exceed total depth
                total = collar_depths.get(interval.hole_id)
                if total and interval.to_depth > total:
                    errors.append(ImportValidationError(
                        hole_id=interval.hole_id,
                        field="To",
                        message=f"Interval to-depth {interval.to_depth}m exceeds total depth {total}m",
                        row_number=interval.row_number,
                        severity="warning"
                    ))
                
                # Check from < to
                if interval.from_depth >= interval.to_depth:
                    errors.append(ImportValidationError(
                        hole_id=interval.hole_id,
                        field="From/To",
                        message=f"From depth {interval.from_depth}m >= To depth {interval.to_depth}m",
                        row_number=interval.row_number,
                        severity="error"
                    ))
        
        return errors

    def validate_surveys(
        self,
        collar: CollarRecord,
        surveys: List[SurveyRecord]
    ) -> List[ImportValidationError]:
        """Backward-compatible wrapper for survey validation."""
        return self.validate_records([collar], surveys, [])

    def validate_intervals(
        self,
        collar: CollarRecord,
        intervals: List[IntervalRecord]
    ) -> List[ImportValidationError]:
        """Backward-compatible wrapper for interval depth validation."""
        return self.validate_records([collar], [], intervals)

    def validate_interval_order(
        self,
        intervals: List[IntervalRecord]
    ) -> List[ImportValidationError]:
        """Validate interval ordering independently from collar checks."""
        errors: List[ImportValidationError] = []
        for interval in intervals:
            if interval.from_depth >= interval.to_depth:
                errors.append(ImportValidationError(
                    hole_id=interval.hole_id,
                    field="From/To",
                    message=f"From depth {interval.from_depth}m >= To depth {interval.to_depth}m",
                    row_number=interval.row_number,
                    severity="error"
                ))
        return errors
    
    # =========================================================================
    # 3D TRACE CALCULATION
    # =========================================================================
    
    def calculate_3d_trace(
        self,
        collar: CollarRecord,
        surveys: List[SurveyRecord],
        interval_meters: float = 5.0,
        include_depth: bool = False,
        max_depth: Optional[float] = None
    ) -> List[Tuple[float, float, float, float]]:
        """
        Calculate 3D trace points for a borehole.
        
        Uses minimum curvature method for deviation calculations.
        
        Args:
            collar: Collar record with starting location
            surveys: Survey records sorted by depth
            interval_meters: Spacing between calculated points
            
        Returns:
            List of (depth, easting, northing, elevation) tuples
        """
        trace_points = []
        
        # Start at collar
        current_e = collar.easting
        current_n = collar.northing
        current_z = collar.elevation
        current_depth = 0.0
        
        trace_points.append((0.0, current_e, current_n, current_z))
        
        # Sort surveys by depth
        sorted_surveys = sorted(surveys, key=lambda s: s.depth)
        
        # Add collar as first "survey" if not present
        if not sorted_surveys or sorted_surveys[0].depth > 0:
            sorted_surveys.insert(0, SurveyRecord(
                hole_id=collar.hole_id,
                depth=0.0,
                azimuth=collar.azimuth,
                dip=collar.dip
            ))

        # Extend trace smoothly to collar.total_depth (or max_depth) along last known orientation (Re-Audit #33)
        ext_depth = float(collar.total_depth or 0.0)
        if max_depth is not None:
            ext_depth = max(ext_depth, float(max_depth))
        if ext_depth > sorted_surveys[-1].depth + 1e-6:
            last_s = sorted_surveys[-1]
            sorted_surveys.append(SurveyRecord(
                hole_id=collar.hole_id,
                depth=ext_depth,
                azimuth=last_s.azimuth,
                dip=last_s.dip,
            ))
        
        # Calculate trace between survey points
        for i in range(len(sorted_surveys) - 1):
            s1 = sorted_surveys[i]
            s2 = sorted_surveys[i + 1]
            
            # Minimum curvature calculation
            dMD = s2.depth - s1.depth  # Measured depth difference
            
            if dMD <= 0:
                continue
            
            # Convert angles to radians
            I1 = math.radians(90 + s1.dip)  # Inclination from vertical
            I2 = math.radians(90 + s2.dip)
            A1 = math.radians(s1.azimuth)
            A2 = math.radians(s2.azimuth)
            
            # Dogleg angle
            cos_DL = math.cos(I2 - I1) - math.sin(I1) * math.sin(I2) * (1 - math.cos(A2 - A1))
            cos_DL = max(-1, min(1, cos_DL))  # Clamp to valid range
            DL = math.acos(cos_DL)
            
            # Ratio factor
            if DL > 0.0001:
                RF = 2 / DL * math.tan(DL / 2)
            else:
                RF = 1.0
            
            # Displacements
            dN = (dMD / 2) * (math.sin(I1) * math.cos(A1) + math.sin(I2) * math.cos(A2)) * RF
            dE = (dMD / 2) * (math.sin(I1) * math.sin(A1) + math.sin(I2) * math.sin(A2)) * RF
            dZ = (dMD / 2) * (math.cos(I1) + math.cos(I2)) * RF
            
            # Update position
            current_e += dE
            current_n += dN
            current_z -= dZ  # Subtract because depth increases downward
            current_depth = s2.depth
            
            trace_points.append((current_depth, current_e, current_n, current_z))

        if include_depth:
            return trace_points

        # Backward-compatible shape: (easting, northing, elevation)
        return [(e, n, z) for _, e, n, z in trace_points]
    
    # =========================================================================
    # IMPORT METHODS
    # =========================================================================
    
    def import_boreholes(
        self,
        site_id: str,
        collar_content: bytes,
        collar_filename: str,
        survey_content: Optional[bytes] = None,
        survey_filename: Optional[str] = None,
        assay_content: Optional[bytes] = None,
        assay_filename: Optional[str] = None,
        collar_mappings: Optional[Dict[str, str]] = None,
        survey_mappings: Optional[Dict[str, str]] = None,
        assay_mappings: Optional[Dict[str, str]] = None,
        quality_columns: Optional[List[str]] = None,
        source_format: str = "CSV"
    ) -> BoreholeImportResult:
        """
        Import borehole data from files.
        
        Args:
            site_id: Target site ID
            collar_content: Collar file content
            collar_filename: Collar filename
            survey_content: Optional survey file content
            assay_content: Optional assay file content
            *_mappings: Optional column mappings
            quality_columns: List of quality column names
            source_format: Source format identifier
            
        Returns:
            BoreholeImportResult with counts and errors
        """
        result = BoreholeImportResult(success=False)
        
        # Parse collars
        collars, collar_errors = self.parse_collar_file(
            collar_content, collar_filename, collar_mappings, return_errors=True
        )
        result.errors.extend([e for e in collar_errors if e.severity == "error"])
        result.warnings.extend([e for e in collar_errors if e.severity == "warning"])
        
        if not collars:
            result.errors.append(ImportValidationError(
                hole_id="",
                field="",
                message="No valid collar records found"
            ))
            return result
        
        # Parse surveys
        surveys: List[SurveyRecord] = []
        if survey_content:
            surveys, survey_errors = self.parse_survey_file(
                survey_content, survey_filename or "survey.csv", survey_mappings, return_errors=True
            )
            result.errors.extend([e for e in survey_errors if e.severity == "error"])
            result.warnings.extend([e for e in survey_errors if e.severity == "warning"])
        
        # Parse intervals/assays
        intervals: List[IntervalRecord] = []
        if assay_content:
            intervals, interval_errors = self.parse_assay_file(
                assay_content, assay_filename or "assay.csv", 
                assay_mappings, quality_columns, return_errors=True
            )
            result.errors.extend([e for e in interval_errors if e.severity == "error"])
            result.warnings.extend([e for e in interval_errors if e.severity == "warning"])
        
        # Validate relationships
        validation_errors = self.validate_records(collars, surveys, intervals)
        result.errors.extend([e for e in validation_errors if e.severity == "error"])
        result.warnings.extend([e for e in validation_errors if e.severity == "warning"])
        
        # Check for blocking errors
        if any(e.severity == "error" for e in result.errors):
            return result
        
        # Create database records
        try:
            collar_map = self._create_collar_records(
                site_id, collars, source_format, collar_filename
            )
            result.collars_imported = len(collar_map)
            result.collar_ids = list(collar_map.values())
            
            # Create surveys
            if surveys:
                self._create_survey_records(collar_map, surveys)
                result.surveys_imported = len(surveys)
            
            # Calculate 3D traces
            surveys_by_hole = {}
            for s in surveys:
                if s.hole_id not in surveys_by_hole:
                    surveys_by_hole[s.hole_id] = []
                surveys_by_hole[s.hole_id].append(s)
            
            for collar in collars:
                hole_surveys = surveys_by_hole.get(collar.hole_id, [])
                trace_points = self.calculate_3d_trace(collar, hole_surveys, include_depth=True)
                self._create_trace_records(collar_map[collar.hole_id], trace_points)
                result.traces_calculated += len(trace_points)
            
            # Create intervals and assays
            if intervals:
                interval_ids = self._create_interval_records(collar_map, intervals)
                result.intervals_imported = len(intervals)
                result.assays_imported = sum(
                    len(i.quality_values) for i in intervals
                )
            
            self.db.commit()
            result.success = True
            
        except Exception:
            self.db.rollback()
            result.errors.append(ImportValidationError(
                hole_id="",
                field="",
                message="Database error while persisting borehole import"
            ))
        
        return result
    
    def _create_collar_records(
        self,
        site_id: str,
        collars: List[CollarRecord],
        source_format: str,
        source_file: str
    ) -> Dict[str, str]:
        """Create collar records and return hole_id -> collar_id map."""
        collar_map = {}
        
        for record in collars:
            collar = BoreholeCollar(
                site_id=site_id,
                hole_id=record.hole_id,
                easting=record.easting,
                northing=record.northing,
                elevation=record.elevation,
                total_depth=record.total_depth,
                azimuth=record.azimuth,
                dip=record.dip,
                hole_type=record.hole_type,
                source_format=source_format,
                source_file=source_file
            )
            self.db.add(collar)
            collar_map[record.hole_id] = collar.collar_id
        
        self.db.flush()  # Get IDs without committing
        return collar_map
    
    def _create_survey_records(
        self,
        collar_map: Dict[str, str],
        surveys: List[SurveyRecord]
    ):
        """Create survey records."""
        for record in surveys:
            if record.hole_id not in collar_map:
                continue
            
            survey = BoreholeSurvey(
                collar_id=collar_map[record.hole_id],
                depth=record.depth,
                azimuth=record.azimuth,
                dip=record.dip
            )
            self.db.add(survey)
    
    def _create_trace_records(
        self,
        collar_id: str,
        trace_points: List[Tuple[float, float, float, float]]
    ):
        """Create 3D trace records."""
        for i, (depth, e, n, z) in enumerate(trace_points):
            trace = Borehole3DTrace(
                collar_id=collar_id,
                sequence=i,
                depth=depth,
                easting=e,
                northing=n,
                elevation=z
            )
            self.db.add(trace)
    
    def _create_interval_records(
        self,
        collar_map: Dict[str, str],
        intervals: List[IntervalRecord]
    ) -> Dict[str, str]:
        """Create interval and assay records."""
        interval_map = {}
        
        for record in intervals:
            if record.hole_id not in collar_map:
                continue
            
            interval = BoreholeInterval(
                collar_id=collar_map[record.hole_id],
                from_depth=record.from_depth,
                to_depth=record.to_depth,
                seam_name=record.seam_name,
                lithology_code=record.lithology_code,
                quality_vector=record.quality_values
            )
            self.db.add(interval)
            self.db.flush()
            
            # Create individual assay records
            for field_name, value in record.quality_values.items():
                assay = BoreholeAssay(
                    interval_id=interval.interval_id,
                    quality_field_name=field_name,
                    value=value
                )
                self.db.add(assay)
            
            interval_map[f"{record.hole_id}_{record.from_depth}_{record.to_depth}"] = interval.interval_id
        
        return interval_map

    @staticmethod
    def _bulk_insert_chunks(db: Session, model_cls, mappings: List[Dict[str, Any]], chunk_size: int = 5000):
        """Insert ORM row mappings in bounded chunks (safe for SQLite/Postgres)."""
        for idx in range(0, len(mappings), chunk_size):
            db.bulk_insert_mappings(model_cls, mappings[idx : idx + chunk_size])

    @staticmethod
    def _merge_lithology_and_assays(
        lithology_intervals: List[IntervalRecord],
        assay_intervals: List[IntervalRecord],
    ) -> List[IntervalRecord]:
        """
        Merge separate lithology/seam intervals with assay quality intervals by hole_id & depth.
        Exact (from, to) matches merge quality/seam metadata directly; partial overlaps
        attach lithology/seam tags onto assay intervals without dropping records.
        """
        if not lithology_intervals:
            return assay_intervals
        if not assay_intervals:
            return lithology_intervals

        exact_assays: Dict[Tuple[str, float, float], IntervalRecord] = {}
        assays_by_hole: Dict[str, List[IntervalRecord]] = {}
        for a in assay_intervals:
            key = (a.hole_id, round(a.from_depth, 4), round(a.to_depth, 4))
            exact_assays[key] = a
            assays_by_hole.setdefault(a.hole_id, []).append(a)

        merged: List[IntervalRecord] = []
        used_assay_keys = set()

        for lith in lithology_intervals:
            key = (lith.hole_id, round(lith.from_depth, 4), round(lith.to_depth, 4))
            if key in exact_assays:
                match = exact_assays[key]
                used_assay_keys.add(key)
                combined_q = dict(lith.quality_values)
                combined_q.update(match.quality_values)
                merged.append(
                    IntervalRecord(
                        hole_id=lith.hole_id,
                        from_depth=lith.from_depth,
                        to_depth=lith.to_depth,
                        seam_name=lith.seam_name or match.seam_name,
                        lithology_code=lith.lithology_code or match.lithology_code,
                        quality_values=combined_q,
                        row_number=lith.row_number,
                    )
                )
            else:
                # Check if assay intervals sub-divide this lithology interval
                sub_matches = [
                    a
                    for a in assays_by_hole.get(lith.hole_id, [])
                    if a.from_depth >= lith.from_depth - 1e-4 and a.to_depth <= lith.to_depth + 1e-4
                ]
                if sub_matches:
                    for sm in sub_matches:
                        skey = (sm.hole_id, round(sm.from_depth, 4), round(sm.to_depth, 4))
                        used_assay_keys.add(skey)
                        merged.append(
                            IntervalRecord(
                                hole_id=sm.hole_id,
                                from_depth=sm.from_depth,
                                to_depth=sm.to_depth,
                                seam_name=sm.seam_name or lith.seam_name,
                                lithology_code=sm.lithology_code or lith.lithology_code,
                                quality_values=dict(sm.quality_values),
                                row_number=sm.row_number,
                            )
                        )
                else:
                    merged.append(lith)

        for a in assay_intervals:
            key = (a.hole_id, round(a.from_depth, 4), round(a.to_depth, 4))
            if key not in used_assay_keys:
                merged.append(a)

        return merged

    def check_qaqc(
        self,
        collars: List[CollarRecord],
        surveys: List[SurveyRecord],
        intervals: List[IntervalRecord],
        dtm_surface_id: Optional[str] = None,
        site_id: Optional[str] = None,
    ) -> List[ImportValidationError]:
        """Comprehensive QA/QC validation including duplicates, overlaps, and optional DTM check."""
        issues = self.validate_records(collars, surveys, intervals)

        # Finite / range checks on collars, surveys & intervals (G-15, SEC-8-02)
        for c in collars:
            for fname, val in (
                ("Easting", c.easting),
                ("Northing", c.northing),
                ("Elevation", c.elevation),
                ("TotalDepth", c.total_depth),
            ):
                if fname == "TotalDepth" and val is None:
                    continue
                if val is None or not math.isfinite(float(val)):
                    issues.append(ImportValidationError(
                        hole_id=c.hole_id, field=fname,
                        message=f"Non-finite {fname} value '{val}'",
                        row_number=c.row_number, severity="error",
                    ))
            if c.total_depth is not None and math.isfinite(float(c.total_depth)) and float(c.total_depth) <= 0:
                issues.append(ImportValidationError(
                    hole_id=c.hole_id, field="TotalDepth",
                    message=f"TotalDepth must be positive, got {c.total_depth}",
                    row_number=c.row_number, severity="error",
                ))

        for s in surveys:
            for fname, val in (("Depth", s.depth), ("Azimuth", s.azimuth), ("Dip", s.dip)):
                if val is None or not math.isfinite(float(val)):
                    issues.append(ImportValidationError(
                        hole_id=s.hole_id, field=fname,
                        message=f"Non-finite survey {fname} value '{val}'",
                        row_number=s.row_number, severity="error",
                    ))
            if math.isfinite(float(s.depth)) and float(s.depth) < 0:
                issues.append(ImportValidationError(
                    hole_id=s.hole_id, field="Depth",
                    message=f"Survey depth cannot be negative ({s.depth})",
                    row_number=s.row_number, severity="error",
                ))
            if math.isfinite(float(s.dip)) and not (-90.0 <= float(s.dip) <= 90.0):
                issues.append(ImportValidationError(
                    hole_id=s.hole_id, field="Dip",
                    message=f"Survey dip must be in [-90, 90], got {s.dip}",
                    row_number=s.row_number, severity="error",
                ))
            if math.isfinite(float(s.azimuth)) and not (0.0 <= float(s.azimuth) <= 360.0):
                issues.append(ImportValidationError(
                    hole_id=s.hole_id, field="Azimuth",
                    message=f"Survey azimuth must be in [0, 360], got {s.azimuth}",
                    row_number=s.row_number, severity="error",
                ))

        for iv in intervals:
            if not (math.isfinite(float(iv.from_depth)) and math.isfinite(float(iv.to_depth))):
                issues.append(ImportValidationError(
                    hole_id=iv.hole_id, field="From/To",
                    message=f"Non-finite interval depth ({iv.from_depth}-{iv.to_depth})",
                    row_number=iv.row_number, severity="error",
                ))
            elif float(iv.from_depth) < 0 or float(iv.to_depth) <= float(iv.from_depth):
                issues.append(ImportValidationError(
                    hole_id=iv.hole_id, field="From/To",
                    message=f"Invalid interval range ({iv.from_depth}-{iv.to_depth})",
                    row_number=iv.row_number, severity="error",
                ))
            for qk, qv in (iv.quality_values or {}).items():
                try:
                    fv = float(qv)
                except (TypeError, ValueError):
                    fv = float("nan")
                if not math.isfinite(fv):
                    issues.append(ImportValidationError(
                        hole_id=iv.hole_id, field=qk,
                        message=f"Non-finite assay value '{qv}' for '{qk}'",
                        row_number=iv.row_number, severity="error",
                    ))

        # Duplicate hole IDs (blocking error in strict import validation)
        seen_holes: Dict[str, int] = {}
        for c in collars:
            if c.hole_id in seen_holes:
                issues.append(
                    ImportValidationError(
                        hole_id=c.hole_id,
                        field="HoleID",
                        message=f"Duplicate collar HoleID '{c.hole_id}' (first at row {seen_holes[c.hole_id]})",
                        row_number=c.row_number,
                        severity="error",
                    )
                )
            else:
                seen_holes[c.hole_id] = c.row_number

        # Overlapping intervals per hole
        by_hole: Dict[str, List[IntervalRecord]] = {}
        for iv in intervals:
            by_hole.setdefault(iv.hole_id, []).append(iv)
        for hid, ivs in by_hole.items():
            ivs_sorted = sorted(ivs, key=lambda x: (x.from_depth, x.to_depth))
            for idx in range(1, len(ivs_sorted)):
                prev = ivs_sorted[idx - 1]
                curr = ivs_sorted[idx]
                if curr.from_depth < prev.to_depth - 1e-4:
                    issues.append(
                        ImportValidationError(
                            hole_id=hid,
                            field="From/To",
                            message=(
                                f"Overlapping intervals {prev.from_depth}-{prev.to_depth}m "
                                f"and {curr.from_depth}-{curr.to_depth}m"
                            ),
                            row_number=curr.row_number,
                            severity="warning",
                        )
                    )

        # Optional Collar RL vs Topography DTM discrepancy check (reject missing/foreign DTM)
        if dtm_surface_id:
            from .surface_service import get_surface_service
            from ..domain.models_surface import Surface as _Surf

            surf_row = self.db.query(_Surf).filter(_Surf.surface_id == dtm_surface_id).first()
            if surf_row is None:
                raise ValueError(f"DTM surface '{dtm_surface_id}' not found")
            if site_id and str(surf_row.site_id) != str(site_id):
                raise ValueError(f"DTM surface '{dtm_surface_id}' does not belong to site '{site_id}'")
            surf_svc = get_surface_service(self.db)
            tin = surf_svc.load_surface(dtm_surface_id)
            if tin:
                for c in collars:
                    z_dtm = surf_svc.query_elevation(tin, c.easting, c.northing)
                    if z_dtm is not None and abs(c.elevation - z_dtm) > 5.0:
                        issues.append(
                            ImportValidationError(
                                hole_id=c.hole_id,
                                field="Elevation",
                                message=f"Collar RL {c.elevation:.2f}m differs from DTM {z_dtm:.2f}m by >5m",
                                row_number=c.row_number,
                                severity="warning",
                            )
                        )
        return issues

    def import_boreholes_bulk(
        self,
        site_id: str,
        collar_content: bytes,
        collar_filename: str = "collar.csv",
        survey_content: Optional[bytes] = None,
        survey_filename: Optional[str] = None,
        lithology_content: Optional[bytes] = None,
        lithology_filename: Optional[str] = None,
        assay_content: Optional[bytes] = None,
        assay_filename: Optional[str] = None,
        collar_mappings: Optional[Dict[str, str]] = None,
        survey_mappings: Optional[Dict[str, str]] = None,
        lithology_mappings: Optional[Dict[str, str]] = None,
        assay_mappings: Optional[Dict[str, str]] = None,
        quality_columns: Optional[List[str]] = None,
        source_format: str = "CSV",
        dtm_surface_id: Optional[str] = None,
        persist_assay_rows: bool = True,
    ) -> BoreholeImportResult:
        """
        High-scale 4-table borehole importer (Collar + Survey + Lithology + Assay).
        Uses chunked SQLAlchemy `bulk_insert_mappings` so 2,500+ boreholes / 30,000+ intervals
        import cleanly in a few seconds with full QA/QC validation and minimum-curvature traces.
        """
        result = BoreholeImportResult(success=False)

        collars, collar_errors = self.parse_collar_file(
            collar_content, collar_filename, collar_mappings, return_errors=True
        )
        result.errors.extend([e for e in collar_errors if e.severity == "error"])
        result.warnings.extend([e for e in collar_errors if e.severity == "warning"])
        if not collars:
            result.errors.append(
                ImportValidationError(hole_id="", field="", message="No valid collar records found")
            )
            return result

        surveys: List[SurveyRecord] = []
        if survey_content:
            surveys, survey_errors = self.parse_survey_file(
                survey_content, survey_filename or "survey.csv", survey_mappings, return_errors=True
            )
            result.errors.extend([e for e in survey_errors if e.severity == "error"])
            result.warnings.extend([e for e in survey_errors if e.severity == "warning"])

        lith_intervals: List[IntervalRecord] = []
        if lithology_content:
            lith_intervals, lith_errors = self.parse_assay_file(
                lithology_content,
                lithology_filename or "lithology.csv",
                lithology_mappings,
                quality_columns,
                return_errors=True,
            )
            result.errors.extend([e for e in lith_errors if e.severity == "error"])
            result.warnings.extend([e for e in lith_errors if e.severity == "warning"])

        assay_intervals: List[IntervalRecord] = []
        if assay_content:
            assay_intervals, assay_errors = self.parse_assay_file(
                assay_content,
                assay_filename or "assay.csv",
                assay_mappings,
                quality_columns,
                return_errors=True,
            )
            result.errors.extend([e for e in assay_errors if e.severity == "error"])
            result.warnings.extend([e for e in assay_errors if e.severity == "warning"])

        intervals = self._merge_lithology_and_assays(lith_intervals, assay_intervals)

        qaqc_issues = self.check_qaqc(collars, surveys, intervals, dtm_surface_id=dtm_surface_id, site_id=site_id)
        result.errors.extend([e for e in qaqc_issues if e.severity == "error"])
        result.warnings.extend([e for e in qaqc_issues if e.severity == "warning"])

        if any(e.severity == "error" for e in result.errors):
            return result

        try:
            now = datetime.utcnow()
            collar_map: Dict[str, str] = {}
            collar_rows: List[Dict[str, Any]] = []
            for rec in collars:
                if rec.hole_id in collar_map:
                    continue
                cid = str(uuid.uuid4())
                collar_map[rec.hole_id] = cid
                collar_rows.append(
                    {
                        "collar_id": cid,
                        "site_id": site_id,
                        "hole_id": rec.hole_id,
                        "easting": rec.easting,
                        "northing": rec.northing,
                        "elevation": rec.elevation,
                        "total_depth": rec.total_depth,
                        "azimuth": rec.azimuth,
                        "dip": rec.dip,
                        "hole_type": rec.hole_type,
                        "status": "Active",
                        "source_format": source_format,
                        "source_file": collar_filename,
                        "import_date": now,
                        "created_at": now,
                    }
                )
            self._bulk_insert_chunks(self.db, BoreholeCollar, collar_rows)
            result.collars_imported = len(collar_rows)
            result.collar_ids = list(collar_map.values())

            surveys_by_hole: Dict[str, List[SurveyRecord]] = {}
            survey_rows: List[Dict[str, Any]] = []
            for s in surveys:
                cid = collar_map.get(s.hole_id)
                if not cid:
                    continue
                surveys_by_hole.setdefault(s.hole_id, []).append(s)
                survey_rows.append(
                    {
                        "survey_id": str(uuid.uuid4()),
                        "collar_id": cid,
                        "depth": s.depth,
                        "azimuth": s.azimuth,
                        "dip": s.dip,
                        "is_reliable": True,
                        "created_at": now,
                    }
                )
            if survey_rows:
                self._bulk_insert_chunks(self.db, BoreholeSurvey, survey_rows)
                result.surveys_imported = len(survey_rows)

            trace_rows: List[Dict[str, Any]] = []
            trace_by_hole: Dict[str, List[Tuple[float, float, float, float]]] = {}
            max_int_depth_by_hole: Dict[str, float] = {}
            for rec_i in intervals:
                prev_md = max_int_depth_by_hole.get(rec_i.hole_id, 0.0)
                if rec_i.to_depth is not None and float(rec_i.to_depth) > prev_md:
                    max_int_depth_by_hole[rec_i.hole_id] = float(rec_i.to_depth)

            for rec in collars:
                cid = collar_map.get(rec.hole_id)
                if not cid:
                    continue
                hole_surveys = sorted(surveys_by_hole.get(rec.hole_id, []), key=lambda s: float(s.depth))
                hole_max_d = max(float(rec.total_depth or 0.0), max_int_depth_by_hole.get(rec.hole_id, 0.0))
                trace_pts = self.calculate_3d_trace(rec, hole_surveys, include_depth=True, max_depth=hole_max_d)
                trace_by_hole[rec.hole_id] = trace_pts
                for seq, (depth, e, n, z) in enumerate(trace_pts):
                    trace_rows.append(
                        {
                            "trace_id": str(uuid.uuid4()),
                            "collar_id": cid,
                            "sequence": seq,
                            "depth": depth,
                            "easting": e,
                            "northing": n,
                            "elevation": z,
                        }
                    )
            if trace_rows:
                self._bulk_insert_chunks(self.db, Borehole3DTrace, trace_rows)
                result.traces_calculated = len(trace_rows)

            def _interp_trace(hid: str, mid_d: float) -> Tuple[Optional[float], Optional[float], Optional[float]]:
                pts = trace_by_hole.get(hid) or []
                if not pts:
                    return (None, None, None)
                if mid_d <= pts[0][0]:
                    return (pts[0][1], pts[0][2], pts[0][3])
                for i in range(1, len(pts)):
                    d0, e0, n0, z0 = pts[i - 1]
                    d1, e1, n1, z1 = pts[i]
                    if mid_d <= d1:
                        t = (mid_d - d0) / max(1e-9, d1 - d0)
                        return (e0 + t * (e1 - e0), n0 + t * (n1 - n0), z0 + t * (z1 - z0))
                # Extrapolate linearly along final segment direction instead of collapsing to collar/last point (Re-Audit #33)
                if len(pts) >= 2:
                    d0, e0, n0, z0 = pts[-2]
                    d1, e1, n1, z1 = pts[-1]
                    dd = max(1e-9, d1 - d0)
                    extra = mid_d - d1
                    return (
                        e1 + (e1 - e0) / dd * extra,
                        n1 + (n1 - n0) / dd * extra,
                        z1 + (z1 - z0) / dd * extra,
                    )
                return (pts[-1][1], pts[-1][2], pts[-1][3] - (mid_d - pts[-1][0]))

            interval_rows: List[Dict[str, Any]] = []
            assay_rows: List[Dict[str, Any]] = []
            for rec in intervals:
                cid = collar_map.get(rec.hole_id)
                if not cid:
                    continue
                iid = str(uuid.uuid4())
                mid_d = 0.5 * (float(rec.from_depth) + float(rec.to_depth))
                ce, cn, cz = _interp_trace(rec.hole_id, mid_d)
                interval_rows.append(
                    {
                        "interval_id": iid,
                        "collar_id": cid,
                        "from_depth": rec.from_depth,
                        "to_depth": rec.to_depth,
                        "seam_name": rec.seam_name,
                        "lithology_code": rec.lithology_code,
                        "quality_vector": rec.quality_values,
                        "calc_easting": ce,
                        "calc_northing": cn,
                        "calc_elevation": cz,
                        "created_at": now,
                    }
                )
                if persist_assay_rows and rec.quality_values:
                    for q_name, q_val in rec.quality_values.items():
                        assay_rows.append(
                            {
                                "assay_id": str(uuid.uuid4()),
                                "interval_id": iid,
                                "quality_field_name": q_name,
                                "value": float(q_val),
                                "created_at": now,
                            }
                        )
            if interval_rows:
                self._bulk_insert_chunks(self.db, BoreholeInterval, interval_rows)
                result.intervals_imported = len(interval_rows)
            if assay_rows:
                self._bulk_insert_chunks(self.db, BoreholeAssay, assay_rows)
                result.assays_imported = len(assay_rows)
            else:
                result.assays_imported = sum(len(iv.quality_values) for iv in intervals)

            self.db.commit()
            result.success = True
        except Exception:
            self.db.rollback()
            result.errors.append(
                ImportValidationError(hole_id="", field="", message="Database error while persisting borehole import")
            )
        return result


def get_borehole_import_service(db: Session) -> BoreholeImportService:
    """Get a borehole import service instance."""
    return BoreholeImportService(db)
