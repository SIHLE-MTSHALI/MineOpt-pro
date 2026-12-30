"""
Block Model Service - Phase 3 Block Model with Kriging

Service for creating and estimating block models:
- Define block model grids
- Generate blocks from borehole data
- Estimate grades using kriging or IDW
- Create activity areas from block groups
- Generate parcels from blocks

Integrates with KrigingService for grade estimation.
"""

from dataclasses import dataclass, field
from typing import List, Dict, Optional, Tuple, Any
from datetime import datetime
import math
import uuid
from sqlalchemy.orm import Session

from .kriging_service import (
    get_kriging_service, 
    KrigingService, 
    SamplePoint, 
    VariogramParams,
    VariogramModel,
    BlockEstimate
)
from ..domain.models_block_model import BlockModelDefinition, Block, BlockModelRun
from ..domain.models_borehole import BoreholeCollar, BoreholeInterval
from ..domain.models_resource import Activity, ActivityArea, MaterialType


@dataclass
class BlockModelConfig:
    """Configuration for creating a block model."""
    name: str
    site_id: str
    
    # Grid origin (auto-calculated from data if None)
    origin_x: Optional[float] = None
    origin_y: Optional[float] = None
    origin_z: Optional[float] = None
    
    # Block dimensions
    block_size_x: float = 10.0
    block_size_y: float = 10.0
    block_size_z: float = 5.0
    
    # Grid extent (auto-calculated if None)
    count_x: Optional[int] = None
    count_y: Optional[int] = None
    count_z: Optional[int] = None
    
    # Padding around data (meters)
    padding: float = 50.0
    rotation: float = 0.0
    description: str = ""


@dataclass
class EstimationConfig:
    """Configuration for grade estimation."""
    quality_field: str
    method: str = "kriging"  # kriging, idw
    
    # Variogram settings
    variogram_model: VariogramModel = VariogramModel.SPHERICAL
    auto_fit_variogram: bool = True
    
    # Search parameters
    max_samples: int = 20
    min_samples: int = 3
    search_radius: Optional[float] = None
    
    # IDW settings
    idw_power: float = 2.0
    
    # Cross-validation
    run_cross_validation: bool = True

    # Kriging fallback control (GEO-7-06)
    allow_idw_fallback: bool = False

    # Geological domain & compositing (Re-Audit #34)
    seam_domain: Optional[str] = None
    composite_length_m: Optional[float] = None
    # Typed 3D anisotropy (GEO-05)
    anisotropy: Optional[Tuple[float, float, float]] = None
    azimuth_deg: float = 0.0


@dataclass 
class BlockModelResult:
    """Result of block model creation/estimation."""
    success: bool
    model_id: Optional[str] = None
    run_id: Optional[str] = None
    blocks_created: int = 0
    blocks_estimated: int = 0
    variogram_params: Optional[VariogramParams] = None
    cv_rmse: Optional[float] = None
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


MAX_BLOCK_MODEL_CELLS = 500_000


