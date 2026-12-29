"""
Wash Table Router - API endpoints for wash tables and wash plants

Provides endpoints for:
- Wash table CRUD operations
- Row interpolation
- Cutpoint selection analysis
- Plant processing simulation
"""

import csv
import io
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy.orm import Session
from ..database import get_db
from ..domain.models_wash_table import WashTable, WashTableRow, WashPlantOperatingPoint
from ..domain.models_flow import WashPlantConfig, FlowNode, FlowNetwork
from ..services.security import UserContext, get_current_user, scope_query_to_user_sites
from ..services.wash_plant_service import WashPlantService
from pydantic import BaseModel, field_validator
from ..schemas.base import FiniteBaseModel
from typing import Any, List, Optional, Dict
import uuid

router = APIRouter(prefix="/wash-plants", tags=["Wash Plants"])


# =============================================================================
# Pydantic Models
# =============================================================================

class WashTableCreate(FiniteBaseModel):
    """Request body for creating a wash table."""
    site_id: str
    table_name: str
    source_description: Optional[str] = None
    table_type: str = "Cumulative"  # Cumulative or Incremental


class WashTableRowCreate(FiniteBaseModel):
    """Request body for adding a row to a wash table."""
    rd_cutpoint: float
    cumulative_yield: float
    product_quality_vector: Dict[str, float]
    reject_quality_vector: Optional[Dict[str, float]] = None
    sequence: Optional[int] = None

    @field_validator("rd_cutpoint", "cumulative_yield", mode="before")
    @classmethod
    def _reject_bool_scalar(cls, v: Any) -> Any:
        if isinstance(v, bool):
            raise ValueError("Boolean values are not allowed for numeric fields")
        return v

    @field_validator("product_quality_vector", "reject_quality_vector", mode="before")
    @classmethod
    def _reject_bool_in_vector(cls, v: Any) -> Any:
        if isinstance(v, dict):
            for k, val in v.items():
                if isinstance(val, bool):
                    raise ValueError(f"Boolean value is not allowed for quality field '{k}'")
        return v


class WashTableRowsUpdate(FiniteBaseModel):
    """Request body to replace all rows in a wash table."""
    rows: List[Dict]


class InterpolateRequest(FiniteBaseModel):
    """Request for interpolation at a cutpoint."""
    rd_cutpoint: float


class TargetQualityRequest(FiniteBaseModel):
    """Request for target quality cutpoint selection."""
    target_field: str
    target_value: float
    target_type: str = "Max"  # Max, Min, Target
    feed_tonnes: float = 1000.0


class OptimizerRequest(FiniteBaseModel):
    """Request for optimizer cutpoint selection."""
    feed_tonnes: float
    product_price_per_tonne: float
    reject_cost_per_tonne: float = 0.0
    quality_penalties: Optional[List[Dict]] = None


class ProcessFeedRequest(FiniteBaseModel):
    """Request to process material through a wash plant."""
    feed_tonnes: float
    feed_quality: Dict[str, float]
    period_id: Optional[str] = None
    schedule_version_id: Optional[str] = None


class WashPlantConfigUpdate(FiniteBaseModel):
    """Request body for updating wash plant runtime parameters."""
    feed_capacity_tph: Optional[float] = None
    cutpoint_selection_mode: Optional[str] = None
    yield_adjustment_factor: Optional[float] = None


# =============================================================================
# Wash Table CRUD
# =============================================================================

@router.get("/tables/site/{site_id}")
def get_wash_tables(site_id: str, db: Session = Depends(get_db)):
    """Get all wash tables for a site."""
    tables = db.query(WashTable)\
        .filter(WashTable.site_id == site_id)\
        .all()
    
    return {
        "site_id": site_id,
        "tables": [
            {
                "table_id": t.wash_table_id,
                "table_name": t.name,
                "source_description": t.source_reference,
                "table_type": t.table_format,
                "row_count": len(t.rows) if t.rows else 0
            }
            for t in tables
        ]
    }


