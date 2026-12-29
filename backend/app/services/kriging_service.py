"""
Kriging Service - Phase 3 Block Model with Kriging

Geostatistical estimation for block model grade prediction.
Implements:
- Semi-variogram calculation and fitting
- Ordinary kriging estimation
- Inverse Distance Weighting (IDW) fallback
- Cross-validation for model selection

Uses PyKrige library for kriging calculations (BSD license - FREE).
"""

from dataclasses import dataclass, field
from typing import List, Dict, Optional, Tuple, Any
from enum import Enum
import numpy as np
from scipy.spatial.distance import pdist, squareform
from scipy.optimize import curve_fit
import math

try:
    from pykrige.ok import OrdinaryKriging
    from pykrige.ok3d import OrdinaryKriging3D
    PYKRIGE_AVAILABLE = True
except ImportError:
    OrdinaryKriging = None
    OrdinaryKriging3D = None
    PYKRIGE_AVAILABLE = False


class VariogramModel(str, Enum):
    """Supported variogram models."""
    SPHERICAL = "spherical"
    EXPONENTIAL = "exponential"
    GAUSSIAN = "gaussian"
    LINEAR = "linear"


@dataclass
class SamplePoint:
    """A sample point with coordinates and value."""
    x: float  # Easting
    y: float  # Northing
    z: float  # Elevation
    value: float
    weight: float = 1.0
    hole_id: Optional[str] = None


@dataclass
class VariogramParams:
    """Fitted variogram parameters."""
    model: VariogramModel
    nugget: float = 0.0      # Micro-scale variance (C0)
    sill: float = 1.0        # Total variance (C0 + C)
    range: float = 100.0     # Range of influence (a)
    anisotropy: Any = (1.0, 1.0, 1.0)  # Scalar Z factor or (scale_major, scale_minor, scale_z)
    azimuth: float = 0.0     # Compass azimuth (deg clockwise from North) of major axis
    r_squared: float = 0.0   # Fit quality
    
    @property
    def partial_sill(self) -> float:
        """The structured variance component (C = sill - nugget)."""
        return self.sill - self.nugget


@dataclass
class ExperimentalVariogram:
    """Experimental variogram data."""
    lags: np.ndarray
    semivariances: np.ndarray
    pair_counts: np.ndarray
    

@dataclass
class BlockEstimate:
    """Estimated value for a block."""
    block_id: str
    x: float
    y: float
    z: float
    estimated_value: float
    estimation_variance: float
    estimation_method: str
    num_samples: int


@dataclass
class KrigingResult:
    """Result of a kriging estimation."""
    success: bool
    estimates: List[BlockEstimate] = field(default_factory=list)
    variogram_params: Optional[VariogramParams] = None
    cross_validation_rmse: Optional[float] = None
    errors: List[str] = field(default_factory=list)


