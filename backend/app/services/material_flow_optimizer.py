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
    mode: str = "schedule_locked"  # "schedule_locked" | "co_optimized"
    tromp_ep: float = 0.04
    rd_candidates: List[float] = field(
        default_factory=lambda: [1.35, 1.45, 1.55, 1.65, 1.75]
    )
    time_limit_seconds: float = 20.0


def _norm_type(t: Optional[str]) -> str:
    return (t or "").strip().lower().replace("_", "").replace(" ", "")


def _normalize_quality(q: Optional[Dict[str, Any]]) -> Dict[str, float]:
    out: Dict[str, float] = {}
    if not isinstance(q, dict):
        return out
    for k, v in q.items():
        if isinstance(v, (int, float)):
            out[str(k)] = float(v)
    return out


class MaterialFlowOptimizer:
    """Multi-period OR-Tools MILP for Material Flow, Blending, Stockpiles & CHPP."""

    def optimize(self, db: Session, cfg: MaterialFlowConfig) -> Dict[str, Any]:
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

        cal_ids = [
            c.calendar_id
            for c in db.query(Calendar).filter(Calendar.site_id == cfg.site_id).all()
        ]
        periods: List[Period] = (
            db.query(Period)
            .filter(Period.calendar_id.in_(cal_ids))
            .order_by(Period.start_datetime.asc())
            .all()
            if cal_ids
            else []
        )
        tasks: List[Task] = (
            db.query(Task)
            .filter(Task.schedule_version_id == cfg.schedule_version_id)
            .all()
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
                is_coal = bool(t.kpi_tags["is_coal"])
            elif t.material_type_id and t.material_type_id in mat_by_id:
                cat = (mat_by_id[t.material_type_id].category or "").lower()
                is_coal = "waste" not in cat and "overburden" not in cat
            else:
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
                )
            )

        # Add stockpile opening inventories at period 0 as tracked streams
        sp_configs: Dict[str, StockpileConfig] = {}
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
                if open_t > 1e-6:
                    opening_total_tonnes += open_t
                    streams.append(
                        _Stream(
                            stream_id=f"open_{sp.node_id}",
                            source_node_id=sp.node_id,
                            period_idx=0,
                            tonnes=open_t,
                            quality=_normalize_quality(sc.current_grade_vector),
                            material_type_id=None,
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

        wp_options: Dict[str, List[_CutOption]] = {}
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
            if table and table.rows:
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
                opts.append(
                    _CutOption(
                        rd=float(wpc.default_rd_cutpoint or 1.50) if wpc and wpc.default_rd_cutpoint else 1.50,
                        yield_frac=max(0.0, min(1.0, 0.80 * y_adj)),
                        prod_q={"Ash": 10.0, "Ash_ADB": 10.0, "CV": 27.0, "CV_ARB": 27.0},
                        rej_q={"Ash": 55.0, "Ash_ADB": 55.0, "CV": 6.0, "CV_ARB": 6.0},
                        is_synthetic=True,
                    )
                )
            wp_options[wp.node_id] = opts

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

        # Variables
        # 1. Raw / stockpiled stream flow on arcs NOT exiting a WashPlant: f[s_idx, arc_id, t]
        f: Dict[Tuple[int, str, int], Any] = {}
        # 2. Dispatched or curtailed supply from raw mined stream
        unrouted: Dict[int, Any] = {}
        for s_idx, st in enumerate(streams):
            is_open_stream = st.stream_id.startswith("open_")
            if not is_open_stream:
                ub = st.tonnes if cfg.mode == "co_optimized" else st.tonnes
                unrouted[s_idx] = solver.NumVar(0.0, ub, f"unr_s{s_idx}")
            for t in range(st.period_idx, num_periods):
                for a in arcs:
                    from_norm = _norm_type(node_by_id[a.from_node_id].node_type)
                    if from_norm in PLANT_TYPES:
                        continue
                    f[(s_idx, a.arc_id, t)] = solver.NumVar(0.0, BIG_M, f"f_s{s_idx}_{a.arc_id[:6]}_t{t}")

        # 3. Stockpile closing inventory per stream: inv[s_idx, sp_node_id, t]
        inv: Dict[Tuple[int, str, int], Any] = {}
        for sp in stockpile_nodes:
            for s_idx, st in enumerate(streams):
                for t in range(st.period_idx, num_periods):
                    inv[(s_idx, sp.node_id, t)] = solver.NumVar(
                        0.0, BIG_M, f"inv_s{s_idx}_{sp.node_id[:6]}_t{t}"
                    )

        # 4. WashPlant cutpoint feed & product dispatch:
        # wp_feed[wp_id, opt_idx, t], wp_select[wp_id, opt_idx, t], wp_prod_arc[wp_id, opt_idx, arc_id, t], wp_rej[wp_id, t]
        wp_feed: Dict[Tuple[str, int, int], Any] = {}
        wp_select: Dict[Tuple[str, int, int], Any] = {}
        wp_prod_arc: Dict[Tuple[str, int, str, int], Any] = {}
        wp_rej: Dict[Tuple[str, int], Any] = {}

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
            for t in range(num_periods):
                p_hrs = max(1.0, float(periods[t].calculated_duration_hours or 12.0))
                wp_cap = BIG_M
                if wpc and wpc.feed_capacity_tph:
                    wp_cap = float(wpc.feed_capacity_tph) * p_hrs
                elif wp.capacity_tonnes:
                    wp_cap = float(wp.capacity_tonnes)

                sel_vars = []
                for k in range(len(opts)):
                    fv = solver.NumVar(0.0, wp_cap, f"wpf_{wp.node_id[:6]}_k{k}_t{t}")
                    sv = solver.BoolVar(f"wpsel_{wp.node_id[:6]}_k{k}_t{t}")
                    wp_feed[(wp.node_id, k, t)] = fv
                    wp_select[(wp.node_id, k, t)] = sv
                    sel_vars.append(sv)
                    solver.Add(fv <= wp_cap * sv)

                    prod_arcs_terms = []
                    for a in prod_out_arcs:
                        pv = solver.NumVar(0.0, wp_cap, f"wpp_{wp.node_id[:6]}_k{k}_{a.arc_id[:6]}_t{t}")
                        wp_prod_arc[(wp.node_id, k, a.arc_id, t)] = pv
                        prod_arcs_terms.append(pv)
                    if prod_arcs_terms:
                        solver.Add(sum(prod_arcs_terms) == opts[k].yield_frac * fv)

                if sel_vars:
                    solver.Add(sum(sel_vars) <= 1)

                rv = solver.NumVar(0.0, wp_cap, f"wprej_{wp.node_id[:6]}_t{t}")
                wp_rej[(wp.node_id, t)] = rv
                solver.Add(
                    rv == sum((1.0 - opts[k].yield_frac) * wp_feed[(wp.node_id, k, t)] for k in range(len(opts)))
                )

                # Plant feed mass balance: sum incoming stream flows == sum_k wp_feed
                inflow_terms = [
                    f[(s_idx, a.arc_id, t)]
                    for a in arcs_to.get(wp.node_id, [])
                    for s_idx in range(len(streams))
                    if (s_idx, a.arc_id, t) in f
                ]
                solver.Add(
                    (sum(inflow_terms) if inflow_terms else 0.0)
                    == sum(wp_feed[(wp.node_id, k, t)] for k in range(len(opts)))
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
                    if total_inv_vars:
                        solver.Add(sum(total_inv_vars) >= min_cap)
                        solver.Add(sum(total_inv_vars) <= max_cap)
            else:
                # Source / Crusher / Conveyor pass-through nodes
                for t in range(num_periods):
                    for s_idx, st in enumerate(streams):
                        if t < st.period_idx:
                            continue
                        sup = st.tonnes if (st.source_node_id == n.node_id and t == st.period_idx) else 0.0
                        in_s = [
                            f[(s_idx, a.arc_id, t)]
                            for a in arcs_to.get(n.node_id, [])
                            if (s_idx, a.arc_id, t) in f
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
                    wp_id = a.from_node_id
                    terms.extend(
                        wp_prod_arc[(wp_id, k, a.arc_id, t)]
                        for k in range(len(wp_options[wp_id]))
                        if (wp_id, k, a.arc_id, t) in wp_prod_arc
                    )
                if terms:
                    solver.Add(sum(terms) <= cap_a)

        # True linear destination blending constraints from ArcQualityObjectives
        quality_slacks: List[Tuple[float, Any, str]] = []
        for t in range(num_periods):
            for sink in sink_nodes:
                in_arcs_sink = arcs_to.get(sink.node_id, [])
                if not in_arcs_sink:
                    continue
                # Group incoming flows by objective on incoming arcs (destination blend!)
                dest_objs: List[ArcQualityObjective] = []
                for a in in_arcs_sink:
                    dest_objs.extend(arc_objectives.get(a.arc_id, []))

                if not dest_objs:
                    continue

                # Build list of (var, quality_dict) entering this sink in period t
                in_components: List[Tuple[Any, Dict[str, float]]] = []
                for a in in_arcs_sink:
                    from_ntype = _norm_type(node_by_id[a.from_node_id].node_type)
                    if from_ntype in PLANT_TYPES:
                        wp_id = a.from_node_id
                        for k, opt in enumerate(wp_options[wp_id]):
                            key = (wp_id, k, a.arc_id, t)
                            if key in wp_prod_arc:
                                in_components.append((wp_prod_arc[key], opt.prod_q))
                    else:
                        for s_i, st in enumerate(streams):
                            key = (s_i, a.arc_id, t)
                            if key in f:
                                in_components.append((f[key], st.quality))

                if not in_components:
                    continue

                for obj_rule in dest_objs:
                    qf = qfield_by_id.get(obj_rule.quality_field_id)
                    fname = qf.name if qf else None
                    if not fname:
                        continue
                    pw = max(1.0, float(obj_rule.penalty_weight or 50.0))

                    # Strict exact canonical key lookup (case-insensitive only — no substring matching)
                    def _lookup_q(qdict: Dict[str, float], target_name: str = fname) -> Optional[float]:
                        if target_name in qdict:
                            return qdict[target_name]
                        low = target_name.lower()
                        for kk, vv in qdict.items():
                            if kk.lower() == low:
                                return vv
                        return None

                    missing_stream_count = sum(1 for _, qd in in_components if _lookup_q(qd) is None)
                    if missing_stream_count == len(in_components):
                        msg = (
                            f"Sink '{sink.name}' period '{periods[t].name}' rule requires canonical quality "
                            f"field '{fname}', which is missing from all incoming streams."
                        )
                        if obj_rule.hard_constraint:
                            return {
                                "success": False,
                                "solver_status": "VALIDATION_ERROR",
                                "schedule_version_id": cfg.schedule_version_id,
                                "network_id": network.network_id,
                                "diagnostics": [msg],
                            }
                        solver_diagnostics.append(f"WARNING: {msg}")
                        continue
                    if missing_stream_count > 0:
                        msg = (
                            f"Sink '{sink.name}' period '{periods[t].name}' field '{fname}' missing on "
                            f"{missing_stream_count}/{len(in_components)} incoming stream components."
                        )
                        if obj_rule.hard_constraint:
                            return {
                                "success": False,
                                "solver_status": "VALIDATION_ERROR",
                                "schedule_version_id": cfg.schedule_version_id,
                                "network_id": network.network_id,
                                "diagnostics": [msg],
                            }
                        solver_diagnostics.append(f"WARNING: {msg}")

                    if obj_rule.max_value is not None:
                        qmax = float(obj_rule.max_value)
                        tol = float(obj_rule.tolerance or 0.0)
                        terms = []
                        for var, qd in in_components:
                            qv = _lookup_q(qd)
                            if qv is not None:
                                terms.append((qv - (qmax + tol)) * var)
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
                        for var, qd in in_components:
                            qv = _lookup_q(qd)
                            if qv is not None:
                                terms.append(((qmin - tol) - qv) * var)
                        if terms:
                            if obj_rule.hard_constraint:
                                solver.Add(sum(terms) <= 0.0)
                            else:
                                sl_min = solver.NumVar(0.0, BIG_M * 100.0, f"qmin_{sink.node_id[:5]}_{fname}_{t}")
                                solver.Add(sum(terms) <= sl_min)
                                quality_slacks.append((pw, sl_min, f"{sink.name} {fname} >= {qmin} @ {periods[t].name}"))

        # CustomerOrder demand fulfillment constraints (destination/product/due-date scoped with shortfall slack)
        order_tracking: List[Tuple[CustomerOrder, Any, Any, float]] = []
        for order in active_orders:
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

            # Match periods with start_datetime <= due_date (or all periods if due_date is None)
            due_dt = getattr(order, "due_date", None)
            if due_dt is not None:
                eligible_t = [
                    idx
                    for idx, p in enumerate(periods)
                    if (p.start_datetime is not None and p.start_datetime <= due_dt)
                    or (p.end_datetime is not None and p.end_datetime <= due_dt)
                ]
                if not eligible_t:
                    eligible_t = [num_periods - 1]
            else:
                eligible_t = list(range(num_periods))

            deliv_terms: List[Any] = []
            for a in arcs:
                if a.to_node_id not in matched_sink_ids:
                    continue
                from_ntype = _norm_type(node_by_id[a.from_node_id].node_type)
                for t_idx in eligible_t:
                    if from_ntype in PLANT_TYPES:
                        wp_id = a.from_node_id
                        for k in range(len(wp_options[wp_id])):
                            key = (wp_id, k, a.arc_id, t_idx)
                            if key in wp_prod_arc:
                                deliv_terms.append(wp_prod_arc[key])
                    else:
                        for s_i in range(len(streams)):
                            key = (s_i, a.arc_id, t_idx)
                            if key in f:
                                deliv_terms.append(f[key])

            if deliv_terms:
                deliv_var = solver.NumVar(0.0, BIG_M, f"ord_del_{order.order_id[:6]}")
                short_var = solver.NumVar(0.0, target_t, f"ord_sh_{order.order_id[:6]}")
                solver.Add(deliv_var == sum(deliv_terms))
                solver.Add(deliv_var + short_var >= target_t)
                pen_total = float(getattr(order, "penalty_if_missed", None) or 0.0)
                pen_per_t = (pen_total / target_t) if pen_total > 0 else 25.0
                order_tracking.append((order, deliv_var, short_var, pen_per_t))

        # Objective: Maximize delivered product benefit - arc cost - penalties
        obj = solver.Objective()
        for (s_i, arc_id, t), var in f.items():
            arc = next(a for a in arcs if a.arc_id == arc_id)
            to_ntype = _norm_type(node_by_id[arc.to_node_id].node_type)
            ben = float(arc.benefit_per_tonne or 0.0)
            if to_ntype in SINK_TYPES and ben == 0.0:
                ben = 100.0
            cost = float(arc.cost_per_tonne or 0.0)
            obj.SetCoefficient(var, ben - cost)

        for (wp_id, k, arc_id, t), var in wp_prod_arc.items():
            arc = next(a for a in arcs if a.arc_id == arc_id)
            to_ntype = _norm_type(node_by_id[arc.to_node_id].node_type)
            ben = float(arc.benefit_per_tonne or 0.0)
            if to_ntype in SINK_TYPES and ben == 0.0:
                ben = 110.0
            cost = float(arc.cost_per_tonne or 0.0)
            obj.SetCoefficient(var, ben - cost)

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
        status_code = solver.Solve()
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
        if hasattr(DecisionExplanation, "rule_name"):
            db.query(DecisionExplanation).filter(
                DecisionExplanation.schedule_version_id == cfg.schedule_version_id,
                DecisionExplanation.rule_name.in_(["CHPP_CUTPOINT", "MATERIAL_FLOW", "FLOW_BLENDING"]),
            ).delete(synchronize_session=False)

        # Persist aggregated FlowResult rows per (arc, period)
        flows_out: List[Dict[str, Any]] = []
        total_product_tonnes = 0.0
        total_reject_tonnes = 0.0
        total_waste_tonnes = sum(waste_by_period.values())
        total_unrouted_tonnes = sum(float(v.solution_value()) for v in unrouted.values())

        for t, period in enumerate(periods):
            for a in arcs:
                from_ntype = _norm_type(node_by_id[a.from_node_id].node_type)
                arc_qty = 0.0
                q_num: Dict[str, float] = defaultdict(float)

                if from_ntype in PLANT_TYPES:
                    wp_id = a.from_node_id
                    for k, opt in enumerate(wp_options[wp_id]):
                        key = (wp_id, k, a.arc_id, t)
                        if key in wp_prod_arc:
                            val = float(wp_prod_arc[key].solution_value())
                            if val > 1e-4:
                                arc_qty += val
                                for qk, qv in opt.prod_q.items():
                                    q_num[qk] += val * qv
                else:
                    for s_i, st in enumerate(streams):
                        key = (s_i, a.arc_id, t)
                        if key in f:
                            val = float(f[key].solution_value())
                            if val > 1e-4:
                                arc_qty += val
                                for qk, qv in st.quality.items():
                                    q_num[qk] += val * qv

                if arc_qty > 1e-4:
                    qvec = {k: round(v / arc_qty, 4) for k, v in q_num.items()}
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
                                        feed_q_num[qk] += v_in * qv
                                        feed_q_w[qk] += v_in
                    feed_q_vec = {
                        k: round(feed_q_num[k] / feed_q_w[k], 4)
                        for k in feed_q_num
                        if feed_q_w[k] > 1e-6
                    }
                    prod_t = feed_t * chosen_opt.yield_frac
                    rej_t = feed_t - prod_t
                    total_reject_tonnes += rej_t
                    sel_mode = "SyntheticFallback" if chosen_opt.is_synthetic else "OptimizerSelected"
                    sel_rationale = (
                        f"UNMEASURED FALLBACK: no lab washability table linked (placeholder RD {chosen_opt.rd:.2f}, yield {chosen_opt.yield_frac:.2%})"
                        if chosen_opt.is_synthetic
                        else f"Tromp Ep={cfg.tromp_ep} MILP cutpoint RD {chosen_opt.rd:.2f}"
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
                        product_quality_vector=chosen_opt.prod_q,
                        reject_tonnes=round(rej_t, 4),
                        reject_quality_vector=chosen_opt.rej_q,
                        yield_fraction=round(chosen_opt.yield_frac, 4),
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

        # Persist Stockpile InventoryBalance rows across periods
        balances_out: List[Dict[str, Any]] = []
        total_closing_stockpile_tonnes = 0.0
        for sp in stockpile_nodes:
            sc = sp_configs.get(sp.node_id)
            cap_sp = (
                sc.max_capacity_tonnes
                if sc and sc.max_capacity_tonnes is not None
                else sp.capacity_tonnes
            )
            prev_close = float(sc.current_inventory_tonnes or 0.0) if sc else 0.0
            prev_q = _normalize_quality(sc.current_grade_vector) if sc else {}

            for t, period in enumerate(periods):
                add_t = 0.0
                rec_t = 0.0
                close_t = 0.0
                add_q_num: Dict[str, float] = defaultdict(float)
                rec_q_num: Dict[str, float] = defaultdict(float)
                close_q_num: Dict[str, float] = defaultdict(float)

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
                                    add_q_num[qk] += a_val * qv
                    for a in arcs_from.get(sp.node_id, []):
                        key = (s_i, a.arc_id, t)
                        if key in f:
                            r_val = float(f[key].solution_value())
                            if r_val > 1e-4:
                                rec_t += r_val
                                for qk, qv in st.quality.items():
                                    rec_q_num[qk] += r_val * qv
                    c_val = float(inv[(s_i, sp.node_id, t)].solution_value())
                    if c_val > 1e-4:
                        close_t += c_val
                        for qk, qv in st.quality.items():
                            close_q_num[qk] += c_val * qv

                add_q = (
                    {k: round(v / add_t, 4) for k, v in add_q_num.items()}
                    if add_t > 1e-4
                    else {}
                )
                rec_q = (
                    {k: round(v / rec_t, 4) for k, v in rec_q_num.items()}
                    if rec_t > 1e-4
                    else {}
                )
                close_q = (
                    {k: round(v / close_t, 4) for k, v in close_q_num.items()}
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
                    closing_quality_vector=close_q,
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
                        "additions_quality_vector": add_q,
                        "reclaim_quality_vector": rec_q,
                        "closing_quality_vector": close_q,
                        "utilization_percent": util,
                        "stockpile_mixing_mode": "SegregatedStreamLP",
                    }
                )
                prev_close = close_t
                prev_q = close_q
            total_closing_stockpile_tonnes += prev_close

        # Exact Mass Balance Verification
        total_mined_coal = sum(s.tonnes for s in streams if not s.stream_id.startswith("open_"))
        mass_in = total_mined_coal + total_waste_tonnes + opening_total_tonnes
        mass_out = (
            total_product_tonnes
            + total_reject_tonnes
            + total_waste_tonnes
            + total_closing_stockpile_tonnes
            + total_unrouted_tonnes
        )
        mass_err = round(abs(mass_in - mass_out), 6)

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

        quality_penalty_total = sum(pw * sv.solution_value() for pw, sv, _ in quality_slacks)
        total_penalty = round(quality_penalty_total + order_penalty_total, 2)

        summary_msg = (
            f"Material Flow MILP ({status_name}, mode={cfg.mode}): "
            f"{total_product_tonnes:,.1f}t product, {total_reject_tonnes:,.1f}t CHPP reject, "
            f"closing stockpile {total_closing_stockpile_tonnes:,.1f}t, mass balance error {mass_err:.6f}t."
        )
        db.add(
            DecisionExplanation(
                explanation_id=str(uuid.uuid4()),
                schedule_version_id=cfg.schedule_version_id,
                period_id=periods[0].period_id,
                decision_type="Blend",
                summary_text=summary_msg,
                binding_constraints=slack_violations,
                total_penalty=total_penalty,
            )
        )
        db.commit()

        return {
            "success": True,
            "solver_status": status_name,
            "mode": cfg.mode,
            "stockpile_mixing_mode": "SegregatedStreamLP",
            "solver_objective_value": solver_objective_value,
            "total_penalty": total_penalty,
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