@router.get("/tables/{table_id}")
def get_wash_table(table_id: str, db: Session = Depends(get_db)):
    """Get a wash table with all rows."""
    table = db.query(WashTable)\
        .filter(WashTable.wash_table_id == table_id)\
        .first()
    
    if not table:
        raise HTTPException(status_code=404, detail="Wash table not found")
    
    rows = sorted(table.rows, key=lambda r: r.rd_cutpoint) if table.rows else []
    
    return {
        "table_id": table.wash_table_id,
        "table_name": table.name,
        "source_description": table.source_reference,
        "table_type": table.table_format,
        "rows": [
            {
                "row_id": r.row_id,
                "rd_cutpoint": r.rd_cutpoint,
                "cumulative_yield": r.cumulative_yield_fraction,
                "product_quality": r.product_quality_vector,
                "reject_quality": r.reject_quality_vector
            }
            for r in rows
        ]
    }


@router.post("/tables")
def create_wash_table(table: WashTableCreate, db: Session = Depends(get_db)):
    """Create a new wash table."""
    db_table = WashTable(
        wash_table_id=str(uuid.uuid4()),
        site_id=table.site_id,
        name=table.table_name,
        source_reference=table.source_description,
        table_format=table.table_type
    )
    db.add(db_table)
    db.commit()
    db.refresh(db_table)
    
    return {
        "table_id": db_table.wash_table_id,
        "table_name": db_table.name,
        "message": "Wash table created"
    }


@router.post("/tables/{table_id}/rows")
def add_table_row(table_id: str, row: WashTableRowCreate, db: Session = Depends(get_db)):
    """Add a row to a wash table."""
    table = db.query(WashTable)\
        .filter(WashTable.wash_table_id == table_id)\
        .first()
    
    if not table:
        raise HTTPException(status_code=404, detail="Wash table not found")

    if row.rd_cutpoint <= 0:
        raise HTTPException(status_code=422, detail="rd_cutpoint must be > 0")
    if not (0.0 <= row.cumulative_yield <= 1.0):
        raise HTTPException(status_code=422, detail="cumulative_yield must be in [0, 1]")
    _pct_keys = {"ash", "moisture", "sulphur", "sulfur", "volatile", "fc", "fixed_carbon", "feed_ash_min", "feed_ash_max"}
    for vec_name, vec in (
        ("product_quality_vector", row.product_quality_vector or {}),
        ("reject_quality_vector", row.reject_quality_vector or {}),
    ):
        for k, v in vec.items():
            if isinstance(v, bool) or v < 0:
                raise HTTPException(status_code=422, detail=f"{vec_name}['{k}'] must be a non-negative number")
            kl = str(k).strip().lower()
            if kl in _pct_keys and v > 100.0:
                raise HTTPException(status_code=422, detail=f"{vec_name}['{k}'] must be in [0, 100]")
            if kl in {"cv", "calorific_value"} and v > 40.0:
                raise HTTPException(status_code=422, detail=f"{vec_name}['{k}'] must be in [0, 40]")
    rej_vec = {str(k).strip().lower(): v for k, v in (row.reject_quality_vector or {}).items()}
    if "feed_ash_min" in rej_vec and "feed_ash_max" in rej_vec and rej_vec["feed_ash_min"] > rej_vec["feed_ash_max"]:
        raise HTTPException(status_code=422, detail="reject_quality_vector['feed_ash_min'] cannot exceed 'feed_ash_max'")
    
    db_row = WashTableRow(
        row_id=str(uuid.uuid4()),
        wash_table_id=table_id,
        rd_cutpoint=row.rd_cutpoint,
        cumulative_yield_fraction=row.cumulative_yield,
        product_quality_vector=row.product_quality_vector,
        reject_quality_vector=row.reject_quality_vector,
        sequence=row.sequence
    )
    db.add(db_row)
    db.commit()
    
    return {"row_id": db_row.row_id, "message": "Row added"}


