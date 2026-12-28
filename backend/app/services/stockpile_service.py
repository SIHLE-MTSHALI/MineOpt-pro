"""
Stockpile Service - Section 3.11 of Enterprise Specification

Comprehensive stockpile management providing:
- Multiple reclaim methods (FIFO, LIFO, BlendedProportional)
- Parcel-tracked inventory
- Inventory balance tracking per period
- Capacity constraint enforcement
- Integration with quality blending
"""

from typing import Any, List, Dict, Tuple, Optional
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified
from dataclasses import dataclass, field
from datetime import datetime
import uuid

from ..domain.models_calendar import Period
from ..domain.models_flow import FlowNode, StockpileConfig
from ..domain.models_parcel import Parcel
from ..domain.models_resource import MaterialType
from ..domain.models_schedule_results import InventoryBalance
from ..services.quality_service import QualityService, quality_service


@dataclass
class ReclaimResult:
    """Result of a reclaim operation."""
    reclaimed_tonnes: float
    reclaimed_quality: Dict[str, float]
    remaining_tonnes: float
    remaining_quality: Dict[str, float]
    parcels_used: List[str]  # Parcel IDs if parcel-tracked
    warnings: List[str]


@dataclass
class StockpileState:
    """Current state of a stockpile."""
    node_id: str
    name: str
    current_tonnes: float
    current_quality: Dict[str, float]
    capacity_tonnes: Optional[float]
    utilization_percent: float
    parcel_count: int
    inventory_method: str
    quality_coverage: Dict[str, float] = field(default_factory=dict)


@dataclass
class BalanceRecord:
    """Inventory balance for a period."""
    period_id: str
    opening_tonnes: float
    additions_tonnes: float
    reclaim_tonnes: float
    closing_tonnes: float
    closing_quality: Dict[str, float]


