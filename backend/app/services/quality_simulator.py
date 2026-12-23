"""
Coal Quality Simulation Service

Implements Monte Carlo simulation for:
- Quality uncertainty propagation through blending
- Probability of meeting product specifications
- Quality confidence intervals
- Sensitivity analysis (which parcels drive variance)

Uses numpy for efficient sampling and statistical calculations.
"""

import numpy as np
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple, Any
from datetime import datetime
import logging

logger = logging.getLogger(__name__)


@dataclass
class QualityDistribution:
    """
    Represents uncertainty in a quality parameter.
    
    Supports normal, triangular, and uniform distributions.
    """
    field_name: str
    mean: float
    std_dev: float = 0.0  # For normal distribution
    min_val: Optional[float] = None  # For triangular/uniform
    max_val: Optional[float] = None
    distribution_type: str = "normal"  # normal, triangular, uniform
    
    def sample(self, n_samples: int = 1000, rng: np.random.Generator = None) -> np.ndarray:
        """Generate random samples from this distribution (preserving zero variance exactly)."""
        if rng is None:
            rng = np.random.default_rng()

        if self.distribution_type == "normal":
            if self.std_dev <= 0.0:
                return np.full(n_samples, float(self.mean))
            return rng.normal(self.mean, float(self.std_dev), n_samples)

        elif self.distribution_type == "triangular":
            left = self.min_val if self.min_val is not None else self.mean - 3 * self.std_dev
            right = self.max_val if self.max_val is not None else self.mean + 3 * self.std_dev
            if right <= left:
                return np.full(n_samples, float(self.mean))
            return rng.triangular(left, self.mean, right, n_samples)

        elif self.distribution_type == "uniform":
            low = self.min_val if self.min_val is not None else self.mean - self.std_dev
            high = self.max_val if self.max_val is not None else self.mean + self.std_dev
            if high <= low:
                return np.full(n_samples, float(self.mean))
            return rng.uniform(low, high, n_samples)

        else:
            # Default to constant
            return np.full(n_samples, float(self.mean))


@dataclass
class ParcelQualityModel:
    """
    Quality model for a parcel with uncertainty.
    """
    parcel_id: str
    source_reference: str
    quantity_tonnes: float
    quality_distributions: Dict[str, QualityDistribution] = field(default_factory=dict)
    
    @classmethod
    def from_parcel(cls, parcel, uncertainty_factors: Dict[str, float] = None):
        """
        Create quality model from a parcel with specified uncertainty.
        
        uncertainty_factors: Dict of field_name -> relative std dev (e.g., 0.05 for 5%)
        """
        uncertainty_factors = uncertainty_factors or {
            'CV': 0.03,
            'CV_ARB': 0.03,
            'CV_ADB': 0.03,
            'Ash': 0.08,
            'Ash_ADB': 0.08,
            'Ash_DB': 0.08,
            'Ash_ARB': 0.08,
            'Moisture': 0.10,
            'TM': 0.10,
            'IM': 0.08,
            'Sulphur': 0.05,
            'Sulphur_ADB': 0.05,
            'Volatile': 0.05,
            'VM_ADB': 0.05,
            'FC_ADB': 0.04,
        }
        
        quality = parcel.quality_vector or {}
        distributions = {}
        
        for field_name, mean_value in quality.items():
            if isinstance(mean_value, (int, float)):
                rel_std = uncertainty_factors.get(field_name, 0.05)
                distributions[field_name] = QualityDistribution(
                    field_name=field_name,
                    mean=float(mean_value),
                    std_dev=float(mean_value) * rel_std,
                    distribution_type="normal"
                )
        
        return cls(
            parcel_id=parcel.parcel_id,
            source_reference=parcel.source_reference or '',
            quantity_tonnes=parcel.quantity_tonnes or 0,
            quality_distributions=distributions
        )