@router.put("/tables/{table_id}/rows")
def replace_table_rows(table_id: str, payload: WashTableRowsUpdate, db: Session = Depends(get_db)):
    """Replace all rows in a wash table."""
    table = db.query(WashTable)\
        .filter(WashTable.wash_table_id == table_id)\
        .first()

    if not table:
        raise HTTPException(status_code=404, detail="Wash table not found")

    import math as _math

    def _req_finite(raw_val: Any, label: str, row_idx: int, allow_none: bool = False, default: float = 0.0) -> Optional[float]:
        if raw_val is None or (isinstance(raw_val, str) and raw_val.strip() == ""):
            return None if allow_none else default
        if isinstance(raw_val, bool):
            raise HTTPException(status_code=422, detail=f"Row {row_idx + 1} field '{label}' must be a finite number")
        try:
            fv = float(raw_val)
        except (TypeError, ValueError, OverflowError) as exc:
            raise HTTPException(status_code=422, detail=f"Row {row_idx + 1} field '{label}' has invalid numeric value '{raw_val}'") from exc
        if not _math.isfinite(fv):
            raise HTTPException(status_code=422, detail=f"Row {row_idx + 1} field '{label}' must be finite (got '{raw_val}')")
        return fv

    # Validate ALL rows BEFORE deleting existing table rows so invalid/NaN input never wipes data (SEC-8-01).
    prepared_rows = []
    for index, row in enumerate(payload.rows):
        rd_cut = _req_finite(row.get("rd_cutpoint", index + 1), "rd_cutpoint", index, default=float(index + 1))
        if rd_cut is None or rd_cut <= 0.0:
            raise HTTPException(status_code=422, detail=f"Row {index + 1} rd_cutpoint must be positive")
        py_raw = row.get("product_yield")
        has_py = py_raw is not None and not (isinstance(py_raw, str) and py_raw.strip() == "")
        if has_py:
            raw_y = _req_finite(py_raw, "product_yield", index, default=0.0)
            if raw_y is None or not (0.0 <= raw_y <= 100.0):
                raise HTTPException(status_code=422, detail=f"Row {index + 1} product_yield must be in [0, 100]")
            cum_y = raw_y / 100.0
        else:
            raw_y = _req_finite(row.get("cumulative_yield"), "cumulative_yield", index, default=0.0)
            if raw_y is None or not (0.0 <= raw_y <= 1.0):
                raise HTTPException(status_code=422, detail=f"Row {index + 1} cumulative_yield must be in [0, 1]")
            cum_y = raw_y
        p_ash = _req_finite(row.get("product_ash", 0), "product_ash", index, default=0.0)
        p_cv = _req_finite(row.get("product_cv", 0), "product_cv", index, default=0.0)
        r_ash = _req_finite(row.get("reject_ash", 0), "reject_ash", index, default=0.0)
        f_min = _req_finite(row.get("feed_ash_min"), "feed_ash_min", index, allow_none=True)
        f_max = _req_finite(row.get("feed_ash_max"), "feed_ash_max", index, allow_none=True)
        if p_ash is not None and not (0.0 <= p_ash <= 100.0):
            raise HTTPException(status_code=422, detail=f"Row {index + 1} product_ash must be in [0, 100]")
        if p_cv is not None and not (0.0 <= p_cv <= 40.0):
            raise HTTPException(status_code=422, detail=f"Row {index + 1} product_cv must be in [0, 40]")
        if r_ash is not None and not (0.0 <= r_ash <= 100.0):
            raise HTTPException(status_code=422, detail=f"Row {index + 1} reject_ash must be in [0, 100]")
        if f_min is not None and not (0.0 <= f_min <= 100.0):
            raise HTTPException(status_code=422, detail=f"Row {index + 1} feed_ash_min must be in [0, 100]")
        if f_max is not None and not (0.0 <= f_max <= 100.0):
            raise HTTPException(status_code=422, detail=f"Row {index + 1} feed_ash_max must be in [0, 100]")
        if f_min is not None and f_max is not None and f_min > f_max:
            raise HTTPException(status_code=422, detail=f"Row {index + 1} feed_ash_min cannot exceed feed_ash_max")
        prepared_rows.append(
            WashTableRow(
                row_id=str(uuid.uuid4()),
                wash_table_id=table_id,
                rd_cutpoint=rd_cut,
                cumulative_yield_fraction=cum_y,
                product_quality_vector={"Ash": p_ash, "CV": p_cv},
                reject_quality_vector={"Ash": r_ash, "feed_ash_min": f_min, "feed_ash_max": f_max},
                sequence=index,
            )
        )

    db.query(WashTableRow)\
        .filter(WashTableRow.wash_table_id == table_id)\
        .delete()

    for db_row in prepared_rows:
        db.add(db_row)

    db.commit()
    return {"message": "Rows replaced", "row_count": len(prepared_rows)}


