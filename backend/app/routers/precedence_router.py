"""
Precedence Router — Phase 2 Issue #17

CRUD for precedence rules, template management, and validation.
"""

from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, Field
from ..schemas.base import FiniteBaseModel
from typing import List, Dict, Optional, Any
from datetime import datetime
from sqlalchemy.orm import Session

from ..database import get_db
from ..domain.models_precedence import PrecedenceRule, PrecedenceTemplate

router = APIRouter(prefix="/precedence", tags=["Precedence"])


# ── Schemas ─────────────────────────────────────────────────────────────────

class RuleCreate(FiniteBaseModel):
    site_id: str
    rule_type: str = Field("activity_sequence", pattern="^(activity_sequence|bench_sequence|start_start|custom)$")
    name: Optional[str] = None
    description: Optional[str] = None
    predecessor_activity_id: Optional[str] = None
    predecessor_area_id: Optional[str] = None
    successor_activity_id: Optional[str] = None
    successor_area_id: Optional[str] = None
    lag_periods: int = Field(0, ge=0)
    min_completion_pct: float = Field(100.0, ge=0.0, le=100.0)


class RuleResponse(FiniteBaseModel):
    rule_id: str
    site_id: str
    rule_type: str
    name: Optional[str]
    predecessor_activity_id: Optional[str]
    predecessor_area_id: Optional[str]
    successor_activity_id: Optional[str]
    successor_area_id: Optional[str]
    lag_periods: int
    min_completion_pct: float
    is_active: bool
    created_at: datetime


class TemplateResponse(FiniteBaseModel):
    template_id: str
    name: str
    description: Optional[str]
    template_rules: List[Dict[str, Any]]
    is_builtin: bool


class ApplyTemplateRequest(FiniteBaseModel):
    site_id: str
    template_id: str


class AutoPrecedenceRequest(FiniteBaseModel):
    site_id: str
    advance_azimuth_deg: Optional[float] = None
    vertical_xy_tolerance: float = 50.0
    strip_step_distance: float = 250.0
    lag_periods: int = 0
    clear_existing: bool = False


# ── Rule endpoints ──────────────────────────────────────────────────────────

@router.post("/rules", response_model=RuleResponse)
def create_rule(req: RuleCreate, db: Session = Depends(get_db)):
    """Create a precedence rule (rejecting self-area loops and empty rules)."""
    if (
        not req.predecessor_area_id
        and not req.successor_area_id
        and not req.predecessor_activity_id
        and not req.successor_activity_id
    ):
        raise HTTPException(
            status_code=422,
            detail="Precedence rule must specify at least one predecessor/successor area or activity.",
        )
    if (
        req.predecessor_area_id
        and req.successor_area_id
        and req.predecessor_area_id == req.successor_area_id
    ):
        raise HTTPException(
            status_code=422,
            detail="Self-area precedence rules (predecessor_area_id == successor_area_id) are not supported.",
        )
    rule = PrecedenceRule(
        site_id=req.site_id,
        rule_type=req.rule_type,
        name=req.name,
        description=req.description,
        predecessor_activity_id=req.predecessor_activity_id,
        predecessor_area_id=req.predecessor_area_id,
        successor_activity_id=req.successor_activity_id,
        successor_area_id=req.successor_area_id,
        lag_periods=req.lag_periods,
        min_completion_pct=req.min_completion_pct,
    )
    db.add(rule)
    db.commit()
    return _rule_resp(rule)


@router.get("/rules/site/{site_id}", response_model=List[RuleResponse])
def list_rules(site_id: str, db: Session = Depends(get_db)):
    """List all precedence rules for a site."""
    rules = (
        db.query(PrecedenceRule)
        .filter(PrecedenceRule.site_id == site_id, PrecedenceRule.is_active == True)
        .all()
    )
    return [_rule_resp(r) for r in rules]


@router.delete("/rules/{rule_id}")
def delete_rule(rule_id: str, db: Session = Depends(get_db)):
    """Deactivate a precedence rule."""
    rule = db.query(PrecedenceRule).filter(PrecedenceRule.rule_id == rule_id).first()
    if not rule:
        raise HTTPException(status_code=404, detail="Rule not found")
    rule.is_active = False
    db.commit()
    return {"deleted": True}


# ── Validation endpoint ────────────────────────────────────────────────────