class StockpileService:
    """
    Comprehensive stockpile management service.
    
    Supports:
    - FIFO/LIFO/Proportional reclaim methods
    - Parcel-tracked and aggregate inventory
    - Capacity constraints
    - Period-by-period balance tracking
    """
    
    def __init__(self, db: Session):
        self.db = db
    
    # -------------------------------------------------------------------------
    # Stockpile State
    # -------------------------------------------------------------------------
    
    def get_stockpile_state(self, node_id: str) -> Optional[StockpileState]:
        """Get the current state of a stockpile."""
        node = self.db.query(FlowNode)\
            .filter(FlowNode.node_id == node_id)\
            .first()
        
        if not node or node.node_type not in ["Stockpile", "StagedStockpile"]:
            return None
        
        config = node.stockpile_config
        if not config:
            return StockpileState(
                node_id=node_id,
                name=node.name,
                current_tonnes=0.0,
                current_quality={},
                capacity_tonnes=node.capacity_tonnes,
                utilization_percent=0.0,
                parcel_count=0,
                inventory_method="Aggregate"
            )
        
        capacity = (
            config.max_capacity_tonnes
            if config.max_capacity_tonnes is not None
            else node.capacity_tonnes
        )
        current = config.current_inventory_tonnes or 0.0
        utilization = (current / capacity * 100) if (capacity is not None and capacity > 0) else 0.0
        
        # Count parcels if parcel-tracked
        parcel_count = 0
        if config.inventory_method == "ParcelTracked":
            parcel_ids = list(config.parcel_ids or [])
            parcel_count = len(parcel_ids)
        
        return StockpileState(
            node_id=node_id,
            name=node.name,
            current_tonnes=current,
            current_quality=config.current_grade_vector or {},
            capacity_tonnes=capacity,
            utilization_percent=round(utilization, 1),
            parcel_count=parcel_count,
            inventory_method=config.inventory_method or "Aggregate",
            quality_coverage=dict(config.current_quality_coverage or {}),
        )
    
    # -------------------------------------------------------------------------
    # Dump Material
    # -------------------------------------------------------------------------
    
    def dump_material(
        self,
        node_id: str,
        quantity_tonnes: float,
        quality_vector: Dict[str, float],
        source_reference: Optional[str] = None,
        period_id: Optional[str] = None,
        create_parcel: bool = False,
        material_type_id: Optional[str] = None,
    ) -> Tuple[bool, str, Dict]:
        """
        Deposit material onto a stockpile.
        
        Args:
            node_id: Target stockpile node
            quantity_tonnes: Amount to deposit
            quality_vector: Quality of material
            source_reference: Optional source tracking
            period_id: Scheduling period context
            create_parcel: Whether to create a parcel record
            
        Returns:
            Tuple of (success, message, updated_state)
        """
        import math as _math
        try:
            qty_f = float(quantity_tonnes)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Quantity must be a finite positive number") from exc
        if isinstance(quantity_tonnes, bool) or not isinstance(quantity_tonnes, (int, float)) or not _math.isfinite(qty_f) or qty_f <= 0:
            raise ValueError("Quantity must be a finite positive number")
        quantity_tonnes = qty_f
        if not isinstance(quality_vector, dict):
            raise ValueError("quality_vector must be a mapping")
        for _qk, _qv in quality_vector.items():
            if _qv is None:
                continue
            try:
                _qf = float(_qv)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"Non-finite quality value for '{_qk}' is not allowed") from exc
            if isinstance(_qv, bool) or not isinstance(_qv, (int, float)) or not _math.isfinite(_qf):
                raise ValueError(f"Non-finite quality value for '{_qk}' is not allowed")

        node = self.db.query(FlowNode)\
            .filter(FlowNode.node_id == node_id)\
            .first()
        
        if not node:
            return False, "Stockpile not found", {}
        if (node.node_type or "").strip().lower().replace("_", "") not in {"stockpile", "stagedstockpile", "rom"}:
            return False, f"Node '{node.name}' (type={node.node_type}) is not a stockpile node", {}
        
        config = node.stockpile_config
        if not config:
            # Auto-create config
            config = StockpileConfig(
                config_id=str(uuid.uuid4()),
                node_id=node_id,
                inventory_method="Aggregate"
            )
            self.db.add(config)
            self.db.flush()

        # Check capacity (explicit 0.0 means zero capacity, NOT unlimited — FLOW-08)
        current = config.current_inventory_tonnes or 0.0
        capacity = (
            config.max_capacity_tonnes
            if config.max_capacity_tonnes is not None
            else node.capacity_tonnes
        )

        if capacity is not None and (current + quantity_tonnes) > capacity + 1e-6:
            overflow = (current + quantity_tonnes) - capacity
            return False, f"Capacity exceeded by {overflow:.0f}t", {}
        
        # Calculate new blended quality with PERSISTED coverage tracking (H-04, FLOW-R5)
        existing_cov = dict(config.current_quality_coverage) if isinstance(config.current_quality_coverage, dict) else None
        if current > 0.0 and existing_cov is None:
            existing_cov = {}
        new_quality, field_cov = quality_service.calculate_incremental_blend_with_coverage(
            config.current_grade_vector or {},
            current,
            quality_vector,
            quantity_tonnes,
            existing_coverage=existing_cov,
        )
        
        # Update state
        config.current_inventory_tonnes = current + quantity_tonnes
        config.current_grade_vector = new_quality
        config.current_quality_coverage = field_cov
        flag_modified(config, "current_grade_vector")
        flag_modified(config, "current_quality_coverage")
        
        # Create parcel if tracked
        if create_parcel or config.inventory_method == "ParcelTracked":
            site_id = node.network.site_id if node.network else None
            resolved_mat_id = material_type_id
            if not resolved_mat_id:
                mat_q = self.db.query(MaterialType)
                if site_id:
                    mat_q = mat_q.filter(MaterialType.site_id == site_id)
                first_mat = mat_q.first()
                if first_mat:
                    resolved_mat_id = first_mat.material_type_id
                elif site_id:
                    fallback_mat = MaterialType(
                        material_type_id=str(uuid.uuid4()),
                        site_id=site_id,
                        name="Default ROM",
                        category="Coal",
                    )
                    self.db.add(fallback_mat)
                    self.db.flush()
                    resolved_mat_id = fallback_mat.material_type_id

            parcel = Parcel(
                parcel_id=str(uuid.uuid4()),
                site_id=site_id or "",
                source_reference=source_reference or f"dump:{node_id}",
                period_available_from=period_id,
                quantity_tonnes=quantity_tonnes,
                material_type_id=resolved_mat_id or "",
                quality_vector=quality_vector,
                status="InStockpile",
                created_at=datetime.utcnow()
            )
            self.db.add(parcel)
            
            # Copy-on-write assignment + flag_modified so JSON change persists on commit
            parcel_ids = list(config.parcel_ids or [])
            parcel_ids.append(parcel.parcel_id)
            config.parcel_ids = parcel_ids
            flag_modified(config, "parcel_ids")
            self.db.flush()
            active_parcels = (
                self.db.query(Parcel)
                .filter(Parcel.parcel_id.in_(parcel_ids))
                .all()
            )
            config.current_quality_coverage = self._recompute_parcel_coverage(active_parcels)
            flag_modified(config, "current_quality_coverage")
        
        self.db.commit()
        
        return True, "Material deposited", {
            "node_id": node_id,
            "current_tonnes": config.current_inventory_tonnes,
            "current_quality": config.current_grade_vector,
            "quality_coverage": config.current_quality_coverage or {},
        }
    
    # -------------------------------------------------------------------------
    # Reclaim Material
    # -------------------------------------------------------------------------
    
    def reclaim_material(
        self,
        node_id: str,
        quantity_tonnes: float,
        reclaim_method: str = "FIFO",
        period_id: Optional[str] = None
    ) -> ReclaimResult:
        """
        Reclaim material from a stockpile.
        
        Args:
            node_id: Source stockpile node
            quantity_tonnes: Amount to reclaim
            reclaim_method: FIFO, LIFO, or BlendedProportional
            period_id: Scheduling period context
            
        Returns:
            ReclaimResult with reclaimed quality and updated state
        """
        import math as _math
        try:
            qty_f = float(quantity_tonnes)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Reclaim quantity must be a finite positive number.") from exc
        if isinstance(quantity_tonnes, bool) or not isinstance(quantity_tonnes, (int, float)) or not _math.isfinite(qty_f) or qty_f <= 0:
            raise ValueError("Reclaim quantity must be a finite positive number.")
        quantity_tonnes = qty_f

        node = self.db.query(FlowNode)\
            .filter(FlowNode.node_id == node_id)\
            .first()
        
        if not node:
            return ReclaimResult(
                reclaimed_tonnes=0,
                reclaimed_quality={},
                remaining_tonnes=0,
                remaining_quality={},
                parcels_used=[],
                warnings=["Stockpile not found"]
            )
        
        config = node.stockpile_config
        if not config:
            return ReclaimResult(
                reclaimed_tonnes=0,
                reclaimed_quality={},
                remaining_tonnes=0,
                remaining_quality={},
                parcels_used=[],
                warnings=["No stockpile configuration"]
            )
        
        current = config.current_inventory_tonnes or 0.0
        current_quality = config.current_grade_vector or {}

        # Reject over-reclaim instead of silently clamping away inventory errors
        if quantity_tonnes > current + 1e-6:
            raise ValueError(
                f"Over-reclaim rejected: requested {quantity_tonnes:.2f}t exceeds available {current:.2f}t."
            )
        if quantity_tonnes > current:
            quantity_tonnes = current
        
        # Choose reclaim method
        if config.inventory_method == "ParcelTracked":
            result = self._reclaim_parcel_tracked(
                config, quantity_tonnes, reclaim_method
            )
        else:
            result = self._reclaim_aggregate(
                config, quantity_tonnes, current, current_quality
            )
        
        self.db.commit()
        return result
    
    def _reclaim_aggregate(
        self,
        config: StockpileConfig,
        quantity: float,
        current: float,
        current_quality: Dict[str, float]
    ) -> ReclaimResult:
        """Reclaim from aggregate (non-parcel-tracked) stockpile."""
        # For aggregate, reclaimed quality = current quality
        reclaimed_quality = current_quality.copy()
        
        remaining = current - quantity
        if remaining <= 1e-9:
            remaining = 0.0
            config.current_grade_vector = {}
            config.current_quality_coverage = {}
            flag_modified(config, "current_grade_vector")
            flag_modified(config, "current_quality_coverage")
        
        # Update config
        config.current_inventory_tonnes = remaining
        
        return ReclaimResult(
            reclaimed_tonnes=quantity,
            reclaimed_quality=reclaimed_quality,
            remaining_tonnes=remaining,
            remaining_quality=config.current_grade_vector or {},
            parcels_used=[],
            warnings=[]
        )
    
    @staticmethod
    def _recompute_parcel_coverage(parcels: List[Parcel]) -> Dict[str, float]:
        """Compute exact tonnage-weighted assay coverage across remaining positive-tonne parcels (SIX-19)."""
        import math as _math

        active = [p for p in parcels if float(p.quantity_tonnes or 0.0) > 1e-9]
        total_t = sum(float(p.quantity_tonnes or 0.0) for p in active)
        if total_t <= 1e-9:
            return {}
        assayed_t: Dict[str, float] = {}
        for p in active:
            qty = float(p.quantity_tonnes or 0.0)
            qv = p.quality_vector if isinstance(p.quality_vector, dict) else {}
            for k, v in qv.items():
                if (
                    v is not None
                    and isinstance(v, (int, float))
                    and not isinstance(v, bool)
                    and _math.isfinite(float(v))
                ):
                    assayed_t[k] = assayed_t.get(k, 0.0) + qty
        return {k: round(min(1.0, max(0.0, t / total_t)), 6) for k, t in assayed_t.items()}

    def _reclaim_parcel_tracked(
        self,
        config: StockpileConfig,
        quantity: float,
        method: str
    ) -> ReclaimResult:
        """Reclaim from parcel-tracked stockpile."""
        parcel_ids = list(config.parcel_ids or [])
        
        if not parcel_ids:
            return ReclaimResult(
                reclaimed_tonnes=0,
                reclaimed_quality={},
                remaining_tonnes=config.current_inventory_tonnes or 0,
                remaining_quality=config.current_grade_vector or {},
                parcels_used=[],
                warnings=["No parcels in stockpile"]
            )
        
        # Fetch parcels
        parcels = self.db.query(Parcel)\
            .filter(Parcel.parcel_id.in_(parcel_ids))\
            .all()
        
        # Sort based on method
        if method == "LIFO":
            parcels.sort(key=lambda p: p.created_at or datetime.min, reverse=True)
        elif method == "FIFO":
            parcels.sort(key=lambda p: p.created_at or datetime.min)
        # BlendedProportional takes proportionally from all
        
        reclaimed_parcels = []
        reclaimed_sources = []
        remaining_to_reclaim = quantity
        
        if method == "BlendedProportional":
            # Take proportionally from all parcels
            total_available = sum(p.quantity_tonnes for p in parcels)
            if total_available + 1e-6 < quantity:
                raise ValueError(
                    f"Partial reclaim shortfall: requested {quantity:.2f}t exceeds "
                    f"tracked parcel inventory {total_available:.2f}t."
                )
            if total_available > 0:
                ratio = min(quantity / total_available, 1.0)
                
                for parcel in parcels:
                    take = parcel.quantity_tonnes * ratio
                    reclaimed_parcels.append({
                        'quantity_tonnes': take,
                        'quality_vector': parcel.quality_vector or {}
                    })
                    reclaimed_sources.append(parcel.parcel_id)
                    parcel.quantity_tonnes -= take
                    
                    # Preserve depleted parcel history instead of hard-deleting
                    if parcel.quantity_tonnes <= 1e-9:
                        parcel.quantity_tonnes = 0.0
                        parcel.status = "Depleted"
                        if parcel.parcel_id in parcel_ids:
                            parcel_ids.remove(parcel.parcel_id)
        else:
            # Verify tracked parcels cover requested quantity before mutating
            total_available = sum(p.quantity_tonnes for p in parcels)
            if total_available + 1e-6 < quantity:
                raise ValueError(
                    f"Partial reclaim shortfall: requested {quantity:.2f}t exceeds "
                    f"tracked parcel inventory {total_available:.2f}t."
                )
            # FIFO or LIFO - take from sorted order
            for parcel in parcels:
                if remaining_to_reclaim <= 0:
                    break
                
                available = parcel.quantity_tonnes
                take = min(available, remaining_to_reclaim)
                
                reclaimed_parcels.append({
                    'quantity_tonnes': take,
                    'quality_vector': parcel.quality_vector or {}
                })
                reclaimed_sources.append(parcel.parcel_id)
                
                remaining_to_reclaim -= take
                parcel.quantity_tonnes -= take
                
                # Preserve depleted parcel history instead of hard-deleting
                if parcel.quantity_tonnes <= 1e-9:
                    parcel.quantity_tonnes = 0.0
                    parcel.status = "Depleted"
                    if parcel.parcel_id in parcel_ids:
                        parcel_ids.remove(parcel.parcel_id)
        
        # Calculate blended quality of reclaimed material
        if reclaimed_parcels:
            blend_result = quality_service.calculate_blend_quality(reclaimed_parcels)
            reclaimed_quality = blend_result.quality_vector
            reclaimed_tonnes = blend_result.total_tonnes
        else:
            reclaimed_quality = {}
            reclaimed_tonnes = 0
        
        # Update config (copy-on-write JSON flag)
        config.parcel_ids = list(parcel_ids)
        flag_modified(config, "parcel_ids")
        config.current_inventory_tonnes = sum(
            p.quantity_tonnes for p in parcels if p.parcel_id in parcel_ids
        )
        
        # Recalculate remaining quality AND coverage (SIX-19)
        remaining_parcels = [p for p in parcels if p.parcel_id in parcel_ids]
        if remaining_parcels:
            remaining_sources = [{
                'quantity_tonnes': p.quantity_tonnes,
                'quality_vector': p.quality_vector or {}
            } for p in remaining_parcels]
            remaining_blend = quality_service.calculate_blend_quality(remaining_sources)
            config.current_grade_vector = remaining_blend.quality_vector
            config.current_quality_coverage = self._recompute_parcel_coverage(remaining_parcels)
        else:
            config.current_grade_vector = {}
            config.current_quality_coverage = {}
        flag_modified(config, "current_grade_vector")
        flag_modified(config, "current_quality_coverage")
        
        return ReclaimResult(
            reclaimed_tonnes=reclaimed_tonnes,
            reclaimed_quality=reclaimed_quality,
            remaining_tonnes=config.current_inventory_tonnes,
            remaining_quality=config.current_grade_vector,
            parcels_used=reclaimed_sources,
            warnings=[]
        )
    
    # -------------------------------------------------------------------------
    # Inventory Balance Tracking
    # -------------------------------------------------------------------------
    
    def create_balance_record(
        self,
        schedule_version_id: str,
        period_id: str,
        node_id: str,
        opening_tonnes: float,
        additions_tonnes: float,
        reclaim_tonnes: float,
        closing_quality: Dict[str, float]
    ) -> InventoryBalance:
        """Create an inventory balance record for a period (rejects non-finite & negative closing inventory)."""
        import math as _math
        for _lbl, _val in (("opening_tonnes", opening_tonnes), ("additions_tonnes", additions_tonnes), ("reclaim_tonnes", reclaim_tonnes)):
            try:
                _fv = float(_val)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"{_lbl} must be a finite non-negative number") from exc
            if isinstance(_val, bool) or not isinstance(_val, (int, float)) or not _math.isfinite(_fv) or _fv < 0.0:
                raise ValueError(f"{_lbl} must be a finite non-negative number")
        opening_tonnes = float(opening_tonnes)
        additions_tonnes = float(additions_tonnes)
        reclaim_tonnes = float(reclaim_tonnes)
        if closing_quality is not None and not isinstance(closing_quality, dict):
            raise ValueError("closing_quality must be a mapping or None")
        if isinstance(closing_quality, dict):
            for _qk, _qv in closing_quality.items():
                if _qv is None:
                    continue
                try:
                    _qf = float(_qv)
                except (TypeError, ValueError, OverflowError) as exc:
                    raise ValueError(f"Non-finite closing quality value for '{_qk}'") from exc
                if isinstance(_qv, bool) or not isinstance(_qv, (int, float)) or not _math.isfinite(_qf):
                    raise ValueError(f"Non-finite closing quality value for '{_qk}'")
        closing_tonnes = opening_tonnes + additions_tonnes - reclaim_tonnes
        if not _math.isfinite(closing_tonnes):
            raise ValueError("Closing inventory overflowed to a non-finite value")
        if closing_tonnes < -1e-6:
            raise ValueError(
                f"Closing inventory cannot be negative (opening={opening_tonnes:.2f}, "
                f"additions={additions_tonnes:.2f}, reclaim={reclaim_tonnes:.2f}, closing={closing_tonnes:.2f})."
            )
        if closing_tonnes < 0:
            closing_tonnes = 0.0
        
        balance = InventoryBalance(
            balance_id=str(uuid.uuid4()),
            schedule_version_id=schedule_version_id,
            period_id=period_id,
            node_id=node_id,
            opening_tonnes=opening_tonnes,
            additions_tonnes=additions_tonnes,
            reclaim_tonnes=reclaim_tonnes,
            closing_tonnes=closing_tonnes,
            closing_quality_vector=closing_quality
        )
        self.db.add(balance)
        return balance
    
    def get_balance_history(
        self,
        schedule_version_id: str,
        node_id: str
    ) -> List[BalanceRecord]:
        """Get inventory balance history ordered chronologically by Period.start_datetime."""
        rows = (
            self.db.query(InventoryBalance, Period)
            .outerjoin(Period, InventoryBalance.period_id == Period.period_id)
            .filter(InventoryBalance.schedule_version_id == schedule_version_id)
            .filter(InventoryBalance.node_id == node_id)
            .order_by(Period.start_datetime.asc(), InventoryBalance.period_id.asc())
            .all()
        )
        
        return [
            BalanceRecord(
                period_id=b.period_id,
                opening_tonnes=b.opening_tonnes,
                additions_tonnes=b.additions_tonnes,
                reclaim_tonnes=b.reclaim_tonnes,
                closing_tonnes=b.closing_tonnes,
                closing_quality=b.closing_quality_vector or {}
            )
            for b, _ in rows
        ]
    
    def calculate_period_balance(
        self,
        schedule_version_id: str,
        period_id: str,
        node_id: str
    ) -> BalanceRecord:
        """Calculate balance for a specific period using chronological prior state and additions quality."""
        from ..domain.models_schedule_results import FlowResult
        
        target_period = self.db.query(Period).filter(Period.period_id == period_id).first()
        prev_balance = None
        if target_period is not None and target_period.start_datetime is not None:
            prev_row = (
                self.db.query(InventoryBalance, Period)
                .join(Period, InventoryBalance.period_id == Period.period_id)
                .filter(InventoryBalance.schedule_version_id == schedule_version_id)
                .filter(InventoryBalance.node_id == node_id)
                .filter(Period.start_datetime < target_period.start_datetime)
                .order_by(Period.start_datetime.desc())
                .first()
            )
            prev_balance = prev_row[0] if prev_row else None
        else:
            prev_balance = (
                self.db.query(InventoryBalance)
                .filter(InventoryBalance.schedule_version_id == schedule_version_id)
                .filter(InventoryBalance.node_id == node_id)
                .filter(InventoryBalance.period_id < period_id)
                .order_by(InventoryBalance.period_id.desc())
                .first()
            )
        
        opening = prev_balance.closing_tonnes if prev_balance else 0.0
        opening_q = (prev_balance.closing_quality_vector or {}) if prev_balance else {}
        
        # Sum additions (flows TO this node)
        additions = self.db.query(FlowResult)\
            .filter(FlowResult.schedule_version_id == schedule_version_id)\
            .filter(FlowResult.period_id == period_id)\
            .filter(FlowResult.to_node_id == node_id)\
            .all()
        additions_tonnes = sum(f.tonnes for f in additions)
        
        # Sum reclaims (flows FROM this node)
        reclaims = self.db.query(FlowResult)\
            .filter(FlowResult.schedule_version_id == schedule_version_id)\
            .filter(FlowResult.period_id == period_id)\
            .filter(FlowResult.from_node_id == node_id)\
            .all()
        reclaim_tonnes = sum(f.tonnes for f in reclaims)
        
        closing = opening + additions_tonnes - reclaim_tonnes

        # Reclaim-aware closing quality respecting configured FIFO / LIFO / BlendedProportional method
        node = self.db.query(FlowNode).filter(FlowNode.node_id == node_id).first()
        reclaim_method = "FIFO"
        if node and node.stockpile_config and getattr(node.stockpile_config, "reclaim_method", None):
            reclaim_method = node.stockpile_config.reclaim_method

        lots: List[Dict[str, Any]] = []
        if opening > 1e-9:
            lots.append({"quantity_tonnes": float(opening), "quality_vector": dict(opening_q or {})})
        for fr in additions:
            if fr.tonnes and fr.tonnes > 1e-9:
                lots.append({"quantity_tonnes": float(fr.tonnes), "quality_vector": dict(fr.quality_vector or {})})

        if closing <= 1e-6 or not lots:
            closing_quality: Dict[str, float] = {}
        else:
            rem_reclaim = max(0.0, float(reclaim_tonnes))
            if reclaim_method == "BlendedProportional":
                tot_avail = sum(l["quantity_tonnes"] for l in lots)
                keep_ratio = max(0.0, min(1.0, (tot_avail - rem_reclaim) / tot_avail)) if tot_avail > 0 else 0.0
                remaining_lots = [
                    {"quantity_tonnes": l["quantity_tonnes"] * keep_ratio, "quality_vector": l["quality_vector"]}
                    for l in lots
                    if l["quantity_tonnes"] * keep_ratio > 1e-9
                ]
            else:
                ordered = list(reversed(lots)) if reclaim_method == "LIFO" else list(lots)
                remaining_lots = []
                for lot in ordered:
                    if rem_reclaim <= 1e-9:
                        remaining_lots.append(lot)
                    elif lot["quantity_tonnes"] <= rem_reclaim + 1e-9:
                        rem_reclaim -= lot["quantity_tonnes"]
                    else:
                        remaining_lots.append({
                            "quantity_tonnes": lot["quantity_tonnes"] - rem_reclaim,
                            "quality_vector": lot["quality_vector"],
                        })
                        rem_reclaim = 0.0

            blend_sources = [l for l in remaining_lots if l["quantity_tonnes"] > 1e-9 and l["quality_vector"]]
            if blend_sources:
                closing_quality = quality_service.calculate_blend_quality(blend_sources).quality_vector
            else:
                closing_quality = {}
        
        return BalanceRecord(
            period_id=period_id,
            opening_tonnes=opening,
            additions_tonnes=additions_tonnes,
            reclaim_tonnes=reclaim_tonnes,
            closing_tonnes=closing,
            closing_quality=closing_quality
        )
    
    # -------------------------------------------------------------------------
    # Capacity Enforcement
    # -------------------------------------------------------------------------
    
    def check_capacity(
        self,
        node_id: str,
        additional_tonnes: float
    ) -> Tuple[bool, float]:
        """
        Check if stockpile can accept additional material.
        
        Returns:
            Tuple of (can_accept, available_capacity)
        """
        import math as _math
        try:
            add_f = float(additional_tonnes)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("additional_tonnes must be a finite non-negative number") from exc
        if isinstance(additional_tonnes, bool) or not isinstance(additional_tonnes, (int, float)) or not _math.isfinite(add_f) or add_f < 0.0:
            raise ValueError("additional_tonnes must be a finite non-negative number")
        additional_tonnes = add_f
        state = self.get_stockpile_state(node_id)
        if not state:
            return False, 0.0
        
        if state.capacity_tonnes is None:
            # No capacity limit configured
            return True, float('inf')

        available = max(0.0, state.capacity_tonnes - state.current_tonnes)
        can_accept = additional_tonnes <= available + 1e-6

        return can_accept, available
    
    def get_utilization(self, node_id: str) -> float:
        """Get current capacity utilization percentage."""
        state = self.get_stockpile_state(node_id)
        return state.utilization_percent if state else 0.0