@dataclass
class QualitySpec:
    """Product quality specification with min/max limits."""
    field_name: str
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    target_value: Optional[float] = None
    penalty_per_unit: float = 0.0  # $/unit deviation
    is_hard_constraint: bool = True


@dataclass
class SimulationResult:
    """Results from a Monte Carlo simulation run."""
    n_simulations: int
    quality_stats: Dict[str, Dict[str, float]]  # field -> {mean, std, p5, p50, p95, ...}
    spec_compliance: Dict[str, float]  # field -> probability of meeting spec
    overall_compliance: float  # Probability all specs met
    confidence_intervals: Dict[str, Tuple[float, float]]  # field -> (lower, upper)
    sensitivity: Dict[str, float]  # parcel_id -> contribution to variance
    simulation_time_ms: float
    random_seed: Optional[int] = None
    quantiles: Tuple[float, ...] = (5.0, 50.0, 95.0)
    unrecognized_wash_fields: List[str] = field(default_factory=list)
    field_coverage: Dict[str, float] = field(default_factory=dict)
    partial_fields: List[str] = field(default_factory=list)
    
    def to_dict(self) -> Dict:
        """Convert to serializable dictionary."""
        return {
            "n_simulations": self.n_simulations,
            "random_seed": self.random_seed,
            "quantiles": list(self.quantiles),
            "unrecognized_wash_fields": self.unrecognized_wash_fields,
            "field_coverage": self.field_coverage,
            "partial_fields": self.partial_fields,
            "quality_stats": self.quality_stats,
            "spec_compliance": self.spec_compliance,
            "overall_compliance": self.overall_compliance,
            "confidence_intervals": {
                k: {"lower": v[0], "upper": v[1]} 
                for k, v in self.confidence_intervals.items()
            },
            "sensitivity": self.sensitivity,
            "simulation_time_ms": self.simulation_time_ms
        }


