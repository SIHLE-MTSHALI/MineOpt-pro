"""
Flow Network Router — Milestone 6 Fixed ORM Mappings & Optimization API.

Provides complete CRUD for FlowNetworks, FlowNodes, FlowArcs, ArcQualityObjectives,
network layout saving, validation, plus schedule-aligned Material Flow & CHPP
optimization (`POST /flow/optimize`, `GET /flow/results/{schedule_version_id}`).
"""

from typing import Any, Dict, List, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from ..schemas.base import FiniteBaseModel
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from ..database import get_db
from ..domain.models_flow import (
    ArcQualityObjective,
    FlowArc,
    FlowNetwork,
    FlowNode,
    StockpileConfig,
    WashPlantConfig,
)
from ..domain.models_schedule_results import FlowResult, InventoryBalance
from ..domain.models_wash_table import WashPlantOperatingPoint, WashTable, WashTableRow
from ..services.chpp_circuit_service import DEFAULT_CIRCUIT_STAGES, simulate_chpp_circuit
from ..services.material_flow_optimizer import (
    MaterialFlowConfig,
    material_flow_optimizer,
)
from ..services.security import UserContext, assert_site_access, get_current_user

router = APIRouter(prefix="/flow", tags=["Flow Network"])


# =============================================================================
# Schemas
# =============================================================================


class FlowNodeCreate(FiniteBaseModel):
    name: str
    node_type: str  # Source, Stockpile, StagedStockpile, WashPlant, ProductSink, Dump, Crusher
    position_x: Optional[float] = 100.0
    position_y: Optional[float] = 100.0
    capacity: Optional[float] = None
    capacity_tonnes: Optional[float] = None
    feed_capacity_tph: Optional[float] = None
    operating_resource_id: Optional[str] = None
    wash_table_id: Optional[str] = None


class FlowNodeUpdate(FiniteBaseModel):
    name: Optional[str] = None
    node_type: Optional[str] = None
    position_x: Optional[float] = None
    position_y: Optional[float] = None
    capacity: Optional[float] = None
    capacity_tonnes: Optional[float] = None
    feed_capacity_tph: Optional[float] = None


class FlowArcCreate(FiniteBaseModel):
    from_node_id: str
    to_node_id: str
    max_throughput_tph: Optional[float] = None
    capacity_tonnes_per_period: Optional[float] = None
    priority: Optional[int] = 0
    allowed_material_types: Optional[List[str]] = None
    cost_per_tonne: Optional[float] = 0.0
    benefit_per_tonne: Optional[float] = 0.0


class FlowArcUpdate(FiniteBaseModel):
    max_throughput_tph: Optional[float] = None
    capacity_tonnes_per_period: Optional[float] = None
    priority: Optional[int] = None
    allowed_material_types: Optional[List[str]] = None
    cost_per_tonne: Optional[float] = None
    benefit_per_tonne: Optional[float] = None


class QualityObjectiveCreate(FiniteBaseModel):
    quality_field_id: str
    objective_type: Optional[str] = None
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    target_value: Optional[float] = None
    hard_constraint: Optional[bool] = None
    softness: Optional[str] = "Medium"  # Hard | Medium | Soft
    penalty_weight: Optional[float] = 1.0
    tolerance: Optional[float] = 0.0


class NetworkLayout(FiniteBaseModel):
    nodes: List[Dict[str, Any]]
    arcs: List[Dict[str, Any]]


class FlowOptimizeRequest(FiniteBaseModel):
    site_id: str
    schedule_version_id: str
    network_id: Optional[str] = None
    calendar_id: Optional[str] = None
    mode: str = Field("schedule_locked", pattern="^(schedule_locked|co_optimized)$")
    tromp_ep: float = Field(0.04, ge=0.0, le=0.5)
    rd_candidates: Optional[List[float]] = None


class CircuitStagePayload(FiniteBaseModel):
    stage_name: str
    stream_type: str = "dmc"
    feed_fraction: float = 0.25
    cutpoint_rd: Optional[float] = 1.50
    tromp_ep: float = 0.035
    product_moisture_pct: float = 8.5
    bypass_ash_pct: Optional[float] = None
    bypass_cv_mj_kg: Optional[float] = None


class CircuitSimulationRequest(FiniteBaseModel):
    feed_tonnes: float = Field(..., gt=0)
    feed_ash: float = 24.0
    feed_cv: float = 21.5
    feed_moisture_pct: float = 8.0
    wash_table_id: Optional[str] = None
    stages: Optional[List[CircuitStagePayload]] = None


# =============================================================================
# Serializers (Map real ORM attributes to clean JSON shapes)
# =============================================================================


_STAGE_COLUMN_X = {
    "source": 50.0,
    "sourcepit": 50.0,
    "pit": 50.0,
    "crusher": 290.0,
    "stockpile": 540.0,
    "stagedstockpile": 540.0,
    "rom": 540.0,
    "washplant": 800.0,
    "chpp": 800.0,
    "productsink": 1070.0,
    "destination": 1070.0,
    "loadout": 1070.0,
    "dump": 800.0,
}