@router.get("/validate/site/{site_id}")
def validate_precedence(site_id: str, db: Session = Depends(get_db)):
    """
    Check all active precedence rules for a site and report violations.

    Returns list of violations found in the latest schedule version.
    """
    from ..domain.models_scheduling import ScheduleVersion, Task

    rules = (
        db.query(PrecedenceRule)
        .filter(PrecedenceRule.site_id == site_id, PrecedenceRule.is_active == True)
        .all()
    )

    # Get latest schedule version
    version = (
        db.query(ScheduleVersion)
        .filter(ScheduleVersion.site_id == site_id)
        .order_by(ScheduleVersion.created_at.desc())
        .first()
    )
    if not version:
        return {"violations": [], "message": "No schedule version found"}

    tasks = (
        db.query(Task)
        .filter(Task.schedule_version_id == version.version_id)
        .all()
    )

    violations = []
    for rule in rules:
        # Find predecessor tasks
        pred_tasks = [
            t for t in tasks
            if (rule.predecessor_activity_id and t.activity_id == rule.predecessor_activity_id)
            or (rule.predecessor_area_id and t.activity_area_id == rule.predecessor_area_id)
        ]
        # Find successor tasks
        succ_tasks = [
            t for t in tasks
            if (rule.successor_activity_id and t.activity_id == rule.successor_activity_id)
            or (rule.successor_area_id and t.activity_area_id == rule.successor_area_id)
        ]

        # Check: successor should not appear in a period before predecessor completes
        for st in succ_tasks:
            if not st.period_id:
                continue
            for pt in pred_tasks:
                if not pt.period_id:
                    continue
                # Simple check: if predecessor and successor share an area,
                # successor must be in a later or same period
                if st.activity_area_id == pt.activity_area_id:
                    if st.start_datetime and pt.end_datetime:
                        if st.start_datetime < pt.end_datetime:
                            violations.append({
                                "rule_id": rule.rule_id,
                                "rule_name": rule.name,
                                "predecessor_task_id": pt.task_id,
                                "successor_task_id": st.task_id,
                                "message": (
                                    f"Successor task starts before predecessor completes "
                                    f"(rule: {rule.name or rule.rule_type})"
                                ),
                            })

    return {
        "schedule_version_id": version.version_id,
        "rules_checked": len(rules),
        "violations": violations,
        "valid": len(violations) == 0,
    }


# ── Templates ───────────────────────────────────────────────────────────────

@router.get("/templates", response_model=List[TemplateResponse])
def list_templates(db: Session = Depends(get_db)):
    """List available precedence templates."""
    templates = db.query(PrecedenceTemplate).all()

    # Add built-in templates if table is empty
    if not templates:
        _seed_builtin_templates(db)
        templates = db.query(PrecedenceTemplate).all()

    return [_template_resp(t) for t in templates]


@router.post("/templates/apply")
def apply_template(req: ApplyTemplateRequest, db: Session = Depends(get_db)):
    """Apply a precedence template to a site, creating rules from the template."""
    template = (
        db.query(PrecedenceTemplate)
        .filter(PrecedenceTemplate.template_id == req.template_id)
        .first()
    )
    if not template:
        raise HTTPException(status_code=404, detail="Template not found")

    from ..domain.models_resource import Activity

    activities = db.query(Activity).filter(Activity.site_id == req.site_id).all()
    activity_map = {a.name.lower(): a.activity_id for a in activities}

    created = 0
    for rule_def in template.template_rules:
        pred_name = rule_def.get("predecessor_activity", "").lower()
        succ_name = rule_def.get("successor_activity", "").lower()
        lag = rule_def.get("lag", 0)

        pred_id = activity_map.get(pred_name)
        succ_id = activity_map.get(succ_name)

        if pred_id and succ_id:
            rule = PrecedenceRule(
                site_id=req.site_id,
                rule_type="activity_sequence",
                name=f"{rule_def.get('predecessor_activity')} → {rule_def.get('successor_activity')}",
                predecessor_activity_id=pred_id,
                successor_activity_id=succ_id,
                lag_periods=lag,
            )
            db.add(rule)
            created += 1

    db.commit()
    return {"template": template.name, "rules_created": created}


