"""
Schedule-Aligned Material Flow, Blending & Wash Plant MILP Optimizer — Milestone 6 (Pillar 3).

Couples scheduled Production (`Task` rows) with multi-period material routing,
stockpile inventory carryover, discrete Tromp-Ep CHPP cutpoint selection,
and exact linear destination blending specs in a single Google OR-Tools MILP.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
import uuid

from ortools.linear_solver import pywraplp
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from ..domain.models_calendar import Calendar, Period
from ..domain.models_demand import CustomerOrder
from ..domain.models_flow import (
    ArcQualityObjective,
    FlowArc,
    FlowNetwork,
    FlowNode,
    StockpileConfig,
    WashPlantConfig,
)
from ..domain.models_resource import MaterialType, QualityField
from ..domain.models_schedule_results import (
    DecisionExplanation,
    FlowResult,
    InventoryBalance,
)
from ..domain.models_scheduling import ScheduleVersion, Task
from ..domain.models_wash_table import WashPlantOperatingPoint, WashTable
from .canonical_quality import lookup_ash, lookup_cv, resolve_quality_field_value
from .chpp_circuit_service import (
    DEFAULT_REF_FEED_ASH,
    adjust_wash_for_feed_quality_checked,
    evaluate_default_chpp_fallback,
)
from .material_classification import parse_strict_bool
from .wash_plant_service import WashPlantService


SOURCE_TYPES = {"source", "sourcepit", "pit", "miningface"}
STOCKPILE_TYPES = {"stockpile", "stagedstockpile", "rom"}
PLANT_TYPES = {"washplant", "chpp"}
SINK_TYPES = {"productsink", "destination", "loadout", "product"}
DUMP_TYPES = {"dump", "waste", "rejects"}


@dataclass
class MaterialFlowConfig:
    site_id: str
    schedule_version_id: str
    network_id: Optional[str] = None
    calendar_id: Optional[str] = None
    mode: str = "schedule_locked"  # "schedule_locked" | "co_optimized"
    tromp_ep: float = 0.04
    allow_unlimited_plant_capacity: bool = False
    rd_candidates: List[float] = field(
        default_factory=lambda: [1.35, 1.45, 1.55, 1.65, 1.75]
    )
    time_limit_seconds: float = 20.0


def _norm_type(t: Optional[str]) -> str:
    return (t or "").strip().lower().replace("_", "").replace(" ", "")


def _clamp_cov(val: Any) -> float:
    """Strictly parse a coverage fraction in [0, 1]; returns 0.0 on bool/non-finite/invalid."""
    import math as _math

    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return 0.0
    try:
        fv = float(val)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not _math.isfinite(fv):
        return 0.0
    return max(0.0, min(1.0, fv))


def _resolve_stream_cov(cdict: Dict[str, Any], target_name: str) -> float:
    """Resolve canonical coverage fraction for target_name; fails closed to 0.0 on any error/conflict."""
    if not isinstance(cdict, dict) or not cdict:
        return 0.0
    val, err = resolve_quality_field_value(cdict, target_name)
    if err is not None:
        return 0.0
    if val is not None:
        return _clamp_cov(val)
    return 0.0


def _normalize_quality(q: Optional[Dict[str, Any]]) -> Dict[str, float]:
    import math as _math

    out: Dict[str, float] = {}
    if not isinstance(q, dict):
        return out
    for k, v in q.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool) and _math.isfinite(float(v)):
            out[str(k)] = float(v)
    return out


class MaterialFlowOptimizer:
    """Multi-period OR-Tools MILP for Material Flow, Blending, Stockpiles & CHPP."""

    def optimize(
        self,
        db: Session,
        cfg: MaterialFlowConfig,
        commit: bool = True,
        cancel_check: Optional[Any] = None,
        solver_register_hook: Optional[Any] = None,
    ) -> Dict[str, Any]:
        version = (
            db.query(ScheduleVersion)
            .filter(ScheduleVersion.version_id == cfg.schedule_version_id)
            .first()
        )
        if not version:
            raise ValueError(f"ScheduleVersion '{cfg.schedule_version_id}' not found")
        if (version.status or "").lower() in {"published", "archived"}:
            raise PermissionError(
                f"Schedule version '{version.name}' is {version.status} and immutable; "
                "fork a new draft before re-optimizing material flow."
            )

        network_q = db.query(FlowNetwork).filter(FlowNetwork.site_id == cfg.site_id)
        if cfg.network_id:
            network_q = network_q.filter(FlowNetwork.network_id == cfg.network_id)
        network = network_q.filter(FlowNetwork.is_active.is_(True)).first() or network_q.first()
        if not network:
            raise ValueError(f"No FlowNetwork found for site '{cfg.site_id}'")

        nodes: List[FlowNode] = (
            db.query(FlowNode).filter(FlowNode.network_id == network.network_id).all()
        )
        arcs: List[FlowArc] = (
            db.query(FlowArc)
            .filter(FlowArc.network_id == network.network_id, FlowArc.is_enabled.is_(True))
            .all()
        )
        if not nodes or not arcs:
            return {
                "success": False,
                "solver_status": "EMPTY_NETWORK",
                "schedule_version_id": cfg.schedule_version_id,
                "network_id": network.network_id,
                "diagnostics": ["Flow network must contain nodes and enabled arcs."],
            }

        tasks: List[Task] = (
            db.query(Task)
            .filter(Task.schedule_version_id == cfg.schedule_version_id)
            .all()
        )
        # CAL-09: Infer calendar from tasks FIRST when not explicitly provided; never silently drop tasks!
        if cfg.calendar_id:
            sel_cal = (
                db.query(Calendar)
                .filter(Calendar.calendar_id == cfg.calendar_id, Calendar.site_id == cfg.site_id)
                .first()
            )
            if sel_cal is None:
                return {
                    "success": False,
                    "solver_status": "VALIDATION_ERROR",
                    "schedule_version_id": cfg.schedule_version_id,
                    "network_id": network.network_id,
                    "diagnostics": [f"Calendar '{cfg.calendar_id}' not found for site '{cfg.site_id}'."],
                }
            cal_ids = [sel_cal.calendar_id]
        else:
            task_cal_ids: List[str] = []
            task_pids = [t.period_id for t in tasks if t.period_id]
            if task_pids:
                task_cal_ids = sorted(
                    {
                        cid
                        for (cid,) in db.query(Period.calendar_id)
                        .filter(Period.period_id.in_(task_pids))
                        .all()
                        if cid
                    }
                )
            if len(task_cal_ids) > 1:
                return {
                    "success": False,
                    "solver_status": "VALIDATION_ERROR",
                    "schedule_version_id": cfg.schedule_version_id,
                    "network_id": network.network_id,
                    "diagnostics": [
                        f"Tasks span multiple calendars ({task_cal_ids}). "
                        "Specify calendar_id explicitly or re-schedule on one calendar."
                    ],
                }
            if len(task_cal_ids) == 1:
                cal_ids = task_cal_ids
            else:
                from .calendar_service import get_default_calendar

                default_cal = get_default_calendar(db, cfg.site_id)
                cal_ids = [default_cal.calendar_id] if default_cal is not None else []
        periods: List[Period] = (
            db.query(Period)
            .filter(Period.calendar_id.in_(cal_ids))
            .order_by(Period.start_datetime.asc())
            .all()
            if cal_ids
            else []
        )
        if not periods:
            return {
                "success": False,
                "solver_status": "NO_PERIODS",
                "schedule_version_id": cfg.schedule_version_id,
                "network_id": network.network_id,
                "diagnostics": ["No calendar periods defined for site."],
            }

        period_idx_by_id = {p.period_id: idx for idx, p in enumerate(periods)}
        out_of_cal_tasks = [t for t in tasks if t.period_id not in period_idx_by_id]
        if out_of_cal_tasks:
            excl_t = sum(max(0.0, float(t.planned_quantity or 0.0)) for t in out_of_cal_tasks)
            return {
                "success": False,
                "solver_status": "VALIDATION_ERROR",
                "schedule_version_id": cfg.schedule_version_id,
                "network_id": network.network_id,
                "diagnostics": [
                    f"{len(out_of_cal_tasks)} task(s) ({excl_t:,.1f} t) fall outside selected calendar "
                    f"'{cal_ids[0]}' and cannot be silently omitted."
                ],
            }
        node_by_id = {n.node_id: n for n in nodes}
        mat_by_id = {
            m.material_type_id: m
            for m in db.query(MaterialType).filter(MaterialType.site_id == cfg.site_id).all()
        }
        qfield_by_id = {
            qf.quality_field_id: qf
            for qf in db.query(QualityField).filter(QualityField.site_id == cfg.site_id).all()
        }

        source_nodes = [n for n in nodes if _norm_type(n.node_type) in SOURCE_TYPES]
        stockpile_nodes = [n for n in nodes if _norm_type(n.node_type) in STOCKPILE_TYPES]
        plant_nodes = [n for n in nodes if _norm_type(n.node_type) in PLANT_TYPES]
        sink_nodes = [n for n in nodes if _norm_type(n.node_type) in SINK_TYPES]
        dump_nodes = [n for n in nodes if _norm_type(n.node_type) in DUMP_TYPES]

        # Resolve source streams from scheduled tasks
        @dataclass
        class _Stream:
            stream_id: str
            source_node_id: str
            period_idx: int
            tonnes: float
            quality: Dict[str, float]
            material_type_id: Optional[str]
            quality_coverage: Dict[str, float] = field(default_factory=dict)

        streams: List[_Stream] = []
        waste_by_period: Dict[int, float] = defaultdict(float)

        def _match_source_node(t: Task) -> Optional[str]:
            if t.from_node_id and t.from_node_id in node_by_id:
                return t.from_node_id
            for sn in source_nodes:
                if sn.operating_resource_id and sn.operating_resource_id == t.resource_id:
                    return sn.node_id
            area_name = (t.kpi_tags or {}).get("area_name") if isinstance(t.kpi_tags, dict) else None
            if area_name:
                an_low = str(area_name).lower()
                for sn in source_nodes:
                    if sn.name.lower() in an_low or an_low in sn.name.lower():
                        return sn.node_id
            return source_nodes[0].node_id if source_nodes else None

        grouped_supply: Dict[Tuple[str, int, str, Tuple[Tuple[str, float], ...]], float] = defaultdict(float)
        for t in tasks:
            p_idx = period_idx_by_id.get(t.period_id)
            if p_idx is None:
                continue
            qty = max(0.0, float(t.planned_quantity or 0.0))
            if qty <= 1e-6:
                continue

            is_coal = None
            if isinstance(t.kpi_tags, dict) and "is_coal" in t.kpi_tags:
                parsed_coal = parse_strict_bool(t.kpi_tags["is_coal"])
                if parsed_coal is not None:
                    is_coal = parsed_coal
            if is_coal is None and t.material_type_id and t.material_type_id in mat_by_id:
                cat = (mat_by_id[t.material_type_id].category or "").lower()
                is_coal = "waste" not in cat and "overburden" not in cat
            elif is_coal is None:
                is_coal = True

            if not is_coal:
                waste_by_period[p_idx] += qty
                continue

            src_nid = _match_source_node(t)
            if not src_nid:
                continue
            qvec = _normalize_quality(t.expected_quality_vector)
            qkey = tuple(sorted((k, round(v, 6)) for k, v in qvec.items()))
            grouped_supply[(src_nid, p_idx, t.material_type_id or "", qkey)] += qty

        for idx, ((src_nid, p_idx, mat_id, qkey), qty) in enumerate(grouped_supply.items()):
            streams.append(
                _Stream(
                    stream_id=f"src_{idx}",
                    source_node_id=src_nid,
                    period_idx=p_idx,
                    tonnes=qty,
                    quality=dict(qkey),
                    material_type_id=mat_id or None,
                    quality_coverage={k: 1.0 for k, _ in qkey},
                )
            )

        # Load prior balances for this version so re-runs are idempotent with StockpileConfig sync (H-03)
        prev_balances_by_node: Dict[str, List[InventoryBalance]] = defaultdict(list)
        for pb in (
            db.query(InventoryBalance)
            .filter(InventoryBalance.schedule_version_id == cfg.schedule_version_id)
            .all()
        ):
            prev_balances_by_node[pb.node_id].append(pb)

        # Add stockpile opening inventories at period 0 as tracked streams
        sp_configs: Dict[str, StockpileConfig] = {}
        sp_baseline_open: Dict[str, Tuple[float, Dict[str, float], Dict[str, float]]] = {}
        opening_total_tonnes = 0.0
        for sp in stockpile_nodes:
            sc = sp.stockpile_config
            if sc is None:
                sc = (
                    db.query(StockpileConfig)
                    .filter(StockpileConfig.node_id == sp.node_id)
                    .first()
                )
            if sc is not None:
                sp_configs[sp.node_id] = sc
                open_t = max(0.0, float(sc.current_inventory_tonnes or 0.0))
                open_q = _normalize_quality(sc.current_grade_vector)
                open_cov = {
                    str(k): _clamp_cov(v)
                    for k, v in (sc.current_quality_coverage or {}).items()
                }
                prev_node_bals = prev_balances_by_node.get(sp.node_id, [])
                if prev_node_bals:
                    prev_sorted = sorted(
                        prev_node_bals,
                        key=lambda b: period_idx_by_id.get(b.period_id, 10**9),
                    )
                    prev_first, prev_last = prev_sorted[0], prev_sorted[-1]
                    prev_close_val = max(0.0, float(prev_last.closing_tonnes or 0.0))
                    if abs(open_t - prev_close_val) <= 1e-2:
                        # No intervening reclaim/dump since this version last synced StockpileConfig:
                        # restore period-0 opening baseline & exact opening_quality_coverage (SIX-03).
                        open_t = max(0.0, float(prev_first.opening_tonnes or 0.0))
                        open_q = _normalize_quality(prev_first.opening_quality_vector)
                        if open_t <= 1e-6:
                            open_cov = {}
                        elif isinstance(prev_first.opening_quality_coverage, dict):
                            open_cov = {
                                str(k): _clamp_cov(v)
                                for k, v in prev_first.opening_quality_coverage.items()
                            }
                        else:
                            # Legacy balance row without persisted opening coverage: never synthesize 1.0!
                            open_cov = {}
                sp_baseline_open[sp.node_id] = (open_t, open_q, open_cov)
                if open_t > 1e-6:
                    opening_total_tonnes += open_t
                    streams.append(
                        _Stream(
                            stream_id=f"open_{sp.node_id}",
                            source_node_id=sp.node_id,
                            period_idx=0,
                            tonnes=open_t,
                            quality=open_q,
                            material_type_id=None,
                            quality_coverage=dict(open_cov),
                        )
                    )

        # Evaluate candidate RD operating options for every WashPlant node
        @dataclass
        class _CutOption:
            rd: float
            yield_frac: float
            prod_q: Dict[str, float]
            rej_q: Dict[str, float]
            is_synthetic: bool = False
            yield_adjustment: float = 1.0

        def _adjust_cut_option_for_feed(
            opt: _CutOption, feed_q: Dict[str, float], ref_feed_ash: float
        ) -> Tuple[float, Dict[str, float], Dict[str, float], bool, List[str]]:
            """Delegate feed-quality adjustment & fallback plant generation to shared CHPP model (FLOW-R3, SIX-22)."""
            if opt.is_synthetic:
                try:
                    f_ash = lookup_ash(feed_q)
                    f_cv = lookup_cv(feed_q)
                except ValueError as exc:
                    return opt.yield_frac, dict(opt.prod_q), dict(opt.rej_q), False, [str(exc)]
                if f_ash is None or f_cv is None:
                    missing = [lbl for lbl, v in (("Ash", f_ash), ("CV", f_cv)) if v is None]
                    return (
                        opt.yield_frac,
                        dict(opt.prod_q),
                        dict(opt.rej_q),
                        False,
                        [
                            f"Unverified synthetic CHPP operating point: missing feed {' and '.join(missing)}."
                        ],
                    )
                fb = evaluate_default_chpp_fallback(
                    feed_ash=f_ash,
                    feed_cv=f_cv,
                    yield_adjustment=opt.yield_adjustment,
                )
                return fb["yield_frac"], fb["prod_q"], fb["rej_q"], fb["is_valid"], fb["warnings"]
            return adjust_wash_for_feed_quality_checked(
                opt.yield_frac, opt.prod_q, opt.rej_q, feed_q, ref_feed_ash
            )

        wp_options: Dict[str, List[_CutOption]] = {}
        wp_ref_ash: Dict[str, float] = {}
        wp_configs: Dict[str, WashPlantConfig] = {}
        solver_diagnostics: List[str] = []
        for wp in plant_nodes:
            wpc = wp.wash_plant_config or (
                db.query(WashPlantConfig).filter(WashPlantConfig.node_id == wp.node_id).first()
            )
            wp_configs[wp.node_id] = wpc
            table = None
            if wpc and wpc.wash_table_id:
                table = (
                    db.query(WashTable)
                    .filter(WashTable.wash_table_id == wpc.wash_table_id)
                    .first()
                )
            y_adj = float(wpc.yield_adjustment_factor or 1.0) if wpc else 1.0
            opts: List[_CutOption] = []
            ref_ash_samples: List[float] = []
            if table and table.rows:
                for row in table.rows:
                    cy = max(0.0, min(1.0, float(row.cumulative_yield_fraction or 0.0)))
                    pa = lookup_ash(row.product_quality_vector)
                    ra = lookup_ash(row.reject_quality_vector)
                    if pa is not None and ra is not None:
                        ref_ash_samples.append(cy * pa + (1.0 - cy) * ra)
                if wpc and wpc.cutpoint_selection_mode == "FixedRD" and wpc.default_rd_cutpoint:
                    rd_list = [float(wpc.default_rd_cutpoint)]
                else:
                    rd_list = sorted({float(r.rd_cutpoint) for r in table.rows} | set(cfg.rd_candidates))
                for rd in rd_list:
                    yf, pq, rq = WashPlantService.evaluate_tromp_cutpoint(
                        table, rd_cutpoint=rd, ep=cfg.tromp_ep, yield_adjustment=y_adj
                    )
                    opts.append(_CutOption(rd=rd, yield_frac=yf, prod_q=pq, rej_q=rq, is_synthetic=False))
            else:
                solver_diagnostics.append(
                    f"WashPlant '{wp.name}' has no linked washability table; SyntheticFallback placeholder curves applied."
                )
                # SIX-22: Baseline derived from the same shared CHPP circuit fallback simulator.
                fb_base = evaluate_default_chpp_fallback(
                    feed_ash=DEFAULT_REF_FEED_ASH,
                    feed_cv=22.5,
                    yield_adjustment=y_adj,
                )
                opts.append(
                    _CutOption(
                        rd=float(wpc.default_rd_cutpoint or 1.50) if wpc and wpc.default_rd_cutpoint else 1.50,
                        yield_frac=fb_base["yield_frac"],
                        prod_q=fb_base["prod_q"],
                        rej_q=fb_base["rej_q"],
                        is_synthetic=True,
                        yield_adjustment=y_adj,
                    )
                )
                ref_ash_samples.append(DEFAULT_REF_FEED_ASH)
            wp_options[wp.node_id] = opts
            wp_ref_ash[wp.node_id] = (
                round(sum(ref_ash_samples) / len(ref_ash_samples), 4)
                if ref_ash_samples
                else DEFAULT_REF_FEED_ASH
            )

        # Load arc quality objectives + customer orders
        arc_objectives: Dict[str, List[ArcQualityObjective]] = defaultdict(list)
        for ao in (
            db.query(ArcQualityObjective)
            .filter(ArcQualityObjective.arc_id.in_([a.arc_id for a in arcs]))
            .all()
        ):
            arc_objectives[ao.arc_id].append(ao)

        active_orders: List[CustomerOrder] = (
            db.query(CustomerOrder).filter(CustomerOrder.site_id == cfg.site_id).all()
        )

        # Build Google OR-Tools MILP
        solver = pywraplp.Solver.CreateSolver("SCIP") or pywraplp.Solver.CreateSolver("CBC")
        if solver is None:
            raise RuntimeError("No compatible OR-Tools MILP solver available")
        solver.SetTimeLimit(int(max(1.0, cfg.time_limit_seconds) * 1000))

        num_periods = len(periods)
        arcs_from: Dict[str, List[FlowArc]] = defaultdict(list)
        arcs_to: Dict[str, List[FlowArc]] = defaultdict(list)
        for a in arcs:
            arcs_from[a.from_node_id].append(a)
            arcs_to[a.to_node_id].append(a)

        BIG_M = max(
            1e6,
            sum(s.tonnes for s in streams) * 2.0 + opening_total_tonnes + 1000.0,
        )

        # Build unified stream list: raw streams (0..n_raw-1) + washed product streams (n_raw..len-1) (Re-Audit C-05, #17)
        @dataclass
        class _WashedMeta:
            wp_id: str
            opt_idx: int
            raw_stream_idx: int
            yield_frac: float
            rej_q: Dict[str, float]
            rej_cov: Dict[str, float] = field(default_factory=dict)
            is_synthetic: bool = False
            is_valid: bool = True
            violations: List[str] = field(default_factory=list)

        raw_streams = list(streams)
        n_raw = len(raw_streams)
        washed_meta: Dict[int, _WashedMeta] = {}
        invalid_washed_logged: set[Tuple[str, int, str]] = set()
        for wp in plant_nodes:
            opts = wp_options[wp.node_id]
            ref_ash = wp_ref_ash[wp.node_id]
            for k, opt in enumerate(opts):
                for s_i, rst in enumerate(raw_streams):
                    eff_y, eff_pq, eff_rq, is_ok, viols = _adjust_cut_option_for_feed(
                        opt, rst.quality, ref_ash
                    )
                    ws_idx = len(streams)
                    ws_prod_cov = {
                        qk: _resolve_stream_cov(rst.quality_coverage, qk)
                        for qk in eff_pq
                    }
                    ws_rej_cov = {
                        qk: _resolve_stream_cov(rst.quality_coverage, qk)
                        for qk in eff_rq
                    }
                    streams.append(
                        _Stream(
                            stream_id=f"wp_{wp.node_id[:6]}_k{k}_s{s_i}",
                            source_node_id=wp.node_id,
                            period_idx=rst.period_idx,
                            tonnes=0.0,
                            quality=eff_pq,
                            material_type_id=rst.material_type_id,
                            quality_coverage=ws_prod_cov,
                        )
                    )
                    washed_meta[ws_idx] = _WashedMeta(
                        wp_id=wp.node_id,
                        opt_idx=k,
                        raw_stream_idx=s_i,
                        yield_frac=eff_y,
                        rej_q=eff_rq,
                        rej_cov=ws_rej_cov,
                        is_synthetic=opt.is_synthetic,
                        is_valid=is_ok,
                        violations=viols,
                    )
                    if not is_ok:
                        log_key = (wp.node_id, k, viols[0] if viols else "invalid")
                        if log_key not in invalid_washed_logged:
                            invalid_washed_logged.add(log_key)
                            solver_diagnostics.append(
                                f"CHPP_INVALID_OPERATING_POINT: WashPlant '{wp.name}' RD={opt.rd:.2f} "
                                f"excluded for stream '{rst.stream_id}': {'; '.join(viols)}"
                            )

        # Variables
        # 1. Unified stream flow on arcs NOT exiting a WashPlant: f[s_idx, arc_id, t]
        #    (raw streams can travel anywhere; washed product streams cannot re-enter a WashPlant to prevent re-wash loops)
        f: Dict[Tuple[int, str, int], Any] = {}
        # 2. Dispatched or curtailed supply from raw mined stream
        unrouted: Dict[int, Any] = {}
        for s_idx, st in enumerate(streams):
            is_washed = s_idx >= n_raw
            is_open_stream = st.stream_id.startswith("open_")
            if not is_washed and not is_open_stream:
                ub = 0.0 if cfg.mode == "schedule_locked" else st.tonnes
                unrouted[s_idx] = solver.NumVar(0.0, ub, f"unr_s{s_idx}")
            for t in range(st.period_idx, num_periods):
                for a in arcs:
                    from_norm = _norm_type(node_by_id[a.from_node_id].node_type)
                    to_norm = _norm_type(node_by_id[a.to_node_id].node_type)
                    if from_norm in PLANT_TYPES:
                        continue
                    if is_washed and to_norm in PLANT_TYPES:
                        continue
                    f[(s_idx, a.arc_id, t)] = solver.NumVar(0.0, BIG_M, f"f_s{s_idx}_{a.arc_id[:6]}_t{t}")

        # 3. Stockpile closing inventory per stream (raw AND washed product): inv[s_idx, sp_node_id, t]
        inv: Dict[Tuple[int, str, int], Any] = {}
        for sp in stockpile_nodes:
            for s_idx, st in enumerate(streams):
                for t in range(st.period_idx, num_periods):
                    inv[(s_idx, sp.node_id, t)] = solver.NumVar(
                        0.0, BIG_M, f"inv_s{s_idx}_{sp.node_id[:6]}_t{t}"
                    )

        # 4. WashPlant per-stream cutpoint feed & unified washed product output arcs:
        wp_stream_feed: Dict[Tuple[int, int], Any] = {}  # (ws_idx, t) -> feed tonnes
        wp_feed: Dict[Tuple[str, int, int], Any] = {}
        wp_select: Dict[Tuple[str, int, int], Any] = {}
        wp_prod_arc: Dict[Tuple[int, str, int], Any] = {}  # (ws_idx, arc_id, t) -> washed product flow
        wp_rej_stream_arc: Dict[Tuple[int, str, int], Any] = {}  # (ws_idx, arc_id_or_syn, t) -> per-stream reject flow (H-03)
        wp_rej_arc: Dict[Tuple[str, str, int], Any] = {}   # (wp_id, arc_id, t) -> aggregate reject flow (FLOW-03)
        wp_rej: Dict[Tuple[str, int], Any] = {}

        ws_by_wp_opt: Dict[Tuple[str, int], List[int]] = defaultdict(list)
        ws_by_wp_raw: Dict[Tuple[str, int], List[int]] = defaultdict(list)
        for ws_idx, meta in washed_meta.items():
            ws_by_wp_opt[(meta.wp_id, meta.opt_idx)].append(ws_idx)
            ws_by_wp_raw[(meta.wp_id, meta.raw_stream_idx)].append(ws_idx)

        for wp in plant_nodes:
            opts = wp_options[wp.node_id]
            wpc = wp_configs.get(wp.node_id)
            out_arcs = arcs_from.get(wp.node_id, [])
            rej_dest = wpc.reject_destination_node_id if wpc else None
            prod_out_arcs = [
                a for a in out_arcs
                if a.to_node_id != rej_dest
                and _norm_type(node_by_id[a.to_node_id].node_type) not in DUMP_TYPES
            ]
            rej_out_arcs = [
                a for a in out_arcs
                if a.to_node_id == rej_dest
                or _norm_type(node_by_id[a.to_node_id].node_type) in DUMP_TYPES
            ]
            for t in range(num_periods):
                period = periods[t]
                # Respect calendar working flag, maintenance window, and exact duration hours (Re-Audit #22)
                raw_hrs = float(period.calculated_duration_hours or 0.0)
                if not period.is_working_period or period.is_maintenance_window or raw_hrs <= 0.0:
                    wp_cap = 0.0
                    solver_diagnostics.append(
                        f"WashPlant '{wp.name}' unavailable during period '{period.name}' (maintenance/non-working)."
                    )
                else:
                    if wpc is not None and wpc.feed_capacity_tph is not None:
                        wp_cap = max(0.0, float(wpc.feed_capacity_tph)) * raw_hrs
                    elif wp.capacity_tonnes is not None:
                        wp_cap = max(0.0, float(wp.capacity_tonnes))
                    elif cfg.allow_unlimited_plant_capacity:
                        wp_cap = BIG_M
                        solver_diagnostics.append(
                            f"WARNING: WashPlant '{wp.name}' running with explicit allow_unlimited_plant_capacity=True."
                        )
                    else:
                        return {
                            "success": False,
                            "solver_status": "VALIDATION_ERROR",
                            "schedule_version_id": cfg.schedule_version_id,
                            "network_id": network.network_id,
                            "diagnostics": [
                                f"WashPlant '{wp.name}' has no feed_capacity_tph or node capacity_tonnes configured "
                                "(set capacity or pass allow_unlimited_plant_capacity=True)."
                            ],
                        }

                rej_arc_ids = [ra.arc_id for ra in rej_out_arcs]
                if not rej_arc_ids and rej_dest and rej_dest in node_by_id:
                    rej_arc_ids = [f"rej::{wp.node_id}->{rej_dest}"]

                sel_vars = []
                rej_terms = []
                rej_stream_by_arc: Dict[str, List[Any]] = defaultdict(list)
                for k in range(len(opts)):
                    fv = solver.NumVar(0.0, wp_cap, f"wpf_{wp.node_id[:6]}_k{k}_t{t}")
                    sv = solver.BoolVar(f"wpsel_{wp.node_id[:6]}_k{k}_t{t}")
                    wp_feed[(wp.node_id, k, t)] = fv
                    wp_select[(wp.node_id, k, t)] = sv
                    sel_vars.append(sv)
                    solver.Add(fv <= wp_cap * sv)

                    k_feed_terms = []
                    for ws_idx in ws_by_wp_opt.get((wp.node_id, k), []):
                        meta = washed_meta[ws_idx]
                        rst = raw_streams[meta.raw_stream_idx]
                        if t < rst.period_idx:
                            continue
                        sfv = solver.NumVar(0.0, wp_cap, f"wpsf_{ws_idx}_t{t}")
                        wp_stream_feed[(ws_idx, t)] = sfv
                        k_feed_terms.append(sfv)
                        if not meta.is_valid:
                            # FLOW-R3: Exclude physically invalid cutpoint options (clamped/non-conserving CV or Ash)
                            solver.Add(sfv == 0.0)
                        rej_terms.append((1.0 - meta.yield_frac) * sfv)

                        prod_arcs_terms = []
                        for a in prod_out_arcs:
                            pv = solver.NumVar(0.0, wp_cap, f"wpp_{ws_idx}_{a.arc_id[:6]}_t{t}")
                            wp_prod_arc[(ws_idx, a.arc_id, t)] = pv
                            prod_arcs_terms.append(pv)
                        if prod_arcs_terms:
                            solver.Add(sum(prod_arcs_terms) == meta.yield_frac * sfv)
                        else:
                            # Cannot wash if no product exit arc exists
                            solver.Add(sfv == 0.0)

                        if rej_arc_ids:
                            rs_terms = []
                            for r_arc_id in rej_arc_ids:
                                rsv = solver.NumVar(0.0, wp_cap, f"wprs_{ws_idx}_{r_arc_id[:6]}_t{t}")
                                wp_rej_stream_arc[(ws_idx, r_arc_id, t)] = rsv
                                rs_terms.append(rsv)
                                rej_stream_by_arc[r_arc_id].append(rsv)
                            solver.Add(sum(rs_terms) == (1.0 - meta.yield_frac) * sfv)

                    solver.Add(fv == (sum(k_feed_terms) if k_feed_terms else 0.0))

                if sel_vars:
                    solver.Add(sum(sel_vars) <= 1)

                rv = solver.NumVar(0.0, wp_cap, f"wprej_{wp.node_id[:6]}_t{t}")
                wp_rej[(wp.node_id, t)] = rv
                solver.Add(rv == (sum(rej_terms) if rej_terms else 0.0))
                if rej_out_arcs:
                    rej_arc_vars = []
                    for ra in rej_out_arcs:
                        rav = solver.NumVar(0.0, wp_cap, f"wpreja_{wp.node_id[:5]}_{ra.arc_id[:5]}_t{t}")
                        wp_rej_arc[(wp.node_id, ra.arc_id, t)] = rav
                        rej_arc_vars.append(rav)
                        r_parts = rej_stream_by_arc.get(ra.arc_id, [])
                        solver.Add(rav == (sum(r_parts) if r_parts else 0.0))
                    solver.Add(sum(rej_arc_vars) == rv)
                elif rej_dest and rej_dest in node_by_id:
                    # Synthetic conservation arc tracking for configured reject destination (FLOW-03)
                    rej_arc_id = f"rej::{wp.node_id}->{rej_dest}"
                    rav = solver.NumVar(0.0, wp_cap, f"wprejd_{wp.node_id[:5]}_t{t}")
                    wp_rej_arc[(wp.node_id, rej_arc_id, t)] = rav
                    r_parts = rej_stream_by_arc.get(rej_arc_id, [])
                    solver.Add(rav == (sum(r_parts) if r_parts else 0.0))
                    solver.Add(rav == rv)

                # Per-raw-stream plant feed conservation: incoming raw stream == sum over cutpoints k
                for s_i, rst in enumerate(raw_streams):
                    if t < rst.period_idx:
                        continue
                    in_s = [
                        f[(s_i, a.arc_id, t)]
                        for a in arcs_to.get(wp.node_id, [])
                        if (s_i, a.arc_id, t) in f
                    ]
                    out_s = [
                        wp_stream_feed[(ws_idx, t)]
                        for ws_idx in ws_by_wp_raw.get((wp.node_id, s_i), [])
                        if (ws_idx, t) in wp_stream_feed
                    ]
                    if in_s or out_s:
                        solver.Add(
                            (sum(in_s) if in_s else 0.0) == (sum(out_s) if out_s else 0.0)
                        )
                solver.Add(sum(wp_feed[(wp.node_id, k, t)] for k in range(len(opts))) <= wp_cap)

        # Flow conservation at Source, Pass-through, and Stockpile nodes
        for n in nodes:
            ntype = _norm_type(n.node_type)
            if ntype in PLANT_TYPES or ntype in SINK_TYPES or ntype in DUMP_TYPES:
                continue

            if ntype in STOCKPILE_TYPES:
                sc = sp_configs.get(n.node_id)
                min_cap = max(0.0, float(sc.min_capacity_tonnes or 0.0)) if sc else 0.0
                max_cap = (
                    float(sc.max_capacity_tonnes)
                    if sc and sc.max_capacity_tonnes is not None
                    else (float(n.capacity_tonnes) if n.capacity_tonnes is not None else BIG_M)
                )
                for t in range(num_periods):
                    total_inv_vars = []
                    for s_idx, st in enumerate(streams):
                        if t < st.period_idx:
                            continue
                        open_s = (
                            st.tonnes
                            if (t == 0 and st.stream_id == f"open_{n.node_id}")
                            else (inv[(s_idx, n.node_id, t - 1)] if t > st.period_idx else 0.0)
                        )
                        in_s = [
                            f[(s_idx, a.arc_id, t)]
                            for a in arcs_to.get(n.node_id, [])
                            if (s_idx, a.arc_id, t) in f
                        ] + [
                            wp_prod_arc[(s_idx, a.arc_id, t)]
                            for a in arcs_to.get(n.node_id, [])
                            if (s_idx, a.arc_id, t) in wp_prod_arc
                        ]
                        out_s = [
                            f[(s_idx, a.arc_id, t)]
                            for a in arcs_from.get(n.node_id, [])
                            if (s_idx, a.arc_id, t) in f
                        ]
                        inv_t = inv[(s_idx, n.node_id, t)]
                        total_inv_vars.append(inv_t)
                        solver.Add(
                            open_s + (sum(in_s) if in_s else 0.0) - (sum(out_s) if out_s else 0.0)
                            == inv_t
                        )
                    rej_in_vars = []
                    for wp_node in plant_nodes:
                        for a in arcs_to.get(n.node_id, []):
                            if a.from_node_id == wp_node.node_id and (wp_node.node_id, a.arc_id, t) in wp_rej_arc:
                                rej_in_vars.append(wp_rej_arc[(wp_node.node_id, a.arc_id, t)])
                        syn_key = (wp_node.node_id, f"rej::{wp_node.node_id}->{n.node_id}", t)
                        if syn_key in wp_rej_arc:
                            rej_in_vars.append(wp_rej_arc[syn_key])
                    # FLOW-R4: Include cumulative wash-plant reject inflows in stockpile capacity!
                    if total_inv_vars or rej_in_vars:
                        cum_rej_in_vars = []
                        for t_prev in range(t + 1):
                            for wp_node in plant_nodes:
                                for a in arcs_to.get(n.node_id, []):
                                    if a.from_node_id == wp_node.node_id and (wp_node.node_id, a.arc_id, t_prev) in wp_rej_arc:
                                        cum_rej_in_vars.append(wp_rej_arc[(wp_node.node_id, a.arc_id, t_prev)])
                                syn_k = (wp_node.node_id, f"rej::{wp_node.node_id}->{n.node_id}", t_prev)
                                if syn_k in wp_rej_arc:
                                    cum_rej_in_vars.append(wp_rej_arc[syn_k])
                        tot_expr = (sum(total_inv_vars) if total_inv_vars else 0.0) + (sum(cum_rej_in_vars) if cum_rej_in_vars else 0.0)
                        solver.Add(tot_expr >= min_cap)
                        solver.Add(tot_expr <= max_cap)
            else:
                # Source / Crusher / Conveyor pass-through nodes
                for t in range(num_periods):
                    for s_idx, st in enumerate(streams):
                        if t < st.period_idx:
                            continue
                        sup = st.tonnes if (s_idx < n_raw and st.source_node_id == n.node_id and t == st.period_idx) else 0.0
                        in_s = [
                            f[(s_idx, a.arc_id, t)]
                            for a in arcs_to.get(n.node_id, [])
                            if (s_idx, a.arc_id, t) in f
                        ] + [
                            wp_prod_arc[(s_idx, a.arc_id, t)]
                            for a in arcs_to.get(n.node_id, [])
                            if (s_idx, a.arc_id, t) in wp_prod_arc
                        ]
                        out_s = [
                            f[(s_idx, a.arc_id, t)]
                            for a in arcs_from.get(n.node_id, [])
                            if (s_idx, a.arc_id, t) in f
                        ]
                        unr = unrouted[s_idx] if (sup > 0 and s_idx in unrouted) else 0.0
                        if sup > 0 or in_s or out_s:
                            solver.Add(
                                sup + (sum(in_s) if in_s else 0.0)
                                == (sum(out_s) if out_s else 0.0) + unr
                            )

        # Arc capacity limits
        for a in arcs:
            if a.capacity_tonnes_per_period is None:
                continue
            cap_a = float(a.capacity_tonnes_per_period)
            for t in range(num_periods):
                terms = [f[(s_i, a.arc_id, t)] for s_i in range(len(streams)) if (s_i, a.arc_id, t) in f]
                if _norm_type(node_by_id[a.from_node_id].node_type) in PLANT_TYPES:
                    terms.extend(
                        wp_prod_arc[(ws_idx, a.arc_id, t)]
                        for ws_idx in washed_meta
                        if (ws_idx, a.arc_id, t) in wp_prod_arc
                    )
                    if (a.from_node_id, a.arc_id, t) in wp_rej_arc:
                        terms.append(wp_rej_arc[(a.from_node_id, a.arc_id, t)])
                if terms:
                    solver.Add(sum(terms) <= cap_a)

        # True linear destination blending constraints from ArcQualityObjectives (H-03: all target nodes, incl. non-sink!)
        quality_slacks: List[Tuple[float, Any, str]] = []
        target_nodes_with_objs = [
            n
            for n in nodes
            if any(arc_objectives.get(a.arc_id) for a in arcs_to.get(n.node_id, []))
        ]
        for t in range(num_periods):
            for sink in target_nodes_with_objs:
                in_arcs_sink = arcs_to.get(sink.node_id, [])
                if not in_arcs_sink:
                    continue
                # Group incoming flows by objective on incoming arcs (destination blend!)
                dest_objs: List[ArcQualityObjective] = []
                for a in in_arcs_sink:
                    dest_objs.extend(arc_objectives.get(a.arc_id, []))

                if not dest_objs:
                    continue

                # Build list of (var, quality_dict, coverage_dict) entering this sink in period t
                # H-03 / FLOW-7-01: Include BOTH washed product AND wash-plant reject stream components WITH coverage!
                in_components: List[Tuple[Any, Dict[str, float], Dict[str, float]]] = []
                for a in in_arcs_sink:
                    from_ntype = _norm_type(node_by_id[a.from_node_id].node_type)
                    if from_ntype in PLANT_TYPES:
                        for ws_idx, ws_st in enumerate(streams):
                            if ws_idx < n_raw:
                                continue
                            key = (ws_idx, a.arc_id, t)
                            if key in wp_prod_arc:
                                in_components.append((wp_prod_arc[key], ws_st.quality, ws_st.quality_coverage))
                            if key in wp_rej_stream_arc:
                                in_components.append((wp_rej_stream_arc[key], washed_meta[ws_idx].rej_q, washed_meta[ws_idx].rej_cov))
                    else:
                        for s_i, st in enumerate(streams):
                            key = (s_i, a.arc_id, t)
                            if key in f:
                                in_components.append((f[key], st.quality, st.quality_coverage))

                if not in_components:
                    continue

                for obj_rule in dest_objs:
                    qf = qfield_by_id.get(obj_rule.quality_field_id)
                    fname = qf.name if qf else None
                    if not fname:
                        continue
                    pw = max(1.0, float(obj_rule.penalty_weight or 50.0))

                    # Unified canonical basis-safe & finite lookup (FLOW-06, FLOW-07)
                    def _lookup_q(qdict: Dict[str, float], target_name: str = fname) -> Optional[float]:
                        val, err = resolve_quality_field_value(qdict, target_name)
                        if err is not None:
                            return None
                        return val

                    def _lookup_q_err(qdict: Dict[str, float], target_name: str = fname) -> Optional[str]:
                        _, err = resolve_quality_field_value(qdict, target_name)
                        return err

                    def _lookup_cov(qdict: Dict[str, float], cdict: Dict[str, float], target_name: str = fname) -> float:
                        if _lookup_q(qdict, target_name) is None:
                            return 0.0
                        return _resolve_stream_cov(cdict, target_name)

                    missing_terms = [
                        (1.0 - _lookup_cov(qd, cd)) * var
                        for var, qd, cd in in_components
                        if _lookup_cov(qd, cd) < 1.0 - 1e-6
                    ]
                    missing_stream_count = len(missing_terms)
                    conflict_errs = [e for _, qd, _ in in_components if (e := _lookup_q_err(qd)) is not None]
                    if conflict_errs and obj_rule.hard_constraint:
                        return {
                            "success": False,
                            "solver_status": "VALIDATION_ERROR",
                            "schedule_version_id": cfg.schedule_version_id,
                            "network_id": network.network_id,
                            "diagnostics": [
                                f"Sink '{sink.name}' period '{periods[t].name}' rule '{fname}' "
                                f"has invalid/conflicting analyte data: {conflict_errs[0]}"
                            ],
                        }
                    if missing_stream_count > 0:
                        msg = (
                            f"Sink '{sink.name}' period '{periods[t].name}' field '{fname}' incomplete/missing on "
                            f"{missing_stream_count}/{len(in_components)} incoming stream components."
                        )
                        if obj_rule.hard_constraint:
                            if all(_lookup_cov(qd, cd) <= 1e-6 for _, qd, cd in in_components):
                                return {
                                    "success": False,
                                    "solver_status": "VALIDATION_ERROR",
                                    "schedule_version_id": cfg.schedule_version_id,
                                    "network_id": network.network_id,
                                    "diagnostics": [
                                        f"Sink '{sink.name}' period '{periods[t].name}' rule requires canonical quality "
                                        f"field '{fname}', which has 0% coverage across all incoming streams."
                                    ],
                                }
                            for var, qd, cd in in_components:
                                if _lookup_cov(qd, cd) < 1.0 - 1e-6:
                                    solver.Add(var == 0.0)
                            solver_diagnostics.append(f"INFO: {msg} Excluded unmeasured/partial-coverage streams from hard rule.")
                        else:
                            # ALWAYS penalize unmeasured flow on soft rules — weighted by (1 - cov)! (FLOW-01, FLOW-7-01)
                            solver_diagnostics.append(f"WARNING: {msg}")
                            sl_miss = solver.NumVar(0.0, BIG_M, f"qmiss_{sink.node_id[:5]}_{fname}_{t}")
                            solver.Add(sl_miss == sum(missing_terms))
                            quality_slacks.append((pw, sl_miss, f"{sink.name} {fname} unmeasured @ {periods[t].name}"))

                    if obj_rule.max_value is not None:
                        qmax = float(obj_rule.max_value)
                        tol = float(obj_rule.tolerance or 0.0)
                        terms = []
                        for var, qd, cd in in_components:
                            qv = _lookup_q(qd)
                            cov = _lookup_cov(qd, cd)
                            if qv is not None and cov > 1e-6:
                                terms.append((qv - (qmax + tol)) * cov * var)
                        if terms:
                            if obj_rule.hard_constraint:
                                solver.Add(sum(terms) <= 0.0)
                            else:
                                sl_max = solver.NumVar(0.0, BIG_M * 100.0, f"qmax_{sink.node_id[:5]}_{fname}_{t}")
                                solver.Add(sum(terms) <= sl_max)
                                quality_slacks.append((pw, sl_max, f"{sink.name} {fname} <= {qmax} @ {periods[t].name}"))

                    if obj_rule.min_value is not None:
                        qmin = float(obj_rule.min_value)
                        tol = float(obj_rule.tolerance or 0.0)
                        terms = []
                        for var, qd, cd in in_components:
                            qv = _lookup_q(qd)
                            cov = _lookup_cov(qd, cd)
                            if qv is not None and cov > 1e-6:
                                terms.append(((qmin - tol) - qv) * cov * var)
                        if terms:
                            if obj_rule.hard_constraint:
                                solver.Add(sum(terms) <= 0.0)
                            else:
                                sl_min = solver.NumVar(0.0, BIG_M * 100.0, f"qmin_{sink.node_id[:5]}_{fname}_{t}")
                                solver.Add(sum(terms) <= sl_min)
                                quality_slacks.append((pw, sl_min, f"{sink.name} {fname} >= {qmin} @ {periods[t].name}"))

                    if (obj_rule.objective_type or "").strip().lower() == "target" and obj_rule.target_value is not None:
                        qtgt = float(obj_rule.target_value)
                        tol = float(obj_rule.tolerance or 0.0)
                        hi_terms = []
                        lo_terms = []
                        for var, qd, cd in in_components:
                            qv = _lookup_q(qd)
                            cov = _lookup_cov(qd, cd)
                            if qv is not None and cov > 1e-6:
                                hi_terms.append((qv - (qtgt + tol)) * cov * var)
                                lo_terms.append(((qtgt - tol) - qv) * cov * var)
                        if hi_terms:
                            if obj_rule.hard_constraint:
                                solver.Add(sum(hi_terms) <= 0.0)
                                solver.Add(sum(lo_terms) <= 0.0)
                            else:
                                sl_hi = solver.NumVar(0.0, BIG_M * 100.0, f"qtgthi_{sink.node_id[:5]}_{fname}_{t}")
                                sl_lo = solver.NumVar(0.0, BIG_M * 100.0, f"qtgtlo_{sink.node_id[:5]}_{fname}_{t}")
                                solver.Add(sum(hi_terms) <= sl_hi)
                                solver.Add(sum(lo_terms) <= sl_lo)
                                quality_slacks.append((pw, sl_hi, f"{sink.name} {fname} <= target {qtgt} @ {periods[t].name}"))
                                quality_slacks.append((pw, sl_lo, f"{sink.name} {fname} >= target {qtgt} @ {periods[t].name}"))

        # CustomerOrder demand fulfillment constraints — explicit non-overlapping allocation (Re-Audit C-04, #16)
        order_tracking: List[Tuple[CustomerOrder, Any, Any, float]] = []
        sink_period_allocs: Dict[Tuple[str, int], List[Any]] = defaultdict(list)

        def _sink_inflow_terms(sink_id: str, t_idx: int) -> List[Any]:
            terms: List[Any] = []
            for a in arcs_to.get(sink_id, []):
                from_ntype = _norm_type(node_by_id[a.from_node_id].node_type)
                if from_ntype in PLANT_TYPES:
                    for ws_idx in washed_meta:
                        key = (ws_idx, a.arc_id, t_idx)
                        if key in wp_prod_arc:
                            terms.append(wp_prod_arc[key])
                else:
                    for s_i in range(len(streams)):
                        key = (s_i, a.arc_id, t_idx)
                        if key in f:
                            terms.append(f[key])
            return terms

        for o_idx, order in enumerate(active_orders):
            status_low = (order.status or "open").strip().lower()
            if status_low in {"cancelled", "fulfilled"}:
                continue
            target_t = float(getattr(order, "order_tonnes", None) or 0.0)
            if target_t <= 0.0:
                continue

            # Match destination sinks by product_name / product_id / customer_name (or all sinks if no specific match)
            match_tokens = {
                tok.strip().lower()
                for tok in [order.product_name, order.product_id, order.customer_name]
                if tok and str(tok).strip()
            }
            matched_sink_ids = {
                s.node_id
                for s in sink_nodes
                if any(tok in (s.name or "").lower() for tok in match_tokens)
            }
            if not matched_sink_ids:
                matched_sink_ids = {s.node_id for s in sink_nodes}
                solver_diagnostics.append(
                    f"Order '{order.order_id}' ({order.customer_name} / {order.product_name}) did not match a specific sink name; scoped to all sink nodes."
                )

            # Strict due date: period must FINISH on or before due_date; never fall back to last period (Re-Audit #16)
            due_dt = getattr(order, "due_date", None)
            if due_dt is not None:
                eligible_t = [
                    idx
                    for idx, p in enumerate(periods)
                    if p.end_datetime is not None and p.end_datetime <= due_dt
                ]
                if not eligible_t:
                    solver_diagnostics.append(
                        f"Order '{order.order_id}' due_date ({due_dt}) precedes completion of all scheduling periods; full shortfall recorded."
                    )
            else:
                eligible_t = list(range(num_periods))

            alloc_vars: List[Any] = []
            for s_id in sorted(matched_sink_ids):
                for t_idx in eligible_t:
                    if not _sink_inflow_terms(s_id, t_idx):
                        continue
                    av = solver.NumVar(0.0, target_t, f"ord_{o_idx}_{s_id[:4]}_t{t_idx}")
                    alloc_vars.append(av)
                    sink_period_allocs[(s_id, t_idx)].append(av)

            deliv_var = solver.NumVar(0.0, target_t, f"ord_del_{order.order_id[:6]}")
            short_var = solver.NumVar(0.0, target_t, f"ord_sh_{order.order_id[:6]}")
            solver.Add(deliv_var == (sum(alloc_vars) if alloc_vars else 0.0))
            solver.Add(deliv_var + short_var >= target_t)
            pen_total = float(getattr(order, "penalty_if_missed", None) or 0.0)
            pen_per_t = (pen_total / target_t) if pen_total > 0 else 25.0
            order_tracking.append((order, deliv_var, short_var, pen_per_t))

        # Shared sink-period allocation conservation: sum(order allocations) <= total physical inflow (Re-Audit C-04)
        for (s_id, t_idx), a_vars in sink_period_allocs.items():
            inflow_terms = _sink_inflow_terms(s_id, t_idx)
            solver.Add(sum(a_vars) <= (sum(inflow_terms) if inflow_terms else 0.0))

        # Objective: Maximize delivered product benefit - arc cost - penalties
        obj = solver.Objective()
        arc_by_id = {a.arc_id: a for a in arcs}
        for (s_i, arc_id, t), var in f.items():
            arc = arc_by_id[arc_id]
            to_ntype = _norm_type(node_by_id[arc.to_node_id].node_type)
            ben = float(arc.benefit_per_tonne or 0.0)
            if to_ntype in SINK_TYPES and ben == 0.0:
                ben = 110.0 if s_i >= n_raw else 100.0
            cost = float(arc.cost_per_tonne or 0.0)
            obj.SetCoefficient(var, ben - cost)

        for (ws_idx, arc_id, t), var in wp_prod_arc.items():
            arc = arc_by_id[arc_id]
            to_ntype = _norm_type(node_by_id[arc.to_node_id].node_type)
            ben = float(arc.benefit_per_tonne or 0.0)
            if to_ntype in SINK_TYPES and ben == 0.0:
                ben = 110.0
            cost = float(arc.cost_per_tonne or 0.0)
            obj.SetCoefficient(var, ben - cost)

        for (wp_id, arc_id, t), var in wp_rej_arc.items():
            arc = arc_by_id.get(arc_id)
            if arc is None:
                continue
            cost = float(arc.cost_per_tonne or 0.0)
            if cost != 0.0:
                obj.SetCoefficient(var, -cost)

        # Inventory holding tiny negative tie-breaker so material moves promptly unless blending benefits
        for var in inv.values():
            obj.SetCoefficient(var, -0.05)

        unrouted_penalty = 5000.0 if cfg.mode == "schedule_locked" else 5.0
        for s_i, var in unrouted.items():
            obj.SetCoefficient(var, -unrouted_penalty)

        for pw, sl_var, _ in quality_slacks:
            obj.SetCoefficient(sl_var, -pw)

        for _, _, short_var, pen_per_t in order_tracking:
            obj.SetCoefficient(short_var, -pen_per_t)

        obj.SetMaximization()
        if solver_register_hook is not None:
            solver_register_hook(solver)
        try:
            if cancel_check is not None and cancel_check():
                return {
                    "success": False,
                    "solver_status": "CANCELLED",
                    "schedule_version_id": cfg.schedule_version_id,
                    "network_id": network.network_id,
                    "diagnostics": ["Material flow optimization cancelled before solve."],
                }
            status_code = solver.Solve()
        finally:
            if solver_register_hook is not None:
                solver_register_hook(None)
        solver_objective_value = (
            round(float(obj.Value()), 2)
            if status_code in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE)
            else 0.0
        )
        status_map = {
            pywraplp.Solver.OPTIMAL: "OPTIMAL",
            pywraplp.Solver.FEASIBLE: "FEASIBLE",
            pywraplp.Solver.INFEASIBLE: "INFEASIBLE",
        }
        status_name = status_map.get(status_code, "OTHER")
        if status_code not in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE):
            from .observability import record_domain_event

            record_domain_event(
                "material_flow_solver_infeasible",
                site_id=cfg.site_id,
                details={"schedule_version_id": cfg.schedule_version_id, "status": status_name},
                metric_name="solver_infeasible_total",
            )
            return {
                "success": False,
                "solver_status": status_name,
                "schedule_version_id": cfg.schedule_version_id,
                "network_id": network.network_id,
                "diagnostics": [f"Material flow MILP returned {status_name}"],
            }

        # Clear previous flow/inventory/CHPP results for this version
        db.query(FlowResult).filter(
            FlowResult.schedule_version_id == cfg.schedule_version_id
        ).delete(synchronize_session=False)
        db.query(InventoryBalance).filter(
            InventoryBalance.schedule_version_id == cfg.schedule_version_id
        ).delete(synchronize_session=False)
        db.query(WashPlantOperatingPoint).filter(
            WashPlantOperatingPoint.schedule_version_id == cfg.schedule_version_id
        ).delete(synchronize_session=False)
        from ..domain.models_schedule_results import DecisionExplanation
        # FLOW-9-01: Delete prior flow explanations using actual column `decision_type` (was broken `rule_name`).
        db.query(DecisionExplanation).filter(
            DecisionExplanation.schedule_version_id == cfg.schedule_version_id,
            DecisionExplanation.decision_type.in_(["Blend", "Routing", "Cutpoint", "CHPP_CUTPOINT", "MATERIAL_FLOW", "FLOW_BLENDING"]),
        ).delete(synchronize_session=False)

        flows_out: List[Dict[str, Any]] = []
        total_product_tonnes = 0.0
        total_reject_tonnes = 0.0
        total_waste_tonnes = sum(waste_by_period.values())
        total_unrouted_tonnes = sum(float(v.solution_value()) for v in unrouted.values())

        # Persist aggregated FlowResult rows per (arc, period) — including CHPP reject flows & quality (H-03 / FLOW-03)
        def _weighted_reject_quality(r_arc_id: str, t_idx: int) -> Dict[str, float]:
            q_num: Dict[str, float] = defaultdict(float)
            q_w: Dict[str, float] = defaultdict(float)
            for ws_idx, meta in washed_meta.items():
                rsk = (ws_idx, r_arc_id, t_idx)
                if rsk in wp_rej_stream_arc:
                    rv = float(wp_rej_stream_arc[rsk].solution_value())
                    if rv > 1e-4:
                        for qk, qv in meta.rej_q.items():
                            rw_frac = _resolve_stream_cov(meta.rej_cov, qk)
                            if rw_frac > 0.0:
                                q_num[qk] += rv * rw_frac * qv
                                q_w[qk] += rv * rw_frac
            return {k: round(q_num[k] / q_w[k], 4) for k in q_num if q_w[k] > 1e-6}

        reject_to_node_period: Dict[Tuple[str, int], float] = defaultdict(float)
        for t, period in enumerate(periods):
            for wp in plant_nodes:
                wpc = wp_configs.get(wp.node_id)
                rej_dest = wpc.reject_destination_node_id if wpc else None
                rej_candidates = [
                    ra for ra in arcs_from.get(wp.node_id, [])
                    if ra.to_node_id == rej_dest or _norm_type(node_by_id[ra.to_node_id].node_type) in DUMP_TYPES
                ]
                for ra in rej_candidates:
                    rkey = (wp.node_id, ra.arc_id, t)
                    if rkey in wp_rej_arc:
                        rqty = float(wp_rej_arc[rkey].solution_value())
                        if rqty > 1e-4:
                            rej_qvec = _weighted_reject_quality(ra.arc_id, t)
                            fr_r = FlowResult(
                                flow_result_id=str(uuid.uuid4()),
                                schedule_version_id=cfg.schedule_version_id,
                                period_id=period.period_id,
                                from_node_id=wp.node_id,
                                to_node_id=ra.to_node_id,
                                arc_id=ra.arc_id,
                                tonnes=round(rqty, 4),
                                quality_vector=rej_qvec,
                                cost=round(rqty * float(ra.cost_per_tonne or 0.0), 2),
                                benefit=0.0,
                                penalty_cost=0.0,
                            )
                            db.add(fr_r)
                            flows_out.append(
                                {
                                    "flow_result_id": fr_r.flow_result_id,
                                    "period_id": period.period_id,
                                    "from_node_id": wp.node_id,
                                    "to_node_id": ra.to_node_id,
                                    "arc_id": ra.arc_id,
                                    "stream_type": "reject",
                                    "tonnes": fr_r.tonnes,
                                    "quality_vector": rej_qvec,
                                }
                            )
                            reject_to_node_period[(ra.to_node_id, t)] += rqty
                if rej_dest and rej_dest in node_by_id:
                    syn_arc_id = f"rej::{wp.node_id}->{rej_dest}"
                    syn_key = (wp.node_id, syn_arc_id, t)
                    if syn_key in wp_rej_arc:
                        rqty = float(wp_rej_arc[syn_key].solution_value())
                        if rqty > 1e-4:
                            rej_qvec = _weighted_reject_quality(syn_arc_id, t)
                            fr_r = FlowResult(
                                flow_result_id=str(uuid.uuid4()),
                                schedule_version_id=cfg.schedule_version_id,
                                period_id=period.period_id,
                                from_node_id=wp.node_id,
                                to_node_id=rej_dest,
                                arc_id=None,
                                tonnes=round(rqty, 4),
                                quality_vector=rej_qvec,
                                cost=0.0,
                                benefit=0.0,
                                penalty_cost=0.0,
                            )
                            db.add(fr_r)
                            flows_out.append(
                                {
                                    "flow_result_id": fr_r.flow_result_id,
                                    "period_id": period.period_id,
                                    "from_node_id": wp.node_id,
                                    "to_node_id": rej_dest,
                                    "arc_id": None,
                                    "stream_type": "reject",
                                    "tonnes": fr_r.tonnes,
                                    "quality_vector": rej_qvec,
                                }
                            )
                            reject_to_node_period[(rej_dest, t)] += rqty

        for t, period in enumerate(periods):
            for a in arcs:
                from_ntype = _norm_type(node_by_id[a.from_node_id].node_type)
                arc_qty = 0.0
                q_num: Dict[str, float] = defaultdict(float)
                q_w: Dict[str, float] = defaultdict(float)

                if from_ntype in PLANT_TYPES:
                    for ws_idx, ws_st in enumerate(streams):
                        if ws_idx < n_raw:
                            continue
                        key = (ws_idx, a.arc_id, t)
                        if key in wp_prod_arc:
                            val = float(wp_prod_arc[key].solution_value())
                            if val > 1e-4:
                                arc_qty += val
                                for qk, qv in ws_st.quality.items():
                                    w_frac = _resolve_stream_cov(ws_st.quality_coverage, qk)
                                    if w_frac > 0.0:
                                        q_num[qk] += val * w_frac * qv
                                        q_w[qk] += val * w_frac
                else:
                    for s_i, st in enumerate(streams):
                        key = (s_i, a.arc_id, t)
                        if key in f:
                            val = float(f[key].solution_value())
                            if val > 1e-4:
                                arc_qty += val
                                for qk, qv in st.quality.items():
                                    w_frac = _resolve_stream_cov(st.quality_coverage, qk)
                                    if w_frac > 0.0:
                                        q_num[qk] += val * w_frac * qv
                                        q_w[qk] += val * w_frac

                if arc_qty > 1e-4:
                    qvec = {k: round(q_num[k] / q_w[k], 4) for k in q_num if q_w[k] > 1e-6}
                    cost_v = round(arc_qty * float(a.cost_per_tonne or 0.0), 2)
                    ben_v = round(arc_qty * float(a.benefit_per_tonne or 0.0), 2)
                    fr = FlowResult(
                        flow_result_id=str(uuid.uuid4()),
                        schedule_version_id=cfg.schedule_version_id,
                        period_id=period.period_id,
                        from_node_id=a.from_node_id,
                        to_node_id=a.to_node_id,
                        arc_id=a.arc_id,
                        tonnes=round(arc_qty, 4),
                        quality_vector=qvec,
                        cost=cost_v,
                        benefit=ben_v,
                        penalty_cost=0.0,
                    )
                    db.add(fr)
                    flows_out.append(
                        {
                            "flow_result_id": fr.flow_result_id,
                            "period_id": period.period_id,
                            "from_node_id": a.from_node_id,
                            "to_node_id": a.to_node_id,
                            "arc_id": a.arc_id,
                            "tonnes": fr.tonnes,
                            "quality_vector": qvec,
                        }
                    )
                    if _norm_type(node_by_id[a.to_node_id].node_type) in SINK_TYPES:
                        total_product_tonnes += arc_qty

        # Persist WashPlantOperatingPoint records
        wp_ops_out: List[Dict[str, Any]] = []
        for wp in plant_nodes:
            wpc = wp_configs.get(wp.node_id)
            opts = wp_options[wp.node_id]
            for t, period in enumerate(periods):
                chosen_opt = None
                feed_t = 0.0
                for k, opt in enumerate(opts):
                    val = float(wp_feed[(wp.node_id, k, t)].solution_value())
                    if val > 1e-4:
                        chosen_opt = opt
                        feed_t += val
                if feed_t > 1e-4 and chosen_opt is not None:
                    # Compute actual blended feed quality vector from incoming flows to this WashPlant
                    feed_q_num: Dict[str, float] = defaultdict(float)
                    feed_q_w: Dict[str, float] = defaultdict(float)
                    for a_in in arcs_to.get(wp.node_id, []):
                        for s_i, st in enumerate(streams):
                            key = (s_i, a_in.arc_id, t)
                            if key in f:
                                v_in = float(f[key].solution_value())
                                if v_in > 1e-4:
                                    for qk, qv in st.quality.items():
                                        w_frac = _clamp_cov(st.quality_coverage.get(qk, 0.0))
                                        if w_frac > 0.0:
                                            feed_q_num[qk] += v_in * w_frac * qv
                                            feed_q_w[qk] += v_in * w_frac
                    feed_q_vec = {
                        k: round(feed_q_num[k] / feed_q_w[k], 4)
                        for k in feed_q_num
                        if feed_q_w[k] > 1e-6
                    }
                    prod_t = 0.0
                    prod_q_num: Dict[str, float] = defaultdict(float)
                    prod_q_w: Dict[str, float] = defaultdict(float)
                    rej_q_num: Dict[str, float] = defaultdict(float)
                    rej_q_w: Dict[str, float] = defaultdict(float)
                    rej_t = 0.0
                    for ws_idx, meta in washed_meta.items():
                        if meta.wp_id != wp.node_id:
                            continue
                        skey = (ws_idx, t)
                        if skey in wp_stream_feed:
                            sfv = float(wp_stream_feed[skey].solution_value())
                            if sfv > 1e-4:
                                p_piece = sfv * meta.yield_frac
                                r_piece = sfv - p_piece
                                prod_t += p_piece
                                rej_t += r_piece
                                ws_cov = streams[ws_idx].quality_coverage
                                for qk, qv in streams[ws_idx].quality.items():
                                    w_frac = float(ws_cov.get(qk, 0.0))
                                    if w_frac > 0.0:
                                        prod_q_num[qk] += p_piece * w_frac * qv
                                        prod_q_w[qk] += p_piece * w_frac
                                for qk, qv in meta.rej_q.items():
                                    rw_frac = _clamp_cov(meta.rej_cov.get(qk, 0.0))
                                    if rw_frac > 0.0:
                                        rej_q_num[qk] += r_piece * rw_frac * qv
                                        rej_q_w[qk] += r_piece * rw_frac
                    eff_yield = (prod_t / feed_t) if feed_t > 1e-6 else chosen_opt.yield_frac
                    eff_prod_q = (
                        {k: round(prod_q_num[k] / prod_q_w[k], 4) for k in prod_q_num if prod_q_w[k] > 1e-6}
                        if prod_t > 1e-4
                        else chosen_opt.prod_q
                    )
                    eff_rej_q = (
                        {k: round(rej_q_num[k] / rej_q_w[k], 4) for k in rej_q_num if rej_q_w[k] > 1e-6}
                        if rej_t > 1e-4
                        else chosen_opt.rej_q
                    )
                    total_reject_tonnes += rej_t
                    sel_mode = "SyntheticFallback" if chosen_opt.is_synthetic else "OptimizerSelected"
                    sel_rationale = (
                        f"UNMEASURED FALLBACK: no lab washability table linked (placeholder RD {chosen_opt.rd:.2f}, yield {eff_yield:.2%})"
                        if chosen_opt.is_synthetic
                        else f"Tromp Ep={cfg.tromp_ep} feed-adjusted MILP cutpoint RD {chosen_opt.rd:.2f}"
                    )
                    op = WashPlantOperatingPoint(
                        operating_point_id=str(uuid.uuid4()),
                        schedule_version_id=cfg.schedule_version_id,
                        period_id=period.period_id,
                        plant_node_id=wp.node_id,
                        selected_rd_cutpoint=chosen_opt.rd,
                        wash_table_id=wpc.wash_table_id if wpc else None,
                        feed_tonnes=round(feed_t, 4),
                        feed_quality_vector=feed_q_vec,
                        product_tonnes=round(prod_t, 4),
                        product_quality_vector=eff_prod_q,
                        reject_tonnes=round(rej_t, 4),
                        reject_quality_vector=eff_rej_q,
                        yield_fraction=round(eff_yield, 4),
                        cutpoint_selection_mode=sel_mode,
                        selection_rationale=sel_rationale,
                    )
                    db.add(op)
                    wp_ops_out.append(
                        {
                            "operating_point_id": op.operating_point_id,
                            "plant_node_id": wp.node_id,
                            "plant_name": wp.name,
                            "period_id": period.period_id,
                            "period_name": period.name,
                            "selected_rd_cutpoint": op.selected_rd_cutpoint,
                            "yield_fraction": op.yield_fraction,
                            "feed_tonnes": op.feed_tonnes,
                            "product_tonnes": op.product_tonnes,
                            "reject_tonnes": op.reject_tonnes,
                            "product_quality_vector": op.product_quality_vector,
                        }
                    )

        # Persist Stockpile InventoryBalance rows across periods & idempotently sync StockpileConfig (H-03 / H-04)
        balances_out: List[Dict[str, Any]] = []
        total_closing_stockpile_tonnes = 0.0
        total_reject_in_stockpiles = 0.0
        final_stockpile_snapshots: Dict[str, Tuple[float, Dict[str, float], Dict[str, float]]] = {}
        for sp in stockpile_nodes:
            sc = sp_configs.get(sp.node_id)
            cap_sp = (
                sc.max_capacity_tonnes
                if sc and sc.max_capacity_tonnes is not None
                else sp.capacity_tonnes
            )
            base_open_t, base_open_q, base_open_cov = sp_baseline_open.get(
                sp.node_id,
                (
                    float(sc.current_inventory_tonnes or 0.0) if sc else 0.0,
                    _normalize_quality(sc.current_grade_vector) if sc else {},
                    {},
                ),
            )
            prev_close = base_open_t
            prev_q = base_open_q
            prev_cov = base_open_cov
            cum_rej_close_t = 0.0
            cum_rej_q_num: Dict[str, float] = defaultdict(float)
            cum_rej_q_w: Dict[str, float] = defaultdict(float)

            for t, period in enumerate(periods):
                add_t = 0.0
                rec_t = 0.0
                close_t = 0.0
                add_q_num: Dict[str, float] = defaultdict(float)
                add_q_w: Dict[str, float] = defaultdict(float)
                rec_q_num: Dict[str, float] = defaultdict(float)
                rec_q_w: Dict[str, float] = defaultdict(float)
                close_q_num: Dict[str, float] = defaultdict(float)
                close_q_w: Dict[str, float] = defaultdict(float)

                for s_i, st in enumerate(streams):
                    if t < st.period_idx:
                        continue
                    for a in arcs_to.get(sp.node_id, []):
                        key = (s_i, a.arc_id, t)
                        if key in f:
                            a_val = float(f[key].solution_value())
                            if a_val > 1e-4:
                                add_t += a_val
                                for qk, qv in st.quality.items():
                                    w_frac = _resolve_stream_cov(st.quality_coverage, qk)
                                    if w_frac > 0.0:
                                        add_q_num[qk] += a_val * w_frac * qv
                                        add_q_w[qk] += a_val * w_frac
                        if key in wp_prod_arc:
                            a_val = float(wp_prod_arc[key].solution_value())
                            if a_val > 1e-4:
                                add_t += a_val
                                for qk, qv in st.quality.items():
                                    w_frac = _resolve_stream_cov(st.quality_coverage, qk)
                                    if w_frac > 0.0:
                                        add_q_num[qk] += a_val * w_frac * qv
                                        add_q_w[qk] += a_val * w_frac
                    for a in arcs_from.get(sp.node_id, []):
                        key = (s_i, a.arc_id, t)
                        if key in f:
                            r_val = float(f[key].solution_value())
                            if r_val > 1e-4:
                                rec_t += r_val
                                for qk, qv in st.quality.items():
                                    w_frac = _resolve_stream_cov(st.quality_coverage, qk)
                                    if w_frac > 0.0:
                                        rec_q_num[qk] += r_val * w_frac * qv
                                        rec_q_w[qk] += r_val * w_frac
                    c_val = float(inv[(s_i, sp.node_id, t)].solution_value())
                    if c_val > 1e-4:
                        close_t += c_val
                        is_open_s = st.stream_id == f"open_{sp.node_id}"
                        for qk, qv in st.quality.items():
                            w_frac = _resolve_stream_cov(base_open_cov if is_open_s else st.quality_coverage, qk)
                            if w_frac > 0.0:
                                close_q_num[qk] += c_val * w_frac * qv
                                close_q_w[qk] += c_val * w_frac

                # H-03 / FLOW-R4: Include wash-plant reject inflows AND reject quality/coverage
                rej_add_t = 0.0
                for wp_node in plant_nodes:
                    for a in arcs_to.get(sp.node_id, []):
                        if a.from_node_id != wp_node.node_id:
                            continue
                        for ws_idx, meta in washed_meta.items():
                            if meta.wp_id != wp_node.node_id:
                                continue
                            rsk = (ws_idx, a.arc_id, t)
                            if rsk in wp_rej_stream_arc:
                                rv_sol = float(wp_rej_stream_arc[rsk].solution_value())
                                if rv_sol > 1e-4:
                                    rej_add_t += rv_sol
                                    for qk, qv in meta.rej_q.items():
                                        rw_frac = _clamp_cov(meta.rej_cov.get(qk, 0.0))
                                        if rw_frac > 0.0:
                                            add_q_num[qk] += rv_sol * rw_frac * qv
                                            add_q_w[qk] += rv_sol * rw_frac
                                            cum_rej_q_num[qk] += rv_sol * rw_frac * qv
                                            cum_rej_q_w[qk] += rv_sol * rw_frac
                    syn_arc_id = f"rej::{wp_node.node_id}->{sp.node_id}"
                    for ws_idx, meta in washed_meta.items():
                        if meta.wp_id != wp_node.node_id:
                            continue
                        rsk = (ws_idx, syn_arc_id, t)
                        if rsk in wp_rej_stream_arc:
                            rv_sol = float(wp_rej_stream_arc[rsk].solution_value())
                            if rv_sol > 1e-4:
                                rej_add_t += rv_sol
                                for qk, qv in meta.rej_q.items():
                                    rw_frac = _clamp_cov(meta.rej_cov.get(qk, 0.0))
                                    if rw_frac > 0.0:
                                        add_q_num[qk] += rv_sol * rw_frac * qv
                                        add_q_w[qk] += rv_sol * rw_frac
                                        cum_rej_q_num[qk] += rv_sol * rw_frac * qv
                                        cum_rej_q_w[qk] += rv_sol * rw_frac
                add_t += rej_add_t
                cum_rej_close_t += rej_add_t
                close_t += cum_rej_close_t
                for qk in cum_rej_q_num:
                    close_q_num[qk] += cum_rej_q_num[qk]
                    close_q_w[qk] += cum_rej_q_w[qk]

                add_q = (
                    {k: round(add_q_num[k] / add_q_w[k], 4) for k in add_q_num if add_q_w[k] > 1e-6}
                    if add_t > 1e-4
                    else {}
                )
                add_cov = (
                    {k: round(min(1.0, add_q_w[k] / add_t), 6) for k in add_q_w if add_q_w[k] > 1e-6}
                    if add_t > 1e-4
                    else {}
                )
                rec_q = (
                    {k: round(rec_q_num[k] / rec_q_w[k], 4) for k in rec_q_num if rec_q_w[k] > 1e-6}
                    if rec_t > 1e-4
                    else {}
                )
                close_q = (
                    {k: round(close_q_num[k] / close_q_w[k], 4) for k in close_q_num if close_q_w[k] > 1e-6}
                    if close_t > 1e-4
                    else {}
                )
                close_cov = (
                    {k: round(min(1.0, close_q_w[k] / close_t), 6) for k in close_q_w if close_q_w[k] > 1e-6}
                    if close_t > 1e-4
                    else {}
                )
                util = round(100.0 * close_t / cap_sp, 1) if cap_sp and cap_sp > 0 else None
                ib = InventoryBalance(
                    balance_id=str(uuid.uuid4()),
                    schedule_version_id=cfg.schedule_version_id,
                    period_id=period.period_id,
                    node_id=sp.node_id,
                    opening_tonnes=round(prev_close, 4),
                    additions_tonnes=round(add_t, 4),
                    reclaim_tonnes=round(rec_t, 4),
                    closing_tonnes=round(close_t, 4),
                    opening_quality_vector=prev_q,
                    additions_quality_vector=add_q,
                    closing_quality_vector=close_q,
                    opening_quality_coverage=prev_cov,
                    additions_quality_coverage=add_cov,
                    closing_quality_coverage=close_cov,
                    capacity_tonnes=cap_sp,
                    utilization_percent=util,
                )
                db.add(ib)
                balances_out.append(
                    {
                        "balance_id": ib.balance_id,
                        "node_id": sp.node_id,
                        "node_name": sp.name,
                        "period_id": period.period_id,
                        "period_name": period.name,
                        "opening_tonnes": ib.opening_tonnes,
                        "additions_tonnes": ib.additions_tonnes,
                        "reclaim_tonnes": ib.reclaim_tonnes,
                        "closing_tonnes": ib.closing_tonnes,
                        "opening_quality_vector": prev_q,
                        "opening_quality_coverage": prev_cov,
                        "additions_quality_vector": add_q,
                        "reclaim_quality_vector": rec_q,
                        "closing_quality_vector": close_q,
                        "additions_quality_coverage": add_cov,
                        "closing_quality_coverage": close_cov,
                        "utilization_percent": util,
                        "stockpile_mixing_mode": "SegregatedStreamLP",
                    }
                )
                prev_close = close_t
                prev_q = close_q
                prev_cov = close_cov
            total_closing_stockpile_tonnes += prev_close
            total_reject_in_stockpiles += cum_rej_close_t
            final_stockpile_snapshots[sp.node_id] = (prev_close, prev_q, prev_cov)

        # Enforced Exact Mass Balance Verification (Re-Audit C-05, FLOW-R4: avoid double-counting stocked rejects!)
        total_mined_coal = sum(s.tonnes for s in raw_streams if not s.stream_id.startswith("open_"))
        mass_in = total_mined_coal + total_waste_tonnes + opening_total_tonnes
        mass_out = (
            total_product_tonnes
            + max(0.0, total_reject_tonnes - total_reject_in_stockpiles)
            + total_waste_tonnes
            + total_closing_stockpile_tonnes
            + total_unrouted_tonnes
        )
        mass_err = round(abs(mass_in - mass_out), 6)
        if mass_err > 1e-2:
            from .observability import record_domain_event

            record_domain_event(
                "material_flow_mass_balance_violation",
                site_id=cfg.site_id,
                details={"schedule_version_id": cfg.schedule_version_id, "mass_balance_error_tonnes": mass_err},
                metric_name="mass_balance_violation_total",
            )
            db.rollback()
            return {
                "success": False,
                "solver_status": "MASS_BALANCE_ERROR",
                "schedule_version_id": cfg.schedule_version_id,
                "network_id": network.network_id,
                "mass_balance_error_tonnes": mass_err,
                "diagnostics": [
                    f"Mass conservation violated: mass_in={mass_in:,.4f}t vs mass_out={mass_out:,.4f}t (error={mass_err:,.4f}t)."
                ],
            }

        slack_violations = [
            {"rule": label, "deviation_tonne_units": round(float(sv.solution_value()), 4)}
            for _, sv, label in quality_slacks
            if sv.solution_value() > 1e-2
        ]
        order_fulfillment: List[Dict[str, Any]] = []
        order_penalty_total = 0.0
        for order, d_var, s_var, pen_per_t in order_tracking:
            tgt = float(order.order_tonnes or 0.0)
            deliv_v = round(float(d_var.solution_value()), 2)
            short_v = round(float(s_var.solution_value()), 2)
            pen_v = round(short_v * pen_per_t, 2)
            order_penalty_total += pen_v
            order_fulfillment.append(
                {
                    "order_id": order.order_id,
                    "customer_name": order.customer_name,
                    "product_name": order.product_name,
                    "target_tonnes": round(tgt, 2),
                    "delivered_tonnes": deliv_v,
                    "shortfall_tonnes": short_v,
                    "fulfillment_pct": round(100.0 * deliv_v / tgt, 1) if tgt > 0 else 100.0,
                    "penalty": pen_v,
                }
            )

        quality_penalty_total = round(sum(pw * sv.solution_value() for pw, sv, _ in quality_slacks), 2)
        unrouted_penalty_total = round(total_unrouted_tonnes * unrouted_penalty, 2)
        holding_penalty_total = round(sum(0.05 * float(v.solution_value()) for v in inv.values()), 2)
        # Include ALL MILP penalty terms in total_penalty and DecisionExplanation (FLOW-11)
        total_penalty = round(
            quality_penalty_total + order_penalty_total + unrouted_penalty_total + holding_penalty_total,
            2,
        )
        penalty_breakdown = {
            "quality_penalty": quality_penalty_total,
            "order_shortfall_penalty": round(order_penalty_total, 2),
            "unrouted_penalty": unrouted_penalty_total,
            "inventory_holding_penalty": holding_penalty_total,
            "total_penalty": total_penalty,
        }

        summary_msg = (
            f"Material Flow MILP ({status_name}, mode={cfg.mode}): "
            f"{total_product_tonnes:,.1f}t product, {total_reject_tonnes:,.1f}t CHPP reject, "
            f"closing stockpile {total_closing_stockpile_tonnes:,.1f}t, mass balance error {mass_err:.6f}t, "
            f"total_penalty=${total_penalty:,.2f} "
            f"(q={quality_penalty_total:,.2f}, ord={order_penalty_total:,.2f}, "
            f"unr={unrouted_penalty_total:,.2f}, hold={holding_penalty_total:,.2f})."
        )
        db.add(
            DecisionExplanation(
                explanation_id=str(uuid.uuid4()),
                schedule_version_id=cfg.schedule_version_id,
                period_id=periods[0].period_id,
                decision_type="Blend",
                summary_text=summary_msg,
                binding_constraints=slack_violations,
                penalty_breakdown=[penalty_breakdown],
                total_penalty=total_penalty,
            )
        )
        # Sync final-period closing state to StockpileConfig ONLY after mass balance passes (H-03)
        for sp_node_id, (close_t, close_q, close_cov) in final_stockpile_snapshots.items():
            sc = sp_configs.get(sp_node_id)
            if sc is None:
                continue
            if close_t <= 1e-9:
                sc.current_inventory_tonnes = 0.0
                sc.current_grade_vector = {}
                sc.current_quality_coverage = {}
            else:
                sc.current_inventory_tonnes = round(close_t, 4)
                sc.current_grade_vector = dict(close_q)
                sc.current_quality_coverage = dict(close_cov)
            flag_modified(sc, "current_grade_vector")
            flag_modified(sc, "current_quality_coverage")

        if cancel_check is not None and cancel_check():
            db.rollback()
            return {
                "success": False,
                "solver_status": "CANCELLED",
                "schedule_version_id": cfg.schedule_version_id,
                "network_id": network.network_id,
                "diagnostics": ["Material flow optimization cancelled before commit."],
            }
        fresh_status = (
            db.query(ScheduleVersion.status)
            .filter(ScheduleVersion.version_id == cfg.schedule_version_id)
            .scalar()
        )
        if fresh_status is None or str(fresh_status).strip().lower() in {"published", "archived"}:
            db.rollback()
            raise PermissionError(
                f"Schedule version became '{fresh_status}' and immutable before material flow commit."
            )
        if commit:
            db.commit()
        else:
            db.flush()

        return {
            "success": True,
            "solver_status": status_name,
            "mode": cfg.mode,
            "stockpile_mixing_mode": "SegregatedStreamLP",
            "solver_objective_value": solver_objective_value,
            "total_penalty": total_penalty,
            "penalty_breakdown": penalty_breakdown,
            "reject_destination_tonnes": {
                f"{nid}@{periods[ti].period_id}": round(qty, 4)
                for (nid, ti), qty in reject_to_node_period.items()
            },
            "schedule_version_id": cfg.schedule_version_id,
            "network_id": network.network_id,
            "total_mined_coal_tonnes": round(total_mined_coal, 2),
            "total_waste_tonnes": round(total_waste_tonnes, 2),
            "opening_stockpile_tonnes": round(opening_total_tonnes, 2),
            "total_product_tonnes": round(total_product_tonnes, 2),
            "total_reject_tonnes": round(total_reject_tonnes, 2),
            "closing_stockpile_tonnes": round(total_closing_stockpile_tonnes, 2),
            "total_unrouted_tonnes": round(total_unrouted_tonnes, 2),
            "mass_balance_error_tonnes": mass_err,
            "quality_violations": slack_violations,
            "order_fulfillment": order_fulfillment,
            "diagnostics": solver_diagnostics,
            "flows": flows_out,
            "wash_plant_operating_points": wp_ops_out,
            "inventory_balances": balances_out,
        }


material_flow_optimizer = MaterialFlowOptimizer()