@router.post("/tables/{table_id}/import-csv")
async def import_wash_table_csv(
    table_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """Import float-sink washability rows from a CSV file, replacing existing rows."""
    table = (
        db.query(WashTable)
        .filter(WashTable.wash_table_id == table_id)
        .first()
    )
    if not table:
        raise HTTPException(status_code=404, detail="Wash table not found")

    max_bytes = 25 * 1024 * 1024
    chunks = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail="CSV upload exceeds 25 MB limit")
        chunks.append(chunk)
    raw_bytes = b"".join(chunks)
    text = raw_bytes.decode("utf-8-sig", errors="replace").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Uploaded CSV file is empty")

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise HTTPException(status_code=400, detail="CSV missing header row")

    import math as _math
    parsed_rows = []
    for idx, raw_row in enumerate(reader):
        norm = {
            str(k).strip().lower(): v.strip()
            for k, v in raw_row.items()
            if k is not None and isinstance(v, str)
        }

        def _pick(*keys, default=None):
            for k in keys:
                val = norm.get(k)
                if val is not None and val != "":
                    try:
                        fv = float(val)
                    except (TypeError, ValueError, OverflowError) as exc:
                        raise HTTPException(
                            status_code=422,
                            detail=f"Row {idx + 1} column '{k}' has invalid numeric value '{val}'",
                        ) from exc
                    if not _math.isfinite(fv):
                        raise HTTPException(
                            status_code=422,
                            detail=f"Row {idx + 1} column '{k}' has non-finite value '{val}'",
                        )
                    return fv
            return default

        rd = _pick("rd_cutpoint", "rd", "sg", "density", "float_rd")
        yld = _pick("cumulative_yield", "cumulative_yield_fraction", "yield", "yield_pct", "product_yield")
        if rd is None or yld is None:
            continue
        if rd <= 0.0:
            raise HTTPException(status_code=422, detail=f"Row {idx + 1} rd_cutpoint must be positive")
        if yld < 0.0:
            raise HTTPException(status_code=422, detail=f"Row {idx + 1} cumulative_yield cannot be negative")
        if yld > 1.0:
            if yld > 100.0:
                raise HTTPException(status_code=422, detail=f"Row {idx + 1} cumulative_yield exceeds 100%")
            yld = yld / 100.0
        yld = max(0.0, min(1.0, yld))

        ash = _pick("product_ash", "ash", "ash_pct")
        cv = _pick("product_cv", "cv", "cv_mj_kg", "calorific_value")
        rej_ash = _pick("reject_ash", "sink_ash")
        moist = _pick("moisture", "moisture_pct")
        sulphur = _pick("sulphur", "sulfur", "s_pct")

        if ash is not None and not (0.0 <= ash <= 100.0):
            raise HTTPException(status_code=422, detail=f"Row {idx + 1} product_ash must be in [0, 100]")
        if rej_ash is not None and not (0.0 <= rej_ash <= 100.0):
            raise HTTPException(status_code=422, detail=f"Row {idx + 1} reject_ash must be in [0, 100]")
        if moist is not None and not (0.0 <= moist <= 100.0):
            raise HTTPException(status_code=422, detail=f"Row {idx + 1} moisture must be in [0, 100]")
        if cv is not None and not (0.0 <= cv <= 40.0):
            raise HTTPException(status_code=422, detail=f"Row {idx + 1} product_cv must be in [0, 40]")
        if sulphur is not None and not (0.0 <= sulphur <= 100.0):
            raise HTTPException(status_code=422, detail=f"Row {idx + 1} sulphur must be in [0, 100]")

        prod_q = {}
        if ash is not None:
            prod_q["Ash"] = round(ash, 3)
        if cv is not None:
            prod_q["CV"] = round(cv, 3)
        if moist is not None:
            prod_q["Moisture"] = round(moist, 3)
        if sulphur is not None:
            prod_q["Sulphur"] = round(sulphur, 3)
        rej_q = {"Ash": round(rej_ash, 3)} if rej_ash is not None else {}

        parsed_rows.append(
            {
                "rd": float(rd),
                "yield": float(yld),
                "prod_q": prod_q,
                "rej_q": rej_q,
                "seq": idx,
            }
        )

    if not parsed_rows:
        raise HTTPException(
            status_code=400,
            detail="No valid float-sink rows found. Expected columns like rd_cutpoint, cumulative_yield, product_ash, product_cv.",
        )

    parsed_rows.sort(key=lambda r: r["rd"])
    db.query(WashTableRow).filter(WashTableRow.wash_table_id == table_id).delete()

    created = []
    for seq_idx, pr in enumerate(parsed_rows):
        db_row = WashTableRow(
            row_id=str(uuid.uuid4()),
            wash_table_id=table_id,
            rd_cutpoint=pr["rd"],
            cumulative_yield_fraction=pr["yield"],
            product_quality_vector=pr["prod_q"],
            reject_quality_vector=pr["rej_q"],
            sequence=seq_idx,
        )
        db.add(db_row)
        created.append(
            {
                "row_id": db_row.row_id,
                "rd_cutpoint": db_row.rd_cutpoint,
                "cumulative_yield": db_row.cumulative_yield_fraction,
                "product_quality": db_row.product_quality_vector,
                "reject_quality": db_row.reject_quality_vector,
            }
        )

    db.commit()
    return {
        "table_id": table_id,
        "table_name": table.name,
        "rows_imported": len(created),
        "rows": created,
    }


