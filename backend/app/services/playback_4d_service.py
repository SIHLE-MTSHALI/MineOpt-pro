"""4D Excavation Playback & End-of-Period (EOP) Dynamic Pit Surface Service (Wave 29).

Provides:
- ``build_playback_4d(version_id)``: Ordered calendar periods, canonicalized
  ActivityArea geometry/material metadata, per-period 5-state excavation frames
  (``active_coal`` | ``active_waste`` | ``partial`` | ``mined`` | ``future``),
  cumulative production/strip-ratio KPIs, and stockpile inventory balances.
- ``build_eop_surface(version_id, period_id)``: Depresses the site's original
  non-carved terrain TIN vertices inside mined/partially-mined block polygons
  down to each block's end-of-period ``current_top_rl`` (or ``bottom_rl`` when
  fully mined), returning an excavated TIN mesh for live 3D rendering.
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Tuple

from shapely.geometry import Point, Polygon
from shapely.prepared import prep
from sqlalchemy.orm import Session

from ..domain.models_calendar import Calendar, Period
from ..domain.models_resource import ActivityArea, Resource
from ..domain.models_schedule_results import InventoryBalance
from ..domain.models_scheduling import ScheduleVersion, Task
from ..domain.models_surface import Surface

_COAL_NAME_RE = re.compile(
    r"seam|coal|anderson|dietz|canyon|smith|roland|rom|bituminous|thermal|coking",
    re.IGNORECASE,
)


def _is_finite_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def _infer_is_coal(area: ActivityArea, task_coal_hint: Optional[bool] = None) -> bool:
    if task_coal_hint is True:
        return True
    if task_coal_hint is False:
        return False
    if _COAL_NAME_RE.search(area.name or "") or _COAL_NAME_RE.search(area.bench_level or ""):
        return True
    if isinstance(area.slice_states, list):
        for s in area.slice_states:
            if not isinstance(s, dict):
                continue
            if s.get("is_coal") is True:
                return True
            if _COAL_NAME_RE.search(str(s.get("material") or s.get("material_name") or "")):
                return True
    return False


def _canonicalize_area(
    area: ActivityArea,
    total_planned_tonnes: float,
    task_coal_hint: Optional[bool] = None,
) -> Dict[str, Any]:
    """Normalize ActivityArea polygon/box coordinates & elevation bounds (Y-up safe)."""
    geom = area.geometry if isinstance(area.geometry, dict) else {}
    poly_raw = geom.get("polygon")
    polygon: Optional[List[List[float]]] = None
    if isinstance(poly_raw, list) and len(poly_raw) >= 3:
        pts: List[List[float]] = []
        for p in poly_raw:
            if isinstance(p, (list, tuple)) and len(p) >= 2 and _is_finite_num(p[0]) and _is_finite_num(p[1]):
                pts.append([float(p[0]), float(p[1])])
        if len(pts) >= 3:
            polygon = pts

    size = geom.get("size") if isinstance(geom.get("size"), (list, tuple)) else None
    pos = geom.get("position") if isinstance(geom.get("position"), (list, tuple)) else None

    if size and len(size) >= 3 and _is_finite_num(size[1]):
        bench_h = max(0.5, float(size[1]))
    elif _is_finite_num(geom.get("top_rl")) and _is_finite_num(geom.get("bottom_rl")):
        bench_h = max(0.5, float(geom["top_rl"]) - float(geom["bottom_rl"]))
    else:
        bench_h = 8.0

    # Derive world (easting, northing, top_rl, bottom_rl) consistently across producers
    if _is_finite_num(geom.get("top_rl")):
        top_rl = float(geom["top_rl"])
    elif _is_finite_num(geom.get("bottom_rl")):
        top_rl = float(geom["bottom_rl"]) + bench_h
    elif _is_finite_num(area.elevation_rl):
        top_rl = float(area.elevation_rl)
    elif pos and len(pos) >= 3 and _is_finite_num(pos[1]):
        # Three.js Y-up [easting, elev, northing]
        top_rl = float(pos[1]) + bench_h * 0.5
    else:
        top_rl = 0.0

    if _is_finite_num(geom.get("bottom_rl")):
        bottom_rl = float(geom["bottom_rl"])
    else:
        bottom_rl = top_rl - bench_h

    if top_rl <= bottom_rl:
        top_rl = bottom_rl + max(0.5, bench_h)
    bench_h = top_rl - bottom_rl

    # Fallback rectangle polygon from box position + size [w_x, h_y, d_z] for EOP carving
    if polygon is None and pos and len(pos) >= 2 and _is_finite_num(pos[0]):
        cx = float(pos[0])
        cy = float(pos[2]) if len(pos) >= 3 and _is_finite_num(pos[2]) else float(pos[1])
        wx = float(size[0]) if size and len(size) >= 1 and _is_finite_num(size[0]) else 22.0
        wy = float(size[2]) if size and len(size) >= 3 and _is_finite_num(size[2]) else wx
        hw, hd = max(1.0, wx * 0.5), max(1.0, wy * 0.5)
        polygon = [
            [cx - hw, cy - hd],
            [cx + hw, cy - hd],
            [cx + hw, cy + hd],
            [cx - hw, cy + hd],
        ]

    # Slice reserve total fallback when no tasks exist yet
    slice_tonnes = 0.0
    if isinstance(area.slice_states, list):
        for s in area.slice_states:
            if isinstance(s, dict):
                t_val = s.get("tonnes", s.get("quantity"))
                if _is_finite_num(t_val):
                    slice_tonnes += max(0.0, float(t_val))

    total_t = max(float(total_planned_tonnes), slice_tonnes)
    is_coal = _infer_is_coal(area, task_coal_hint)
    return {
        "area_id": area.area_id,
        "name": area.name,
        "bench_level": area.bench_level or f"{int(round(top_rl))}mRL",
        "is_coal": is_coal,
        "is_locked": bool(area.is_locked),
        "priority": area.priority or 0,
        "top_rl": round(top_rl, 3),
        "bottom_rl": round(bottom_rl, 3),
        "bench_height": round(bench_h, 3),
        "polygon": polygon,
        "total_planned_tonnes": round(float(total_planned_tonnes), 2),
        "total_effective_tonnes": round(total_t, 2),
        "has_tasks": total_planned_tonnes > 0.0,
    }


def _resolve_schedule_calendar(
    db: Session,
    sv: ScheduleVersion,
    tasks: List[Task],
) -> Tuple[Optional[Calendar], List[Period]]:
    """Resolve the ordered calendar periods covering a schedule version."""
    task_pids = {t.period_id for t in tasks if t.period_id}
    cal: Optional[Calendar] = None

    if sv.horizon_start_period_id:
        p0 = db.query(Period).filter(Period.period_id == sv.horizon_start_period_id).first()
        if p0:
            cal = db.query(Calendar).filter(Calendar.calendar_id == p0.calendar_id).first()

    if cal is None and task_pids:
        sample_p = db.query(Period).filter(Period.period_id.in_(list(task_pids))).first()
        if sample_p:
            cal = db.query(Calendar).filter(Calendar.calendar_id == sample_p.calendar_id).first()

    if cal is None:
        cal = (
            db.query(Calendar)
            .filter(Calendar.site_id == sv.site_id, Calendar.is_default.is_(True))
            .first()
        )
    if cal is None:
        cal = db.query(Calendar).filter(Calendar.site_id == sv.site_id).first()

    if cal is None:
        return None, []

    periods = (
        db.query(Period)
        .filter(Period.calendar_id == cal.calendar_id)
        .order_by(Period.start_datetime.asc(), Period.period_id.asc())
        .all()
    )
    return cal, periods


def _weighted_quality(entries: List[Tuple[float, Optional[float]]]) -> Optional[float]:
    num = 0.0
    den = 0.0
    for w, val in entries:
        if w > 0 and _is_finite_num(val):
            num += w * float(val)
            den += w
    return round(num / den, 3) if den > 0 else None


class Playback4DService:
    """Computes structured 4D excavation playback frames and EOP pit surfaces."""

    def __init__(self, db: Session):
        self.db = db

    def build_playback_4d(self, version_id: str) -> Dict[str, Any]:
        sv = (
            self.db.query(ScheduleVersion)
            .filter(ScheduleVersion.version_id == version_id)
            .first()
        )
        if not sv:
            raise ValueError(f"Schedule version '{version_id}' not found")

        tasks = (
            self.db.query(Task)
            .filter(Task.schedule_version_id == version_id)
            .all()
        )
        areas = (
            self.db.query(ActivityArea)
            .filter(ActivityArea.site_id == sv.site_id)
            .all()
        )
        resources = {
            r.resource_id: r.name
            for r in self.db.query(Resource).filter(Resource.site_id == sv.site_id).all()
        }
        cal, periods = _resolve_schedule_calendar(self.db, sv, tasks)

        # Group tasks by (period_id, area_id) and compute per-area totals
        planned_by_area: Dict[str, float] = {}
        coal_hint_by_area: Dict[str, bool] = {}
        tasks_by_period_area: Dict[Tuple[str, str], List[Task]] = {}
        period_coal_t: Dict[str, float] = {}
        period_waste_t: Dict[str, float] = {}
        first_idx_by_area: Dict[str, int] = {}
        last_idx_by_area: Dict[str, int] = {}

        pid_to_idx = {p.period_id: i for i, p in enumerate(periods)}
        for t in tasks:
            qty = max(0.0, float(t.planned_quantity or 0.0))
            if qty <= 0.0:
                continue
            tags = t.kpi_tags if isinstance(t.kpi_tags, dict) else {}
            is_coal_task = bool(tags.get("is_coal")) if "is_coal" in tags else None

            if t.activity_area_id:
                planned_by_area[t.activity_area_id] = planned_by_area.get(t.activity_area_id, 0.0) + qty
                if is_coal_task is True:
                    coal_hint_by_area[t.activity_area_id] = True
                elif t.activity_area_id not in coal_hint_by_area and is_coal_task is False:
                    coal_hint_by_area[t.activity_area_id] = False
                if t.period_id and t.period_id in pid_to_idx:
                    p_i = pid_to_idx[t.period_id]
                    first_idx_by_area[t.activity_area_id] = min(
                        first_idx_by_area.get(t.activity_area_id, p_i), p_i
                    )
                    last_idx_by_area[t.activity_area_id] = max(
                        last_idx_by_area.get(t.activity_area_id, p_i), p_i
                    )
                    tasks_by_period_area.setdefault((t.period_id, t.activity_area_id), []).append(t)

            if t.period_id:
                if is_coal_task:
                    period_coal_t[t.period_id] = period_coal_t.get(t.period_id, 0.0) + qty
                else:
                    # Refine using area name if tag missing
                    period_waste_t[t.period_id] = period_waste_t.get(t.period_id, 0.0) + qty

        canon_areas = [
            _canonicalize_area(
                a,
                planned_by_area.get(a.area_id, 0.0),
                coal_hint_by_area.get(a.area_id),
            )
            for a in areas
        ]
        canon_by_id = {c["area_id"]: c for c in canon_areas}

        # Recompute period coal/waste using canonical area material when task lacks explicit is_coal tag
        p_coal_exact: Dict[str, float] = {p.period_id: 0.0 for p in periods}
        p_waste_exact: Dict[str, float] = {p.period_id: 0.0 for p in periods}
        for t in tasks:
            if not t.period_id or t.period_id not in p_coal_exact:
                continue
            qty = max(0.0, float(t.planned_quantity or 0.0))
            if qty <= 0.0:
                continue
            tags = t.kpi_tags if isinstance(t.kpi_tags, dict) else {}
            if "is_coal" in tags:
                is_c = bool(tags["is_coal"])
            elif t.activity_area_id and t.activity_area_id in canon_by_id:
                is_c = bool(canon_by_id[t.activity_area_id]["is_coal"])
            else:
                is_c = False
            if is_c:
                p_coal_exact[t.period_id] += qty
            else:
                p_waste_exact[t.period_id] += qty

        lom_total_t = sum(p_coal_exact.values()) + sum(p_waste_exact.values())

        # Preload stockpile inventory balances by period_id
        inv_rows = (
            self.db.query(InventoryBalance)
            .filter(InventoryBalance.schedule_version_id == version_id)
            .all()
        )
        inv_by_period: Dict[str, Dict[str, Dict[str, Any]]] = {}
        for row in inv_rows:
            cap = float(row.capacity_tonnes) if _is_finite_num(row.capacity_tonnes) and float(row.capacity_tonnes) > 0 else None
            closing = max(0.0, float(row.closing_tonnes or 0.0))
            util = round((closing / cap) * 100.0, 1) if cap else (round(float(row.utilization_percent), 1) if _is_finite_num(row.utilization_percent) else None)
            inv_by_period.setdefault(row.period_id, {})[row.node_id] = {
                "opening_tonnes": round(float(row.opening_tonnes or 0.0), 2),
                "additions_tonnes": round(float(row.additions_tonnes or 0.0), 2),
                "reclaim_tonnes": round(float(row.reclaim_tonnes or 0.0), 2),
                "closing_tonnes": round(closing, 2),
                "capacity_tonnes": round(cap, 2) if cap is not None else None,
                "utilization_pct": util,
            }

        # Build sequential period frames
        cum_by_area: Dict[str, float] = {c["area_id"]: 0.0 for c in canon_areas}
        cum_coal = 0.0
        cum_waste = 0.0
        period_meta: List[Dict[str, Any]] = []
        period_frames: List[Dict[str, Any]] = []

        for idx, p in enumerate(periods):
            wk_hrs = getattr(p, "working_hours", None)
            period_meta.append({
                "period_id": p.period_id,
                "index": idx,
                "name": p.name,
                "start_datetime": p.start_datetime.isoformat() if p.start_datetime else None,
                "end_datetime": p.end_datetime.isoformat() if p.end_datetime else None,
                "duration_hours": round(float(p.duration_hours or 0.0), 2),
                "working_hours": round(float(wk_hrs), 2) if _is_finite_num(wk_hrs) else None,
            })

            pc = p_coal_exact.get(p.period_id, 0.0)
            pw = p_waste_exact.get(p.period_id, 0.0)
            pt = pc + pw
            cum_coal += pc
            cum_waste += pw
            cum_total = cum_coal + cum_waste

            area_states: Dict[str, Dict[str, Any]] = {}
            active_benches_set = set()
            active_cnt = 0
            partial_cnt = 0
            mined_cnt = 0

            for ca in canon_areas:
                aid = ca["area_id"]
                t_list = tasks_by_period_area.get((p.period_id, aid), [])
                p_tonnes = sum(max(0.0, float(t.planned_quantity or 0.0)) for t in t_list)
                prev_cum = cum_by_area[aid]
                new_cum = prev_cum + p_tonnes
                cum_by_area[aid] = new_cum

                denom = max(ca["total_effective_tonnes"], new_cum, 0.0)
                if denom > 0.0:
                    mined_frac = max(0.0, min(1.0, new_cum / denom))
                else:
                    mined_frac = 0.0

                is_coal = ca["is_coal"]
                first_i = first_idx_by_area.get(aid)
                last_i = last_idx_by_area.get(aid)

                if p_tonnes > 1e-6:
                    # Active in this period (if partially mined across periods, report partial when < 98% and multi-period, or active_coal/active_waste)
                    active_benches_set.add(ca["bench_level"])
                    if mined_frac < 0.985 and first_i is not None and last_i is not None and first_i < last_i:
                        state = "partial"
                        partial_cnt += 1
                    else:
                        state = "active_coal" if is_coal else "active_waste"
                    active_cnt += 1
                elif mined_frac >= 0.985 or (last_i is not None and idx > last_i):
                    state = "mined"
                    mined_cnt += 1
                    mined_frac = 1.0
                elif mined_frac > 1e-4:
                    state = "partial"
                    partial_cnt += 1
                else:
                    state = "future"

                orig_top = ca["top_rl"]
                bot = ca["bottom_rl"]
                cur_top = orig_top - (orig_top - bot) * mined_frac

                ash_entries: List[Tuple[float, Optional[float]]] = []
                cv_entries: List[Tuple[float, Optional[float]]] = []
                dominant_res_id: Optional[str] = None
                dominant_res_qty = -1.0
                for t in t_list:
                    tq = max(0.0, float(t.planned_quantity or 0.0))
                    qv = t.expected_quality_vector if isinstance(t.expected_quality_vector, dict) else {}
                    ash_entries.append((tq, qv.get("Ash", qv.get("ash_pct"))))
                    cv_entries.append((tq, qv.get("CV", qv.get("cv_mj_kg"))))
                    if t.resource_id and tq > dominant_res_qty:
                        dominant_res_qty = tq
                        dominant_res_id = t.resource_id

                area_states[aid] = {
                    "state": state,
                    "period_tonnes": round(p_tonnes, 2),
                    "cum_mined_tonnes": round(new_cum, 2),
                    "total_tonnes": round(denom, 2),
                    "mined_fraction": round(mined_frac, 4),
                    "current_top_rl": round(cur_top, 3),
                    "original_top_rl": round(orig_top, 3),
                    "bottom_rl": round(bot, 3),
                    "first_mined_period_idx": first_i,
                    "last_mined_period_idx": last_i,
                    "ash_pct": _weighted_quality(ash_entries),
                    "cv_mj_kg": _weighted_quality(cv_entries),
                    "resource_id": dominant_res_id,
                    "resource_name": resources.get(dominant_res_id) if dominant_res_id else None,
                    "is_coal": is_coal,
                }

            period_sr = round(pw / pc, 3) if pc > 0 else None
            cum_sr = round(cum_waste / cum_coal, 3) if cum_coal > 0 else None
            pct_complete = round((cum_total / lom_total_t) * 100.0, 2) if lom_total_t > 0 else 0.0

            period_frames.append({
                "period_id": p.period_id,
                "period_index": idx,
                "period_name": p.name,
                "start_datetime": p.start_datetime.isoformat() if p.start_datetime else None,
                "end_datetime": p.end_datetime.isoformat() if p.end_datetime else None,
                "kpis": {
                    "period_coal_t": round(pc, 2),
                    "period_waste_t": round(pw, 2),
                    "period_total_t": round(pt, 2),
                    "period_strip_ratio": period_sr,
                    "cum_coal_t": round(cum_coal, 2),
                    "cum_waste_t": round(cum_waste, 2),
                    "cum_total_t": round(cum_total, 2),
                    "cum_strip_ratio": cum_sr,
                    "pct_complete": pct_complete,
                    "active_area_count": active_cnt,
                    "partial_area_count": partial_cnt,
                    "mined_area_count": mined_cnt,
                    "active_benches": sorted(active_benches_set),
                },
                "area_states": area_states,
                "stockpile_balances": inv_by_period.get(p.period_id, {}),
            })

        return {
            "schedule_version_id": sv.version_id,
            "schedule_version_name": sv.name,
            "site_id": sv.site_id,
            "calendar_id": cal.calendar_id if cal else None,
            "calendar_name": cal.name if cal else None,
            "lom_total_tonnes": round(lom_total_t, 2),
            "periods": period_meta,
            "areas": canon_areas,
            "period_frames": period_frames,
        }

    def build_eop_surface(self, version_id: str, period_id: str) -> Dict[str, Any]:
        """Depress the original non-carved terrain TIN to EOP block elevations."""
        playback = self.build_playback_4d(version_id)
        frame = next(
            (f for f in playback["period_frames"] if f["period_id"] == period_id),
            None,
        )
        if frame is None:
            raise ValueError(f"Period '{period_id}' not found in schedule calendar for version '{version_id}'")

        site_id = playback["site_id"]
        terrains = (
            self.db.query(Surface)
            .filter(Surface.site_id == site_id, Surface.surface_type == "terrain")
            .order_by(Surface.created_at.asc())
            .all()
        )
        # Prefer original non-carved terrain surface (SIX-06 parity)
        source = next(
            (
                s
                for s in terrains
                if (s.source_type or "").lower() != "pit_carved"
                and "excavated" not in (s.name or "").lower()
            ),
            terrains[0] if terrains else None,
        )
        if source is None or not source.vertex_data or not source.triangle_data:
            raise LookupError(f"No terrain surface available for site '{site_id}'")

        # Build prepared polygons for areas mined/partially mined up to this period
        excav_polys: List[Tuple[Any, float, Tuple[float, float, float, float]]] = []
        area_by_id = {a["area_id"]: a for a in playback["areas"]}
        for aid, st in frame["area_states"].items():
            if st["state"] not in ("mined", "partial", "active_coal", "active_waste"):
                continue
            if st["mined_fraction"] <= 0.0:
                continue
            poly_pts = (area_by_id.get(aid) or {}).get("polygon")
            if not poly_pts or len(poly_pts) < 3:
                continue
            try:
                poly = Polygon(poly_pts)
                if not poly.is_valid:
                    poly = poly.buffer(0)
                if poly.is_empty:
                    continue
                target_z = float(st["bottom_rl"] if st["state"] == "mined" else st["current_top_rl"])
                excav_polys.append((prep(poly), target_z, poly.bounds))
            except Exception:
                continue

        out_verts: List[List[float]] = []
        depressed_count = 0
        min_rl = float("inf")
        max_rl = float("-inf")
        for v in source.vertex_data:
            x, y, z = float(v[0]), float(v[1]), float(v[2])
            new_z = z
            if excav_polys:
                pt = Point(x, y)
                for ppoly, target_z, (mnx, mny, mxx, mxy) in excav_polys:
                    if x < mnx or x > mxx or y < mny or y > mxy:
                        continue
                    if ppoly.covers(pt) and target_z < new_z:
                        new_z = target_z
            if new_z < z - 1e-4:
                depressed_count += 1
            if new_z < min_rl:
                min_rl = new_z
            if new_z > max_rl:
                max_rl = new_z
            out_verts.append([round(x, 3), round(y, 3), round(new_z, 3)])

        return {
            "period_id": frame["period_id"],
            "period_name": frame["period_name"],
            "source_surface_id": source.surface_id,
            "source_surface_name": source.name,
            "vertices": out_verts,
            "triangles": source.triangle_data,
            "vertex_count": len(out_verts),
            "triangle_count": len(source.triangle_data),
            "depressed_vertex_count": depressed_count,
            "min_rl": round(min_rl, 3) if math.isfinite(min_rl) else None,
            "max_rl": round(max_rl, 3) if math.isfinite(max_rl) else None,
        }