@router.post("/auto-generate")
def auto_generate_precedence(req: AutoPrecedenceRequest, db: Session = Depends(get_db)):
    """Automatically generate vertical top-down bench rules and optional strip-advance rules from ActivityAreas."""
    import math
    from ..domain.models_resource import ActivityArea

    if req.clear_existing:
        db.query(PrecedenceRule).filter(PrecedenceRule.site_id == req.site_id).delete(
            synchronize_session=False
        )
        db.flush()

    areas = (
        db.query(ActivityArea)
        .filter(ActivityArea.site_id == req.site_id)
        .all()
    )
    if len(areas) < 2:
        return {"rules_created": 0, "vertical_rules": 0, "strip_rules": 0, "rules": []}

    def _area_bounds(area: ActivityArea):
        geom = area.geometry or {}
        pts = []
        if isinstance(geom, dict):
            if isinstance(geom.get("polygon"), list) and geom["polygon"]:
                for v in geom["polygon"]:
                    if isinstance(v, (list, tuple)) and len(v) >= 2:
                        pts.append((float(v[0]), float(v[1]), float(v[2]) if len(v) > 2 else 0.0))
            elif isinstance(geom.get("vertices"), list) and geom["vertices"]:
                for v in geom["vertices"]:
                    if isinstance(v, (list, tuple)) and len(v) >= 2:
                        pts.append((float(v[0]), float(v[1]), float(v[2]) if len(v) > 2 else 0.0))
            elif isinstance(geom.get("coordinates"), list) and geom["coordinates"]:
                ring = geom["coordinates"][0] if isinstance(geom["coordinates"][0], list) and isinstance(geom["coordinates"][0][0], (list, tuple)) else geom["coordinates"]
                for v in ring:
                    if isinstance(v, (list, tuple)) and len(v) >= 2:
                        pts.append((float(v[0]), float(v[1]), float(v[2]) if len(v) > 2 else 0.0))
            elif isinstance(geom.get("position"), (list, tuple)) and len(geom["position"]) >= 2:
                pos = geom["position"]
                size = geom.get("size") or [0.0, 0.0, 0.0]
                is_three_pos = len(pos) > 2 and abs(float(pos[2])) > 10000 and abs(float(pos[1])) < 10000
                hx = float(size[0] or 0.0) * 0.5
                hy = float((size[2] if is_three_pos else size[1]) or 0.0) * 0.5
                cx0 = float(pos[0])
                cy0 = float(pos[2] if is_three_pos else pos[1])
                z0 = float(pos[1] if is_three_pos else (pos[2] if len(pos) > 2 else 0.0))
                pts = [
                    (cx0 - hx, cy0 - hy, z0),
                    (cx0 + hx, cy0 + hy, z0),
                ]
        if pts:
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            zs = [p[2] for p in pts]
            cx = sum(xs) / len(xs)
            cy = sum(ys) / len(ys)
            min_x, max_x = min(xs), max(xs)
            min_y, max_y = min(ys), max(ys)
            z_geom = sum(zs) / len(zs)
        else:
            cx = cy = min_x = max_x = min_y = max_y = z_geom = 0.0
        z = float(area.elevation_rl) if area.elevation_rl is not None else z_geom
        return {
            "area": area,
            "cx": cx,
            "cy": cy,
            "min_x": min_x,
            "max_x": max_x,
            "min_y": min_y,
            "max_y": max_y,
            "z": z,
        }

    meta = [_area_bounds(a) for a in areas]
    existing_pairs = {
        (r.predecessor_area_id, r.successor_area_id)
        for r in db.query(PrecedenceRule)
        .filter(PrecedenceRule.site_id == req.site_id, PrecedenceRule.is_active.is_(True))
        .all()
        if r.predecessor_area_id and r.successor_area_id
    }

    created_rules: List[PrecedenceRule] = []
    vertical_count = 0
    strip_count = 0

    def _xy_close(a, b) -> bool:
        a_has_box = (a["max_x"] - a["min_x"]) > 1.0 and (a["max_y"] - a["min_y"]) > 1.0
        b_has_box = (b["max_x"] - b["min_x"]) > 1.0 and (b["max_y"] - b["min_y"]) > 1.0
        if a_has_box and b_has_box:
            ox = min(a["max_x"], b["max_x"]) - max(a["min_x"], b["min_x"])
            oy = min(a["max_y"], b["max_y"]) - max(a["min_y"], b["min_y"])
            return ox > 1.0 and oy > 1.0
        dist = math.hypot(a["cx"] - b["cx"], a["cy"] - b["cy"])
        return dist <= req.vertical_xy_tolerance

    # 1. Vertical bench rules: connect each lower block to the nearest overlying bench block(s)
    for lower in meta:
        overlying = [
            upper
            for upper in meta
            if upper["area"].area_id != lower["area"].area_id
            and upper["z"] > lower["z"] + 2.0
            and _xy_close(upper, lower)
        ]
        if not overlying:
            continue
        min_dz = min(u["z"] - lower["z"] for u in overlying)
        nearest_upper = [u for u in overlying if (u["z"] - lower["z"]) <= min_dz + 0.5]
        for upper in nearest_upper:
            pair = (upper["area"].area_id, lower["area"].area_id)
            if pair in existing_pairs:
                continue
            rule = PrecedenceRule(
                site_id=req.site_id,
                rule_type="bench_sequence",
                name=f"{upper['area'].name} -> {lower['area'].name} (Top-Down)",
                predecessor_area_id=pair[0],
                successor_area_id=pair[1],
                lag_periods=req.lag_periods,
                min_completion_pct=100.0,
            )
            db.add(rule)
            existing_pairs.add(pair)
            created_rules.append(rule)
            vertical_count += 1

    # 2. Optional horizontal strip advance along azimuth (0 = +Y North, 90 = +X East)
    if req.advance_azimuth_deg is not None:
        rad = math.radians(req.advance_azimuth_deg)
        ux, uy = math.sin(rad), math.cos(rad)
        bench_groups: Dict[int, List[Dict[str, Any]]] = {}
        for m in meta:
            b_key = int(round(m["z"] / 2.0))
            bench_groups.setdefault(b_key, []).append(m)
        for group in bench_groups.values():
            if len(group) < 2:
                continue
            ordered = sorted(group, key=lambda m: m["cx"] * ux + m["cy"] * uy)
            for idx in range(len(ordered) - 1):
                pred = ordered[idx]
                succ = ordered[idx + 1]
                proj_delta = (succ["cx"] - pred["cx"]) * ux + (succ["cy"] - pred["cy"]) * uy
                dist = math.hypot(succ["cx"] - pred["cx"], succ["cy"] - pred["cy"])
                if proj_delta > 1.0 and dist <= max(req.strip_step_distance, 1.0):
                    pair = (pred["area"].area_id, succ["area"].area_id)
                    if pair in existing_pairs:
                        continue
                    rule = PrecedenceRule(
                        site_id=req.site_id,
                        rule_type="custom",
                        name=f"{pred['area'].name} -> {succ['area'].name} (Strip {req.advance_azimuth_deg:.0f}°)",
                        predecessor_area_id=pair[0],
                        successor_area_id=pair[1],
                        lag_periods=req.lag_periods,
                        min_completion_pct=100.0,
                    )
                    db.add(rule)
                    existing_pairs.add(pair)
                    created_rules.append(rule)
                    strip_count += 1

    db.commit()
    for r in created_rules:
        db.refresh(r)

    return {
        "rules_created": len(created_rules),
        "vertical_rules": vertical_count,
        "strip_rules": strip_count,
        "rules": [_rule_resp(r) for r in created_rules],
    }