def _node_coords(node: FlowNode, lane_counters: Optional[Dict[float, int]] = None) -> tuple[float, float]:
    geom = node.location_geometry or {}
    cpos = geom.get("canvas_position")
    if isinstance(cpos, (list, tuple)) and len(cpos) >= 2:
        cx, cy = float(cpos[0] or 0.0), float(cpos[1] or 0.0)
        if abs(cx) <= 5000.0 and abs(cy) <= 5000.0:
            return cx, cy

    pos = geom.get("position")
    if isinstance(pos, (list, tuple)) and len(pos) >= 2:
        px, py = float(pos[0] or 0.0), float(pos[1] or 0.0)
        if abs(px) <= 5000.0 and abs(py) <= 5000.0:
            return px, py

    key = (node.node_type or "").strip().lower().replace("_", "").replace(" ", "")
    col_x = _STAGE_COLUMN_X.get(key, 540.0)
    idx = 0
    if lane_counters is not None:
        idx = lane_counters.get(col_x, 0)
        lane_counters[col_x] = idx + 1
    if key == "dump":
        return col_x, 260.0 + idx * 120.0
    return col_x, 55.0 + idx * 125.0


def _serialize_node(node: FlowNode, lane_counters: Optional[Dict[float, int]] = None) -> Dict[str, Any]:
    px, py = _node_coords(node, lane_counters)
    sc = node.stockpile_config
    wpc = node.wash_plant_config
    return {
        "node_id": node.node_id,
        "network_id": node.network_id,
        "name": node.name,
        "node_type": node.node_type,
        "position_x": px,
        "position_y": py,
        "location_geometry": node.location_geometry,
        "capacity": node.capacity_tonnes,
        "capacity_tonnes": node.capacity_tonnes,
        "feed_capacity_tph": wpc.feed_capacity_tph if wpc else None,
        "wash_table_id": wpc.wash_table_id if wpc else None,
        "current_inventory": sc.current_inventory_tonnes if sc else 0.0,
        "operating_resource_id": node.operating_resource_id,
    }


def _serialize_objective(obj: ArcQualityObjective) -> Dict[str, Any]:
    return {
        "objective_id": obj.objective_id,
        "quality_field_id": obj.quality_field_id,
        "objective_type": obj.objective_type,
        "min_value": obj.min_value,
        "max_value": obj.max_value,
        "target_value": obj.target_value,
        "hard_constraint": obj.hard_constraint,
        "softness": "Hard" if obj.hard_constraint else "Medium",
        "penalty_weight": obj.penalty_weight,
        "tolerance": obj.tolerance,
    }


def _serialize_arc(
    arc: FlowArc, objectives: Optional[List[ArcQualityObjective]] = None
) -> Dict[str, Any]:
    return {
        "arc_id": arc.arc_id,
        "network_id": arc.network_id,
        "from_node_id": arc.from_node_id,
        "to_node_id": arc.to_node_id,
        "capacity_tonnes_per_period": arc.capacity_tonnes_per_period,
        "max_throughput_tph": arc.capacity_tonnes_per_period,
        "priority": arc.priority,
        "allowed_material_types": arc.allowed_material_types,
        "cost_per_tonne": arc.cost_per_tonne,
        "benefit_per_tonne": arc.benefit_per_tonne,
        "is_enabled": arc.is_enabled,
        "quality_objectives": [
            _serialize_objective(o) for o in (objectives if objectives is not None else arc.quality_objectives)
        ],
    }


# =============================================================================
# Network Endpoints
# =============================================================================


@router.get("/networks/{site_id}")
def get_networks_for_site(site_id: str, db: Session = Depends(get_db)):
    networks = db.query(FlowNetwork).filter(FlowNetwork.site_id == site_id).all()
    return [
        {
            "network_id": n.network_id,
            "site_id": n.site_id,
            "name": n.name,
            "description": n.description,
            "is_active": n.is_active,
        }
        for n in networks
    ]


@router.post("/networks")
def create_network(
    site_id: str,
    name: str,
    description: Optional[str] = None,
    db: Session = Depends(get_db),
):
    network = FlowNetwork(
        network_id=str(uuid.uuid4()),
        site_id=site_id,
        name=name,
        description=description,
        is_active=True,
    )
    db.add(network)
    db.commit()
    db.refresh(network)
    return {
        "network_id": network.network_id,
        "site_id": network.site_id,
        "name": network.name,
        "description": network.description,
        "is_active": network.is_active,
    }


@router.get("/networks/{network_id}/full")
def get_network_full(network_id: str, db: Session = Depends(get_db)):
    network = (
        db.query(FlowNetwork).filter(FlowNetwork.network_id == network_id).first()
    )
    if not network:
        raise HTTPException(status_code=404, detail="Network not found")

    nodes = db.query(FlowNode).filter(FlowNode.network_id == network_id).all()
    arcs = db.query(FlowArc).filter(FlowArc.network_id == network_id).all()
    lane_counters: Dict[float, int] = {}
    return {
        "network_id": network.network_id,
        "site_id": network.site_id,
        "name": network.name,
        "description": network.description,
        "is_active": network.is_active,
        "nodes": [_serialize_node(n, lane_counters) for n in nodes],
        "arcs": [_serialize_arc(a) for a in arcs],
    }


