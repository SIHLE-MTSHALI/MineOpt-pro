"""
Precedence Router — Phase 2 Issue #17

CRUD for precedence rules, template management, and validation.
"""

from fastapi import APIRouter, HTTPException, Depends, Query
from pydantic import BaseModel, Field, field_validator, model_validator
from ..schemas.base import FiniteBaseModel
from typing import List, Dict, Optional, Any
from datetime import datetime, timezone, timedelta
from statistics import median
from sqlalchemy.orm import Session

from ..database import get_db
from ..domain.models_precedence import PrecedenceRule, PrecedenceTemplate

router = APIRouter(prefix="/precedence", tags=["Precedence"])


# ── Schemas ─────────────────────────────────────────────────────────────────

class RuleCreate(FiniteBaseModel):
    site_id: str
    rule_type: str = Field("activity_sequence", pattern="^(activity_sequence|bench_sequence|finish_start|start_start|custom)$")
    name: Optional[str] = None
    description: Optional[str] = None
    predecessor_activity_id: Optional[str] = None
    predecessor_area_id: Optional[str] = None
    successor_activity_id: Optional[str] = None
    successor_area_id: Optional[str] = None
    lag_periods: int = Field(0, ge=0)
    min_completion_pct: Optional[float] = Field(None, ge=0.0, le=100.0)

    @field_validator("rule_type", mode="before")
    @classmethod
    def _normalize_rule_type(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().lower()
        return v

    @model_validator(mode="after")
    def _default_min_completion_pct(self) -> "RuleCreate":
        # SOL-9-05: start_start is a start-order gate (default 0.0%); finish rules default to 100.0%.
        if self.min_completion_pct is None:
            self.min_completion_pct = 0.0 if self.rule_type == "start_start" else 100.0
        return self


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
    from ..domain.models_core import Site
    from ..domain.models_resource import Activity, ActivityArea

    if not db.query(Site).filter(Site.site_id == req.site_id).first():
        raise HTTPException(status_code=404, detail=f"Site '{req.site_id}' not found")
    for act_id in (req.predecessor_activity_id, req.successor_activity_id):
        if act_id and not db.query(Activity).filter(Activity.activity_id == act_id, Activity.site_id == req.site_id).first():
            raise HTTPException(status_code=404, detail=f"Activity '{act_id}' not found for site '{req.site_id}'")
    for ar_id in (req.predecessor_area_id, req.successor_area_id):
        if ar_id and not db.query(ActivityArea).filter(ActivityArea.area_id == ar_id, ActivityArea.site_id == req.site_id).first():
            raise HTTPException(status_code=404, detail=f"ActivityArea '{ar_id}' not found for site '{req.site_id}'")

    # Multi-hop cycle detection before persisting new rule (NEW-PREC-04 + wildcard subsumption)
    existing_rules = (
        db.query(PrecedenceRule)
        .filter(PrecedenceRule.site_id == req.site_id, PrecedenceRule.is_active == True)
        .all()
    )
    cand_node_p = (req.predecessor_area_id or "*", req.predecessor_activity_id or "*")
    cand_node_s = (req.successor_area_id or "*", req.successor_activity_id or "*")
    if cand_node_p != ("*", "*") and cand_node_s != ("*", "*"):
        cycles = _detect_precedence_cycles(
            existing_rules + [
                PrecedenceRule(
                    rule_id="__candidate__",
                    site_id=req.site_id,
                    rule_type=req.rule_type,
                    predecessor_area_id=req.predecessor_area_id,
                    predecessor_activity_id=req.predecessor_activity_id,
                    successor_area_id=req.successor_area_id,
                    successor_activity_id=req.successor_activity_id,
                )
            ]
        )
        if cycles:
            raise HTTPException(
                status_code=422,
                detail=f"Precedence rule introduces a dependency cycle: {cycles[0]['message']}",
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

def _task_matches_endpoint(task, activity_id: Optional[str], area_id: Optional[str]) -> bool:
    """AND semantics when both activity_id and area_id are specified (NEW-PREC-01)."""
    if not activity_id and not area_id:
        return False
    if activity_id and task.activity_id != activity_id:
        return False
    if area_id and task.activity_area_id != area_id:
        return False
    return True


def _detect_precedence_cycles(rules: List[PrecedenceRule]) -> List[Dict[str, Any]]:
    """3-color DFS detecting direct, multi-hop, and wildcard-subsumption cycles.

    Eliminates wildcard nodes via one-way expansion onto concrete axes + ``__ANY__``
    sentinels so orthogonal rules (``A/* -> B/*`` and ``*/Drill -> */Blast``) remain
    acyclic while subsumed cycles (``A/* -> B/*`` + ``B/Mine -> A/Mine``) are caught.
    """
    active_rules = [
        r for r in rules
        if (r.predecessor_area_id or r.predecessor_activity_id)
        and (r.successor_area_id or r.successor_activity_id)
    ]
    if not active_rules:
        return []

    concrete_areas = sorted({
        x for r in active_rules for x in (r.predecessor_area_id, r.successor_area_id) if x
    })
    concrete_acts = sorted({
        x for r in active_rules for x in (r.predecessor_activity_id, r.successor_activity_id) if x
    })
    areas = concrete_areas + ["__ANY__"]
    acts = concrete_acts + ["__ANY__"]

    adj: Dict[tuple, List[tuple]] = {}
    for r in active_rules:
        pa = r.predecessor_area_id
        pact = r.predecessor_activity_id
        sa = r.successor_area_id
        sact = r.successor_activity_id

        if pa is None and sa is None:
            # Pure activity-only rule: applies within every area (never jumps across areas)
            for a in areas:
                adj.setdefault((a, pact), []).append(((a, sact), r.rule_id))
        elif pact is None and sact is None:
            # Pure area-only rule: applies within every activity (never jumps across activities)
            for act in acts:
                adj.setdefault((pa, act), []).append(((sa, act), r.rule_id))
        else:
            # One-way expansion of wildcard positions onto concrete domain + __ANY__ sentinel
            p_as = [pa] if pa is not None else areas
            p_acts = [pact] if pact is not None else acts
            s_as = [sa] if sa is not None else areas
            s_acts = [sact] if sact is not None else acts
            for ua in p_as:
                for uact in p_acts:
                    for va in s_as:
                        for vact in s_acts:
                            adj.setdefault((ua, uact), []).append(((va, vact), r.rule_id))

    color: Dict[tuple, int] = {}  # 0=unvisited, 1=visiting, 2=done
    stack: List[tuple] = []
    cycles: List[Dict[str, Any]] = []
    seen_sigs: set = set()

    def _dfs(node: tuple) -> None:
        color[node] = 1
        stack.append(node)
        for nxt, rid in adj.get(node, []):
            c = color.get(nxt, 0)
            if c == 1:
                idx = stack.index(nxt)
                cyc_nodes = [f"{a}/{act}" for a, act in stack[idx:]] + [f"{nxt[0]}/{nxt[1]}"]
                sig = "->".join(sorted(cyc_nodes[:-1]))
                if sig not in seen_sigs:
                    seen_sigs.add(sig)
                    cycles.append({
                        "violation_type": "cycle",
                        "rule_id": rid,
                        "cycle_nodes": cyc_nodes,
                        "message": f"Precedence cycle detected: {' -> '.join(cyc_nodes)}",
                    })
            elif c == 0:
                _dfs(nxt)
        stack.pop()
        color[node] = 2

    for start in sorted(adj.keys()):
        if color.get(start, 0) == 0:
            _dfs(start)
    return cycles


@router.get("/validate/site/{site_id}")
def validate_precedence(
    site_id: str,
    schedule_version_id: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    """
    Validate all active precedence rules for a site (cross-area, AND semantics,
    rule types, lag_periods, min_completion_pct, missing predecessors, and cycles).
    """
    from ..domain.models_calendar import Calendar, Period
    from ..domain.models_scheduling import ScheduleVersion, Task

    rules = (
        db.query(PrecedenceRule)
        .filter(PrecedenceRule.site_id == site_id, PrecedenceRule.is_active == True)
        .all()
    )

    if schedule_version_id:
        version = (
            db.query(ScheduleVersion)
            .filter(
                ScheduleVersion.version_id == schedule_version_id,
                ScheduleVersion.site_id == site_id,
            )
            .first()
        )
        if not version:
            raise HTTPException(
                status_code=404,
                detail=f"Schedule version '{schedule_version_id}' not found for site '{site_id}'",
            )
    else:
        version = (
            db.query(ScheduleVersion)
            .filter(ScheduleVersion.site_id == site_id)
            .order_by(ScheduleVersion.created_at.desc())
            .first()
        )

    violations: List[Dict[str, Any]] = []
    # Always report active dependency cycles even when no schedule tasks exist yet
    for cyc in _detect_precedence_cycles(rules):
        violations.append(cyc)

    if not version:
        return {
            "schedule_version_id": None,
            "rules_checked": len(rules),
            "violations": violations,
            "valid": len(violations) == 0,
            "message": "No schedule version found",
        }

    tasks = (
        db.query(Task)
        .filter(Task.schedule_version_id == version.version_id)
        .all()
    )

    from ..domain.models_resource import ActivityArea
    from ..services.calendar_service import get_default_calendar
    from ..services.time_contract import period_utc_bounds, resolve_site_timezone, to_utc_aware

    # Map periods PER calendar_id sorted by persisted UTC start (SOL-9-03/04).
    period_ids = sorted({t.period_id for t in tasks if t.period_id})
    period_map: Dict[str, Period] = {}
    period_idx_by_cal: Dict[str, Dict[str, int]] = {}
    cal_periods_utc_cache: Dict[str, List[tuple]] = {}
    cal_obj_cache: Dict[str, Optional[Calendar]] = {}
    cal_tz_map: Dict[str, str] = {}
    site_default_tz = resolve_site_timezone(db, site_id)

    def _period_utc_aw(p_obj: Period, tz_name: str) -> tuple:
        su, eu = period_utc_bounds(p_obj, tz_name)
        return (
            su.replace(tzinfo=timezone.utc) if su is not None else None,
            eu.replace(tzinfo=timezone.utc) if eu is not None else None,
        )

    def _load_cal_periods_utc(cid: str) -> List[tuple]:
        if cid not in cal_periods_utc_cache:
            if cid not in cal_tz_map:
                cal_tz_map[cid] = resolve_site_timezone(db, site_id, calendar_id=cid)
            tz_c = cal_tz_map[cid]
            if cid not in cal_obj_cache:
                cal_obj_cache[cid] = db.query(Calendar).filter(Calendar.calendar_id == cid).first()
            c_pers = db.query(Period).filter(Period.calendar_id == cid).all()
            utc_max = datetime.max.replace(tzinfo=timezone.utc)
            c_pers.sort(key=lambda p: (_period_utc_aw(p, tz_c)[0] or utc_max, p.period_id))
            idx_map: Dict[str, int] = {}
            bounds_list: List[tuple] = []
            for idx, p in enumerate(c_pers):
                period_map[p.period_id] = p
                idx_map[p.period_id] = idx
                su_aw, eu_aw = _period_utc_aw(p, tz_c)
                if su_aw is not None and eu_aw is not None and eu_aw > su_aw:
                    bounds_list.append((su_aw, eu_aw, p))
            period_idx_by_cal[cid] = idx_map
            cal_periods_utc_cache[cid] = bounds_list
        return cal_periods_utc_cache[cid]

    if period_ids:
        cal_ids = sorted({
            p.calendar_id
            for p in db.query(Period).filter(Period.period_id.in_(period_ids)).all()
        })
        for cid in cal_ids:
            _load_cal_periods_utc(cid)

    _GRANULARITY_HOURS = {
        "shift": 12.0,
        "day": 24.0,
        "week": 168.0,
        "fortnight": 336.0,
        "month": 720.0,
        "quarter": 2160.0,
        "semiannual": 4380.0,
        "year": 8760.0,
    }
    _default_cal_obj = get_default_calendar(db, site_id)
    if _default_cal_obj is None:
        _default_cal_obj = (
            db.query(Calendar)
            .filter(Calendar.site_id == site_id)
            .order_by(Calendar.created_at.asc())
            .first()
        )
    if _default_cal_obj is not None:
        cal_obj_cache.setdefault(_default_cal_obj.calendar_id, _default_cal_obj)

    def _resolve_lag_seconds(
        ref_cal_id: Optional[str],
        anchor_utc: Optional[datetime],
        lag_n: int,
        *,
        is_start_anchor: bool = False,
    ) -> float:
        """Derive lag duration in seconds from reference calendar periods/granularity (SOL-9-04, M7)."""
        if lag_n <= 0:
            return 0.0
        target_cid = ref_cal_id or (_default_cal_obj.calendar_id if _default_cal_obj is not None else None)
        if target_cid is not None:
            bounds = _load_cal_periods_utc(target_cid)
            if bounds and anchor_utc is not None:
                med_secs = max(0.0, median((pe_u - ps_u).total_seconds() for ps_u, pe_u, _p in bounds))
                for k, (ps_u, pe_u, _p) in enumerate(bounds):
                    matched = (
                        (ps_u <= anchor_utc < pe_u)
                        if is_start_anchor
                        else (ps_u < anchor_utc <= pe_u)
                    )
                    if matched:
                        if is_start_anchor:
                            if k + lag_n < len(bounds):
                                return max(0.0, (bounds[k + lag_n][0] - ps_u).total_seconds())
                            avail = len(bounds) - 1 - k
                            span = (bounds[-1][0] - ps_u).total_seconds() if avail > 0 else 0.0
                            return max(0.0, span + max(0, lag_n - avail) * med_secs)
                        elif anchor_utc == pe_u:
                            if k + lag_n < len(bounds):
                                return max(0.0, (bounds[k + lag_n][1] - pe_u).total_seconds())
                            avail = len(bounds) - 1 - k
                            span = (bounds[-1][1] - pe_u).total_seconds() if avail > 0 else 0.0
                            return max(0.0, span + max(0, lag_n - avail) * med_secs)
                        else:
                            # Anchor strictly inside period k: lag_n periods spans k .. k+lag_n-1
                            if k + lag_n - 1 < len(bounds):
                                return max(0.0, (bounds[k + lag_n - 1][1] - ps_u).total_seconds())
                            avail = len(bounds) - k
                            span = (bounds[-1][1] - ps_u).total_seconds()
                            return max(0.0, span + max(0, lag_n - avail) * med_secs)
                # M7 / R2-L8: If anchor lands in a gap between periods (or at P_k.start when not is_start_anchor),
                # anchor cleanly to the period starting at anchor_utc (if any) or the most recent ended period.
                exact_start_idx = next(
                    (k for k, (ps_u, _pe_u, _p) in enumerate(bounds) if ps_u == anchor_utc),
                    None,
                )
                if exact_start_idx is not None:
                    if exact_start_idx + lag_n < len(bounds):
                        return max(0.0, (bounds[exact_start_idx + lag_n][0] - bounds[exact_start_idx][0]).total_seconds())
                    avail = len(bounds) - 1 - exact_start_idx
                    span = (bounds[-1][0] - bounds[exact_start_idx][0]).total_seconds() if avail > 0 else 0.0
                    return max(0.0, span + max(0, lag_n - avail) * med_secs)
                prev_idx = None
                for k, (_ps_u, pe_u, _p) in enumerate(bounds):
                    if pe_u <= anchor_utc:
                        prev_idx = k
                if prev_idx is not None:
                    if is_start_anchor and prev_idx + 1 < len(bounds):
                        ps_nxt = bounds[prev_idx + 1][0]
                        if prev_idx + 1 + lag_n < len(bounds):
                            return max(0.0, (bounds[prev_idx + 1 + lag_n][0] - ps_nxt).total_seconds())
                        # R3-M3: Extrapolate from ps_nxt using med_secs (never fall through to pe_prev gap!)
                        avail = len(bounds) - 1 - (prev_idx + 1)
                        span = (bounds[-1][0] - ps_nxt).total_seconds() if avail > 0 else 0.0
                        return max(0.0, span + max(0, lag_n - avail) * med_secs)
                    pe_prev = bounds[prev_idx][1]
                    if prev_idx + lag_n < len(bounds):
                        return max(0.0, (bounds[prev_idx + lag_n][1] - pe_prev).total_seconds())
                    avail = len(bounds) - 1 - prev_idx
                    span = (bounds[-1][1] - pe_prev).total_seconds() if avail > 0 else 0.0
                    return max(0.0, span + max(0, lag_n - avail) * med_secs)
                return lag_n * med_secs
            cal_obj = cal_obj_cache.get(target_cid)
            if cal_obj is not None:
                if cal_obj.default_period_hours and float(cal_obj.default_period_hours) > 0:
                    return lag_n * float(cal_obj.default_period_hours) * 3600.0
                g_key = (cal_obj.period_granularity_type or "").strip().lower()
                if g_key in _GRANULARITY_HOURS:
                    return lag_n * _GRANULARITY_HOURS[g_key] * 3600.0
        return lag_n * 24.0 * 3600.0

    from ..services.production_optimizer import production_optimizer as _prod_opt

    area_tonnes_map: Dict[str, float] = {}
    referenced_areas = {r.predecessor_area_id for r in rules if r.predecessor_area_id}
    if referenced_areas:
        for ar in db.query(ActivityArea).filter(ActivityArea.area_id.in_(referenced_areas)).all():
            tot_t = 0.0
            if isinstance(ar.slice_states, list):
                for sl in ar.slice_states:
                    if not isinstance(sl, dict):
                        continue
                    # M4: Exact parity with production_optimizer (skip completed slices & reuse extractor)
                    if str(sl.get("status", "")).lower() in {"complete", "completed", "mined"}:
                        continue
                    tv = _prod_opt._extract_slice_tonnes(sl)
                    if tv > 1e-6:
                        tot_t += tv
            if tot_t > 0.0:
                area_tonnes_map[ar.area_id] = tot_t

    def _task_cal_and_idx(t: Task):
        p = period_map.get(t.period_id) if t.period_id else None
        if p is None:
            return None, None
        return p.calendar_id, period_idx_by_cal.get(p.calendar_id, {}).get(p.period_id)

    def _task_utc(t: Task, attr: str) -> Optional[datetime]:
        # H1: Prefer exact UTC instant stored in kpi_tags (sub-period DST fall-back safe)
        tags = t.kpi_tags if isinstance(t.kpi_tags, dict) else None
        if tags:
            tag_key = "start_utc" if attr == "start_datetime" else "end_utc"
            raw_iso = tags.get(tag_key)
            if isinstance(raw_iso, str) and raw_iso.strip():
                try:
                    txt = raw_iso.strip()
                    if txt.endswith("Z") or txt.endswith("z"):
                        txt = txt[:-1] + "+00:00"
                    dt_parsed = datetime.fromisoformat(txt)
                    if dt_parsed.tzinfo is None:
                        return dt_parsed.replace(tzinfo=timezone.utc)
                    return dt_parsed.astimezone(timezone.utc)
                except ValueError:
                    pass
        raw = getattr(t, attr, None)
        p = period_map.get(t.period_id) if t.period_id else None
        tz = cal_tz_map.get(p.calendar_id, site_default_tz) if p is not None else site_default_tz
        if p is not None:
            p_su_aw, p_eu_aw = _period_utc_aw(p, tz)
            p_raw = p.start_datetime if attr == "start_datetime" else p.end_datetime
            p_aw = p_su_aw if attr == "start_datetime" else p_eu_aw
            if raw is None or (p_aw is not None and raw == p_raw):
                return p_aw
        if raw is None:
            return None
        return to_utc_aware(raw, tz, strict_dst=False)

    def _task_sort_utc(t: Task) -> datetime:
        u = _task_utc(t, "start_datetime")
        if u is not None:
            return u
        return datetime.max.replace(tzinfo=timezone.utc)

    def _task_order_key(t: Task):
        return (_task_sort_utc(t), t.task_id)

    for rule in rules:
        pred_tasks = [
            t for t in tasks
            if _task_matches_endpoint(t, rule.predecessor_activity_id, rule.predecessor_area_id)
            and (t.period_id or t.start_datetime)
        ]
        succ_tasks = [
            t for t in tasks
            if _task_matches_endpoint(t, rule.successor_activity_id, rule.successor_area_id)
            and (t.period_id or t.start_datetime)
        ]

        if not succ_tasks:
            continue

        if not pred_tasks:
            first_succ = min(succ_tasks, key=_task_order_key)
            violations.append({
                "violation_type": "missing_predecessor",
                "rule_id": rule.rule_id,
                "rule_name": rule.name,
                "rule_type": rule.rule_type,
                "predecessor_task_id": None,
                "successor_task_id": first_succ.task_id,
                "message": (
                    f"Missing predecessor tasks required before successor '{first_succ.task_id}' "
                    f"(rule: {rule.name or rule.rule_type})"
                ),
            })
            continue

        lag = max(0, int(rule.lag_periods or 0))
        norm_rule_type = str(rule.rule_type or "activity_sequence").strip().lower()
        if norm_rule_type == "start_start":
            default_pct = 0.0
        else:
            default_pct = 100.0
        min_pct = max(0.0, min(100.0, float(rule.min_completion_pct if rule.min_completion_pct is not None else default_pct)))
        succ_sorted = sorted(succ_tasks, key=_task_order_key)
        pred_sorted = sorted(pred_tasks, key=_task_order_key)
        first_succ = succ_sorted[0]
        pred_cals = {c for c, _ in (_task_cal_and_idx(t) for t in pred_sorted) if c is not None}
        succ_cals = {c for c, _ in (_task_cal_and_idx(t) for t in succ_sorted) if c is not None}
        all_cals = pred_cals | succ_cals
        # M6: Reject any multi-calendar rule even when one side is period-less
        if len(all_cals) > 1:
            violations.append({
                "violation_type": "mixed_calendar",
                "rule_id": rule.rule_id,
                "rule_name": rule.name,
                "rule_type": rule.rule_type,
                "predecessor_task_id": pred_sorted[0].task_id,
                "successor_task_id": first_succ.task_id,
                "message": (
                    f"Mixed-calendar precedence rule cannot compare period lags reliably "
                    f"(predecessor calendars={sorted(pred_cals)}, successor calendars={sorted(succ_cals)})."
                ),
            })
            continue

        # SOL-9-03: Only take the period-index fast path when EVERY predecessor and successor is indexed
        # on the same single calendar. Mixed indexed + period-less rules always use UTC timestamp evaluation.
        all_preds_indexed = all(_task_cal_and_idx(t)[0] is not None for t in pred_sorted)
        all_succs_indexed = all(_task_cal_and_idx(t)[0] is not None for t in succ_sorted)
        same_single_cal = (
            all_preds_indexed
            and all_succs_indexed
            and len(pred_cals) == 1
            and pred_cals == succ_cals
        )
        ref_cal_id = next(iter(all_cals)) if len(all_cals) == 1 else None

        _sc, succ_pidx = _task_cal_and_idx(first_succ)

        if norm_rule_type not in {"activity_sequence", "bench_sequence", "finish_start", "start_start", "custom"}:
            violations.append({
                "violation_type": "unsupported_rule_type",
                "rule_id": rule.rule_id,
                "rule_name": rule.name,
                "rule_type": norm_rule_type,
                "message": f"Unsupported precedence rule_type '{rule.rule_type}'.",
            })
            continue
        if norm_rule_type == "start_start":
            # SOL-9-03 / SOL-9-05: Area-level start_start gates on earliest start of predecessor area;
            # activity-only start_start gates on all predecessor tasks.
            is_area_level = rule.predecessor_area_id is not None
            if same_single_cal and succ_pidx is not None:
                pred_indexed = [(pt, _task_cal_and_idx(pt)[1]) for pt in pred_sorted]
                valid_pred_idx = [(pt, idx) for pt, idx in pred_indexed if idx is not None]
                if valid_pred_idx:
                    req_pred, req_pidx = (
                        min(valid_pred_idx, key=lambda item: item[1])
                        if is_area_level
                        else max(valid_pred_idx, key=lambda item: item[1])
                    )
                    if succ_pidx < req_pidx + lag:
                        violations.append({
                            "violation_type": "precedence_violation",
                            "rule_id": rule.rule_id,
                            "rule_name": rule.name,
                            "rule_type": norm_rule_type,
                            "predecessor_task_id": req_pred.task_id,
                            "successor_task_id": first_succ.task_id,
                            "required_period_index": req_pidx + lag,
                            "actual_period_index": succ_pidx,
                            "lag_periods": lag,
                            "message": (
                                f"Start-to-start violation: successor starts at period index {succ_pidx}, "
                                f"expected >= {req_pidx + lag} (lag={lag}, rule: {rule.name or norm_rule_type})"
                            ),
                        })
                    elif lag == 0:
                        if is_area_level:
                            if succ_pidx == req_pidx:
                                p_starts = [
                                    (_task_utc(pt, "start_datetime"), pt)
                                    for pt, idx in valid_pred_idx
                                    if idx == req_pidx and _task_utc(pt, "start_datetime") is not None
                                ]
                                s_starts = [
                                    (_task_utc(st, "start_datetime"), st)
                                    for st in succ_sorted
                                    if _task_cal_and_idx(st)[1] == succ_pidx and _task_utc(st, "start_datetime") is not None
                                ]
                                if p_starts and s_starts:
                                    earliest_p_utc, earliest_pt = min(p_starts, key=lambda it: it[0])
                                    for st_utc, st in s_starts:
                                        if st_utc < earliest_p_utc:
                                            violations.append({
                                                "violation_type": "precedence_violation",
                                                "rule_id": rule.rule_id,
                                                "rule_name": rule.name,
                                                "rule_type": norm_rule_type,
                                                "predecessor_task_id": earliest_pt.task_id,
                                                "successor_task_id": st.task_id,
                                                "message": (
                                                    f"Start-to-start violation: successor starts before predecessor starts "
                                                    f"(rule: {rule.name or norm_rule_type})"
                                                ),
                                            })
                        else:
                            for pt in pred_sorted:
                                _pc, p_idx = _task_cal_and_idx(pt)
                                p_utc = _task_utc(pt, "start_datetime")
                                if p_utc is None:
                                    continue
                                for st in succ_sorted:
                                    _stc, st_idx = _task_cal_and_idx(st)
                                    if st_idx != p_idx:
                                        continue
                                    st_utc = _task_utc(st, "start_datetime")
                                    if st_utc is not None and st_utc < p_utc:
                                        violations.append({
                                            "violation_type": "precedence_violation",
                                            "rule_id": rule.rule_id,
                                            "rule_name": rule.name,
                                            "rule_type": norm_rule_type,
                                            "predecessor_task_id": pt.task_id,
                                            "successor_task_id": st.task_id,
                                            "message": (
                                                f"Start-to-start violation: successor starts before predecessor starts "
                                                f"(rule: {rule.name or norm_rule_type})"
                                            ),
                                        })
            else:
                # Period-less / mixed indexed+period-less UTC timestamp branch (SOL-9-03, SOL-9-04)
                pred_starts = [(_task_utc(pt, "start_datetime"), pt) for pt in pred_sorted]
                succ_starts = [(_task_utc(st, "start_datetime"), st) for st in succ_sorted]
                if any(u is None for u, _ in pred_starts) or any(u is None for u, _ in succ_starts):
                    violations.append({
                        "violation_type": "precedence_violation",
                        "rule_id": rule.rule_id,
                        "rule_name": rule.name,
                        "rule_type": norm_rule_type,
                        "predecessor_task_id": pred_sorted[0].task_id,
                        "successor_task_id": first_succ.task_id,
                        "lag_periods": lag,
                        "message": (
                            f"Missing start timestamps to verify start-to-start precedence "
                            f"(rule: {rule.name or norm_rule_type})"
                        ),
                    })
                elif is_area_level:
                    p_utc, first_pt = min(pred_starts, key=lambda it: it[0])
                    st_utc, first_st = min(succ_starts, key=lambda it: it[0])
                    lag_secs = _resolve_lag_seconds(ref_cal_id, p_utc, lag, is_start_anchor=True)
                    if (st_utc - p_utc).total_seconds() < lag_secs - 1e-3:
                        violations.append({
                            "violation_type": "precedence_violation",
                            "rule_id": rule.rule_id,
                            "rule_name": rule.name,
                            "rule_type": norm_rule_type,
                            "predecessor_task_id": first_pt.task_id,
                            "successor_task_id": first_st.task_id,
                            "lag_periods": lag,
                            "message": (
                                f"Start-to-start violation: successor starts before predecessor start"
                                f"{f' + {lag} period(s)' if lag > 0 else ''} (rule: {rule.name or norm_rule_type})"
                            ),
                        })
                else:
                    for p_utc, pt in pred_starts:
                        lag_secs = _resolve_lag_seconds(ref_cal_id, p_utc, lag, is_start_anchor=True)
                        for st_utc, st in succ_starts:
                            if (st_utc - p_utc).total_seconds() < lag_secs - 1e-3:
                                violations.append({
                                    "violation_type": "precedence_violation",
                                    "rule_id": rule.rule_id,
                                    "rule_name": rule.name,
                                    "rule_type": norm_rule_type,
                                    "predecessor_task_id": pt.task_id,
                                    "successor_task_id": st.task_id,
                                    "lag_periods": lag,
                                    "message": (
                                        f"Start-to-start violation: successor starts before predecessor start"
                                        f"{f' + {lag} period(s)' if lag > 0 else ''} (rule: {rule.name or norm_rule_type})"
                                    ),
                                })
            continue

        # Finish/completion-based rules: activity_sequence, bench_sequence, finish_start, custom
        scheduled_pred_qty = sum(max(0.0, float(t.planned_quantity or 0.0)) for t in pred_sorted)
        pred_total_qty = scheduled_pred_qty
        if norm_rule_type == "bench_sequence" and rule.predecessor_area_id in area_tonnes_map:
            pred_total_qty = max(scheduled_pred_qty, area_tonnes_map[rule.predecessor_area_id])
        target_qty = (min_pct / 100.0) * pred_total_qty
        cum_qty = 0.0
        ready_task = pred_sorted[-1]
        _rc, ready_pidx = _task_cal_and_idx(ready_task)
        threshold_reached = pred_total_qty <= 0.0

        if same_single_cal and pred_total_qty > 0.0:
            qty_by_pidx: Dict[int, float] = {}
            task_by_pidx: Dict[int, Task] = {}
            for pt in pred_sorted:
                _ptc, pidx = _task_cal_and_idx(pt)
                if pidx is None:
                    continue
                pq_v = max(0.0, float(pt.planned_quantity or 0.0))
                qty_by_pidx[pidx] = qty_by_pidx.get(pidx, 0.0) + pq_v
                task_by_pidx[pidx] = pt
            for pidx in sorted(qty_by_pidx.keys()):
                cum_qty += qty_by_pidx[pidx]
                # R2-M3: When min_pct == 0.0 on a positive-total predecessor, require >0t (not a 0t dummy task)
                ready_now = (qty_by_pidx[pidx] > 0.0) if min_pct <= 0.0 else (cum_qty >= target_qty - 1e-6)
                if ready_now:
                    ready_pidx = pidx
                    ready_task = task_by_pidx[pidx]
                    threshold_reached = True
                    break
        elif same_single_cal and pred_total_qty <= 0.0 and min_pct <= 0.0:
            ready_task = pred_sorted[0]
            _rc, ready_pidx = _task_cal_and_idx(ready_task)

        if not threshold_reached and same_single_cal:
            violations.append({
                "violation_type": "precedence_violation",
                "rule_id": rule.rule_id,
                "rule_name": rule.name,
                "rule_type": rule.rule_type,
                "predecessor_task_id": ready_task.task_id,
                "successor_task_id": first_succ.task_id,
                "min_completion_pct": min_pct,
                "message": (
                    f"Predecessor completes only {cum_qty:,.1f} / {pred_total_qty:,.1f} t "
                    f"(< {min_pct:.0f}% required before successor '{first_succ.task_id}')."
                ),
            })
        elif same_single_cal and ready_pidx is not None and succ_pidx is not None:
            if succ_pidx < ready_pidx + lag:
                violations.append({
                    "violation_type": "precedence_violation",
                    "rule_id": rule.rule_id,
                    "rule_name": rule.name,
                    "rule_type": rule.rule_type,
                    "predecessor_task_id": ready_task.task_id,
                    "successor_task_id": first_succ.task_id,
                    "required_period_index": ready_pidx + lag,
                    "actual_period_index": succ_pidx,
                    "lag_periods": lag,
                    "min_completion_pct": min_pct,
                    "message": (
                        f"Successor starts at period index {succ_pidx} before predecessor reaches "
                        f"{min_pct:.0f}% + lag {lag} (required >= {ready_pidx + lag}, "
                        f"rule: {rule.name or rule.rule_type})"
                    ),
                })
            elif lag == 0:
                # SOL-8-01: Check same-period timestamps for BOTH full (100%) and partial (<100%) completion,
                # failing closed when timestamps are missing and using cumulative qty for multi-pred partial %.
                for st in succ_tasks:
                    _sc2, s_idx = _task_cal_and_idx(st)
                    st_utc = _task_utc(st, "start_datetime")
                    same_preds = [pt for pt in pred_tasks if _task_cal_and_idx(pt)[1] == s_idx]
                    if not same_preds:
                        continue
                    if min_pct >= 100.0 - 1e-6:
                        for pt in same_preds:
                            pt_start_utc = _task_utc(pt, "start_datetime")
                            pt_end_utc = _task_utc(pt, "end_datetime")
                            if (
                                st_utc is None
                                or pt_end_utc is None
                                or (pt_start_utc is not None and pt_end_utc < pt_start_utc)
                                or ((float(pt.planned_quantity or 0.0) > 0.0 or pred_total_qty <= 0.0) and st_utc < pt_end_utc)
                            ):
                                violations.append({
                                    "violation_type": "precedence_violation",
                                    "rule_id": rule.rule_id,
                                    "rule_name": rule.name,
                                    "rule_type": norm_rule_type,
                                    "predecessor_task_id": pt.task_id,
                                    "successor_task_id": st.task_id,
                                    "message": (
                                        f"Successor task starts before predecessor completes "
                                        f"(or same-period timestamps missing; rule: {rule.name or norm_rule_type})"
                                    ),
                                })
                    else:
                        # Global cumulative quantity completed in strictly earlier periods (M-R2-1)
                        cum_before_qty = sum(
                            max(0.0, float(p.planned_quantity or 0.0))
                            for p in pred_tasks
                            if _task_cal_and_idx(p)[1] is not None and s_idx is not None and _task_cal_and_idx(p)[1] < s_idx
                        )
                        if min_pct <= 0.0:
                            # M5 / R2-M3: Unified min_pct==0 semantics — pred must have started (positive qty, or earliest task if total==0)
                            if pred_total_qty <= 0.0:
                                p_starts = [
                                    _task_utc(p, "start_datetime")
                                    for p in same_preds
                                    if _task_utc(p, "start_datetime") is not None
                                ]
                                earlier_started = any(
                                    _task_cal_and_idx(p)[1] is not None and s_idx is not None and _task_cal_and_idx(p)[1] < s_idx
                                    for p in pred_tasks
                                )
                                if earlier_started:
                                    continue
                                if not p_starts or st_utc is None or st_utc < min(p_starts):
                                    violations.append({
                                        "violation_type": "precedence_violation",
                                        "rule_id": rule.rule_id,
                                        "rule_name": rule.name,
                                        "rule_type": norm_rule_type,
                                        "predecessor_task_id": same_preds[0].task_id,
                                        "successor_task_id": st.task_id,
                                        "min_completion_pct": min_pct,
                                        "message": (
                                            f"Successor starts before predecessor begins "
                                            f"(min_completion_pct=0%; rule: {rule.name or norm_rule_type})"
                                        ),
                                    })
                                continue
                            earlier_started = any(
                                float(p.planned_quantity or 0.0) > 0.0
                                and _task_cal_and_idx(p)[1] is not None
                                and s_idx is not None
                                and _task_cal_and_idx(p)[1] < s_idx
                                for p in pred_tasks
                            )
                            if earlier_started:
                                continue
                            pos_p_starts = [
                                _task_utc(p, "start_datetime")
                                for p in same_preds
                                if float(p.planned_quantity or 0.0) > 0.0 and _task_utc(p, "start_datetime") is not None
                            ]
                            if not pos_p_starts or st_utc is None or st_utc < min(pos_p_starts):
                                violations.append({
                                    "violation_type": "precedence_violation",
                                    "rule_id": rule.rule_id,
                                    "rule_name": rule.name,
                                    "rule_type": norm_rule_type,
                                    "predecessor_task_id": same_preds[0].task_id,
                                    "successor_task_id": st.task_id,
                                    "min_completion_pct": min_pct,
                                    "message": (
                                        f"Successor starts before predecessor begins "
                                        f"(min_completion_pct=0%; rule: {rule.name or norm_rule_type})"
                                    ),
                                })
                            continue
                        if cum_before_qty >= target_qty - 1e-6:
                            continue
                        if st_utc is None:
                            violations.append({
                                "violation_type": "precedence_violation",
                                "rule_id": rule.rule_id,
                                "rule_name": rule.name,
                                "rule_type": norm_rule_type,
                                "predecessor_task_id": same_preds[0].task_id,
                                "successor_task_id": st.task_id,
                                "min_completion_pct": min_pct,
                                "message": (
                                    f"Successor missing start timestamp for same-period {min_pct:.0f}% partial "
                                    f"completion check (rule: {rule.name or norm_rule_type})"
                                ),
                            })
                            continue
                        missing_ts = any(
                            _task_utc(p, "start_datetime") is None
                            or _task_utc(p, "end_datetime") is None
                            or (
                                _task_utc(p, "end_datetime") <= _task_utc(p, "start_datetime")
                                if float(p.planned_quantity or 0.0) > 0.0
                                else _task_utc(p, "end_datetime") < _task_utc(p, "start_datetime")
                            )
                            for p in same_preds
                        )
                        if missing_ts:
                            violations.append({
                                "violation_type": "precedence_violation",
                                "rule_id": rule.rule_id,
                                "rule_name": rule.name,
                                "rule_type": norm_rule_type,
                                "predecessor_task_id": same_preds[0].task_id,
                                "successor_task_id": st.task_id,
                                "min_completion_pct": min_pct,
                                "message": (
                                    f"Predecessor missing valid timestamps for same-period {min_pct:.0f}% partial "
                                    f"completion check (rule: {rule.name or norm_rule_type})"
                                ),
                            })
                            continue
                        # Cumulative predecessor quantity completed by st_utc (linear within each task window)
                        done_qty = 0.0
                        for pt in same_preds:
                            pq = max(0.0, float(pt.planned_quantity or 0.0))
                            if pq <= 0.0:
                                continue
                            ps_u = _task_utc(pt, "start_datetime")
                            pe_u = _task_utc(pt, "end_datetime")
                            if st_utc >= pe_u:
                                done_qty += pq
                            elif st_utc > ps_u:
                                frac = (st_utc - ps_u).total_seconds() / (pe_u - ps_u).total_seconds()
                                done_qty += pq * frac
                        total_done_qty = cum_before_qty + done_qty
                        if pred_total_qty > 0.0 and total_done_qty < target_qty - 1e-6:
                            violations.append({
                                "violation_type": "precedence_violation",
                                "rule_id": rule.rule_id,
                                "rule_name": rule.name,
                                "rule_type": norm_rule_type,
                                "predecessor_task_id": same_preds[0].task_id,
                                "successor_task_id": st.task_id,
                                "min_completion_pct": min_pct,
                                "message": (
                                    f"Successor starts when predecessor is only {100.0 * total_done_qty / pred_total_qty:.1f}% "
                                    f"complete (< {min_pct:.0f}% required; rule: {rule.name or norm_rule_type})"
                                ),
                            })
        else:
            # Period-less / mixed indexed+period-less UTC timestamp branch (SOL-9-03, SOL-9-04, M5, L4):
            # Reject inverted timestamps unconditionally; require start/end strictly ordered on positive-qty
            # predecessors for partial-% rules.
            def _pred_ts_invalid(pt: Task) -> bool:
                ps_u = _task_utc(pt, "start_datetime")
                pe_u = _task_utc(pt, "end_datetime")
                if pe_u is None:
                    return True
                if ps_u is not None and pe_u < ps_u:
                    return True
                if 0.0 < min_pct < 100.0 - 1e-6 and float(pt.planned_quantity or 0.0) > 0.0:
                    if ps_u is None or pe_u <= ps_u:
                        return True
                return False

            missing_pred_ts = any(_pred_ts_invalid(pt) for pt in pred_sorted)
            missing_succ_ts = any(_task_utc(st, "start_datetime") is None for st in succ_sorted)
            if missing_pred_ts or missing_succ_ts:
                violations.append({
                    "violation_type": "precedence_violation",
                    "rule_id": rule.rule_id,
                    "rule_name": rule.name,
                    "rule_type": norm_rule_type,
                    "predecessor_task_id": pred_sorted[-1].task_id,
                    "successor_task_id": first_succ.task_id,
                    "lag_periods": lag,
                    "min_completion_pct": min_pct,
                    "message": (
                        f"Missing valid timestamps to verify period-less/mixed precedence "
                        f"(rule: {rule.name or norm_rule_type})"
                    ),
                })
                continue

            if pred_total_qty > 0.0 and (
                (min_pct <= 0.0 and scheduled_pred_qty <= 0.0)
                or scheduled_pred_qty < target_qty - 1e-6
            ):
                violations.append({
                    "violation_type": "precedence_violation",
                    "rule_id": rule.rule_id,
                    "rule_name": rule.name,
                    "rule_type": norm_rule_type,
                    "predecessor_task_id": pred_sorted[-1].task_id,
                    "successor_task_id": first_succ.task_id,
                    "min_completion_pct": min_pct,
                    "message": (
                        f"Predecessor completes only {scheduled_pred_qty:,.1f} / {pred_total_qty:,.1f} t "
                        f"(< {min_pct:.0f}% required before successor '{first_succ.task_id}')."
                    ),
                })
                continue

            ready_utc: Optional[datetime] = None
            if pred_total_qty <= 0.0:
                ready_utc = (
                    min((_task_utc(pt, "start_datetime") or _task_utc(pt, "end_datetime")) for pt in pred_sorted)
                    if min_pct <= 0.0
                    else max(_task_utc(pt, "end_datetime") for pt in pred_sorted)
                )
            elif min_pct <= 0.0:
                pos_starts = [
                    _task_utc(pt, "start_datetime") or _task_utc(pt, "end_datetime")
                    for pt in pred_sorted
                    if float(pt.planned_quantity or 0.0) > 0.0
                ]
                ready_utc = min(pos_starts) if pos_starts else min(_task_utc(pt, "end_datetime") for pt in pred_sorted)
            elif min_pct >= 100.0 - 1e-6:
                pos_ends = [
                    _task_utc(pt, "end_datetime")
                    for pt in pred_sorted
                    if float(pt.planned_quantity or 0.0) > 0.0
                ]
                ready_utc = max(pos_ends) if pos_ends else max(_task_utc(pt, "end_datetime") for pt in pred_sorted)
            else:
                # Exact piecewise-linear cumulative quantity sweep across all predecessor intervals
                intervals = []
                pts_set = set()
                for pt in pred_sorted:
                    pq = max(0.0, float(pt.planned_quantity or 0.0))
                    if pq <= 0.0:
                        continue
                    ps_u = _task_utc(pt, "start_datetime")
                    pe_u = _task_utc(pt, "end_datetime")
                    dur_s = (pe_u - ps_u).total_seconds()
                    if dur_s <= 0.0:
                        continue
                    intervals.append((ps_u, pe_u, pq / dur_s))
                    pts_set.add(ps_u)
                    pts_set.add(pe_u)
                breakpoints = sorted(pts_set)
                cum_q = 0.0
                for bi in range(len(breakpoints) - 1):
                    t0_u, t1_u = breakpoints[bi], breakpoints[bi + 1]
                    rate_q = sum(r_q for ps_u, pe_u, r_q in intervals if ps_u <= t0_u and pe_u >= t1_u)
                    seg_q = rate_q * (t1_u - t0_u).total_seconds()
                    if cum_q + seg_q >= target_qty - 1e-6:
                        if rate_q > 0.0:
                            need_s = max(0.0, (target_qty - cum_q) / rate_q)
                            ready_utc = t0_u + timedelta(seconds=need_s)
                        else:
                            ready_utc = t0_u
                        break
                    cum_q += seg_q
                if ready_utc is None:
                    ready_utc = breakpoints[-1] if breakpoints else max(_task_utc(pt, "end_datetime") for pt in pred_sorted)

            lag_secs = _resolve_lag_seconds(ref_cal_id, ready_utc, lag, is_start_anchor=False)
            for st in succ_sorted:
                st_utc = _task_utc(st, "start_datetime")
                if (st_utc - ready_utc).total_seconds() < lag_secs - 1e-3:
                    violations.append({
                        "violation_type": "precedence_violation",
                        "rule_id": rule.rule_id,
                        "rule_name": rule.name,
                        "rule_type": norm_rule_type,
                        "predecessor_task_id": pred_sorted[-1].task_id,
                        "successor_task_id": st.task_id,
                        "lag_periods": lag,
                        "min_completion_pct": min_pct,
                        "message": (
                            f"Successor task starts before predecessor reaches {min_pct:.0f}% completion"
                            f"{f' + lag {lag} period(s)' if lag > 0 else ''} (rule: {rule.name or norm_rule_type})"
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

    existing_rules = (
        db.query(PrecedenceRule)
        .filter(PrecedenceRule.site_id == req.site_id, PrecedenceRule.is_active == True)
        .all()
    )
    existing_act_pairs = {
        (r.predecessor_activity_id, r.successor_activity_id)
        for r in existing_rules
        if r.predecessor_area_id is None and r.successor_area_id is None
    }
    created = 0
    candidate_rules = list(existing_rules)
    for rule_def in template.template_rules:
        pred_name = rule_def.get("predecessor_activity", "").lower()
        succ_name = rule_def.get("successor_activity", "").lower()
        lag = rule_def.get("lag", 0)

        pred_id = activity_map.get(pred_name)
        succ_id = activity_map.get(succ_name)

        if not pred_id or not succ_id:
            continue
        # Skip self-activity-only template entries (e.g. Mining -> Mining without area IDs)
        if pred_id == succ_id:
            continue
        if (pred_id, succ_id) in existing_act_pairs:
            continue
        rule = PrecedenceRule(
            site_id=req.site_id,
            rule_type="activity_sequence",
            name=f"{rule_def.get('predecessor_activity')} → {rule_def.get('successor_activity')}",
            predecessor_activity_id=pred_id,
            successor_activity_id=succ_id,
            lag_periods=lag,
        )
        if _detect_precedence_cycles(candidate_rules + [rule]):
            db.rollback()
            raise HTTPException(
                status_code=422,
                detail=f"Template '{template.name}' introduces a precedence cycle.",
            )
        db.add(rule)
        candidate_rules.append(rule)
        existing_act_pairs.add((pred_id, succ_id))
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

    if created_rules:
        db.flush()
        all_site_rules = (
            db.query(PrecedenceRule)
            .filter(PrecedenceRule.site_id == req.site_id, PrecedenceRule.is_active == True)
            .all()
        )
        cycles = _detect_precedence_cycles(all_site_rules)
        if cycles:
            db.rollback()
            raise HTTPException(
                status_code=422,
                detail=f"Auto-generated precedence rules conflict with existing rules: {cycles[0]['message']}",
            )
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