# ── Helpers ──────────────────────────────────────────────────────────────────

def _seed_builtin_templates(db: Session):
    """Seed the built-in drill→blast→mine template."""
    t = PrecedenceTemplate(
        name="Drill → Blast → Mine",
        description="Standard open-cut coal mining activity sequence",
        is_builtin=True,
        template_rules=[
            {"predecessor_activity": "Drilling", "successor_activity": "Blasting", "lag": 0},
            {"predecessor_activity": "Blasting", "successor_activity": "Mining", "lag": 1},
        ],
    )
    db.add(t)
    t2 = PrecedenceTemplate(
        name="Bench Sequence (Top-Down)",
        description="Upper bench must be mined before lower bench",
        is_builtin=True,
        template_rules=[
            {"predecessor_activity": "Mining", "successor_activity": "Mining", "lag": 0},
        ],
    )
    db.add(t2)
    db.commit()


def _rule_resp(r) -> RuleResponse:
    return RuleResponse(
        rule_id=r.rule_id,
        site_id=r.site_id,
        rule_type=r.rule_type,
        name=r.name,
        predecessor_activity_id=r.predecessor_activity_id,
        predecessor_area_id=r.predecessor_area_id,
        successor_activity_id=r.successor_activity_id,
        successor_area_id=r.successor_area_id,
        lag_periods=r.lag_periods,
        min_completion_pct=r.min_completion_pct,
        is_active=r.is_active,
        created_at=r.created_at,
    )


def _template_resp(t) -> TemplateResponse:
    return TemplateResponse(
        template_id=t.template_id,
        name=t.name,
        description=t.description,
        template_rules=t.template_rules or [],
        is_builtin=t.is_builtin,
    )