@router.delete("/networks/{network_id}")
def delete_network(network_id: str, db: Session = Depends(get_db)):
    network = (
        db.query(FlowNetwork).filter(FlowNetwork.network_id == network_id).first()
    )
    if not network:
        raise HTTPException(status_code=404, detail="Network not found")

    db.delete(network)
    db.commit()
    return {"message": "Network deleted"}


# =============================================================================
# Node Endpoints
# =============================================================================


@router.post("/networks/{network_id}/nodes")
def add_node(network_id: str, node: FlowNodeCreate, db: Session = Depends(get_db)):
    network = (
        db.query(FlowNetwork).filter(FlowNetwork.network_id == network_id).first()
    )
    if not network:
        raise HTTPException(status_code=404, detail="Network not found")

    if node.wash_table_id:
        wt_chk = db.query(WashTable).filter(WashTable.wash_table_id == node.wash_table_id).first()
        if not wt_chk:
            raise HTTPException(status_code=404, detail=f"Wash table '{node.wash_table_id}' not found")
        if str(wt_chk.site_id) != str(network.site_id):
            raise HTTPException(status_code=403, detail="Wash table belongs to a different site")
    cap = node.capacity_tonnes if node.capacity_tonnes is not None else node.capacity
    new_node = FlowNode(
        node_id=str(uuid.uuid4()),
        network_id=network_id,
        name=node.name,
        node_type=node.node_type,
        location_geometry={"position": [node.position_x or 100.0, node.position_y or 100.0, 0.0]},
        capacity_tonnes=cap,
        operating_resource_id=node.operating_resource_id,
    )
    db.add(new_node)
    db.flush()

    if node.node_type in ("WashPlant", "CHPP") and (
        node.feed_capacity_tph is not None or node.wash_table_id is not None
    ):
        db.add(
            WashPlantConfig(
                config_id=str(uuid.uuid4()),
                node_id=new_node.node_id,
                feed_capacity_tph=node.feed_capacity_tph,
                wash_table_id=node.wash_table_id,
            )
        )
    elif node.node_type in ("Stockpile", "StagedStockpile"):
        db.add(
            StockpileConfig(
                config_id=str(uuid.uuid4()),
                node_id=new_node.node_id,
                max_capacity_tonnes=cap,
                current_inventory_tonnes=0.0,
            )
        )

    db.commit()
    db.refresh(new_node)
    return _serialize_node(new_node)