class KrigingService:
    """
    Geostatistical estimation service.
    
    Provides:
    - Variogram calculation and fitting
    - Ordinary kriging estimation
    - IDW estimation as fallback
    - Cross-validation
    """
    
    def __init__(self):
        self._check_dependencies()
    
    def _check_dependencies(self):
        """Check that required libraries are available."""
        if not PYKRIGE_AVAILABLE:
            print("Warning: PyKrige not installed. Some kriging features may be limited.")
    
    # =========================================================================
    # VARIOGRAM CALCULATION
    # =========================================================================
    
    def calculate_experimental_variogram(
        self,
        samples: List[SamplePoint],
        num_lags: int = 15,
        lag_size: Optional[float] = None,
        max_lag: Optional[float] = None
    ) -> ExperimentalVariogram:
        """
        Calculate the experimental semi-variogram.
        
        Args:
            samples: List of sample points with values
            num_lags: Number of lag bins
            lag_size: Size of each lag bin (auto-calculated if None)
            max_lag: Maximum lag distance (auto-calculated if None)
            
        Returns:
            ExperimentalVariogram with lag distances and semivariances
        """
        n = len(samples)
        if n < 2:
            return ExperimentalVariogram(
                lags=np.zeros(num_lags),
                semivariances=np.zeros(num_lags),
                pair_counts=np.zeros(num_lags, dtype=int),
            )

        # Extract coordinates and values
        coords = np.array([[s.x, s.y, s.z] for s in samples], dtype=float)
        values = np.array([s.value for s in samples], dtype=float)

        # Calculate pairwise distances
        distances = squareform(pdist(coords))

        # Auto-calculate lag parameters with coincident-point guard
        if max_lag is None:
            max_lag = float(np.max(distances)) / 2.0
        if max_lag <= 0.0:
            return ExperimentalVariogram(
                lags=np.zeros(num_lags),
                semivariances=np.zeros(num_lags),
                pair_counts=np.zeros(num_lags, dtype=int),
            )

        if lag_size is None:
            lag_size = max_lag / max(num_lags, 1)
        if lag_size <= 0.0:
            lag_size = 1.0
        
        # Initialize lag bins
        lags = np.zeros(num_lags)
        semivariances = np.zeros(num_lags)
        pair_counts = np.zeros(num_lags, dtype=int)
        
        # Calculate semivariance for each lag
        for i in range(n):
            for j in range(i + 1, n):
                dist = distances[i, j]
                if dist > 0 and dist <= max_lag:
                    # Determine lag bin
                    lag_idx = int(dist / lag_size)
                    if lag_idx >= num_lags:
                        lag_idx = num_lags - 1
                    
                    # Add to semivariance
                    squared_diff = (values[i] - values[j]) ** 2
                    semivariances[lag_idx] += squared_diff
                    pair_counts[lag_idx] += 1
        
        # Finalize semivariances (divide by 2N)
        for k in range(num_lags):
            lags[k] = (k + 0.5) * lag_size
            if pair_counts[k] > 0:
                semivariances[k] = semivariances[k] / (2 * pair_counts[k])
        
        return ExperimentalVariogram(
            lags=lags,
            semivariances=semivariances,
            pair_counts=pair_counts
        )
    
    def fit_variogram(
        self,
        experimental: ExperimentalVariogram,
        model: VariogramModel = VariogramModel.SPHERICAL,
        initial_params: Optional[Dict[str, float]] = None
    ) -> VariogramParams:
        """
        Fit a theoretical variogram model to experimental data.
        
        Args:
            experimental: Experimental variogram
            model: Theoretical model type
            initial_params: Initial parameter estimates
            
        Returns:
            VariogramParams with fitted parameters
        """
        # Filter out lags with no pairs
        valid = experimental.pair_counts > 0
        lags = experimental.lags[valid]
        semivar = experimental.semivariances[valid]
        
        if len(lags) < 3:
            # Not enough data, return defaults
            return VariogramParams(
                model=model,
                nugget=0.0,
                sill=np.var([s for s in semivar if s > 0]) if any(semivar > 0) else 1.0,
                range=max(lags) / 2 if len(lags) > 0 else 100.0
            )
        
        # Define model functions
        def spherical(h, c0, c, a):
            """Spherical variogram model."""
            result = np.zeros_like(h)
            mask = h <= a
            result[mask] = c0 + c * (1.5 * h[mask] / a - 0.5 * (h[mask] / a) ** 3)
            result[~mask] = c0 + c
            return result
        
        def exponential(h, c0, c, a):
            """Exponential variogram model."""
            return c0 + c * (1 - np.exp(-h / a))
        
        def gaussian(h, c0, c, a):
            """Gaussian variogram model."""
            return c0 + c * (1 - np.exp(-(h / a) ** 2))
        
        def linear(h, c0, c, a):
            """Linear variogram model."""
            return c0 + c * np.minimum(h / a, 1.0)
        
        model_funcs = {
            VariogramModel.SPHERICAL: spherical,
            VariogramModel.EXPONENTIAL: exponential,
            VariogramModel.GAUSSIAN: gaussian,
            VariogramModel.LINEAR: linear,
        }
        
        func = model_funcs[model]
        
        # Initial parameter estimates
        if initial_params:
            p0 = [
                initial_params.get("nugget", 0),
                initial_params.get("sill", np.max(semivar)),
                initial_params.get("range", lags[np.argmax(semivar > 0.95 * np.max(semivar))] if any(semivar > 0) else max(lags) / 2)
            ]
        else:
            # Auto-estimate
            p0 = [
                0,  # Nugget
                np.max(semivar) if any(semivar > 0) else 1.0,  # Sill
                max(lags) / 2  # Range
            ]
        
        # Bounds
        bounds = (
            [0, 0, lags[0] if len(lags) > 0 else 0.001],  # Lower bounds
            [np.max(semivar) * 0.5, np.max(semivar) * 2, max(lags) * 2]  # Upper bounds
        )
        
        try:
            popt, pcov = curve_fit(
                func, lags, semivar, p0=p0, bounds=bounds, maxfev=10000
            )
            
            # Calculate R-squared
            ss_res = np.sum((semivar - func(lags, *popt)) ** 2)
            ss_tot = np.sum((semivar - np.mean(semivar)) ** 2)
            r_squared = 1 - (ss_res / ss_tot) if ss_tot > 0 else 0
            
            return VariogramParams(
                model=model,
                nugget=popt[0],
                sill=popt[0] + popt[1],
                range=popt[2],
                r_squared=r_squared
            )
            
        except Exception as e:
            # Fallback to defaults
            return VariogramParams(
                model=model,
                nugget=0.0,
                sill=np.max(semivar) if any(semivar > 0) else 1.0,
                range=max(lags) / 2 if len(lags) > 0 else 100.0,
                r_squared=0.0
            )
    
    def auto_fit_variogram(
        self,
        samples: List[SamplePoint]
    ) -> VariogramParams:
        """
        Automatically fit the best variogram model.
        
        Tries multiple models and returns the best fit.
        """
        experimental = self.calculate_experimental_variogram(samples)
        
        best_params = None
        best_r_squared = -1
        
        for model in [VariogramModel.SPHERICAL, VariogramModel.EXPONENTIAL, VariogramModel.GAUSSIAN]:
            params = self.fit_variogram(experimental, model)
            if params.r_squared > best_r_squared:
                best_r_squared = params.r_squared
                best_params = params
        
        return best_params or VariogramParams(model=VariogramModel.SPHERICAL)
    
    # =========================================================================
    # KRIGING ESTIMATION
    # =========================================================================
    
    def ordinary_kriging(
        self,
        samples: List[SamplePoint],
        target_points: List[Tuple[float, float, float]],
        variogram_params: Optional[VariogramParams] = None,
        max_samples: int = 20,
        min_samples: int = 3,
        search_radius: Optional[float] = None,
        allow_idw_fallback: bool = False,
    ) -> List[BlockEstimate]:
        """
        Perform ordinary kriging estimation.
        Fails closed (marks points unestimated with NaN) instead of silently falling back
        to IDW with 0.0 variance unless allow_idw_fallback=True is explicitly requested.
        """
        if len(samples) < min_samples:
            return []
        
        if variogram_params is None:
            variogram_params = self.auto_fit_variogram(samples)
        
        if PYKRIGE_AVAILABLE:
            return self._kriging_with_pykrige(
                samples, target_points, variogram_params,
                max_samples, min_samples, search_radius,
                allow_idw_fallback=allow_idw_fallback,
            )
        if allow_idw_fallback:
            return self._kriging_simple(
                samples, target_points, variogram_params,
                max_samples, min_samples, search_radius,
                allow_idw_fallback=True,
            )
        raise RuntimeError("PyKrige is required for ordinary kriging when allow_idw_fallback=False.")
    
    @staticmethod
    def _build_aniso_transform(params: VariogramParams) -> Any:
        """Validate anisotropy/azimuth and return shared 3D rotation+scale transform (GEO-R6, GEO-R7)."""
        aniso = getattr(params, "anisotropy", (1.0, 1.0, 1.0))
        if isinstance(aniso, (list, tuple)) and len(aniso) >= 3:
            raw_scales = [aniso[0], aniso[1], aniso[2]]
        elif isinstance(aniso, (int, float)) and not isinstance(aniso, bool):
            raw_scales = [1.0, 1.0, float(aniso)]
        else:
            raw_scales = [1.0, 1.0, 1.0]

        for idx_a, sc in enumerate(raw_scales):
            fsc = float(sc if sc is not None else 1.0)
            if not math.isfinite(fsc) or fsc <= 0.05:
                raise ValueError(
                    f"anisotropy[{idx_a}] must be finite and > 0.05 (got {sc!r})"
                )
        sx_sc, sy_sc, sz_sc = (float(s if s is not None else 1.0) for s in raw_scales)
        az_val = float(getattr(params, "azimuth", 0.0) or 0.0)
        if not math.isfinite(az_val):
            raise ValueError(f"azimuth must be finite (got {az_val!r})")
        az_rad = math.radians(az_val)
        sin_az, cos_az = math.sin(az_rad), math.cos(az_rad)

        def _transform_aniso(x_val: float, y_val: float, z_val: float) -> Tuple[float, float, float]:
            u = x_val * sin_az + y_val * cos_az
            v = x_val * cos_az - y_val * sin_az
            return (u * sx_sc, v * sy_sc, z_val * sz_sc)

        return _transform_aniso

    def _kriging_with_pykrige(
        self,
        samples: List[SamplePoint],
        target_points: List[Tuple[float, float, float]],
        params: VariogramParams,
        max_samples: int,
        min_samples: int,
        search_radius: Optional[float],
        allow_idw_fallback: bool = False,
    ) -> List[BlockEstimate]:
        """Use PyKrige 3D (or 2D when coplanar in Z) ordinary kriging estimation."""
        if not samples or not target_points:
            return []

        model_map = {
            VariogramModel.SPHERICAL: "spherical",
            VariogramModel.EXPONENTIAL: "exponential",
            VariogramModel.GAUSSIAN: "gaussian",
            VariogramModel.LINEAR: "linear",
        }
        v_model = model_map.get(params.model, "spherical")
        sill = float(params.sill)
        nugget = float(params.nugget)
        v_range = float(params.range)
        if not (math.isfinite(sill) and math.isfinite(nugget) and math.isfinite(v_range)):
            raise ValueError("Variogram sill, nugget, and range must be finite")
        sill = max(sill, 1e-9)
        nugget = min(max(nugget, 0.0), sill * 0.99)
        v_range = max(v_range, 1e-3)
        if v_model == "linear":
            v_params = {"slope": max((sill - nugget) / v_range, 1e-9), "nugget": nugget}
        else:
            v_params = {"sill": sill, "range": v_range, "nugget": nugget}

        _transform_aniso = self._build_aniso_transform(params)

        def _fit_and_exec(local_samples: List[SamplePoint], tx: float, ty: float, tz: float) -> Tuple[float, float, str]:
            t_pts = [_transform_aniso(s.x, s.y, s.z) for s in local_samples]
            lx = np.array([p[0] for p in t_pts], dtype=float)
            ly = np.array([p[1] for p in t_pts], dtype=float)
            lz = np.array([p[2] for p in t_pts], dtype=float)
            lv = np.array([s.value for s in local_samples], dtype=float)
            ttx, tty, ttz = _transform_aniso(tx, ty, tz)
            is_3d = np.ptp(lz) > 1e-6 and OrdinaryKriging3D is not None
            if is_3d:
                ok3 = OrdinaryKriging3D(
                    lx, ly, lz, lv,
                    variogram_model=v_model,
                    variogram_parameters=v_params,
                    nlags=min(15, max(4, len(local_samples))),
                    verbose=False,
                    enable_plotting=False,
                )
                est_val, est_var = ok3.execute(
                    "points",
                    np.array([ttx], dtype=float),
                    np.array([tty], dtype=float),
                    np.array([ttz], dtype=float),
                )
                return float(est_val[0]), max(0.0, float(est_var[0])), "ordinary_kriging_3d"
            ok2 = OrdinaryKriging(
                lx, ly, lv,
                variogram_model=v_model,
                variogram_parameters=v_params,
                nlags=min(15, max(4, len(local_samples))),
                verbose=False,
                enable_plotting=False,
            )
            est_val, est_var = ok2.execute(
                "points",
                np.array([ttx], dtype=float),
                np.array([tty], dtype=float),
            )
            return float(est_val[0]), max(0.0, float(est_var[0])), "ordinary_kriging_2d"

        use_local_search = search_radius is not None or len(samples) > max_samples
        estimates: List[BlockEstimate] = []

        if not use_local_search and len(samples) >= min_samples:
            st_pts = [_transform_aniso(s.x, s.y, s.z) for s in samples]
            sx = np.array([p[0] for p in st_pts], dtype=float)
            sy = np.array([p[1] for p in st_pts], dtype=float)
            sz = np.array([p[2] for p in st_pts], dtype=float)
            sv = np.array([s.value for s in samples], dtype=float)
            is_3d = np.ptp(sz) > 1e-6 and OrdinaryKriging3D is not None
            try:
                t_targets = [_transform_aniso(p[0], p[1], p[2]) for p in target_points]
                tx_arr = np.array([p[0] for p in t_targets], dtype=float)
                ty_arr = np.array([p[1] for p in t_targets], dtype=float)
                tz_arr = np.array([p[2] for p in t_targets], dtype=float)
                if is_3d:
                    ok_global = OrdinaryKriging3D(
                        sx, sy, sz, sv,
                        variogram_model=v_model,
                        variogram_parameters=v_params,
                        nlags=min(15, max(4, len(samples))),
                        verbose=False,
                        enable_plotting=False,
                    )
                    vals_out, vars_out = ok_global.execute("points", tx_arr, ty_arr, tz_arr)
                    method_name = "ordinary_kriging_3d"
                else:
                    ok_global = OrdinaryKriging(
                        sx, sy, sv,
                        variogram_model=v_model,
                        variogram_parameters=v_params,
                        nlags=min(15, max(4, len(samples))),
                        verbose=False,
                        enable_plotting=False,
                    )
                    vals_out, vars_out = ok_global.execute("points", tx_arr, ty_arr)
                    method_name = "ordinary_kriging_2d"

                for i, (tx, ty, tz) in enumerate(target_points):
                    v_i = float(vals_out[i])
                    var_i = max(0.0, float(vars_out[i]))
                    if not (math.isfinite(v_i) and math.isfinite(var_i)):
                        raise ValueError("Non-finite kriging output")
                    estimates.append(BlockEstimate(
                        block_id=f"block_{i}",
                        x=tx, y=ty, z=tz,
                        estimated_value=v_i,
                        estimation_variance=var_i,
                        estimation_method=method_name,
                        num_samples=len(samples),
                    ))
                return estimates
            except Exception:
                pass

        # Local neighborhood kriging (consistent 3D rotated anisotropy — GEO-05)
        sample_coords = np.array([_transform_aniso(s.x, s.y, s.z) for s in samples], dtype=float)
        for i, (tx, ty, tz) in enumerate(target_points):
            t_coord = np.array(_transform_aniso(tx, ty, tz), dtype=float)
            dists = np.linalg.norm(sample_coords - t_coord, axis=1)
            order = np.argsort(dists)
            if search_radius is not None:
                order = [idx for idx in order if dists[idx] <= search_radius]
            chosen_idx = list(order)[:max_samples]
            local_samples = [samples[idx] for idx in chosen_idx]

            if len(local_samples) >= min_samples:
                try:
                    est_val, est_var, method = _fit_and_exec(local_samples, tx, ty, tz)
                    if math.isfinite(est_val) and math.isfinite(est_var):
                        estimates.append(BlockEstimate(
                            block_id=f"block_{i}",
                            x=tx, y=ty, z=tz,
                            estimated_value=est_val,
                            estimation_variance=est_var,
                            estimation_method=method,
                            num_samples=len(local_samples),
                        ))
                        continue
                except Exception:
                    pass

            if allow_idw_fallback:
                # GEO-R6: Apply same anisotropy transform and return exact sample count used!
                idw_est, idw_used_count = self._idw_single_point_with_count(
                    samples,
                    tx,
                    ty,
                    tz,
                    power=2.0,
                    max_samples=max_samples,
                    search_radius=search_radius,
                    transform_fn=_transform_aniso,
                )
                estimates.append(BlockEstimate(
                    block_id=f"block_{i}",
                    x=tx, y=ty, z=tz,
                    estimated_value=idw_est,
                    estimation_variance=float("nan"),
                    estimation_method="idw_fallback" if (idw_used_count > 0 and math.isfinite(idw_est)) else "unestimated",
                    num_samples=idw_used_count,
                ))
            else:
                estimates.append(BlockEstimate(
                    block_id=f"block_{i}",
                    x=tx, y=ty, z=tz,
                    estimated_value=float("nan"),
                    estimation_variance=float("nan"),
                    estimation_method="unestimated",
                    num_samples=len(local_samples),
                ))

        return estimates
    
    def _kriging_simple(
        self,
        samples: List[SamplePoint],
        target_points: List[Tuple[float, float, float]],
        params: VariogramParams,
        max_samples: int,
        min_samples: int,
        search_radius: Optional[float],
        allow_idw_fallback: bool = True,
    ) -> List[BlockEstimate]:
        """Fallback IDW sharing exact anisotropy, azimuth & fallback contract with PyKrige path (GEO-R6, SIX-23)."""
        transform_fn = self._build_aniso_transform(params)
        estimates: List[BlockEstimate] = []
        for i, (tx, ty, tz) in enumerate(target_points):
            est_val, used_count = self._idw_single_point_with_count(
                samples,
                tx,
                ty,
                tz,
                power=2.0,
                max_samples=max_samples,
                search_radius=search_radius,
                transform_fn=transform_fn,
            )
            if allow_idw_fallback and used_count > 0 and math.isfinite(est_val):
                estimates.append(BlockEstimate(
                    block_id=f"block_{i}",
                    x=tx,
                    y=ty,
                    z=tz,
                    estimated_value=est_val,
                    estimation_variance=float("nan"),
                    estimation_method="idw_fallback",
                    num_samples=used_count,
                ))
            else:
                estimates.append(BlockEstimate(
                    block_id=f"block_{i}",
                    x=tx,
                    y=ty,
                    z=tz,
                    estimated_value=float("nan"),
                    estimation_variance=float("nan"),
                    estimation_method="unestimated",
                    num_samples=used_count,
                ))
        return estimates
    
    # =========================================================================
    # INVERSE DISTANCE WEIGHTING
    # =========================================================================
    
    def inverse_distance_weighting(
        self,
        samples: List[SamplePoint],
        target_points: List[Tuple[float, float, float]],
        power: float = 2.0,
        max_samples: int = 20,
        search_radius: Optional[float] = None
    ) -> List[BlockEstimate]:
        """
        Estimate using Inverse Distance Weighting.
        
        Args:
            samples: Sample data points
            target_points: Points to estimate
            power: Power parameter (higher = more weight to nearest)
            max_samples: Maximum samples to use
            search_radius: Optional search radius
            
        Returns:
            List of BlockEstimate
        """
        estimates = []
        
        for i, (tx, ty, tz) in enumerate(target_points):
            est_value, used_count = self._idw_single_point_with_count(
                samples, tx, ty, tz, power, max_samples, search_radius
            )
            
            estimates.append(BlockEstimate(
                block_id=f"block_{i}",
                x=tx,
                y=ty,
                z=tz,
                estimated_value=est_value,
                estimation_variance=float("nan"),  # IDW does not quantify estimation variance
                estimation_method="inverse_distance_weighting" if used_count > 0 else "unestimated",
                num_samples=used_count
            ))
        
        return estimates
    
    def _idw_single_point(
        self,
        samples: List[SamplePoint],
        tx: float, ty: float, tz: float,
        power: float = 2.0,
        max_samples: int = 20,
        search_radius: Optional[float] = None
    ) -> float:
        """Estimate a single point using IDW."""
        val, _ = self._idw_single_point_with_count(samples, tx, ty, tz, power, max_samples, search_radius)
        return val

    def _idw_single_point_with_count(
        self,
        samples: List[SamplePoint],
        tx: float, ty: float, tz: float,
        power: float = 2.0,
        max_samples: int = 20,
        search_radius: Optional[float] = None,
        transform_fn: Optional[Any] = None,
    ) -> Tuple[float, int]:
        """Estimate a single point using IDW and return exact in-radius sample count (Re-Audit #38, GEO-R6)."""
        if not samples:
            return float("nan"), 0

        if transform_fn is not None:
            t_x, t_y, t_z = transform_fn(tx, ty, tz)
        else:
            t_x, t_y, t_z = tx, ty, tz

        # Calculate distances (anisotropy-transformed when transform_fn provided)
        distances = []
        for s in samples:
            if transform_fn is not None:
                s_x, s_y, s_z = transform_fn(s.x, s.y, s.z)
            else:
                s_x, s_y, s_z = s.x, s.y, s.z
            d = math.sqrt((s_x - t_x)**2 + (s_y - t_y)**2 + (s_z - t_z)**2)
            if search_radius is None or d <= search_radius:
                distances.append((d, s.value))
        
        if not distances:
            return float("nan"), 0
        
        # Sort by distance and take nearest
        distances.sort(key=lambda x: x[0])
        distances = distances[:max_samples]
        
        # Check for coincident point
        if distances[0][0] < 0.001:
            return distances[0][1], 1
        
        # Calculate IDW weights
        weights = []
        values = []
        for d, v in distances:
            if d > 0:
                w = 1.0 / (d ** power)
                weights.append(w)
                values.append(v)
        
        if not weights:
            return float("nan"), 0
        
        # Weighted average
        total_weight = sum(weights)
        estimate = sum(w * v for w, v in zip(weights, values)) / total_weight
        return estimate, len(weights)
    
    # =========================================================================
    # CROSS-VALIDATION
    # =========================================================================
    
    def cross_validate(
        self,
        samples: List[SamplePoint],
        variogram_params: Optional[VariogramParams] = None,
        method: str = "kriging",
        allow_idw_fallback: bool = False,
        max_samples: int = 20,
        min_samples: int = 3,
        search_radius: Optional[float] = None,
        idw_power: float = 2.0,
    ) -> float:
        """
        Perform leave-one-out cross-validation on finite samples only.
        
        Returns RMSE of finite cross-validation predictions.
        """
        finite_samples = [s for s in samples if math.isfinite(float(s.value))]
        if len(finite_samples) < 5:
            return float('inf')

        # Fit variogram once per cross-validation run when omitted (prevents N× refit inside LOO loop).
        # Note: global pre-fit trades strict per-fold isolation for O(N) runtime; pass explicit
        # variogram_params for externally validated workflows.
        if method == "kriging" and variogram_params is None:
            variogram_params = self.auto_fit_variogram(finite_samples)

        errors_squared = []
        
        for i, target in enumerate(finite_samples):
            # Use all other finite samples (never leak NaN/Inf across folds!)
            training = [s for j, s in enumerate(finite_samples) if j != i]
            
            # Estimate the left-out point
            if method == "kriging":
                estimates = self.ordinary_kriging(
                    training, 
                    [(target.x, target.y, target.z)],
                    variogram_params,
                    max_samples=max_samples,
                    min_samples=min_samples,
                    search_radius=search_radius,
                    allow_idw_fallback=allow_idw_fallback,
                )
            else:
                estimates = self.inverse_distance_weighting(
                    training,
                    [(target.x, target.y, target.z)],
                    power=idw_power,
                    max_samples=max_samples,
                    search_radius=search_radius,
                )
            
            if estimates:
                ev = float(estimates[0].estimated_value)
                if math.isfinite(ev):
                    error = float(target.value) - ev
                    errors_squared.append(error ** 2)
        
        if not errors_squared:
            return float('inf')
        
        rmse = math.sqrt(sum(errors_squared) / len(errors_squared))
        return rmse


# Singleton instance
_kriging_service: Optional[KrigingService] = None


def get_kriging_service() -> KrigingService:
    """Get the singleton kriging service instance."""
    global _kriging_service
    if _kriging_service is None:
        _kriging_service = KrigingService()
    return _kriging_service
