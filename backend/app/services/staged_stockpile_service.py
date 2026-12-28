"""
Staged Stockpile Service - Section 3.12 of Enterprise Specification

Multi-pile stockpile management providing:
- State machine transitions (Building → Full → Depleting → Empty)
- BuildSpec progression logic
- Quality convergence rules
- Integration with scheduling engine
"""

from typing import List, Dict, Tuple, Optional
from sqlalchemy.orm import Session
from dataclasses import dataclass
from datetime import datetime
import uuid

from ..domain.models_staged_stockpile import (
    StagedStockpileConfig, BuildSpec, StagedPileState, StagedPileTransaction
)
from ..domain.models_flow import FlowNode
from ..domain.models_parcel import Parcel
from ..services.quality_service import QualityService, quality_service


@dataclass
class PileStatus:
    """Current status of a single pile in a staged stockpile."""
    pile_index: int
    pile_name: str
    state: str  # Building, Full, Depleting, Empty
    current_tonnes: float
    target_tonnes: float
    current_quality: Dict[str, float]
    build_spec_name: Optional[str]
    progress_percent: float


@dataclass
class StagedStockpileStatus:
    """Overall status of a staged stockpile."""
    node_id: str
    node_name: str
    number_of_piles: int
    total_tonnes: float
    piles: List[PileStatus]
    building_pile_index: Optional[int]
    depleting_pile_index: Optional[int]
    active_build_spec: Optional[str]


@dataclass
class MaterialAcceptResult:
    """Result of attempting to accept material."""
    accepted: bool
    pile_index: int
    tonnes_accepted: float
    reason: str