@router.put("/nodes/{node_id}")
def update_node(node_id: str, updates: FlowNodeUpdate, db: Session = Depends(get_db)):
    node = db.query(FlowNode).filter(FlowNode.node_id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")

    if updates.name is not None:
        node.name = updates.name
    if updates.node_type is not None:
        node.node_type = updates.node_type
    if updates.position_x is not None or updates.position_y is not None:
        px, py = _node_coords(node)
        nx = updates.position_x if updates.position_x is not None else px
        ny = updates.position_y if updates.position_y is not None else py
        geom_prev = dict(node.location_geometry or {})
        geom_prev["canvas_position"] = [nx, ny]
        node.location_geometry = geom_prev
        flag_modified(node, "location_geometry")

    cap = updates.capacity_tonnes if updates.capacity_tonnes is not None else updates.capacity
    if cap is not None:
        node.capacity_tonnes = cap
    if updates.feed_capacity_tph is not None:
        wpc = node.wash_plant_config
        if wpc is None:
            wpc = WashPlantConfig(config_id=str(uuid.uuid4()), node_id=node.node_id)
            db.add(wpc)
        wpc.feed_capacity_tph = updates.feed_capacity_tph

    db.commit()
    db.refresh(node)
    return _serialize_node(node)


@router.put("/nodes/{node_id}/position")
def update_node_position(
    node_id: str,
    x: float = Query(..., allow_inf_nan=False),
    y: float = Query(..., allow_inf_nan=False),
    db: Session = Depends(get_db),
):
    node = db.query(FlowNode).filter(FlowNode.node_id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")
    geom_prev = dict(node.location_geometry or {})
    geom_prev["canvas_position"] = [x, y]
    node.location_geometry = geom_prev
    flag_modified(node, "location_geometry")
    db.commit()
    return {"node_id": node_id, "x": x, "y": y}


@router.delete("/nodes/{node_id}")
def delete_node(node_id: str, db: Session = Depends(get_db)):
    node = db.query(FlowNode).filter(FlowNode.node_id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")

    connected_arcs = (
        db.query(FlowArc)
        .filter((FlowArc.from_node_id == node_id) | (FlowArc.to_node_id == node_id))
        .all()
    )
    for arc in connected_arcs:
        db.delete(arc)
    db.delete(node)
    db.commit()
    return {"message": "Node deleted", "arcs_removed": len(connected_arcs)}


# =============================================================================
# Arc Endpoints
# =============================================================================


def _validate_allowed_material_types(
    db: Session, network_id: str, allowed_material_types: Optional[List[str]]
) -> None:
    """Reject any material_type_id in allowed_material_types belonging to another site."""
    if not allowed_material_types:
        return
    from ..domain.models_material import MaterialType

    net_row = db.query(FlowNetwork.site_id).filter(FlowNetwork.network_id == network_id).first()
    if not net_row:
        return
    site_id = str(net_row[0])
    for mt in allowed_material_types:
        if not mt:
            continue
        row = (
            db.query(MaterialType.site_id)
            .filter(MaterialType.material_type_id == mt)
            .first()
        )
        if row and str(row[0]) != site_id:
            raise HTTPException(
                status_code=403,
                detail=f"Material type '{mt}' does not belong to site '{site_id}'",
            )
        if not row:
            raise HTTPException(
                status_code=404,
                detail=f"Material type '{mt}' not found for site '{site_id}'",
            )


@router.post("/networks/{network_id}/arcs")
def add_arc(network_id: str, arc: FlowArcCreate, db: Session = Depends(get_db)):
    network = (
        db.query(FlowNetwork).filter(FlowNetwork.network_id == network_id).first()
    )
    if not network:
        raise HTTPException(status_code=404, detail="Network not found")

    _validate_allowed_material_types(db, network_id, arc.allowed_material_types)

    from_node = db.query(FlowNode).filter(FlowNode.node_id == arc.from_node_id).first()
    to_node = db.query(FlowNode).filter(FlowNode.node_id == arc.to_node_id).first()
    if not from_node or not to_node:
        raise HTTPException(status_code=400, detail="Invalid node references")
    if str(from_node.network_id) != str(network_id) or str(to_node.network_id) != str(network_id):
        raise HTTPException(
            status_code=403,
            detail="Arc endpoints must belong to the specified flow network",
        )

    existing = (
        db.query(FlowArc)
        .filter(
            FlowArc.from_node_id == arc.from_node_id,
            FlowArc.to_node_id == arc.to_node_id,
        )
        .first()
    )
    if existing:
        raise HTTPException(status_code=400, detail="Arc already exists between these nodes")

    cap = (
        arc.capacity_tonnes_per_period
        if arc.capacity_tonnes_per_period is not None
        else arc.max_throughput_tph
    )
    new_arc = FlowArc(
        arc_id=str(uuid.uuid4()),
        network_id=network_id,
        from_node_id=arc.from_node_id,
        to_node_id=arc.to_node_id,
        capacity_tonnes_per_period=cap,
        priority=arc.priority or 0,
        allowed_material_types=arc.allowed_material_types,
        cost_per_tonne=arc.cost_per_tonne or 0.0,
        benefit_per_tonne=arc.benefit_per_tonne or 0.0,
    )
    db.add(new_arc)
    db.commit()
    db.refresh(new_arc)
    return _serialize_arc(new_arc, [])


@router.put("/arcs/{arc_id}")
def update_arc(arc_id: str, updates: FlowArcUpdate, db: Session = Depends(get_db)):
    arc = db.query(FlowArc).filter(FlowArc.arc_id == arc_id).first()
    if not arc:
        raise HTTPException(status_code=404, detail="Arc not found")

    cap = (
        updates.capacity_tonnes_per_period
        if updates.capacity_tonnes_per_period is not None
        else updates.max_throughput_tph
    )
    if cap is not None:
        arc.capacity_tonnes_per_period = cap
    if updates.priority is not None:
        arc.priority = updates.priority
    if updates.allowed_material_types is not None:
        _validate_allowed_material_types(db, arc.network_id, updates.allowed_material_types)
        arc.allowed_material_types = updates.allowed_material_types
    if updates.cost_per_tonne is not None:
        arc.cost_per_tonne = updates.cost_per_tonne
    if updates.benefit_per_tonne is not None:
        arc.benefit_per_tonne = updates.benefit_per_tonne

    db.commit()
    db.refresh(arc)
    return _serialize_arc(arc)


@router.delete("/arcs/{arc_id}")
def delete_arc(arc_id: str, db: Session = Depends(get_db)):
    arc = db.query(FlowArc).filter(FlowArc.arc_id == arc_id).first()
    if not arc:
        raise HTTPException(status_code=404, detail="Arc not found")
    db.delete(arc)
    db.commit()
    return {"message": "Arc deleted"}


# =============================================================================
# Quality Objective Endpoints
# =============================================================================


@router.get("/arcs/{arc_id}/objectives")
def get_arc_objectives(arc_id: str, db: Session = Depends(get_db)):
    objectives = (
        db.query(ArcQualityObjective)
        .filter(ArcQualityObjective.arc_id == arc_id)
        .all()
    )
    return [_serialize_objective(o) for o in objectives]


@router.post("/arcs/{arc_id}/objectives")
def add_arc_objective(
    arc_id: str, objective: QualityObjectiveCreate, db: Session = Depends(get_db)
):
    arc = db.query(FlowArc).filter(FlowArc.arc_id == arc_id).first()
    if not arc:
        raise HTTPException(status_code=404, detail="Arc not found")

    obj_type = objective.objective_type
    if not obj_type:
        if objective.min_value is not None and objective.max_value is not None:
            obj_type = "Range"
        elif objective.max_value is not None:
            obj_type = "Max"
        elif objective.min_value is not None:
            obj_type = "Min"
        else:
            obj_type = "Target"

    is_hard = (
        objective.hard_constraint
        if objective.hard_constraint is not None
        else ((objective.softness or "").strip().lower() == "hard")
    )
    new_obj = ArcQualityObjective(
        objective_id=str(uuid.uuid4()),
        arc_id=arc_id,
        quality_field_id=objective.quality_field_id,
        objective_type=obj_type,
        min_value=objective.min_value,
        max_value=objective.max_value,
        target_value=objective.target_value,
        hard_constraint=is_hard,
        penalty_weight=objective.penalty_weight or 1.0,
        tolerance=objective.tolerance or 0.0,
    )
    db.add(new_obj)
    db.commit()
    db.refresh(new_obj)
    return _serialize_objective(new_obj)


@router.delete("/objectives/{objective_id}")
def delete_objective(objective_id: str, db: Session = Depends(get_db)):
    obj = (
        db.query(ArcQualityObjective)
        .filter(ArcQualityObjective.objective_id == objective_id)
        .first()
    )
    if not obj:
        raise HTTPException(status_code=404, detail="Objective not found")
    db.delete(obj)
    db.commit()
    return {"message": "Objective deleted"}


# =============================================================================
# Layout Bulk Save & Validation
# =============================================================================


@router.post("/networks/{network_id}/layout")
@router.put("/networks/{network_id}/layout")
def save_network_layout(
    network_id: str, layout: NetworkLayout, db: Session = Depends(get_db)
):
    network = (
        db.query(FlowNetwork).filter(FlowNetwork.network_id == network_id).first()
    )
    if not network:
        raise HTTPException(status_code=404, detail="Network not found")

    existing_nodes = {
        n.node_id: n
        for n in db.query(FlowNode).filter(FlowNode.network_id == network_id).all()
    }
    existing_arcs = {
        a.arc_id: a
        for a in db.query(FlowArc).filter(FlowArc.network_id == network_id).all()
    }
    node_id_map: Dict[str, str] = {}

    for node_data in layout.nodes:
        frontend_id = node_data.get("id") or node_data.get("node_id")
        nx = node_data.get("x") or node_data.get("position_x")
        ny = node_data.get("y") or node_data.get("position_y")
        cap = node_data.get("capacity_tonnes", node_data.get("capacity"))
        if frontend_id in existing_nodes:
            node = existing_nodes[frontend_id]
            node.name = node_data.get("name", node.name)
            node.node_type = node_data.get("type") or node_data.get(
                "node_type", node.node_type
            )
            if nx is not None and ny is not None:
                geom_prev = dict(node.location_geometry or {})
                geom_prev["canvas_position"] = [float(nx), float(ny)]
                node.location_geometry = geom_prev
                flag_modified(node, "location_geometry")
            if cap is not None:
                node.capacity_tonnes = cap
            node_id_map[frontend_id] = frontend_id
        else:
            new_id = str(uuid.uuid4())
            new_node = FlowNode(
                node_id=new_id,
                network_id=network_id,
                name=node_data.get("name", "Unnamed"),
                node_type=node_data.get("type")
                or node_data.get("node_type", "Stockpile"),
                location_geometry={"position": [nx or 100.0, ny or 100.0, 0.0]},
                capacity_tonnes=cap,
            )
            db.add(new_node)
            if frontend_id:
                node_id_map[frontend_id] = new_id

    db.flush()

    for arc_data in layout.arcs:
        frontend_id = arc_data.get("id") or arc_data.get("arc_id")
        from_id = arc_data.get("from") or arc_data.get("from_node_id")
        to_id = arc_data.get("to") or arc_data.get("to_node_id")
        backend_from = node_id_map.get(from_id, from_id)
        backend_to = node_id_map.get(to_id, to_id)
        for nid in (backend_from, backend_to):
            if nid and nid not in node_id_map.values():
                node_row = (
                    db.query(FlowNode.network_id)
                    .filter(FlowNode.node_id == nid)
                    .first()
                )
                if not node_row or str(node_row[0]) != str(network_id):
                    raise HTTPException(
                        status_code=403,
                        detail=f"Arc endpoint node '{nid}' does not belong to network '{network_id}'",
                    )
        cap = (
            arc_data.get("capacity_tonnes_per_period")
            or arc_data.get("maxThroughput")
            or arc_data.get("max_throughput_tph")
        )
        if frontend_id in existing_arcs:
            arc = existing_arcs[frontend_id]
            arc.from_node_id = backend_from
            arc.to_node_id = backend_to
            if cap is not None:
                arc.capacity_tonnes_per_period = cap
            arc.priority = arc_data.get("priority", arc.priority)
        else:
            db.add(
                FlowArc(
                    arc_id=str(uuid.uuid4()),
                    network_id=network_id,
                    from_node_id=backend_from,
                    to_node_id=backend_to,
                    capacity_tonnes_per_period=cap,
                    priority=arc_data.get("priority", 0),
                    cost_per_tonne=arc_data.get("cost_per_tonne", 0.0),
                    benefit_per_tonne=arc_data.get("benefit_per_tonne", 0.0),
                )
            )

    db.commit()
    return {"message": "Layout saved", "nodes": len(layout.nodes), "arcs": len(layout.arcs)}


@router.get("/networks/{network_id}/validate")
def validate_network(network_id: str, db: Session = Depends(get_db)):
    nodes = db.query(FlowNode).filter(FlowNode.network_id == network_id).all()
    arcs = db.query(FlowArc).filter(FlowArc.network_id == network_id).all()
    from_ids = {a.from_node_id for a in arcs}
    to_ids = {a.to_node_id for a in arcs}
    connected_ids = from_ids | to_ids
    node_map = {n.node_id: n for n in nodes}
    warnings = []

    for node in nodes:
        if node.node_id not in connected_ids:
            warnings.append(
                {
                    "type": "disconnected_node",
                    "severity": "warning",
                    "node_id": node.node_id,
                    "message": f"Node '{node.name}' is not connected to any arcs",
                }
            )
        if node.node_type in ("Stockpile", "StagedStockpile") and node.capacity_tonnes is None:
            warnings.append(
                {
                    "type": "missing_capacity",
                    "severity": "info",
                    "node_id": node.node_id,
                    "message": f"Stockpile '{node.name}' has no capacity defined",
                }
            )
        if node.node_type in ("Source", "SourcePit") and node.node_id not in from_ids:
            warnings.append(
                {
                    "type": "dead_end_source",
                    "severity": "error",
                    "node_id": node.node_id,
                    "message": f"Source '{node.name}' has no outgoing arcs",
                }
            )
        if node.node_type in ("Destination", "ProductSink", "Loadout") and node.node_id not in to_ids:
            warnings.append(
                {
                    "type": "unreachable_destination",
                    "severity": "error",
                    "node_id": node.node_id,
                    "message": f"Destination '{node.name}' has no incoming arcs",
                }
            )

    for arc in arcs:
        if arc.capacity_tonnes_per_period is None:
            fn = node_map.get(arc.from_node_id)
            tn = node_map.get(arc.to_node_id)
            warnings.append(
                {
                    "type": "missing_arc_capacity",
                    "severity": "info",
                    "arc_id": arc.arc_id,
                    "message": f"Arc '{fn.name if fn else '?'}' -> '{tn.name if tn else '?'}' has no capacity limit",
                }
            )

    return {
        "valid": len([w for w in warnings if w["severity"] == "error"]) == 0,
        "warning_count": len(warnings),
        "warnings": warnings,
    }


# =============================================================================
# Schedule-Aligned Flow, Blending & Wash Plant Optimization Endpoints
# =============================================================================


@router.post("/optimize")
def optimize_material_flow(
    req: FlowOptimizeRequest, db: Session = Depends(get_db)
):
    """Run coupled OR-Tools multi-period flow, stockpile, blend, and CHPP optimization under a durable fenced lock."""
    from ..domain.models_scheduling import ScheduleVersion
    from ..services.job_manager import JobConflictError, job_manager

    cfg = MaterialFlowConfig(
        site_id=req.site_id,
        schedule_version_id=req.schedule_version_id,
        network_id=req.network_id,
        calendar_id=req.calendar_id,
        mode=req.mode,
        tromp_ep=req.tromp_ep,
        rd_candidates=req.rd_candidates or [1.35, 1.45, 1.55, 1.65, 1.75],
    )
    # Validate version exists & is mutable BEFORE acquiring a durable lock row
    ver = db.query(ScheduleVersion).filter(ScheduleVersion.version_id == req.schedule_version_id).first()
    if ver is None:
        raise HTTPException(status_code=404, detail=f"ScheduleVersion '{req.schedule_version_id}' not found")
    if ver.site_id != req.site_id:
        raise HTTPException(status_code=422, detail="Schedule version does not belong to site_id")
    if (ver.status or "").strip().lower() in {"published", "archived"}:
        raise HTTPException(
            status_code=409,
            detail=f"Schedule version '{ver.name}' is {ver.status} and immutable; fork a new draft before re-optimizing material flow.",
        )
    try:
        return job_manager.run_fenced_sync(
            db,
            req.site_id,
            req.schedule_version_id,
            job_type="material_flow",
            runner_fn=lambda cc, hook: material_flow_optimizer.optimize(
                db, cfg, commit=False, cancel_check=cc, solver_register_hook=hook
            ),
        )
    except (PermissionError, JobConflictError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/results/{schedule_version_id}")
def get_flow_optimization_results(
    schedule_version_id: str, db: Session = Depends(get_db)
):
    """Retrieve persisted FlowResult, InventoryBalance, and WashPlantOperatingPoint records."""
    flows = (
        db.query(FlowResult)
        .filter(FlowResult.schedule_version_id == schedule_version_id)
        .all()
    )
    balances = (
        db.query(InventoryBalance)
        .filter(InventoryBalance.schedule_version_id == schedule_version_id)
        .all()
    )
    wp_ops = (
        db.query(WashPlantOperatingPoint)
        .filter(WashPlantOperatingPoint.schedule_version_id == schedule_version_id)
        .all()
    )
    node_names = {
        n.node_id: n.name for n in db.query(FlowNode).all()
    }
    return {
        "schedule_version_id": schedule_version_id,
        "flows": [
            {
                "flow_result_id": f.flow_result_id,
                "period_id": f.period_id,
                "from_node_id": f.from_node_id,
                "to_node_id": f.to_node_id,
                "arc_id": f.arc_id,
                "tonnes": f.tonnes,
                "quality_vector": f.quality_vector,
            }
            for f in flows
        ],
        "inventory_balances": [
            {
                "balance_id": b.balance_id,
                "node_id": b.node_id,
                "node_name": node_names.get(b.node_id, b.node_id),
                "period_id": b.period_id,
                "opening_tonnes": b.opening_tonnes,
                "additions_tonnes": b.additions_tonnes,
                "reclaim_tonnes": b.reclaim_tonnes,
                "closing_tonnes": b.closing_tonnes,
                "closing_quality_vector": b.closing_quality_vector,
                "utilization_percent": b.utilization_percent,
            }
            for b in balances
        ],
        "wash_plant_operating_points": [
            {
                "operating_point_id": op.operating_point_id,
                "plant_node_id": op.plant_node_id,
                "plant_name": node_names.get(op.plant_node_id, op.plant_node_id),
                "period_id": op.period_id,
                "selected_rd_cutpoint": op.selected_rd_cutpoint,
                "yield_fraction": op.yield_fraction,
                "feed_tonnes": op.feed_tonnes,
                "product_tonnes": op.product_tonnes,
                "reject_tonnes": op.reject_tonnes,
                "product_quality_vector": op.product_quality_vector,
            }
            for op in wp_ops
        ],
    }


def _load_wash_table_rows(db: Session, wash_table_id: Optional[str]) -> Optional[List[Dict[str, Any]]]:
    if not wash_table_id:
        return None
    rows = (
        db.query(WashTableRow)
        .filter(WashTableRow.wash_table_id == wash_table_id)
        .order_by(WashTableRow.rd_cutpoint.asc())
        .all()
    )
    if not rows:
        return None
    return [
        {
            "rd_cutpoint": r.rd_cutpoint,
            "cumulative_yield": r.cumulative_yield_fraction,
            "product_quality": r.product_quality_vector or {},
            "reject_quality": r.reject_quality_vector or {},
        }
        for r in rows
    ]


@router.post("/wash-plants/simulate-circuit")
def simulate_generic_chpp_circuit(
    req: CircuitSimulationRequest,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Simulate a multi-stage CHPP circuit (Coarse DMC + Spirals + Flotation + Bypass)."""
    if req.wash_table_id:
        wt = db.query(WashTable).filter(WashTable.wash_table_id == req.wash_table_id).first()
        if not wt:
            raise HTTPException(status_code=404, detail=f"Wash table '{req.wash_table_id}' not found")
        assert_site_access(db, current_user, wt.site_id, resource_type="wash_table", resource_id=wt.wash_table_id)
    wash_rows = _load_wash_table_rows(db, req.wash_table_id)
    stages = (
        [s.model_dump() for s in req.stages]
        if req.stages
        else list(DEFAULT_CIRCUIT_STAGES)
    )
    try:
        res = simulate_chpp_circuit(
            feed_tonnes=req.feed_tonnes,
            feed_ash=req.feed_ash,
            feed_cv=req.feed_cv,
            feed_moisture_pct=req.feed_moisture_pct,
            wash_rows=wash_rows,
            stages=stages,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    res["wash_table_id"] = req.wash_table_id
    res["washability_curve"] = wash_rows or []
    return res


@router.post("/wash-plants/{node_id}/simulate-circuit")
def simulate_node_chpp_circuit(
    node_id: str,
    req: CircuitSimulationRequest,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Simulate a multi-stage CHPP circuit bound to a WashPlant FlowNode."""
    node = db.query(FlowNode).filter(FlowNode.node_id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Wash plant node not found")
    node_site_id = node.network.site_id if node.network else None
    if node_site_id:
        assert_site_access(db, current_user, node_site_id, resource_type="flow_node", resource_id=node_id)
    table_id = req.wash_table_id or (
        node.wash_plant_config.wash_table_id if node.wash_plant_config else None
    )
    if table_id:
        wt = db.query(WashTable).filter(WashTable.wash_table_id == table_id).first()
        if not wt:
            raise HTTPException(status_code=404, detail=f"Wash table '{table_id}' not found")
        assert_site_access(db, current_user, wt.site_id, resource_type="wash_table", resource_id=wt.wash_table_id)
        if node_site_id and wt.site_id != node_site_id:
            raise HTTPException(
                status_code=403,
                detail="Wash table belongs to a different site than the wash plant node",
            )
    wash_rows = _load_wash_table_rows(db, table_id)
    stages = (
        [s.model_dump() for s in req.stages]
        if req.stages
        else list(DEFAULT_CIRCUIT_STAGES)
    )
    try:
        res = simulate_chpp_circuit(
            feed_tonnes=req.feed_tonnes,
            feed_ash=req.feed_ash,
            feed_cv=req.feed_cv,
            feed_moisture_pct=req.feed_moisture_pct,
            wash_rows=wash_rows,
            stages=stages,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    res["node_id"] = node_id
    res["node_name"] = node.name
    res["wash_table_id"] = table_id
    res["washability_curve"] = wash_rows or []
    return res


# =============================================================================
# Wave 51: Generalized Multi-Commodity Processing Circuits
# =============================================================================


class ProcessingCircuitCreateRequest(FiniteBaseModel):
    site_id: str
    node_id: Optional[str] = None
    name: str = Field(..., min_length=1, max_length=200)
    circuit_type: str
    description: Optional[str] = None
    parameters: Dict[str, Any] = Field(default_factory=dict)


class ProcessingCircuitSimulateRequest(FiniteBaseModel):
    circuit_id: Optional[str] = None
    site_id: Optional[str] = None
    circuit_type: Optional[str] = None
    feed_tonnes: float = Field(..., ge=0.0)
    feed_quality: Dict[str, float] = Field(default_factory=dict)
    parameters: Optional[Dict[str, Any]] = None


@router.get("/processing-circuits/site/{site_id}")
def list_processing_circuits(
    site_id: str,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """List saved multi-commodity processing circuits for a site."""
    from ..domain.models_processing import ProcessingCircuit

    assert_site_access(db, current_user, site_id, resource_type="site", resource_id=site_id)
    rows = (
        db.query(ProcessingCircuit)
        .filter(ProcessingCircuit.site_id == site_id)
        .order_by(ProcessingCircuit.created_at.desc())
        .all()
    )
    return {
        "site_id": site_id,
        "circuits": [
            {
                "circuit_id": r.circuit_id,
                "site_id": r.site_id,
                "node_id": r.node_id,
                "name": r.name,
                "circuit_type": r.circuit_type,
                "description": r.description,
                "parameters": r.parameters or {},
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ],
    }


@router.post("/processing-circuits", status_code=201)
def create_processing_circuit(
    req: ProcessingCircuitCreateRequest,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Create a generalized processing circuit (DMS/Tromp, Grade-Recovery, Size Split, DSO)."""
    from ..domain.models_processing import ProcessingCircuit, VALID_CIRCUIT_TYPES
    from ..domain.models_core import Site

    assert_site_access(db, current_user, req.site_id, resource_type="site", resource_id=req.site_id)
    if not db.query(Site).filter(Site.site_id == req.site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    ctype = (req.circuit_type or "").strip().lower()
    if ctype not in VALID_CIRCUIT_TYPES:
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported circuit_type '{req.circuit_type}'. Expected one of: {', '.join(VALID_CIRCUIT_TYPES)}",
        )
    if req.node_id:
        node = db.query(FlowNode).filter(FlowNode.node_id == req.node_id).first()
        if not node or not node.network or node.network.site_id != req.site_id:
            raise HTTPException(status_code=403, detail="Flow node does not belong to site")
    row = ProcessingCircuit(
        site_id=req.site_id,
        node_id=req.node_id,
        name=req.name.strip(),
        circuit_type=ctype,
        description=req.description,
        parameters=req.parameters or {},
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {
        "circuit_id": row.circuit_id,
        "site_id": row.site_id,
        "node_id": row.node_id,
        "name": row.name,
        "circuit_type": row.circuit_type,
        "description": row.description,
        "parameters": row.parameters or {},
    }


@router.delete("/processing-circuits/{circuit_id}")
def delete_processing_circuit(
    circuit_id: str,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Delete a processing circuit."""
    from ..domain.models_processing import ProcessingCircuit

    row = db.query(ProcessingCircuit).filter(ProcessingCircuit.circuit_id == circuit_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Processing circuit not found")
    assert_site_access(db, current_user, row.site_id, resource_type="processing_circuit", resource_id=circuit_id)
    db.delete(row)
    db.commit()
    return {"deleted": True, "circuit_id": circuit_id}


@router.post("/processing-circuits/simulate")
def simulate_generalized_processing_circuit(
    req: ProcessingCircuitSimulateRequest,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Simulate a saved or inline generalized processing circuit with post-separation derived formulas."""
    from ..domain.models_processing import ProcessingCircuit
    from ..domain.models_resource import QualityField
    from ..services.processing_circuit_service import simulate_circuit

    ctype = req.circuit_type
    params = dict(req.parameters or {})
    site_id = req.site_id

    if req.circuit_id:
        row = db.query(ProcessingCircuit).filter(ProcessingCircuit.circuit_id == req.circuit_id).first()
        if not row:
            raise HTTPException(status_code=404, detail="Processing circuit not found")
        assert_site_access(db, current_user, row.site_id, resource_type="processing_circuit", resource_id=row.circuit_id)
        site_id = row.site_id
        ctype = ctype or row.circuit_type
        merged_params = dict(row.parameters or {})
        merged_params.update(params)
        params = merged_params
    elif site_id:
        assert_site_access(db, current_user, site_id, resource_type="site", resource_id=site_id)

    site_qfields = (
        db.query(QualityField).filter(QualityField.site_id == site_id).all()
        if site_id
        else None
    )
    if not ctype:
        raise HTTPException(status_code=422, detail="Provide either circuit_id or circuit_type")
    try:
        res = simulate_circuit(
            circuit_type=ctype,
            feed_tonnes=req.feed_tonnes,
            feed_quality=req.feed_quality,
            parameters=params,
            site_quality_fields=site_qfields,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if req.circuit_id:
        res["circuit_id"] = req.circuit_id
    if site_id:
        res["site_id"] = site_id
    return res