@router.delete("/tables/{table_id}")
def delete_wash_table(table_id: str, db: Session = Depends(get_db)):
    """Delete a wash table."""
    table = db.query(WashTable)\
        .filter(WashTable.wash_table_id == table_id)\
        .first()
    
    if not table:
        raise HTTPException(status_code=404, detail="Wash table not found")
    
    # Delete rows first
    db.query(WashTableRow)\
        .filter(WashTableRow.wash_table_id == table_id)\
        .delete()
    
    db.delete(table)
    db.commit()
    
    return {"message": f"Wash table '{table.name}' deleted"}


# =============================================================================
# Interpolation & Analysis
# =============================================================================

@router.post("/tables/{table_id}/interpolate")
def interpolate_at_rd(
    table_id: str, 
    request: InterpolateRequest, 
    db: Session = Depends(get_db)
):
    """Interpolate wash table at a specific RD cutpoint."""
    service = WashPlantService(db)
    yield_frac, prod_qual, reject_qual = service.interpolate_wash_table(
        table_id, request.rd_cutpoint
    )
    
    return {
        "rd_cutpoint": request.rd_cutpoint,
        "yield_fraction": yield_frac,
        "product_quality": prod_qual,
        "reject_quality": reject_qual
    }


@router.post("/tables/{table_id}/find-cutpoint-target")
def find_cutpoint_for_target(
    table_id: str,
    request: TargetQualityRequest,
    db: Session = Depends(get_db)
):
    """Find optimal RD cutpoint to achieve target quality."""
    service = WashPlantService(db)
    result = service.select_cutpoint_target_quality(
        table_id=table_id,
        target_field=request.target_field,
        target_value=request.target_value,
        target_type=request.target_type,
        feed_tonnes=request.feed_tonnes
    )
    
    return {
        "selected_rd": result.cutpoint_rd,
        "yield_fraction": result.yield_fraction,
        "product_tonnes": result.product_tonnes,
        "reject_tonnes": result.reject_tonnes,
        "product_quality": result.product_quality,
        "selection_mode": result.selection_mode,
        "rationale": result.rationale,
        "feasible": result.feasible,
        "violations": result.violations,
    }