class StagedStockpileService:
    """
    Manages multi-pile staged stockpiles with state machine logic.
    
    State Machine:
    - Empty: Awaiting build spec assignment
    - Building: Actively accepting material
    - Full: At target tonnage, awaiting reclaim
    - Depleting: Being reclaimed
    
    Transitions:
    - Empty → Building: When assigned a new build spec
    - Building → Full: When target tonnage reached
    - Full → Depleting: When reclaim begins
    - Depleting → Empty: When pile is empty
    """
    
    def __init__(self, db: Session):
        self.db = db
    
    # -------------------------------------------------------------------------
    # Status Queries
    # -------------------------------------------------------------------------
    
    def get_staged_stockpile_status(
        self, 
        node_id: str
    ) -> Optional[StagedStockpileStatus]:
        """Get comprehensive status of a staged stockpile."""
        node = self.db.query(FlowNode)\
            .filter(FlowNode.node_id == node_id)\
            .first()
        
        if not node or node.node_type != "StagedStockpile":
            return None
        
        # Get config via query since relationship was removed
        config = self.db.query(StagedStockpileConfig)\
            .filter(StagedStockpileConfig.node_id == node_id)\
            .first()
        
        if not config:
            return None
        
        # Get pile states
        pile_states = self.db.query(StagedPileState)\
            .filter(StagedPileState.staged_config_id == config.config_id)\
            .order_by(StagedPileState.pile_index)\
            .all()
        
        piles = []
        building_index = None
        depleting_index = None
        total_tonnes = 0.0
        
        for ps in pile_states:
            # Get build spec if assigned
            build_spec = None
            target_tonnes = 0.0
            if ps.current_build_spec_id:
                build_spec = self.db.query(BuildSpec)\
                    .filter(BuildSpec.spec_id == ps.current_build_spec_id)\
                    .first()
                if build_spec:
                    target_tonnes = build_spec.target_tonnes
            
            progress = (ps.current_tonnes / target_tonnes * 100) if target_tonnes > 0 else 0.0
            
            piles.append(PileStatus(
                pile_index=ps.pile_index,
                pile_name=ps.pile_name or f"Pile {ps.pile_index + 1}",
                state=ps.state,
                current_tonnes=ps.current_tonnes,
                target_tonnes=target_tonnes,
                current_quality=ps.current_quality_vector or {},
                build_spec_name=build_spec.build_name if build_spec else None,
                progress_percent=round(progress, 1)
            ))
            
            total_tonnes += ps.current_tonnes
            
            if ps.state == "Building":
                building_index = ps.pile_index
            elif ps.state == "Depleting":
                depleting_index = ps.pile_index
        
        # Get active build spec
        active_spec = None
        if building_index is not None and piles:
            active_spec = piles[building_index].build_spec_name
        
        return StagedStockpileStatus(
            node_id=node_id,
            node_name=node.name,
            number_of_piles=config.number_of_piles,
            total_tonnes=total_tonnes,
            piles=piles,
            building_pile_index=building_index,
            depleting_pile_index=depleting_index,
            active_build_spec=active_spec
        )
    
    # -------------------------------------------------------------------------
    # Material Acceptance
    # -------------------------------------------------------------------------
    
    def accept_material(
        self,
        node_id: str,
        quantity_tonnes: float,
        quality_vector: Dict[str, float],
        source_reference: str = None,
        period_id: str = None
    ) -> MaterialAcceptResult:
        """
        Accept material into the staged stockpile.
        
        Material goes to the pile in "Building" state.
        Checks quality against build spec if convergence rules apply.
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

        config = self.db.query(StagedStockpileConfig)\
            .filter(StagedStockpileConfig.node_id == node_id)\
            .first()
        
        if not config:
            return MaterialAcceptResult(
                accepted=False,
                pile_index=-1,
                tonnes_accepted=0,
                reason="Staged stockpile config not found"
            )
        
        # SIX-20: Resolve candidate building pile / pending BuildSpec READ-ONLY first;
        # validate quantity & capacity BEFORE any DB mutation or flush!
        building_pile = self.db.query(StagedPileState)\
            .filter(StagedPileState.staged_config_id == config.config_id)\
            .filter(StagedPileState.state == "Building")\
            .first()
        pending_spec = None
        if not building_pile:
            candidate_empty = self.db.query(StagedPileState)\
                .filter(StagedPileState.staged_config_id == config.config_id)\
                .filter(StagedPileState.state == "Empty")\
                .order_by(StagedPileState.pile_index.asc())\
                .first()
            if candidate_empty:
                pending_spec = self.db.query(BuildSpec)\
                    .filter(BuildSpec.staged_config_id == config.config_id)\
                    .filter(BuildSpec.status == "Pending")\
                    .order_by(BuildSpec.sequence)\
                    .first()
            if candidate_empty and pending_spec:
                building_pile = candidate_empty
        
        if not building_pile:
            return MaterialAcceptResult(
                accepted=False,
                pile_index=-1,
                tonnes_accepted=0,
                reason="No pile in Building state"
            )
        
        # Get build spec for capacity check (use candidate pending_spec if not yet assigned)
        build_spec = pending_spec
        if build_spec is None and building_pile.current_build_spec_id:
            build_spec = self.db.query(BuildSpec)\
                .filter(BuildSpec.spec_id == building_pile.current_build_spec_id)\
                .first()
        
        # Check capacity (explicit 0.0 means zero capacity, NOT unlimited — FLOW-08)
        max_capacity = None
        if build_spec and build_spec.max_capacity_tonnes is not None:
            max_capacity = build_spec.max_capacity_tonnes
        elif config.default_pile_capacity_tonnes is not None:
            max_capacity = config.default_pile_capacity_tonnes
        elif build_spec and build_spec.target_tonnes is not None:
            max_capacity = build_spec.target_tonnes

        if max_capacity is not None:
            available = max_capacity - building_pile.current_tonnes
            if available <= 1e-6:
                return MaterialAcceptResult(
                    accepted=False,
                    pile_index=building_pile.pile_index,
                    tonnes_accepted=0,
                    reason="Pile at capacity"
                )
            if quantity_tonnes > available + 1e-6:
                return MaterialAcceptResult(
                    accepted=False,
                    pile_index=building_pile.pile_index,
                    tonnes_accepted=0,
                    reason=f"Exceeds available pile capacity ({available:.2f}t)"
                )

        # All validations passed — NOW mutate pile state & assign pending BuildSpec atomically!
        if pending_spec is not None:
            building_pile.current_build_spec_id = pending_spec.spec_id
            pending_spec.status = "Active"
            self._transition_pile(building_pile, "Building", f"Assigned to {pending_spec.build_name}")

        # Compute cumulative field assay coverage strictly within the CURRENT build cycle (FLOW-R2)
        all_txs = (
            self.db.query(StagedPileTransaction)
            .filter(StagedPileTransaction.pile_state_id == building_pile.state_id)
            .order_by(StagedPileTransaction.transaction_time.asc(), StagedPileTransaction.transaction_id.asc())
            .all()
        )
        last_deplete_idx = -1
        for i_tx, tx_row in enumerate(all_txs):
            if (
                tx_row.transaction_type == "Reclaim"
                and float(tx_row.pile_tonnes_after or 0.0) <= 1e-6
            ):
                last_deplete_idx = i_tx
        prior_additions = [
            tx_row
            for tx_row in all_txs[last_deplete_idx + 1 :]
            if tx_row.transaction_type == "Addition"
        ]
        prior_cov: Dict[str, float] = {}
        if building_pile.current_tonnes > 0 and prior_additions:
            import math as _math

            all_tx_fields = set()
            for tx in prior_additions:
                if isinstance(tx.quality_vector, dict):
                    all_tx_fields.update(tx.quality_vector.keys())
            tot_tx_t = sum(max(0.0, float(tx.tonnes or 0.0)) for tx in prior_additions)
            if tot_tx_t > 0:
                for fn in all_tx_fields:
                    m_t = 0.0
                    for tx in prior_additions:
                        qv_tx = tx.quality_vector or {}
                        raw_v = qv_tx.get(fn)
                        if (
                            raw_v is not None
                            and isinstance(raw_v, (int, float))
                            and not isinstance(raw_v, bool)
                            and _math.isfinite(float(raw_v))
                        ):
                            m_t += max(0.0, float(tx.tonnes or 0.0))
                    prior_cov[fn] = min(1.0, m_t / tot_tx_t)

        # Blend quality and propagate coverage (never pass None when current_tonnes > 0)
        new_quality, field_coverage = quality_service.calculate_incremental_blend_with_coverage(
            building_pile.current_quality_vector or {},
            building_pile.current_tonnes,
            quality_vector,
            quantity_tonnes,
            existing_coverage=prior_cov if building_pile.current_tonnes > 0 else {},
        )

        # Update pile state
        building_pile.current_tonnes += quantity_tonnes
        building_pile.current_quality_vector = new_quality
        building_pile.updated_at = datetime.utcnow()

        # Record transaction
        transaction = StagedPileTransaction(
            transaction_id=str(uuid.uuid4()),
            pile_state_id=building_pile.state_id,
            transaction_type="Addition",
            period_id=period_id,
            tonnes=quantity_tonnes,
            quality_vector=quality_vector,
            source_reference=source_reference,
            pile_tonnes_after=building_pile.current_tonnes,
            pile_quality_after=new_quality
        )
        self.db.add(transaction)

        # Check explicit BuildSpec switching_rule (period_end fires even if below target — FLOW-09)
        if build_spec:
            rule = (build_spec.switching_rule or "tonnage_reached").strip().lower()
            quality_ok = True
            if build_spec.quality_targets:
                chk = quality_service.evaluate_constraints(
                    new_quality,
                    build_spec.quality_targets,
                    field_coverage=field_coverage,
                )
                quality_ok = chk.is_compliant
            reached_target = building_pile.current_tonnes >= build_spec.target_tonnes
            if rule == "period_end" and build_spec.planned_end_period_id and period_id == build_spec.planned_end_period_id:
                if reached_target and quality_ok:
                    reason = "Target tonnage and planned end period reached"
                elif reached_target:
                    reason = "Planned end period reached (off-spec quality warning)"
                else:
                    reason = (
                        f"Planned end period reached under target "
                        f"({building_pile.current_tonnes:.1f}/{build_spec.target_tonnes:.1f}t warning)"
                    )
                self._transition_pile(building_pile, "Full", reason)
                build_spec.status = "Complete"
                self.db.flush()
                self._assign_next_build_spec(config)
            elif reached_target:
                if rule == "manual":
                    reason = "Target tonnage reached; awaiting manual BuildSpec completion"
                elif rule == "period_end":
                    reason = "Target tonnage reached; awaiting planned end period"
                elif rule == "quality_met":
                    if not quality_ok:
                        reason = "Target tonnage reached; awaiting BuildSpec quality compliance"
                    else:
                        reason = "Target tonnage reached and BuildSpec quality met"
                        self._transition_pile(building_pile, "Full", reason)
                        build_spec.status = "Complete"
                        self.db.flush()
                        self._assign_next_build_spec(config)
                elif rule in {"tonnage_reached", "target_tonnes", "tonnage"}:
                    reason = (
                        "Target tonnage reached and BuildSpec quality met"
                        if quality_ok
                        else "Target tonnage reached (off-spec quality warning)"
                    )
                    self._transition_pile(building_pile, "Full", reason)
                    build_spec.status = "Complete"
                    self.db.flush()
                    self._assign_next_build_spec(config)
                else:
                    reason = f"Unsupported switching_rule '{build_spec.switching_rule}'; pile kept open"
            else:
                reason = "Material accepted"
        else:
            reason = "Material accepted"
        
        self.db.commit()
        
        return MaterialAcceptResult(
            accepted=True,
            pile_index=building_pile.pile_index,
            tonnes_accepted=quantity_tonnes,
            reason=reason
        )
    
    # -------------------------------------------------------------------------
    # Material Reclaim
    # -------------------------------------------------------------------------
    
    def reclaim_material(
        self,
        node_id: str,
        quantity_tonnes: float,
        period_id: str = None
    ) -> Tuple[float, Dict[str, float], str]:
        """
        Reclaim material from the depleting pile.
        
        Returns:
            Tuple of (tonnes_reclaimed, quality, message)
        """
        import math as _math
        try:
            qty_f = float(quantity_tonnes)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Reclaim quantity must be a finite positive number.") from exc
        if isinstance(quantity_tonnes, bool) or not isinstance(quantity_tonnes, (int, float)) or not _math.isfinite(qty_f) or qty_f <= 0:
            raise ValueError("Reclaim quantity must be a finite positive number.")
        quantity_tonnes = qty_f

        config = self.db.query(StagedStockpileConfig)\
            .filter(StagedStockpileConfig.node_id == node_id)\
            .first()
        
        if not config:
            return 0, {}, "Config not found"
        
        # SIX-20: Resolve depleting or candidate Full pile READ-ONLY first; validate before mutating!
        depleting_pile = self.db.query(StagedPileState)\
            .filter(StagedPileState.staged_config_id == config.config_id)\
            .filter(StagedPileState.state == "Depleting")\
            .first()
        transition_from_full = False
        if not depleting_pile:
            # Check for Full pile to transition (FIFO order — FLOW-R1)
            full_pile = self.db.query(StagedPileState)\
                .filter(StagedPileState.staged_config_id == config.config_id)\
                .filter(StagedPileState.state == "Full")\
                .order_by(StagedPileState.last_state_change.asc(), StagedPileState.pile_index.asc())\
                .first()
            
            if full_pile:
                depleting_pile = full_pile
                transition_from_full = True
            else:
                return 0, {}, "No pile available for reclaim"
        
        available = depleting_pile.current_tonnes
        if quantity_tonnes > available + 1e-6:
            raise ValueError(
                f"Over-reclaim rejected: requested {quantity_tonnes:.2f}t exceeds available {available:.2f}t."
            )
        if transition_from_full:
            self._transition_pile(depleting_pile, "Depleting", "Reclaim started")
        reclaim = min(quantity_tonnes, available)
        
        reclaim_quality = depleting_pile.current_quality_vector or {}
        
        # Update pile
        depleting_pile.current_tonnes -= reclaim
        depleting_pile.updated_at = datetime.utcnow()
        
        # Record transaction
        transaction = StagedPileTransaction(
            transaction_id=str(uuid.uuid4()),
            pile_state_id=depleting_pile.state_id,
            transaction_type="Reclaim",
            period_id=period_id,
            tonnes=reclaim,
            quality_vector=reclaim_quality,
            pile_tonnes_after=depleting_pile.current_tonnes,
            pile_quality_after=depleting_pile.current_quality_vector
        )
        self.db.add(transaction)
        
        # Check if empty → transition (<= 1e-6 threshold with dust zeroing), flush, start new build (FLOW-R1)
        if depleting_pile.current_tonnes <= 1e-6:
            depleting_pile.current_tonnes = 0.0
            self._transition_pile(depleting_pile, "Empty", "Pile depleted")
            depleting_pile.current_quality_vector = {}
            depleting_pile.current_build_spec_id = None
            self.db.flush()
            # Try to assign new build spec
            self._assign_next_build_spec(config)
        
        self.db.commit()
        
        return reclaim, reclaim_quality, "Material reclaimed"
    
    # -------------------------------------------------------------------------
    # State Machine
    # -------------------------------------------------------------------------
    
    def _transition_pile(
        self,
        pile: StagedPileState,
        new_state: str,
        reason: str
    ):
        """Transition a pile to a new state."""
        pile.state = new_state
        pile.last_state_change = datetime.utcnow()
        pile.state_change_reason = reason
    
    def _assign_next_build_spec(self, config: StagedStockpileConfig):
        """Assign the next pending build spec to an empty pile (single-Building invariant, FLOW-R1)."""
        existing_building = self.db.query(StagedPileState)\
            .filter(StagedPileState.staged_config_id == config.config_id)\
            .filter(StagedPileState.state == "Building")\
            .first()
        if existing_building is not None:
            return

        # Find empty pile (lowest pile_index deterministically)
        empty_pile = self.db.query(StagedPileState)\
            .filter(StagedPileState.staged_config_id == config.config_id)\
            .filter(StagedPileState.state == "Empty")\
            .order_by(StagedPileState.pile_index.asc())\
            .first()
        
        if not empty_pile:
            return  # No empty pile available
        
        # Find next pending build spec
        next_spec = self.db.query(BuildSpec)\
            .filter(BuildSpec.staged_config_id == config.config_id)\
            .filter(BuildSpec.status == "Pending")\
            .order_by(BuildSpec.sequence)\
            .first()
        
        if not next_spec:
            return  # No pending specs
        
        # Assign and transition
        empty_pile.current_build_spec_id = next_spec.spec_id
        next_spec.status = "Active"
        self._transition_pile(empty_pile, "Building", f"Assigned to {next_spec.build_name}")
    
    def start_pile_reclaim(self, node_id: str, pile_index: int) -> Tuple[bool, str]:
        """
        Manually start reclaim on a full pile.
        Transitions pile from Full → Depleting.
        """
        config = self.db.query(StagedStockpileConfig)\
            .filter(StagedStockpileConfig.node_id == node_id)\
            .first()
        
        if not config:
            return False, "Config not found"
        
        pile = self.db.query(StagedPileState)\
            .filter(StagedPileState.staged_config_id == config.config_id)\
            .filter(StagedPileState.pile_index == pile_index)\
            .first()
        
        if not pile:
            return False, "Pile not found"
        
        if pile.state != "Full":
            return False, f"Pile is {pile.state}, not Full"

        active_dep = self.db.query(StagedPileState)\
            .filter(StagedPileState.staged_config_id == config.config_id)\
            .filter(StagedPileState.state == "Depleting")\
            .first()
        if active_dep is not None:
            return False, f"Pile {active_dep.pile_index} is already Depleting"
        
        self._transition_pile(pile, "Depleting", "Manual reclaim started")
        self.db.commit()
        
        return True, "Reclaim started"
    
    # -------------------------------------------------------------------------
    # Initialization
    # -------------------------------------------------------------------------
    
    def initialize_pile_states(self, config_id: str, num_piles: int):
        """Create initial pile state records for a config."""
        for i in range(num_piles):
            existing = self.db.query(StagedPileState)\
                .filter(StagedPileState.staged_config_id == config_id)\
                .filter(StagedPileState.pile_index == i)\
                .first()
            
            if not existing:
                pile = StagedPileState(
                    state_id=str(uuid.uuid4()),
                    staged_config_id=config_id,
                    pile_index=i,
                    pile_name=f"Pile {i + 1}",
                    state="Empty",
                    current_tonnes=0.0,
                    current_quality_vector={}
                )
                self.db.add(pile)
        
        self.db.commit()