class BlockModelService:
    """
    Service for block model creation and estimation.
    
    Provides:
    - Create block model grids from borehole extents
    - Composite borehole data for estimation
    - Estimate grades using kriging or IDW
    - Track estimation runs with parameters
    - Create activity areas from blocks
    """
    
    def __init__(self, db: Session):
        self.db = db
        self.kriging = get_kriging_service()
    
    # =========================================================================
    # BLOCK MODEL CREATION
    # =========================================================================
    
    def create_block_model(
        self,
        config: BlockModelConfig,
        collar_ids: Optional[List[str]] = None
    ) -> BlockModelResult:
        """
        Create a new block model definition.
        
        If collar_ids provided, auto-calculates extent from borehole data.
        
        Args:
            config: Block model configuration
            collar_ids: Optional list of borehole IDs to use for extent
            
        Returns:
            BlockModelResult with model_id
        """
        result = BlockModelResult(success=False)
        
        try:
            from .spatial_validation import validate_coord_finite_bounded, validate_finite_positive

            validate_finite_positive(config.block_size_x, label="block_size_x")
            validate_finite_positive(config.block_size_y, label="block_size_y")
            validate_finite_positive(config.block_size_z, label="block_size_z")
            if config.padding is not None:
                validate_coord_finite_bounded(config.padding, label="padding")
            if config.origin_x is not None:
                validate_coord_finite_bounded(config.origin_x, label="origin_x")
            if config.origin_y is not None:
                validate_coord_finite_bounded(config.origin_y, label="origin_y")
            if config.origin_z is not None:
                validate_coord_finite_bounded(config.origin_z, label="origin_z")

            # Get extent from boreholes if needed
            if collar_ids:
                extent = self._calculate_extent_from_boreholes(collar_ids)
                if extent:
                    min_x, min_y, min_z, max_x, max_y, max_z = extent
                    
                    # Apply padding
                    if config.origin_x is None:
                        config.origin_x = min_x - config.padding
                    if config.origin_y is None:
                        config.origin_y = min_y - config.padding
                    if config.origin_z is None:
                        config.origin_z = min_z - config.padding
                    
                    # Calculate counts (pre-division overflow guard against tiny block sizes)
                    if config.count_x is None:
                        range_x = max(0.0, (max_x + config.padding) - config.origin_x)
                        if range_x > MAX_BLOCK_MODEL_CELLS * config.block_size_x:
                            raise ValueError(f"Block model X span exceeds safe limit ({MAX_BLOCK_MODEL_CELLS:,} cells)")
                        config.count_x = int(range_x / config.block_size_x) + 1
                    if config.count_y is None:
                        range_y = max(0.0, (max_y + config.padding) - config.origin_y)
                        if range_y > MAX_BLOCK_MODEL_CELLS * config.block_size_y:
                            raise ValueError(f"Block model Y span exceeds safe limit ({MAX_BLOCK_MODEL_CELLS:,} cells)")
                        config.count_y = int(range_y / config.block_size_y) + 1
                    if config.count_z is None:
                        range_z = max(0.0, (max_z + config.padding) - config.origin_z)
                        if range_z > MAX_BLOCK_MODEL_CELLS * config.block_size_z:
                            raise ValueError(f"Block model Z span exceeds safe limit ({MAX_BLOCK_MODEL_CELLS:,} cells)")
                        config.count_z = int(range_z / config.block_size_z) + 1
            
            # Validate required fields
            if config.origin_x is None or config.origin_y is None or config.origin_z is None:
                result.errors.append("Origin coordinates required")
                return result
            
            if config.count_x is None or config.count_y is None or config.count_z is None:
                result.errors.append("Grid counts required")
                return result

            if config.count_x <= 0 or config.count_y <= 0 or config.count_z <= 0:
                raise ValueError("Block model dimensions (count_x, count_y, count_z) must be positive")
            total_cells = int(config.count_x) * int(config.count_y) * int(config.count_z)
            if total_cells > MAX_BLOCK_MODEL_CELLS:
                raise ValueError(
                    f"Block model requests {total_cells:,} cells, exceeding MAX_BLOCK_MODEL_CELLS={MAX_BLOCK_MODEL_CELLS:,}."
                )
            
            rot_val = float(config.rotation or 0.0)
            if not math.isfinite(rot_val):
                raise ValueError(f"Block model rotation must be finite, got {config.rotation!r}")

            # Create block model definition
            model = BlockModelDefinition(
                site_id=config.site_id,
                name=config.name,
                description=config.description,
                origin_x=config.origin_x,
                origin_y=config.origin_y,
                origin_z=config.origin_z,
                block_size_x=config.block_size_x,
                block_size_y=config.block_size_y,
                block_size_z=config.block_size_z,
                count_x=config.count_x,
                count_y=config.count_y,
                count_z=config.count_z,
                rotation=rot_val,
                status="Draft"
            )
            
            self.db.add(model)
            self.db.flush()
            
            # Generate blocks
            blocks_created = self._generate_blocks(model)
            
            self.db.commit()
            
            result.success = True
            result.model_id = model.model_id
            result.blocks_created = blocks_created
            
        except Exception as e:
            self.db.rollback()
            result.errors.append(f"Failed to create block model: {str(e)}")
        
        return result
    
    def _calculate_extent_from_boreholes(
        self,
        collar_ids: List[str]
    ) -> Optional[Tuple[float, float, float, float, float, float]]:
        """Calculate extent from borehole intervals."""
        intervals = self.db.query(BoreholeInterval).filter(
            BoreholeInterval.collar_id.in_(collar_ids)
        ).all()
        
        if not intervals:
            # Fall back to collars
            collars = self.db.query(BoreholeCollar).filter(
                BoreholeCollar.collar_id.in_(collar_ids)
            ).all()
            
            if not collars:
                return None
            
            xs = [c.easting for c in collars]
            ys = [c.northing for c in collars]
            zs = [c.elevation for c in collars]
            z_bottoms = [c.elevation - (c.total_depth or 0) for c in collars]
            
            return (min(xs), min(ys), min(z_bottoms), max(xs), max(ys), max(zs))
        
        # Use interval centroids when computed
        xs = [i.calc_easting for i in intervals if i.calc_easting is not None]
        ys = [i.calc_northing for i in intervals if i.calc_northing is not None]
        zs = [i.calc_elevation for i in intervals if i.calc_elevation is not None]

        if not xs:
            collars = self.db.query(BoreholeCollar).filter(
                BoreholeCollar.collar_id.in_(collar_ids)
            ).all()
            if not collars:
                return None
            cxs = [c.easting for c in collars]
            cys = [c.northing for c in collars]
            czs = [c.elevation for c in collars]
            cz_bot = [c.elevation - (c.total_depth or 40.0) for c in collars]
            return (min(cxs), min(cys), min(cz_bot), max(cxs), max(cys), max(czs))

        return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))

    def _generate_blocks(self, model: BlockModelDefinition) -> int:
        """Generate block records in bulk chunks (honors rotated grid azimuth if non-zero)."""
        import math

        total_cells = int(model.count_x) * int(model.count_y) * int(model.count_z)
        if total_cells > MAX_BLOCK_MODEL_CELLS:
            raise ValueError(
                f"Block model requests {total_cells:,} cells, exceeding MAX_BLOCK_MODEL_CELLS={MAX_BLOCK_MODEL_CELLS:,}."
            )

        rot_rad = math.radians(model.rotation or 0.0)
        cos_r, sin_r = math.cos(rot_rad), math.sin(rot_rad)
        vol = model.block_size_x * model.block_size_y * model.block_size_z
        rows = []
        now = datetime.utcnow()

        for i in range(model.count_x):
            dx_local = (i + 0.5) * model.block_size_x
            for j in range(model.count_y):
                dy_local = (j + 0.5) * model.block_size_y
                if rot_rad != 0.0:
                    cx = model.origin_x + dx_local * cos_r - dy_local * sin_r
                    cy = model.origin_y + dx_local * sin_r + dy_local * cos_r
                else:
                    cx = model.origin_x + dx_local
                    cy = model.origin_y + dy_local
                for k in range(model.count_z):
                    cz = model.origin_z + (k + 0.5) * model.block_size_z
                    rows.append(
                        {
                            "block_id": str(uuid.uuid4()),
                            "model_id": model.model_id,
                            "i": i,
                            "j": j,
                            "k": k,
                            "centroid_x": cx,
                            "centroid_y": cy,
                            "centroid_z": cz,
                            "volume_bcm": vol,
                            "is_mineable": True,
                            "is_mined": False,
                            "created_at": now,
                        }
                    )
                    if len(rows) >= 5000:
                        self.db.bulk_insert_mappings(Block, rows)
                        rows.clear()
        if rows:
            self.db.bulk_insert_mappings(Block, rows)
        self.db.flush()
        return int(model.count_x * model.count_y * model.count_z)
    
    # =========================================================================
    # GRADE ESTIMATION
    # =========================================================================
    
    def estimate_grades(
        self,
        model_id: str,
        collar_ids: List[str],
        config: EstimationConfig
    ) -> BlockModelResult:
        """
        Estimate grades for all blocks in a model.
        
        Args:
            model_id: Block model ID
            collar_ids: Borehole collars to use as sample data
            config: Estimation configuration
            
        Returns:
            BlockModelResult with estimation statistics
        """
        result = BlockModelResult(success=False, model_id=model_id)
        start_time = datetime.utcnow()
        
        try:
            # Get model
            model = self.db.query(BlockModelDefinition).filter(
                BlockModelDefinition.model_id == model_id
            ).first()
            
            if not model:
                result.errors.append("Block model not found")
                return result
            
            # Get sample data from boreholes (wired with seam_domain & composite_length_m — Re-Audit #34)
            samples = self._get_samples_from_boreholes(
                collar_ids,
                config.quality_field,
                seam_domain=config.seam_domain,
                composite_length_m=config.composite_length_m,
            )
            
            if len(samples) < config.min_samples:
                result.errors.append(f"Insufficient samples: {len(samples)} < {config.min_samples}")
                return result
            
            # Fail fast if model has 0 blocks before fitting variogram or running CV (L4)
            blocks = self.db.query(Block).filter(
                Block.model_id == model_id
            ).all()
            if not blocks:
                result.errors.append(f"Block model '{model_id}' contains 0 blocks; cannot run estimation.")
                return result

            # Fit variogram if using kriging
            variogram_params = None
            if config.method == "kriging":
                if config.auto_fit_variogram:
                    variogram_params = self.kriging.auto_fit_variogram(samples)
                else:
                    experimental = self.kriging.calculate_experimental_variogram(samples)
                    variogram_params = self.kriging.fit_variogram(
                        experimental, 
                        config.variogram_model
                    )
                if config.anisotropy is not None and variogram_params is not None:
                    import math as _math
                    sx_a, sy_a, sz_a = config.anisotropy
                    if any(not _math.isfinite(float(v)) or float(v) <= 0.05 for v in (sx_a, sy_a, sz_a)):
                        raise ValueError("anisotropy values must be finite and > 0.05")
                    variogram_params.anisotropy = (float(sx_a), float(sy_a), float(sz_a))
                    az_v = float(config.azimuth_deg or 0.0)
                    if not _math.isfinite(az_v):
                        raise ValueError("azimuth_deg must be finite")
                    variogram_params.azimuth = az_v
                result.variogram_params = variogram_params
            
            # Cross-validation (sanitize non-finite RMSE before DB persistence)
            if config.run_cross_validation:
                cv_rmse = self.kriging.cross_validate(
                    samples,
                    variogram_params,
                    config.method,
                    allow_idw_fallback=config.allow_idw_fallback,
                    max_samples=config.max_samples,
                    min_samples=config.min_samples,
                    search_radius=config.search_radius,
                    idw_power=config.idw_power,
                )
                result.cv_rmse = float(cv_rmse) if (cv_rmse is not None and math.isfinite(float(cv_rmse))) else None
            
            # Prepare target points
            target_points = [
                (b.centroid_x, b.centroid_y, b.centroid_z) 
                for b in blocks
            ]
            
            # Estimate
            if config.method == "kriging":
                estimates = self.kriging.ordinary_kriging(
                    samples,
                    target_points,
                    variogram_params,
                    config.max_samples,
                    config.min_samples,
                    config.search_radius,
                    allow_idw_fallback=config.allow_idw_fallback,
                )
            else:
                estimates = self.kriging.inverse_distance_weighting(
                    samples,
                    target_points,
                    config.idw_power,
                    config.max_samples,
                    config.search_radius
                )
            
            # Update blocks with estimates — never persist NaN/Inf as estimated grades (Re-Audit #35)
            import math as _math
            import numpy as np

            values = []
            for block, estimate in zip(blocks, estimates):
                est_val = estimate.estimated_value
                est_var = estimate.estimation_variance
                is_finite = (
                    isinstance(est_val, (int, float))
                    and not isinstance(est_val, bool)
                    and _math.isfinite(float(est_val))
                )
                qv = dict(block.quality_vector) if isinstance(block.quality_vector, dict) else {}

                if is_finite:
                    fval = float(est_val)
                    fvar = (
                        float(est_var)
                        if isinstance(est_var, (int, float)) and not isinstance(est_var, bool) and _math.isfinite(float(est_var))
                        else None
                    )
                    qv[config.quality_field] = fval
                    block.quality_vector = qv
                    if block.primary_field is None or block.primary_field == config.quality_field:
                        block.primary_field = config.quality_field
                        block.primary_value = fval
                    block.estimation_method = estimate.estimation_method
                    block.estimation_variance = fvar
                    block.num_samples = estimate.num_samples
                    values.append(fval)
                else:
                    qv.pop(config.quality_field, None)
                    block.quality_vector = qv
                    if block.primary_field == config.quality_field:
                        block.primary_value = None
                    block.estimation_method = "unestimated"
                    block.estimation_variance = None
                    block.num_samples = 0
                block.updated_at = datetime.utcnow()

            result.blocks_estimated = len(values)
            fallback_count = sum(
                1 for e in estimates if getattr(e, "estimation_method", None) == "idw_fallback"
            )
            unestimated_count = len(blocks) - len(values)
            if fallback_count > 0:
                result.warnings.append(
                    f"IDW fallback used for {fallback_count} block(s) (allow_idw_fallback=True)."
                )
            if unestimated_count > 0:
                result.warnings.append(
                    f"{unestimated_count} block(s) left unestimated (insufficient local samples or non-finite kriging output)."
                )

            end_time = datetime.utcnow()
            duration = (end_time - start_time).total_seconds()
            values_array = np.array(values, dtype=float) if values else np.array([], dtype=float)

            run_status = "Completed" if len(values) > 0 else "NoEstimates"
            run = BlockModelRun(
                model_id=model_id,
                run_name=f"{config.quality_field}_{config.method}",
                quality_field=config.quality_field,
                method=config.method,
                variogram_model=variogram_params.model.value if variogram_params else None,
                variogram_nugget=variogram_params.nugget if variogram_params else None,
                variogram_sill=variogram_params.sill if variogram_params else None,
                variogram_range=variogram_params.range if variogram_params else None,
                variogram_r_squared=variogram_params.r_squared if variogram_params else None,
                max_samples=config.max_samples,
                min_samples=config.min_samples,
                search_radius=config.search_radius,
                idw_power=config.idw_power if config.method == "idw" else None,
                blocks_estimated=len(values),
                mean_value=float(np.mean(values_array)) if values_array.size else None,
                min_value=float(np.min(values_array)) if values_array.size else None,
                max_value=float(np.max(values_array)) if values_array.size else None,
                std_dev=float(np.std(values_array)) if values_array.size else None,
                cv_rmse=result.cv_rmse,
                num_samples_used=len(samples),
                sample_source="boreholes",
                status=run_status,
                started_at=start_time,
                completed_at=end_time,
                duration_seconds=duration
            )
            self.db.add(run)

            if len(values) > 0:
                model.status = "Estimated"
            else:
                # Never mark model as Estimated or run as Completed when 0 blocks got finite estimates,
                # while still committing cleared stale values so re-estimation cannot serve stale grades (GEO-03, GEO-7-06).
                model.status = "Draft"
                result.warnings.append(
                    "Estimation produced 0 valid finite block estimates; run recorded as NoEstimates and model reset to Draft."
                )
            model.updated_at = datetime.utcnow()
            
            self.db.commit()
            
            result.success = True
            result.run_id = run.run_id
            
        except Exception as e:
            self.db.rollback()
            result.errors.append(f"Estimation failed: {str(e)}")
        
        return result
    
    def _get_samples_from_boreholes(
        self,
        collar_ids: List[str],
        quality_field: str,
        seam_domain: Optional[str] = None,
        composite_length_m: Optional[float] = None,
    ) -> List[SamplePoint]:
        """Extract finite sample points from borehole intervals with optional domain filter & length compositing."""
        import math

        samples: List[SamplePoint] = []
        query = self.db.query(BoreholeInterval).filter(
            BoreholeInterval.collar_id.in_(collar_ids)
        )
        if seam_domain:
            query = query.filter(BoreholeInterval.seam_name == seam_domain)
        intervals = query.all()

        from ..domain.models_borehole import Borehole3DTrace

        collar_cache: Dict[str, Optional[BoreholeCollar]] = {}
        trace_cache: Dict[str, List[Any]] = {}

        def _get_collar(cid: str) -> Optional[BoreholeCollar]:
            if cid not in collar_cache:
                collar_cache[cid] = (
                    self.db.query(BoreholeCollar)
                    .filter(BoreholeCollar.collar_id == cid)
                    .first()
                )
            return collar_cache[cid]

        def _interp_hole_xyz(cid: str, depth_m: float) -> Optional[Tuple[float, float, float]]:
            if cid not in trace_cache:
                trace_cache[cid] = (
                    self.db.query(Borehole3DTrace)
                    .filter(Borehole3DTrace.collar_id == cid)
                    .order_by(Borehole3DTrace.depth.asc())
                    .all()
                )
            pts = trace_cache[cid]
            if pts:
                if depth_m <= float(pts[0].depth):
                    return (float(pts[0].easting), float(pts[0].northing), float(pts[0].elevation))
                for idx_t in range(len(pts) - 1):
                    p0, p1 = pts[idx_t], pts[idx_t + 1]
                    d0, d1 = float(p0.depth), float(p1.depth)
                    if d0 <= depth_m <= d1 and d1 > d0:
                        f = (depth_m - d0) / (d1 - d0)
                        return (
                            float(p0.easting) + f * (float(p1.easting) - float(p0.easting)),
                            float(p0.northing) + f * (float(p1.northing) - float(p0.northing)),
                            float(p0.elevation) + f * (float(p1.elevation) - float(p0.elevation)),
                        )
                # Extrapolate past last trace point along collar inclination/azimuth (or last tangent).
                last = pts[-1]
                dd = depth_m - float(last.depth)
                if len(pts) >= 2:
                    prev = pts[-2]
                    span = float(last.depth) - float(prev.depth)
                    if span > 1e-6:
                        ux = (float(last.easting) - float(prev.easting)) / span
                        uy = (float(last.northing) - float(prev.northing)) / span
                        uz = (float(last.elevation) - float(prev.elevation)) / span
                        return (
                            float(last.easting) + ux * dd,
                            float(last.northing) + uy * dd,
                            float(last.elevation) + uz * dd,
                        )
                return (float(last.easting), float(last.northing), float(last.elevation) - dd)

            collar = _get_collar(cid)
            if not collar:
                return None
            dip_val = float(collar.dip) if getattr(collar, "dip", None) is not None else -90.0
            az_val = float(collar.azimuth) if getattr(collar, "azimuth", None) is not None else 0.0
            incl = math.radians(90.0 + dip_val)
            az_r = math.radians(az_val)
            x = float(collar.easting) + depth_m * math.sin(incl) * math.sin(az_r)
            y = float(collar.northing) + depth_m * math.sin(incl) * math.cos(az_r)
            z = float(collar.elevation) - depth_m * math.cos(incl)
            return (x, y, z)

        raw_by_hole: Dict[str, List[Tuple[float, float, Optional[str], float, float, float, float]]] = {}

        for interval in intervals:
            if not interval.quality_vector or quality_field not in interval.quality_vector:
                continue
            raw_v = interval.quality_vector[quality_field]
            if not isinstance(raw_v, (int, float)) or not math.isfinite(float(raw_v)):
                continue
            from_d = float(interval.from_depth)
            to_d = float(interval.to_depth)
            length = to_d - from_d
            if length <= 0:
                continue

            if interval.calc_easting is not None and interval.calc_northing is not None and interval.calc_elevation is not None:
                x, y, z = float(interval.calc_easting), float(interval.calc_northing), float(interval.calc_elevation)
            else:
                xyz = _interp_hole_xyz(interval.collar_id, (from_d + to_d) * 0.5)
                if xyz is None:
                    continue
                x, y, z = xyz

            if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                continue
            raw_by_hole.setdefault(interval.collar_id, []).append(
                (from_d, to_d, getattr(interval, "seam_name", None), x, y, z, float(raw_v))
            )

        for hole_id, recs in raw_by_hole.items():
            recs.sort(key=lambda r: r[0])
            if composite_length_m and composite_length_m > 0:
                # True interval splitting with gap/domain flushing & 3D sub-segment XYZ (GEO-04)
                comp_len = float(composite_length_m)
                bucket: List[Tuple[float, float, float, float, float]] = []
                acc_l = 0.0
                prev_to: Optional[float] = None
                prev_seam: Optional[str] = None

                def _flush_bucket(bkt: List[Tuple[float, float, float, float, float]]) -> None:
                    wsum = sum(b[0] for b in bkt)
                    if wsum > 1e-9:
                        samples.append(SamplePoint(
                            x=sum(b[0] * b[1] for b in bkt) / wsum,
                            y=sum(b[0] * b[2] for b in bkt) / wsum,
                            z=sum(b[0] * b[3] for b in bkt) / wsum,
                            value=sum(b[0] * b[4] for b in bkt) / wsum,
                            hole_id=hole_id,
                        ))

                for from_d, to_d, s_name, x, y, z, v in recs:
                    if bucket and (
                        (prev_to is not None and from_d > prev_to + 1e-6)
                        or (seam_domain is None and s_name != prev_seam)
                    ):
                        _flush_bucket(bucket)
                        bucket.clear()
                        acc_l = 0.0

                    rem_l = to_d - from_d
                    cur_offset = 0.0
                    while rem_l > 1e-9:
                        need = comp_len - acc_l
                        take = min(rem_l, need)
                        seg_mid_d = from_d + cur_offset + 0.5 * take
                        seg_xyz = _interp_hole_xyz(hole_id, seg_mid_d)
                        if seg_xyz is not None and all(math.isfinite(c) for c in seg_xyz):
                            sx, sy, sz = seg_xyz
                        else:
                            sx, sy, sz = x, y, z
                        bucket.append((take, sx, sy, sz, v))
                        acc_l += take
                        cur_offset += take
                        rem_l -= take
                        if acc_l >= comp_len - 1e-9:
                            _flush_bucket(bucket)
                            bucket.clear()
                            acc_l = 0.0
                    prev_to = to_d
                    prev_seam = s_name
                if bucket:
                    _flush_bucket(bucket)
            else:
                for _, _, _, x, y, z, v in recs:
                    samples.append(SamplePoint(x=x, y=y, z=z, value=v, hole_id=hole_id))

        return samples
    
    # =========================================================================
    # BLOCK MODEL QUERIES
    # =========================================================================
    
    def get_model(self, model_id: str) -> Optional[BlockModelDefinition]:
        """Get a block model by ID."""
        return self.db.query(BlockModelDefinition).filter(
            BlockModelDefinition.model_id == model_id
        ).first()
    
    def get_blocks(
        self,
        model_id: str,
        min_value: Optional[float] = None,
        max_value: Optional[float] = None,
        quality_field: Optional[str] = None,
        material_type_id: Optional[str] = None
    ) -> List[Block]:
        """
        Get blocks with optional filtering.
        
        Args:
            model_id: Block model ID
            min_value: Minimum primary value
            max_value: Maximum primary value
            quality_field: Filter by specific quality field
            material_type_id: Filter by material type
            
        Returns:
            List of matching blocks
        """
        query = self.db.query(Block).filter(Block.model_id == model_id)
        
        if min_value is not None:
            query = query.filter(Block.primary_value >= min_value)
        if max_value is not None:
            query = query.filter(Block.primary_value <= max_value)
        if material_type_id:
            query = query.filter(Block.material_type_id == material_type_id)
        
        return query.all()
    
    def get_blocks_for_visualization(
        self,
        model_id: str,
        quality_field: Optional[str] = None,
        k_level: Optional[int] = None,
        max_blocks: int = 8000,
    ) -> List[Dict[str, Any]]:
        """
        Get blocks formatted for 3D visualization.

        Applies a deterministic 3D integer grid stride when the model exceeds
        `max_blocks` so very large block models stay responsive in WebGL.
        """
        import math

        base_q = self.db.query(
            Block.block_id,
            Block.i,
            Block.j,
            Block.k,
            Block.centroid_x,
            Block.centroid_y,
            Block.centroid_z,
            Block.primary_value,
            Block.quality_vector,
            Block.estimation_variance,
            Block.material_type_id,
            Block.is_mineable,
        ).filter(Block.model_id == model_id)

        if k_level is not None:
            base_q = base_q.filter(Block.k == k_level)

        total = base_q.count()
        if max_blocks and max_blocks > 0 and isinstance(total, int) and total > max_blocks:
            stride = max(2, int(math.ceil(math.sqrt(total / float(max_blocks)))))
            base_q = base_q.filter((Block.i % stride) == 0, (Block.j % stride) == 0)
            if base_q.count() > max_blocks:
                z_stride = max(2, int(math.ceil(base_q.count() / float(max_blocks))))
                base_q = base_q.filter((Block.k % z_stride) == 0)
            rows = base_q.limit(max_blocks).all()
        else:
            rows = base_q.all()

        result = []
        for r in rows:
            value = r.primary_value
            if quality_field and r.quality_vector:
                value = r.quality_vector.get(quality_field, r.primary_value)

            result.append({
                "block_id": r.block_id,
                "i": r.i,
                "j": r.j,
                "k": r.k,
                "x": r.centroid_x,
                "y": r.centroid_y,
                "z": r.centroid_z,
                "value": value,
                "variance": r.estimation_variance,
                "material_type_id": r.material_type_id,
                "is_mineable": r.is_mineable,
            })

        return result
    
    # =========================================================================
    # ACTIVITY AREA GENERATION
    # =========================================================================
    
    def create_activity_areas_from_blocks(
        self,
        model_id: str,
        min_value: float,
        max_value: Optional[float] = None,
        activity_type: str = "Coal Mining",
        seam_name: Optional[str] = None
    ) -> List[str]:
        """
        Create activity areas from blocks meeting quality criteria.
        
        Groups adjacent blocks into activity areas for scheduling.
        
        Args:
            model_id: Block model ID
            min_value: Minimum quality value
            max_value: Maximum quality value (optional)
            activity_type: Type of activity
            seam_name: Optional seam name for grouping
            
        Returns:
            List of created activity area IDs
        """
        # Get qualifying blocks
        query = self.db.query(Block).filter(
            Block.model_id == model_id,
            Block.primary_value >= min_value,
            Block.is_mineable == True
        )
        
        if max_value is not None:
            query = query.filter(Block.primary_value <= max_value)
        
        blocks = query.all()
        
        if not blocks:
            return []
        
        # Get model for site_id
        model = self.get_model(model_id)
        if not model:
            return []
        
        # Group blocks by k-level (bench)
        levels: Dict[int, List[Block]] = {}
        for b in blocks:
            if b.k not in levels:
                levels[b.k] = []
            levels[b.k].append(b)
        
        area_ids = []
        activity = (
            self.db.query(Activity)
            .filter(Activity.site_id == model.site_id, Activity.name == activity_type)
            .first()
        )
        for k_level, level_blocks in sorted(levels.items()):
            primary_field = next(
                (b.primary_field for b in level_blocks if getattr(b, "primary_field", None)),
                "grade",
            )
            xs = [b.centroid_x for b in level_blocks]
            ys = [b.centroid_y for b in level_blocks]
            zs = [b.centroid_z for b in level_blocks]

            min_x, max_x = min(xs), max(xs)
            min_y, max_y = min(ys), max(ys)
            avg_z = sum(zs) / len(zs)
            center_x = (min_x + max_x) / 2.0
            center_y = (min_y + max_y) / 2.0
            width_x = max(model.block_size_x, (max_x - min_x) + model.block_size_x)
            depth_y = max(model.block_size_y, (max_y - min_y) + model.block_size_y)
            height_z = model.block_size_z

            vertices = [
                [min_x - model.block_size_x / 2, min_y - model.block_size_y / 2, avg_z],
                [max_x + model.block_size_x / 2, min_y - model.block_size_y / 2, avg_z],
                [max_x + model.block_size_x / 2, max_y + model.block_size_y / 2, avg_z],
                [min_x - model.block_size_x / 2, max_y + model.block_size_y / 2, avg_z],
            ]

            total_tonnes = sum(float(b.tonnes or 0.0) for b in level_blocks)
            weight_sum = sum(float(b.tonnes or 1.0) for b in level_blocks)
            weighted_quality: Dict[str, float] = {}

            if weight_sum > 0:
                weighted_primary = sum(
                    float(b.primary_value or 0.0) * float(b.tonnes or 1.0)
                    for b in level_blocks
                ) / weight_sum
                weighted_quality[primary_field] = round(weighted_primary, 4)

                extra_keys = set()
                for b in level_blocks:
                    if isinstance(b.quality_vector, dict):
                        extra_keys.update(b.quality_vector.keys())
                for qkey in extra_keys:
                    num = 0.0
                    den = 0.0
                    for b in level_blocks:
                        qv = (b.quality_vector or {}).get(qkey)
                        if isinstance(qv, (int, float)):
                            w = float(b.tonnes or 1.0)
                            num += float(qv) * w
                            den += w
                    if den > 0:
                        weighted_quality[qkey] = round(num / den, 4)

            area = ActivityArea(
                site_id=model.site_id,
                name=f"{seam_name or 'Block'}_Level_{k_level}",
                activity_id=activity.activity_id if activity else None,
                bench_level=f"Bench {k_level}",
                elevation_rl=avg_z,
                geometry={
                    "position": [center_x, avg_z, center_y],
                    "size": [width_x, height_z, depth_y],
                    "vertices": vertices,
                    "source": "block_model",
                    "model_id": model_id,
                    "k_level": k_level,
                },
                slice_count=1,
                slice_states=[
                    {
                        "index": 0,
                        "status": "Available",
                        "quantity": total_tonnes,
                        "quality_vector": weighted_quality,
                    }
                ],
            )
            self.db.add(area)
            self.db.flush()

            for b in level_blocks:
                b.linked_activity_area_id = area.area_id

            area_ids.append(area.area_id)

        self.db.commit()
        return area_ids

    def compute_experimental_variogram(
        self,
        site_id: str,
        quality_field: str,
        seam_name: Optional[str] = None,
        n_lags: int = 10,
        lag_distance: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Compute empirical semivariogram lags and auto-fitted spherical model."""
        import math
        import numpy as np
        from .compositing_service import CompositingService

        comp_res = CompositingService(self.db).composite_boreholes(
            site_id=site_id,
            mode="seam" if seam_name else "fixed_length",
            seam_name=seam_name,
            quality_fields=[quality_field],
        )
        pts = [
            SamplePoint(x=c["x"], y=c["y"], z=c["z"], value=c["quality_vector"][quality_field], hole_id=c["hole_id"])
            for c in comp_res["composites"]
            if quality_field in (c.get("quality_vector") or {})
        ]
        if len(pts) < 4:
            return {"sample_count": len(pts), "lags": [], "fitted": None}

        coords = np.array([[p.x, p.y, p.z] for p in pts], dtype=float)
        vals = np.array([p.value for p in pts], dtype=float)
        diffs = coords[:, None, :] - coords[None, :, :]
        dists = np.sqrt(np.sum(diffs ** 2, axis=2))
        sq_diffs = 0.5 * ((vals[:, None] - vals[None, :]) ** 2)

        tri_i, tri_j = np.triu_indices(len(pts), k=1)
        pair_d = dists[tri_i, tri_j]
        pair_g = sq_diffs[tri_i, tri_j]

        max_d = float(np.percentile(pair_d, 85)) if pair_d.size else 100.0
        lag_w = float(lag_distance) if lag_distance and lag_distance > 0 else max(1.0, max_d / max(n_lags, 2))

        lags = []
        for k in range(n_lags):
            d_lo, d_hi = k * lag_w, (k + 1) * lag_w
            mask = (pair_d > d_lo) & (pair_d <= d_hi)
            cnt = int(np.sum(mask))
            if cnt > 0:
                lags.append(
                    {
                        "lag": k + 1,
                        "distance": round(float(np.mean(pair_d[mask])), 2),
                        "semivariance": round(float(np.mean(pair_g[mask])), 4),
                        "pair_count": cnt,
                    }
                )

        # Fit spherical model parameters cleanly
        total_var = float(np.var(vals)) or 1.0
        nugget = round(min(total_var * 0.4, lags[0]["semivariance"] * 0.6), 4) if lags else 0.0
        sill = round(max(total_var, max((l["semivariance"] for l in lags), default=total_var)), 4)
        rng = round(max_d * 0.65, 2)
        c_part = max(0.0, sill - nugget)

        def _sph(h: float) -> float:
            if h <= 0:
                return 0.0
            if h >= rng:
                return sill
            u = h / rng
            return nugget + c_part * (1.5 * u - 0.5 * (u ** 3))

        for l in lags:
            l["model_semivariance"] = round(_sph(l["distance"]), 4)

        return {
            "quality_field": quality_field,
            "sample_count": len(pts),
            "lag_distance": round(lag_w, 2),
            "fitted": {
                "model": "spherical",
                "nugget": nugget,
                "sill": sill,
                "range": rng,
            },
            "lags": lags,
        }

    def compute_swath_and_cv(
        self,
        model_id: str,
        quality_field: str,
        axis: str = "x",
        n_bins: int = 8,
    ) -> Dict[str, Any]:
        """Compare composited sample means vs estimated block means across X/Y/Z swath bins."""
        import numpy as np
        from .compositing_service import CompositingService

        model = (
            self.db.query(BlockModelDefinition)
            .filter(BlockModelDefinition.model_id == model_id)
            .first()
        )
        if not model:
            raise ValueError("Block model not found")

        blocks = (
            self.db.query(Block)
            .filter(Block.model_id == model_id, Block.primary_value.isnot(None))
            .all()
        )
        comp_res = CompositingService(self.db).composite_boreholes(
            site_id=model.site_id,
            mode="fixed_length",
            quality_fields=[quality_field],
        )
        samples = [
            c
            for c in comp_res["composites"]
            if quality_field in (c.get("quality_vector") or {})
        ]

        ax_key = axis.lower() if axis.lower() in {"x", "y", "z"} else "x"
        blk_attr = f"centroid_{ax_key}"

        coords_all = [getattr(b, blk_attr) for b in blocks] + [s[ax_key] for s in samples]
        if not coords_all:
            return {"axis": ax_key, "bins": [], "summary": {}}

        lo, hi = min(coords_all), max(coords_all)
        if hi <= lo:
            hi = lo + 1.0
        edges = np.linspace(lo, hi, n_bins + 1)

        bins = []
        for idx in range(n_bins):
            b0, b1 = float(edges[idx]), float(edges[idx + 1])
            in_b = [
                float(b.primary_value)
                for b in blocks
                if (b0 <= getattr(b, blk_attr) <= b1 if idx == n_bins - 1 else b0 <= getattr(b, blk_attr) < b1)
            ]
            in_s = [
                float(s["quality_vector"][quality_field])
                for s in samples
                if (b0 <= s[ax_key] <= b1 if idx == n_bins - 1 else b0 <= s[ax_key] < b1)
            ]
            bins.append(
                {
                    "bin": idx + 1,
                    "center": round(0.5 * (b0 + b1), 2),
                    "block_mean": round(sum(in_b) / len(in_b), 3) if in_b else None,
                    "block_count": len(in_b),
                    "sample_mean": round(sum(in_s) / len(in_s), 3) if in_s else None,
                    "sample_count": len(in_s),
                }
            )

        b_vals = [float(b.primary_value) for b in blocks]
        s_vals = [float(s["quality_vector"][quality_field]) for s in samples]
        return {
            "model_id": model_id,
            "quality_field": quality_field,
            "axis": ax_key,
            "summary": {
                "block_count": len(b_vals),
                "sample_count": len(s_vals),
                "block_global_mean": round(sum(b_vals) / len(b_vals), 3) if b_vals else None,
                "sample_global_mean": round(sum(s_vals) / len(s_vals), 3) if s_vals else None,
            },
            "bins": bins,
        }

    def subblock_to_seams(
        self,
        model_id: str,
        roof_surface_id: str,
        floor_surface_id: str,
        density_t_m3: float = 1.45,
        material_type_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Compute fractional seam-intersected block volumes/tonnages between Roof & Floor DTMs
        and mark subblocked status on the block model definition.
        """
        from .surface_service import SurfaceService

        model = (
            self.db.query(BlockModelDefinition)
            .filter(BlockModelDefinition.model_id == model_id)
            .first()
        )
        if not model:
            raise ValueError("Block model not found")
        surf_svc = SurfaceService(self.db)
        roof_tin = surf_svc.load_surface(roof_surface_id)
        floor_tin = surf_svc.load_surface(floor_surface_id)
        if not roof_tin or not floor_tin:
            raise ValueError("Roof and Floor surfaces are required")

        blocks = self.db.query(Block).filter(Block.model_id == model_id).all()
        hz = 0.5 * float(model.block_size_z)
        cell_area = float(model.block_size_x * model.block_size_y)
        updated = 0
        coal_tonnes = 0.0

        for blk in blocks:
            rz = surf_svc.query_elevation(roof_tin, blk.centroid_x, blk.centroid_y)
            fz = surf_svc.query_elevation(floor_tin, blk.centroid_x, blk.centroid_y)
            if rz is None or fz is None:
                continue
            ov_h = min(blk.centroid_z + hz, rz) - max(blk.centroid_z - hz, fz)
            if ov_h > 0.05:
                vol = cell_area * ov_h
                blk.volume_bcm = round(vol, 3)
                blk.density = float(density_t_m3)
                blk.tonnes = round(vol * float(density_t_m3), 3)
                blk.rock_code = roof_tin.seam_name or "Seam"
                if material_type_id:
                    blk.material_type_id = material_type_id
                blk.is_mineable = True
                coal_tonnes += blk.tonnes
                updated += 1

        model.subblocked = True
        self.db.commit()
        return {
            "model_id": model_id,
            "blocks_updated": updated,
            "subblocked_tonnes": round(coal_tonnes, 2),
        }

    def interrogate_reserves(
        self,
        model_id: str,
        cutoff_field: Optional[str] = None,
        min_cutoff: Optional[float] = None,
        max_cutoff: Optional[float] = None,
        density_default: float = 1.45,
        geological_loss_pct: float = 5.0,
        mining_loss_pct: float = 5.0,
        dilution_pct: float = 2.0,
    ) -> Dict[str, Any]:
        """Generate Measured / Indicated / Inferred reserve table grouped by elevation bench."""
        model = (
            self.db.query(BlockModelDefinition)
            .filter(BlockModelDefinition.model_id == model_id)
            .first()
        )
        if not model:
            raise ValueError("Block model not found")

        blocks = (
            self.db.query(Block)
            .filter(Block.model_id == model_id, Block.is_mineable == True)
            .all()
        )
        net_factor = (1.0 - geological_loss_pct / 100.0) * (1.0 - mining_loss_pct / 100.0) * (1.0 + dilution_pct / 100.0)

        by_bench: Dict[int, Dict[str, Any]] = {}
        totals = {"Measured": 0.0, "Indicated": 0.0, "Inferred": 0.0}
        unestimated_blocks_excluded = 0
        estimated_block_count = 0

        import math as _math

        def _finite_num(v: Any) -> Optional[float]:
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                fv = float(v)
                if _math.isfinite(fv):
                    return fv
            return None

        for b in blocks:
            raw_val = None
            if cutoff_field:
                if isinstance(b.quality_vector, dict) and cutoff_field in b.quality_vector:
                    raw_val = b.quality_vector[cutoff_field]
                elif b.primary_field == cutoff_field:
                    raw_val = b.primary_value
                val = _finite_num(raw_val)
                # Strict GEO-02: NEVER let unrelated finite quality fields qualify a block
                # whose requested cutoff_field is missing or NaN!
                if val is None:
                    unestimated_blocks_excluded += 1
                    continue
            else:
                if b.estimation_method == "unestimated":
                    unestimated_blocks_excluded += 1
                    continue
                if b.primary_field and isinstance(b.quality_vector, dict) and b.primary_field in b.quality_vector:
                    raw_val = b.quality_vector[b.primary_field]
                else:
                    raw_val = b.primary_value
                val = _finite_num(raw_val)
                if val is None:
                    unestimated_blocks_excluded += 1
                    continue

            if min_cutoff is not None and val < min_cutoff:
                continue
            if max_cutoff is not None and val > max_cutoff:
                continue
            estimated_block_count += 1

            vol = float(b.volume_bcm or (model.block_size_x * model.block_size_y * model.block_size_z))
            dens = float(b.density or density_default)
            insitu_t = float(b.tonnes or (vol * dens))
            rec_t = insitu_t * net_factor

            ns = b.num_samples or 0
            if ns >= 4:
                cat = "Measured"
            elif ns >= 2:
                cat = "Indicated"
            else:
                cat = "Inferred"
            totals[cat] += rec_t

            row = by_bench.setdefault(
                b.k,
                {
                    "bench_k": b.k,
                    "elevation_rl": round(float(b.centroid_z), 2),
                    "block_count": 0,
                    "insitu_volume_bcm": 0.0,
                    "insitu_tonnes": 0.0,
                    "recoverable_tonnes": 0.0,
                    "_q_num": {},
                    "_q_den": 0.0,
                },
            )
            row["block_count"] += 1
            row["insitu_volume_bcm"] += vol
            row["insitu_tonnes"] += insitu_t
            row["recoverable_tonnes"] += rec_t
            row["_q_den"] += insitu_t
            if val is not None:
                row["_q_num"]["primary"] = row["_q_num"].get("primary", 0.0) + val * insitu_t
            for qk, qv in (b.quality_vector or {}).items():
                fv = _finite_num(qv)
                if fv is not None:
                    row["_q_num"][qk] = row["_q_num"].get(qk, 0.0) + fv * insitu_t

        bench_rows = []
        for k_idx in sorted(by_bench.keys(), reverse=True):
            r = by_bench[k_idx]
            den = r.pop("_q_den") or 1.0
            q_num = r.pop("_q_num")
            r["insitu_volume_bcm"] = round(r["insitu_volume_bcm"], 1)
            r["insitu_tonnes"] = round(r["insitu_tonnes"], 1)
            r["recoverable_tonnes"] = round(r["recoverable_tonnes"], 1)
            r["qualities"] = {k: round(v / den, 3) for k, v in q_num.items()}
            bench_rows.append(r)

        return {
            "model_id": model_id,
            "model_name": model.name,
            "classification_basis": "sample_count_mineral_resource_estimate",
            "is_regulatory_reserve": False,
            "regulatory_disclaimer": (
                "Mineral Resource estimate grouped by sample count only — requires Competent Person "
                "sign-off and modifying factor economics before reporting as Reserves."
            ),
            "estimated_block_count": estimated_block_count,
            "unestimated_blocks_excluded": unestimated_blocks_excluded,
            "classification_tonnes": {k: round(v, 1) for k, v in totals.items()},
            "total_insitu_tonnes": round(sum(r["insitu_tonnes"] for r in bench_rows), 1),
            "total_recoverable_tonnes": round(sum(r["recoverable_tonnes"] for r in bench_rows), 1),
            "benches": bench_rows,
        }


def get_block_model_service(db: Session) -> BlockModelService:
    """Get a block model service instance."""
    return BlockModelService(db)