@router.post("/tables/{table_id}/optimize-cutpoint")
def optimize_cutpoint(
    table_id: str,
    request: OptimizerRequest,
    db: Session = Depends(get_db)
):
    """Find optimal RD cutpoint based on economic analysis."""
    service = WashPlantService(db)
    result, analysis = service.select_cutpoint_optimizer(
        table_id=table_id,
        feed_tonnes=request.feed_tonnes,
        product_price=request.product_price_per_tonne,
        reject_cost=request.reject_cost_per_tonne,
        quality_penalties=request.quality_penalties
    )
    
    return {
        "optimal_cutpoint": analysis.optimal_cutpoint,
        "yield_fraction": result.yield_fraction,
        "product_tonnes": result.product_tonnes,
        "reject_tonnes": result.reject_tonnes,
        "product_quality": result.product_quality,
        "selection_rationale": analysis.selection_rationale,
        "analysis_points": analysis.analyses[:10]  # Top 10 for brevity
    }


# =============================================================================
# Plant Processing
# =============================================================================

@router.get("/nodes")
def get_wash_plant_nodes(
    site_id: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Get all wash plant nodes scoped to the user's authorized sites."""
    query = (
        db.query(FlowNode)
        .join(FlowNetwork, FlowNode.network_id == FlowNetwork.network_id)
        .filter(FlowNode.node_type == "WashPlant")
    )
    query = scope_query_to_user_sites(
        query,
        FlowNetwork.site_id,
        current_user,
        site_id=site_id,
        db=db,
    )
    
    nodes = query.all()
    
    return {
        "wash_plants": [
            {
                "node_id": n.node_id,
                "name": n.name,
                "has_config": n.wash_plant_config is not None
            }
            for n in nodes
        ]
    }


@router.get("/site/{site_id}")
def get_wash_plants_by_site(site_id: str, db: Session = Depends(get_db)):
    """
    Get wash plant configuration for a site.
    
    Returns all WashPlant and Processor type nodes for the given site,
    along with their configurations.
    """
    # Get wash plant nodes (FlowNodes with type 'WashPlant' or 'Processor')
    nodes = db.query(FlowNode)\
        .join(FlowNetwork)\
        .filter(FlowNetwork.site_id == site_id)\
        .filter(FlowNode.node_type.in_(["WashPlant", "Processor"]))\
        .all()
    
    result = []
    for node in nodes:
        config = None
        if node.wash_plant_config:
            config = {
                "wash_plant_id": node.wash_plant_config.config_id,
                "capacity_tph": node.wash_plant_config.feed_capacity_tph,
                "yield_fraction": node.wash_plant_config.yield_adjustment_factor
            }
        
        result.append({
            "node_id": node.node_id,
            "name": node.name,
            "node_type": node.node_type,
            "capacity_tonnes_per_hour": node.wash_plant_config.feed_capacity_tph if node.wash_plant_config else 0,
            "wash_plant_config": config
        })
    
    return {"wash_plants": result, "site_id": site_id, "count": len(result)}


@router.get("/{node_id}/config")
def get_wash_plant_config(node_id: str, db: Session = Depends(get_db)):
    """Get wash plant configuration."""
    config = db.query(WashPlantConfig)\
        .filter(WashPlantConfig.node_id == node_id)\
        .first()
    
    if not config:
        raise HTTPException(status_code=404, detail="Wash plant config not found")
    
    return {
        "node_id": node_id,
        "wash_table_id": config.wash_table_id,
        "feed_capacity_tph": config.feed_capacity_tph,
        "cutpoint_selection_mode": config.cutpoint_selection_mode,
        "default_cutpoint_rd": getattr(config, 'default_cutpoint_rd', None),
        "yield_adjustment_factor": config.yield_adjustment_factor
    }


@router.put("/{node_id}/config")
def update_wash_plant_config(
    node_id: str,
    updates: WashPlantConfigUpdate,
    db: Session = Depends(get_db)
):
    """Update wash plant configuration parameters."""
    config = db.query(WashPlantConfig)\
        .filter(WashPlantConfig.node_id == node_id)\
        .first()

    if not config:
        raise HTTPException(status_code=404, detail="Wash plant config not found")

    if updates.feed_capacity_tph is not None:
        config.feed_capacity_tph = updates.feed_capacity_tph
    if updates.cutpoint_selection_mode is not None:
        config.cutpoint_selection_mode = updates.cutpoint_selection_mode
    if updates.yield_adjustment_factor is not None:
        config.yield_adjustment_factor = updates.yield_adjustment_factor

    db.commit()
    db.refresh(config)

    return {
        "node_id": node_id,
        "wash_table_id": config.wash_table_id,
        "feed_capacity_tph": config.feed_capacity_tph,
        "cutpoint_selection_mode": config.cutpoint_selection_mode,
        "yield_adjustment_factor": config.yield_adjustment_factor
    }


@router.post("/{node_id}/process")
def process_feed(
    node_id: str,
    request: ProcessFeedRequest,
    db: Session = Depends(get_db)
):
    """Process material through a wash plant."""
    service = WashPlantService(db)
    result = service.process_feed(
        node_id=node_id,
        feed_tonnes=request.feed_tonnes,
        feed_quality=request.feed_quality,
        period_id=request.period_id,
        schedule_version_id=request.schedule_version_id
    )
    
    return {
        "feed_tonnes": result.feed_tonnes,
        "product_tonnes": result.product_tonnes,
        "reject_tonnes": result.reject_tonnes,
        "yield_fraction": result.product_tonnes / result.feed_tonnes if result.feed_tonnes > 0 else 0,
        "feed_quality": result.feed_quality,
        "product_quality": result.product_quality,
        "reject_quality": result.reject_quality
    }


@router.get("/{node_id}/operating-points/{schedule_version_id}")
def get_operating_points(
    node_id: str,
    schedule_version_id: str,
    db: Session = Depends(get_db)
):
    """Get wash plant operating points for a schedule."""
    points = db.query(WashPlantOperatingPoint)\
        .filter(WashPlantOperatingPoint.plant_node_id == node_id)\
        .filter(WashPlantOperatingPoint.schedule_version_id == schedule_version_id)\
        .order_by(WashPlantOperatingPoint.period_id)\
        .all()
    
    return {
        "node_id": node_id,
        "schedule_version_id": schedule_version_id,
        "operating_points": [
            {
                "period_id": p.period_id,
                "cutpoint_rd": p.selected_rd_cutpoint,
                "feed_tonnes": p.feed_tonnes,
                "product_tonnes": p.product_tonnes,
                "reject_tonnes": p.reject_tonnes,
                "yield_fraction": p.yield_fraction,
                "selection_mode": p.cutpoint_selection_mode,
                "rationale": p.selection_rationale
            }
            for p in points
        ]
    }


# =============================================================================
# Reference Data
# =============================================================================

@router.get("/selection-modes")
def get_selection_modes():
    """Get list of supported cutpoint selection modes."""
    return {
        "modes": [
            {
                "name": "FixedRD",
                "description": "Use a predetermined RD cutpoint"
            },
            {
                "name": "TargetQuality",
                "description": "Find RD that achieves target product quality"
            },
            {
                "name": "OptimizerSelected",
                "description": "Choose RD based on economic optimization"
            }
        ]
    }


# =============================================================================
# Multi-Stage Processing
# =============================================================================

class MultiStageRequest(FiniteBaseModel):
    """Request for multi-stage wash processing."""
    feed_tonnes: float
    feed_quality: Dict[str, float]
    stage_configs: Optional[List[Dict]] = None
    period_id: Optional[str] = None
    schedule_version_id: Optional[str] = None


class CutpointOptimizationRequest(FiniteBaseModel):
    """Request for period-by-period cutpoint optimization."""
    period_feeds: List[Dict]  # [{period_id, feed_tonnes, feed_quality}, ...]
    product_price: float
    reject_cost: float = 0.0
    quality_penalties: Optional[List[Dict]] = None
    constraint_cv_min: Optional[float] = None
    constraint_ash_max: Optional[float] = None


@router.post("/{node_id}/process-multi-stage")
def process_multi_stage(
    node_id: str,
    request: MultiStageRequest,
    db: Session = Depends(get_db)
):
    """
    Process material through multiple wash stages.
    
    Stage 2 can process:
    - Reject from stage 1 (feed_from_reject: true)
    - Product from stage 1 for further cleaning
    
    Default: 2-stage with reject reprocessing
    """
    service = WashPlantService(db)
    result = service.process_multi_stage(
        node_id=node_id,
        feed_tonnes=request.feed_tonnes,
        feed_quality=request.feed_quality,
        stage_configs=request.stage_configs,
        period_id=request.period_id,
        schedule_version_id=request.schedule_version_id
    )
    
    return result


@router.post("/{node_id}/optimize-schedule-cutpoints")
def optimize_schedule_cutpoints(
    node_id: str,
    request: CutpointOptimizationRequest,
    db: Session = Depends(get_db)
):
    """
    Optimize cutpoint selection across multiple periods.
    
    Considers cumulative quality requirements and may accept lower
    yield in one period to maintain overall quality constraints.
    """
    service = WashPlantService(db)
    results = service.optimize_cutpoints_for_schedule(
        node_id=node_id,
        period_feeds=request.period_feeds,
        product_price=request.product_price,
        reject_cost=request.reject_cost,
        quality_penalties=request.quality_penalties,
        constraint_cv_min=request.constraint_cv_min,
        constraint_ash_max=request.constraint_ash_max
    )
    
    if not results:
        return {
            "message": "No valid periods to optimize",
            "plan": []
        }
    
    return {
        "node_id": node_id,
        "periods_optimized": len(results),
        "final_cumulative_product": results[-1].get('cumulative_product', 0) if results else 0,
        "final_cumulative_quality": results[-1].get('cumulative_quality', {}) if results else {},
        "plan": results
    }


@router.post("/{node_id}/calibrate-yield")
def calibrate_yield_model(
    node_id: str,
    lookback_points: int = 10,
    db: Session = Depends(get_db)
):
    """
    Calibrate yield adjustment from historical operating data.
    
    Compares predicted vs actual yields to calculate correction factor.
    """
    service = WashPlantService(db)
    correction_factor = service.calibrate_from_history(node_id, lookback_points)
    
    return {
        "node_id": node_id,
        "lookback_points": lookback_points,
        "calculated_correction_factor": correction_factor,
        "message": "Use this factor in yield_adjustment_factor config"
    }