class QualitySimulator:
    """
    Monte Carlo simulator for coal quality uncertainty.
    
    Propagates quality uncertainty through:
    1. Parcel quality sampling
    2. Blending calculations
    3. Wash plant yield uncertainty
    4. Product quality aggregation
    
    Outputs:
    - Probability of meeting specifications
    - Quality confidence intervals
    - Sensitivity analysis
    """
    
    def __init__(
        self,
        n_simulations: int = 1000,
        random_seed: Optional[int] = None,
        confidence_level: float = 0.90,
        quantiles: Tuple[float, ...] = (5.0, 50.0, 95.0),
    ):
        self.n_simulations = n_simulations
        self.random_seed = random_seed
        self.rng = np.random.default_rng(random_seed)
        self.confidence_level = confidence_level
        self.quantiles = tuple(float(q) for q in quantiles)

    @staticmethod
    def _field_stats(samples: np.ndarray, quantiles: Tuple[float, ...], include_minmax: bool = False) -> Dict[str, float]:
        stats = {
            'mean': float(np.mean(samples)),
            'std': float(np.std(samples)),
        }
        for q in quantiles:
            key = f"p{int(q)}" if float(q).is_integer() else f"p{q}"
            stats[key] = float(np.percentile(samples, q))
        if include_minmax:
            stats['min'] = float(np.min(samples))
            stats['max'] = float(np.max(samples))
        return stats
    
    def simulate_blend(
        self,
        parcels: List[ParcelQualityModel],
        specs: Optional[List[QualitySpec]] = None
    ) -> SimulationResult:
        """
        Run Monte Carlo simulation for blended quality.
        
        Args:
            parcels: List of parcel quality models with uncertainty
            specs: Optional quality specifications to check compliance
        
        Returns:
            SimulationResult with statistics and compliance probabilities
        """
        start_time = datetime.utcnow()
        
        if not parcels:
            return self._empty_result()
        
        # Get all quality fields
        all_fields = set()
        for parcel in parcels:
            all_fields.update(parcel.quality_distributions.keys())
        
        # Sample quality for each parcel
        parcel_samples = {}
        for parcel in parcels:
            parcel_samples[parcel.parcel_id] = {
                'quantity': parcel.quantity_tonnes,
                'quality': {}
            }
            for field in all_fields:
                if field in parcel.quality_distributions:
                    parcel_samples[parcel.parcel_id]['quality'][field] = \
                        parcel.quality_distributions[field].sample(self.n_simulations, self.rng)
        
        # Calculate blended quality using only parcels that define each field
        total_quantity = sum(p.quantity_tonnes for p in parcels)
        
        blended_quality = {}
        field_coverage: Dict[str, float] = {}
        partial_fields: List[str] = []
        for field in all_fields:
            field_total_qty = sum(
                p.quantity_tonnes
                for p in parcels
                if field in parcel_samples[p.parcel_id]['quality']
            )
            cov = (field_total_qty / total_quantity) if total_quantity > 0 else 0.0
            field_coverage[field] = round(cov, 4)
            if total_quantity > 0 and cov < 1.0 - 1e-6:
                partial_fields.append(field)
            weighted_sum = np.zeros(self.n_simulations)
            if field_total_qty > 0:
                for parcel in parcels:
                    if field in parcel_samples[parcel.parcel_id]['quality']:
                        weight = parcel.quantity_tonnes / field_total_qty
                        weighted_sum += weight * parcel_samples[parcel.parcel_id]['quality'][field]
            blended_quality[field] = weighted_sum
        
        # Calculate statistics
        quality_stats = {}
        confidence_intervals = {}
        
        alpha = (1 - self.confidence_level) / 2
        
        for field, samples in blended_quality.items():
            quality_stats[field] = self._field_stats(samples, self.quantiles, include_minmax=True)
            
            confidence_intervals[field] = (
                float(np.percentile(samples, alpha * 100)),
                float(np.percentile(samples, (1 - alpha) * 100))
            )
        
        # Check spec compliance (missing fields fail compliance — never silently skipped)
        spec_compliance = {}
        compliance_mask = np.ones(self.n_simulations, dtype=bool)
        
        if specs:
            for spec in specs:
                if (
                    spec.field_name not in blended_quality
                    or field_coverage.get(spec.field_name, 0.0) < 1.0 - 1e-6
                ):
                    spec_compliance[spec.field_name] = 0.0
                    if spec.is_hard_constraint:
                        compliance_mask[:] = False
                    continue
                    
                samples = blended_quality[spec.field_name]
                field_compliant = np.ones(self.n_simulations, dtype=bool)
                
                if spec.min_value is not None:
                    field_compliant &= (samples >= spec.min_value)
                if spec.max_value is not None:
                    field_compliant &= (samples <= spec.max_value)
                
                spec_compliance[spec.field_name] = float(np.mean(field_compliant))
                
                if spec.is_hard_constraint:
                    compliance_mask &= field_compliant
        
        overall_compliance = float(np.mean(compliance_mask))
        
        # Sensitivity analysis (variance contribution)
        sensitivity = self._calculate_sensitivity(parcels, blended_quality, total_quantity)
        
        end_time = datetime.utcnow()
        duration_ms = (end_time - start_time).total_seconds() * 1000
        
        return SimulationResult(
            n_simulations=self.n_simulations,
            quality_stats=quality_stats,
            spec_compliance=spec_compliance,
            overall_compliance=overall_compliance,
            confidence_intervals=confidence_intervals,
            sensitivity=sensitivity,
            simulation_time_ms=duration_ms,
            random_seed=self.random_seed,
            quantiles=self.quantiles,
            field_coverage=field_coverage,
            partial_fields=partial_fields,
        )
    
    def simulate_with_wash_plant(
        self,
        parcels: List[ParcelQualityModel],
        yield_mean: float = 0.85,
        yield_std: float = 0.02,
        ash_rejection_improvement: float = 0.3,
        specs: Optional[List[QualitySpec]] = None,
        strict_fields: bool = False,
    ) -> SimulationResult:
        """
        Simulate quality including wash plant processing across canonical field names
        (Ash/Ash_ADB/Ash_DB/Ash_ARB, CV/CV_ARB/CV_ADB, Moisture/TM/IM).
        """
        start_time = datetime.utcnow()
        
        if not parcels:
            return self._empty_result()
        
        # Sample wash plant yield (preserve zero variance when yield_std <= 0)
        if yield_std <= 0.0:
            yield_samples = np.full(self.n_simulations, float(np.clip(yield_mean, 0.01, 1.0)))
        else:
            yield_samples = self.rng.normal(yield_mean, yield_std, self.n_simulations)
            yield_samples = np.clip(yield_samples, 0.01, 1.0)
        
        # Get all quality fields
        all_fields = set()
        for parcel in parcels:
            all_fields.update(parcel.quality_distributions.keys())

        ASH_FIELDS = {'ash', 'ash_adb', 'ash_db', 'ash_arb'}
        CV_FIELDS = {'cv', 'cv_arb', 'cv_adb', 'cv_db'}
        MOIST_FIELDS = {'moisture', 'tm', 'im', 'total_moisture', 'inherent_moisture'}
        PASSTHROUGH_FIELDS = {'sulphur', 'sulphur_adb', 'sulphur_db', 'volatile', 'vm_adb', 'fc_adb', 'hgi'}

        unrecognized_wash_fields = sorted(
            f for f in all_fields
            if f.lower() not in (ASH_FIELDS | CV_FIELDS | MOIST_FIELDS | PASSTHROUGH_FIELDS)
        )
        if strict_fields and unrecognized_wash_fields:
            raise ValueError(f"Unrecognized wash simulation quality fields: {unrecognized_wash_fields}")
        
        # Sample and process quality
        total_input_qty = sum(p.quantity_tonnes for p in parcels)
        total_output_qty = total_input_qty * yield_samples
        
        blended_quality = {}
        wash_field_coverage: Dict[str, float] = {}
        wash_partial_fields: List[str] = []
        
        for field in all_fields:
            field_qty = sum(p.quantity_tonnes for p in parcels if field in p.quality_distributions)
            cov = (field_qty / total_input_qty) if total_input_qty > 0 else 0.0
            wash_field_coverage[field] = round(cov, 4)
            if total_input_qty > 0 and cov < 1.0 - 1e-6:
                wash_partial_fields.append(field)
            weighted_sum = np.zeros(self.n_simulations)
            
            if field_qty > 0:
                for parcel in parcels:
                    if field in parcel.quality_distributions:
                        weight = parcel.quantity_tonnes / field_qty
                        samples = parcel.quality_distributions[field].sample(
                            self.n_simulations, self.rng
                        )
                        weighted_sum += weight * samples
            
            # Apply wash plant effects across canonical field families
            fl = field.lower()
            if fl in ASH_FIELDS:
                weighted_sum = weighted_sum * (1.0 - ash_rejection_improvement * (1.0 - yield_samples))
            elif fl in CV_FIELDS:
                weighted_sum = weighted_sum * (1.0 + 0.02 * (1.0 - yield_samples))
            elif fl in MOIST_FIELDS:
                if yield_std <= 0.0:
                    weighted_sum = weighted_sum + 2.0
                else:
                    weighted_sum = weighted_sum + 2.0 * self.rng.uniform(0.8, 1.2, self.n_simulations)
            
            blended_quality[field] = weighted_sum
        
        # Calculate statistics
        quality_stats = {}
        confidence_intervals = {}
        alpha = (1 - self.confidence_level) / 2
        
        for field, samples in blended_quality.items():
            quality_stats[field] = self._field_stats(samples, self.quantiles)
            confidence_intervals[field] = (
                float(np.percentile(samples, alpha * 100)),
                float(np.percentile(samples, (1 - alpha) * 100))
            )
        
        quality_stats['yield'] = self._field_stats(yield_samples, self.quantiles)
        quality_stats['output_tonnes'] = self._field_stats(total_output_qty, self.quantiles)
        
        # Spec compliance (missing fields fail compliance — never silently skipped)
        spec_compliance = {}
        compliance_mask = np.ones(self.n_simulations, dtype=bool)
        
        if specs:
            for spec in specs:
                if (
                    spec.field_name not in blended_quality
                    or wash_field_coverage.get(spec.field_name, 0.0) < 1.0 - 1e-6
                ):
                    spec_compliance[spec.field_name] = 0.0
                    if spec.is_hard_constraint:
                        compliance_mask[:] = False
                    continue
                samples = blended_quality[spec.field_name]
                field_compliant = np.ones(self.n_simulations, dtype=bool)
                if spec.min_value is not None:
                    field_compliant &= (samples >= spec.min_value)
                if spec.max_value is not None:
                    field_compliant &= (samples <= spec.max_value)
                spec_compliance[spec.field_name] = float(np.mean(field_compliant))
                if spec.is_hard_constraint:
                    compliance_mask &= field_compliant
        
        overall_compliance = float(np.mean(compliance_mask))
        
        # Sensitivity
        sensitivity = self._calculate_sensitivity(parcels, blended_quality, total_input_qty)
        
        end_time = datetime.utcnow()
        
        return SimulationResult(
            n_simulations=self.n_simulations,
            quality_stats=quality_stats,
            spec_compliance=spec_compliance,
            overall_compliance=overall_compliance,
            confidence_intervals=confidence_intervals,
            sensitivity=sensitivity,
            simulation_time_ms=(end_time - start_time).total_seconds() * 1000,
            random_seed=self.random_seed,
            quantiles=self.quantiles,
            unrecognized_wash_fields=unrecognized_wash_fields,
            field_coverage=wash_field_coverage,
            partial_fields=wash_partial_fields,
        )
    
    def _calculate_sensitivity(
        self,
        parcels: List[ParcelQualityModel],
        blended_quality: Dict[str, np.ndarray],
        total_quantity: float
    ) -> Dict[str, float]:
        """
        Calculate sensitivity: which parcels contribute most to variance.
        
        Uses a simple weight-based approximation:
        Contribution ≈ (parcel_qty / total_qty)² × parcel_variance
        """
        sensitivity = {}
        
        # Focus on key quality fields
        key_fields = ['CV', 'CV_ARB', 'CV_ADB', 'Ash', 'Ash_ADB', 'Ash_DB', 'Ash_ARB']
        
        for parcel in parcels:
            weight = parcel.quantity_tonnes / total_quantity if total_quantity > 0 else 0
            
            # Calculate contribution to variance
            contribution = 0
            for field in key_fields:
                if field in parcel.quality_distributions:
                    dist = parcel.quality_distributions[field]
                    contribution += (weight ** 2) * (dist.std_dev ** 2)
            
            sensitivity[parcel.parcel_id] = float(contribution)
        
        # Normalize to percentages
        total_contrib = sum(sensitivity.values())
        if total_contrib > 0:
            sensitivity = {k: v / total_contrib * 100 for k, v in sensitivity.items()}
        
        # Sort by contribution
        sensitivity = dict(sorted(sensitivity.items(), key=lambda x: x[1], reverse=True))
        
        return sensitivity
    
    def _empty_result(self) -> SimulationResult:
        """Return empty result for edge cases."""
        return SimulationResult(
            n_simulations=self.n_simulations,
            quality_stats={},
            spec_compliance={},
            overall_compliance=0.0,
            confidence_intervals={},
            sensitivity={},
            simulation_time_ms=0
        )


# Convenience function to create simulator
def create_quality_simulator(
    n_simulations: int = 1000,
    random_seed: int = None
) -> QualitySimulator:
    """Create a quality simulator with specified parameters."""
    return QualitySimulator(n_simulations=n_simulations, random_seed=random_seed)
