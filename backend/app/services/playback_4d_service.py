"""4D Excavation Playback & End-of-Period (EOP) Dynamic Pit Surface Service (Wave 29 / Wave 35).

Provides:
- ``build_playback_4d(version_id)``: Unified chronological timeline merging all
  task-referenced calendar periods (Option A — with per-period ``calendar_id`` /
  ``calendar_name`` metadata), intersected with inclusive schedule horizon bounds
  (SOL-7-03), strict boolean / MaterialType coal classification (PLAY-7-04),
  actual-tonnage 5-state excavation frames (PLAY-7-01), cumulative KPIs, and
  stockpile inventory balances.
- ``build_eop_surface(version_id, period_id)``: True clipped Constrained Delaunay
  (CDT) + vertical bench-wall End-of-Period TIN surface preserving untouched
  outer terrain exactly (PLAY-7-03).
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Tuple

from shapely import constrained_delaunay_triangles
from shapely.geometry import GeometryCollection, MultiPolygon, Point, Polygon
from shapely.ops import unary_union
from shapely.prepared import prep
from sqlalchemy.orm import Session

from ..domain.models_calendar import Calendar, Period
from ..domain.models_resource import ActivityArea, MaterialType, Resource
from ..domain.models_schedule_results import InventoryBalance
from ..domain.models_scheduling import ScheduleVersion, Task
from ..domain.models_surface import Surface
from .material_classification import parse_strict_bool
from .time_contract import period_utc_bounds, resolve_site_timezone, to_utc_aware

_COAL_NAME_RE = re.compile(
    r"seam|coal|anderson|dietz|canyon|smith|roland|rom|bituminous|thermal|coking",
    re.IGNORECASE,
)


def _is_finite_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def _strict_optional_bool(val: Any) -> Optional[bool]:
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    try:
        return parse_strict_bool(val)
    except ValueError:
        return None


def _infer_is_coal(
    area: ActivityArea,
    task_coal_hint: Optional[bool] = None,
) -> bool:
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
            sb = _strict_optional_bool(s.get("is_coal"))
            if sb is True:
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

    if _is_finite_num(geom.get("top_rl")):
        top_rl = float(geom["top_rl"])
    elif _is_finite_num(geom.get("bottom_rl")):
        top_rl = float(geom["bottom_rl"]) + bench_h
    elif _is_finite_num(area.elevation_rl):
        top_rl = float(area.elevation_rl)
    elif pos and len(pos) >= 3 and _is_finite_num(pos[1]):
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


def _resolve_schedule_calendars_and_periods(
    db: Session,
    sv: ScheduleVersion,
    tasks: List[Task],
) -> Tuple[List[Calendar], List[Period]]:
    """Resolve Option A unified chronological timeline across ALL task calendars + horizon.

    - Merges all distinct calendars referenced by tasks (or horizon bounds).
    - Falls back to site default calendar only when neither tasks nor horizon reference one.
    - Intersects inclusively with ``horizon_start_period_id`` .. ``horizon_end_period_id``
      when set (SOL-7-03).
    """
    site_default_tz = resolve_site_timezone(db, sv.site_id)
    cal_map: Dict[str, Calendar] = {}
    task_pids = sorted({t.period_id for t in tasks if t.period_id})

    h_start_p: Optional[Period] = None
    h_end_p: Optional[Period] = None
    if sv.horizon_start_period_id:
        h_start_p = db.query(Period).filter(Period.period_id == sv.horizon_start_period_id).first()
        if h_start_p is None:
            raise ValueError(
                f"Horizon start period '{sv.horizon_start_period_id}' not found for schedule version '{sv.version_id}'"
            )
        hs_cal = db.query(Calendar).filter(Calendar.calendar_id == h_start_p.calendar_id).first()
        if hs_cal is None or hs_cal.site_id != sv.site_id:
            raise ValueError(
                f"Horizon start period '{sv.horizon_start_period_id}' does not belong to site '{sv.site_id}'"
            )
    if sv.horizon_end_period_id:
        h_end_p = db.query(Period).filter(Period.period_id == sv.horizon_end_period_id).first()
        if h_end_p is None:
            raise ValueError(
                f"Horizon end period '{sv.horizon_end_period_id}' not found for schedule version '{sv.version_id}'"
            )
        he_cal = db.query(Calendar).filter(Calendar.calendar_id == h_end_p.calendar_id).first()
        if he_cal is None or he_cal.site_id != sv.site_id:
            raise ValueError(
                f"Horizon end period '{sv.horizon_end_period_id}' does not belong to site '{sv.site_id}'"
            )

    referenced_cal_ids = set()
    if task_pids:
        for (cid,) in db.query(Period.calendar_id).filter(Period.period_id.in_(task_pids)).distinct().all():
            if cid:
                referenced_cal_ids.add(cid)
    if h_start_p and h_start_p.calendar_id:
        referenced_cal_ids.add(h_start_p.calendar_id)
    if h_end_p and h_end_p.calendar_id:
        referenced_cal_ids.add(h_end_p.calendar_id)

    if referenced_cal_ids:
        for c in (
            db.query(Calendar)
            .filter(Calendar.calendar_id.in_(sorted(referenced_cal_ids)), Calendar.site_id == sv.site_id)
            .all()
        ):
            cal_map[c.calendar_id] = c
    if not cal_map:
        cal = (
            db.query(Calendar)
            .filter(Calendar.site_id == sv.site_id, Calendar.is_default.is_(True))
            .first()
            or db.query(Calendar).filter(Calendar.site_id == sv.site_id).first()
        )
        if cal is not None:
            cal_map[cal.calendar_id] = cal

    if not cal_map:
        return [], []

    tz_by_cal: Dict[str, str] = {}
    for cid, c in cal_map.items():
        tz_by_cal[cid] = resolve_site_timezone(db, sv.site_id, calendar=c) if c.timezone else site_default_tz

    all_periods = (
        db.query(Period)
        .filter(Period.calendar_id.in_(sorted(cal_map.keys())))
        .all()
    )

    def _p_sort_utc(p: Period):
        tz = tz_by_cal.get(p.calendar_id, site_default_tz)
        sdt = to_utc_aware(p.start_datetime, tz, strict_dst=False) if p.start_datetime is not None else None
        edt = to_utc_aware(p.end_datetime, tz, strict_dst=False) if p.end_datetime is not None else None
        return (sdt, edt)

    # Sort unified chronological timeline
    from datetime import datetime as _dt, timezone as _tz

    _max_utc = _dt.max.replace(tzinfo=_tz.utc)
    all_periods.sort(key=lambda p: (_p_sort_utc(p)[0] or _max_utc, p.calendar_id, p.period_id))

    # Apply inclusive horizon bounds (SOL-7-03)
    if h_start_p is not None or h_end_p is not None:
        h_s_utc = _p_sort_utc(h_start_p)[0] if h_start_p is not None else None
        h_e_utc = _p_sort_utc(h_end_p)[1] if h_end_p is not None else None
        if h_e_utc is None and h_end_p is not None:
            h_e_utc = _p_sort_utc(h_end_p)[0]
        if h_s_utc is not None and h_e_utc is not None and h_e_utc < h_s_utc:
            raise ValueError("Horizon end period precedes horizon start period")

        filtered: List[Period] = []
        for p in all_periods:
            if len(cal_map) == 1 and (
                (h_start_p is None or p.calendar_id == h_start_p.calendar_id)
                and (h_end_p is None or p.calendar_id == h_end_p.calendar_id)
            ):
                ps, pe = _p_sort_utc(p)
                if h_start_p is not None and p.period_id == h_start_p.period_id:
                    filtered.append(p)
                    continue
                if h_end_p is not None and p.period_id == h_end_p.period_id:
                    filtered.append(p)
                    continue
                if h_s_utc is not None and ps is not None and ps < h_s_utc:
                    continue
                if h_e_utc is not None and ps is not None and ps >= h_e_utc:
                    continue
                filtered.append(p)
            else:
                # Multi-calendar horizon: bound missing endpoints cleanly so unbounded rows never leak
                ps, pe = _p_sort_utc(p)
                if (h_start_p and p.period_id == h_start_p.period_id) or (h_end_p and p.period_id == h_end_p.period_id):
                    filtered.append(p)
                    continue
                eff_ps = ps if ps is not None else pe
                eff_pe = pe if pe is not None else ps
                if eff_ps is None and eff_pe is None:
                    continue
                if h_s_utc is not None and eff_pe is not None and eff_pe <= h_s_utc:
                    continue
                if h_e_utc is not None and eff_ps is not None and eff_ps >= h_e_utc:
                    continue
                filtered.append(p)
        all_periods = filtered

    ordered_cals = [cal_map[cid] for cid in sorted(cal_map.keys())]
    return ordered_cals, all_periods


def classify_area_excavation_state(
    period_tonnes: float,
    mined_frac: float,
    is_coal: bool,
) -> str:
    """Canonical excavation state classification shared across playback & exports."""
    if period_tonnes > 1e-6:
        if mined_frac < 0.985:
            return "partial"
        return "active_coal" if is_coal else "active_waste"
    if mined_frac >= 0.985:
        return "mined"
    if mined_frac > 1e-4:
        return "partial"
    return "future"


def _weighted_quality(entries: List[Tuple[float, Optional[float]]]) -> Optional[float]:
    num = 0.0
    den = 0.0
    for w, val in entries:
        if w > 0 and _is_finite_num(val):
            num += w * float(val)
            den += w
    return round(num / den, 3) if den > 0 else None


def _extract_polygons(geom: Any) -> List[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom] if geom.area > 1e-6 else []
    if isinstance(geom, (MultiPolygon, GeometryCollection)):
        out: List[Polygon] = []
        for sub in geom.geoms:
            out.extend(_extract_polygons(sub))
        return out
    return []


def _triangulate_polygon_cdt(poly: Polygon) -> List[Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float]]]:
    """Triangulate any simple/holed/concave Polygon using Shapely Constrained Delaunay."""
    if not poly.is_valid:
        poly = poly.buffer(0)
    tris: List[Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float]]] = []
    for pg in _extract_polygons(poly):
        pp = prep(pg)
        cdt = constrained_delaunay_triangles(pg)
        for sub in _extract_polygons(cdt):
            coords = list(sub.exterior.coords)[:-1]
            if len(coords) < 3:
                continue
            rp = sub.representative_point()
            if not pp.covers(rp):
                continue
            # Ensure counter-clockwise (upward +Z) winding
            p0, p1, p2 = (float(coords[0][0]), float(coords[0][1])), (float(coords[1][0]), float(coords[1][1])), (float(coords[2][0]), float(coords[2][1]))
            cross = (p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0])
            if abs(cross) <= 1e-10:
                continue
            if cross < 0.0:
                p1, p2 = p2, p1
            tris.append((p0, p1, p2))
    return tris


def _bary_interp_z(
    x: float,
    y: float,
    a: Tuple[float, float, float],
    b: Tuple[float, float, float],
    c: Tuple[float, float, float],
) -> float:
    denom = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
    if abs(denom) <= 1e-12:
        return (a[2] + b[2] + c[2]) / 3.0
    w0 = ((b[1] - c[1]) * (x - c[0]) + (c[0] - b[0]) * (y - c[1])) / denom
    w1 = ((c[1] - a[1]) * (x - c[0]) + (a[0] - c[0]) * (y - c[1])) / denom
    w2 = 1.0 - w0 - w1
    return w0 * a[2] + w1 * b[2] + w2 * c[2]


class Playback4DService:
    """Computes structured 4D excavation playback frames and clipped CDT EOP pit surfaces."""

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
        mat_is_coal: Dict[str, bool] = {
            m.material_type_id: ((m.category or "").strip().lower() == "coal")
            for m in self.db.query(MaterialType).filter(MaterialType.site_id == sv.site_id).all()
        }
        cals, periods = _resolve_schedule_calendars_and_periods(self.db, sv, tasks)
        cal_by_id = {c.calendar_id: c for c in cals}
        site_tz_fallback = resolve_site_timezone(self.db, sv.site_id)

        # Group tasks by (period_id, area_id) and compute per-area totals
        planned_by_area: Dict[str, float] = {}
        coal_hint_by_area: Dict[str, bool] = {}
        tasks_by_period_area: Dict[Tuple[str, str], List[Task]] = {}
        first_idx_by_area: Dict[str, int] = {}
        last_idx_by_area: Dict[str, int] = {}

        pid_to_idx = {p.period_id: i for i, p in enumerate(periods)}
        valid_site_pids = set(pid_to_idx.keys())
        if tasks:
            all_t_pids = sorted({t.period_id for t in tasks if t.period_id})
            if all_t_pids:
                for (pid,) in (
                    self.db.query(Period.period_id)
                    .join(Calendar, Calendar.calendar_id == Period.calendar_id)
                    .filter(Period.period_id.in_(all_t_pids), Calendar.site_id == sv.site_id)
                    .all()
                ):
                    valid_site_pids.add(pid)
        for t in tasks:
            if t.period_id and t.period_id not in valid_site_pids:
                continue
            qty = max(0.0, float(t.planned_quantity or 0.0))
            if qty <= 0.0:
                continue
            tags = t.kpi_tags if isinstance(t.kpi_tags, dict) else {}
            if "is_coal" in tags:
                is_coal_task = _strict_optional_bool(tags.get("is_coal"))
            elif t.material_type_id and t.material_type_id in mat_is_coal:
                is_coal_task = mat_is_coal[t.material_type_id]
            else:
                is_coal_task = None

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

        canon_areas = [
            _canonicalize_area(
                a,
                planned_by_area.get(a.area_id, 0.0),
                coal_hint_by_area.get(a.area_id),
            )
            for a in areas
        ]
        canon_by_id = {c["area_id"]: c for c in canon_areas}

        # Recompute period coal/waste using strict bool -> MaterialType -> area fallback
        p_coal_exact: Dict[str, float] = {p.period_id: 0.0 for p in periods}
        p_waste_exact: Dict[str, float] = {p.period_id: 0.0 for p in periods}
        for t in tasks:
            if not t.period_id or t.period_id not in p_coal_exact:
                continue
            qty = max(0.0, float(t.planned_quantity or 0.0))
            if qty <= 0.0:
                continue
            tags = t.kpi_tags if isinstance(t.kpi_tags, dict) else {}
            parsed_tag = _strict_optional_bool(tags.get("is_coal")) if "is_coal" in tags else None
            if parsed_tag is not None:
                is_c = parsed_tag
            elif t.material_type_id and t.material_type_id in mat_is_coal:
                is_c = mat_is_coal[t.material_type_id]
            elif t.activity_area_id and t.activity_area_id in canon_by_id:
                is_c = bool(canon_by_id[t.activity_area_id]["is_coal"])
            else:
                is_c = False
            if is_c:
                p_coal_exact[t.period_id] += qty
            else:
                p_waste_exact[t.period_id] += qty

        lom_total_t = sum(p_coal_exact.values()) + sum(p_waste_exact.values())

        inv_rows = (
            self.db.query(InventoryBalance)
            .filter(InventoryBalance.schedule_version_id == version_id)
            .all()
        )
        inv_by_period: Dict[str, Dict[str, Dict[str, Any]]] = {}
        for row in inv_rows:
            cap = float(row.capacity_tonnes) if _is_finite_num(row.capacity_tonnes) and float(row.capacity_tonnes) > 0 else None
            closing = max(0.0, float(row.closing_tonnes or 0.0))
            util = (
                round((closing / cap) * 100.0, 1)
                if cap
                else (round(float(row.utilization_percent), 1) if _is_finite_num(row.utilization_percent) else None)
            )
            inv_by_period.setdefault(row.period_id, {})[row.node_id] = {
                "opening_tonnes": round(float(row.opening_tonnes or 0.0), 2),
                "additions_tonnes": round(float(row.additions_tonnes or 0.0), 2),
                "reclaim_tonnes": round(float(row.reclaim_tonnes or 0.0), 2),
                "closing_tonnes": round(closing, 2),
                "capacity_tonnes": round(cap, 2) if cap is not None else None,
                "utilization_pct": util,
            }

        cum_by_area: Dict[str, float] = {c["area_id"]: 0.0 for c in canon_areas}
        cum_coal = 0.0
        cum_waste = 0.0
        period_meta: List[Dict[str, Any]] = []
        period_frames: List[Dict[str, Any]] = []

        for idx, p in enumerate(periods):
            p_cal = cal_by_id.get(p.calendar_id)
            p_tz = resolve_site_timezone(self.db, sv.site_id, calendar=p_cal) if p_cal is not None else site_tz_fallback
            s_utc, e_utc = period_utc_bounds(p, p_tz)
            if s_utc is not None and e_utc is not None and e_utc > s_utc:
                dst_dur_h = (e_utc - s_utc).total_seconds() / 3600.0
            else:
                dst_dur_h = float(p.calculated_duration_hours or 0.0)
            wk_hrs = getattr(p, "working_hours", None)
            period_meta.append({
                "period_id": p.period_id,
                "index": idx,
                "name": p.name,
                "calendar_id": p.calendar_id,
                "calendar_name": p_cal.name if p_cal else None,
                "start_datetime": p.start_datetime.isoformat() if p.start_datetime else None,
                "end_datetime": p.end_datetime.isoformat() if p.end_datetime else None,
                "duration_hours": round(dst_dur_h, 2),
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

                # PLAY-7-01: Keep actual reserve denominator (do not inflate above total_effective_tonnes
                # unless reserve metadata is absent); never overwrite partial fraction with 1.0 after last_i.
                base_reserve = ca["total_effective_tonnes"]
                denom = base_reserve if base_reserve > 0.0 else new_cum
                prev_frac = max(0.0, min(1.0, prev_cum / denom)) if denom > 0.0 else 0.0
                mined_frac = max(0.0, min(1.0, new_cum / denom)) if denom > 0.0 else 0.0

                is_coal = ca["is_coal"]
                first_i = first_idx_by_area.get(aid)
                last_i = last_idx_by_area.get(aid)

                state = classify_area_excavation_state(p_tonnes, mined_frac, is_coal)
                if p_tonnes > 1e-6:
                    active_benches_set.add(ca["bench_level"])
                    active_cnt += 1
                    if state == "partial":
                        partial_cnt += 1
                elif state == "mined":
                    mined_cnt += 1
                elif state == "partial":
                    partial_cnt += 1

                orig_top = ca["top_rl"]
                bot = ca["bottom_rl"]
                prev_top = orig_top - (orig_top - bot) * prev_frac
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
                    "prev_top_rl": round(prev_top, 3),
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
                "calendar_id": p.calendar_id,
                "calendar_name": p_cal.name if p_cal else None,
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
            "calendar_id": cals[0].calendar_id if len(cals) == 1 else (cals[0].calendar_id if cals else None),
            "calendar_name": cals[0].name if len(cals) == 1 else ("Unified Multi-Calendar" if len(cals) > 1 else None),
            "calendar_ids": [c.calendar_id for c in cals],
            "calendar_names": [c.name for c in cals],
            "is_multi_calendar": len(cals) > 1,
            "lom_total_tonnes": round(lom_total_t, 2),
            "periods": period_meta,
            "areas": canon_areas,
            "period_frames": period_frames,
        }

    def build_eop_surface(self, version_id: str, period_id: str) -> Dict[str, Any]:
        """Build a true clipped CDT + vertical bench-wall EOP TIN preserving outer terrain exactly."""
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

        src_verts: List[Tuple[float, float, float]] = [
            (float(v[0]), float(v[1]), float(v[2])) for v in source.vertex_data
        ]
        src_tris = list(source.triangle_data)

        # Collect excavated polygons with their target RL
        excav_items: List[Tuple[Polygon, float]] = []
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
                if poly.is_empty or poly.area <= 1e-6:
                    continue
                target_z = float(st["bottom_rl"] if st["state"] == "mined" else st["current_top_rl"])
                excav_items.append((poly, target_z))
            except Exception:
                continue

        if not excav_items:
            zs = [v[2] for v in src_verts]
            n_v = len(src_verts)
            valid_src_tris = [
                [int(t[0]), int(t[1]), int(t[2])]
                for t in src_tris
                if len(t) >= 3 and 0 <= int(t[0]) < n_v and 0 <= int(t[1]) < n_v and 0 <= int(t[2]) < n_v
            ]
            out_v_early = [[round(x, 3), round(y, 3), round(z, 3)] for x, y, z in src_verts]
            return {
                "period_id": frame["period_id"],
                "period_name": frame["period_name"],
                "source_surface_id": source.surface_id,
                "source_surface_name": source.name,
                "vertices": out_v_early,
                "triangles": valid_src_tris,
                "vertex_count": len(out_v_early),
                "triangle_count": len(valid_src_tris),
                "depressed_vertex_count": 0,
                "min_rl": round(min(zs), 3) if zs else None,
                "max_rl": round(max(zs), 3) if zs else None,
                "manifold_audit": self._audit_mesh_manifold(out_v_early, valid_src_tris),
            }

        # Sort deepest target_z first so overlapping blocks keep the deepest cut floor
        excav_items.sort(key=lambda it: it[1])

        from shapely.geometry import LineString
        from shapely.strtree import STRtree

        src_tri_polys: List[Polygon] = []
        src_tri_data: List[Tuple[Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float]]] = []
        n_src_v = len(src_verts)
        for t in src_tris:
            if any(idx < 0 or idx >= n_src_v for idx in (t[0], t[1], t[2])):
                continue
            a, b, c = src_verts[t[0]], src_verts[t[1]], src_verts[t[2]]
            denom = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
            if abs(denom) <= 1e-12:
                continue  # Skip degenerate terrain triangles
            src_tri_polys.append(Polygon([(a[0], a[1]), (b[0], b[1]), (c[0], c[1])]))
            src_tri_data.append((a, b, c))
        src_tree = STRtree(src_tri_polys)

        def _point_in_tri_2d(px: float, py: float, a, b, c, tol: float = 1e-4) -> bool:
            denom = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
            if abs(denom) <= 1e-12:
                return False
            w0 = ((b[1] - c[1]) * (px - c[0]) + (c[0] - b[0]) * (py - c[1])) / denom
            w1 = ((c[1] - a[1]) * (px - c[0]) + (a[0] - c[0]) * (py - c[1])) / denom
            w2 = 1.0 - w0 - w1
            return w0 >= -tol and w1 >= -tol and w2 >= -tol

        # Canonical source vertex Z registry from referenced valid triangles only (Round-3 M1, Round-4 M1/Low A)
        src_v_z: Dict[Tuple[int, int], float] = {}
        src_v_ambig: set = set()
        for a, b, c in src_tri_data:
            for sv in (a, b, c):
                sk = (int(round(sv[0] * 1000.0)), int(round(sv[1] * 1000.0)))
                if sk in src_v_ambig:
                    continue
                if sk in src_v_z and abs(src_v_z[sk] - sv[2]) > 1e-6:
                    src_v_ambig.add(sk)
                    src_v_z.pop(sk, None)
                else:
                    src_v_z[sk] = float(sv[2])

        def _query_src_z(px: float, py: float, fallback_z: float = 0.0) -> Optional[float]:
            exact = src_v_z.get((int(round(px * 1000.0)), int(round(py * 1000.0))))
            if exact is not None:
                return exact
            pt = Point(px, py)
            for idx in src_tree.query(pt.buffer(1e-3)):
                a, b, c = src_tri_data[int(idx)]
                if _point_in_tri_2d(px, py, a, b, c, tol=1e-6):
                    return _bary_interp_z(px, py, a, b, c)
            best_d = 1.5e-3
            best_z: Optional[float] = None
            for idx in src_tree.query(pt.buffer(1.5e-3)):
                tri_pg = src_tri_polys[int(idx)]
                d = tri_pg.distance(pt)
                if d <= best_d:
                    best_d = d
                    a, b, c = src_tri_data[int(idx)]
                    best_z = _bary_interp_z(px, py, a, b, c)
            return best_z if best_z is not None else fallback_z

        def _clip_poly_above_plane(
            poly: Polygon,
            a: Tuple[float, float, float],
            b: Tuple[float, float, float],
            c: Tuple[float, float, float],
            z_cut: float,
            eps: float = 1e-4,
        ) -> List[Polygon]:
            """Exact linear half-plane clip of `poly` to where triangle plane z_i(x, y) >= z_cut (GEO-8-02)."""
            denom = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
            if abs(denom) <= 1e-12:
                return []
            # Fast check over polygon vertices
            ext_pts = list(poly.exterior.coords)[:-1]
            vals = [_bary_interp_z(float(px), float(py), a, b, c) - z_cut for px, py in ext_pts]
            if max(vals) <= eps:
                return []
            if min(vals) >= -eps:
                return [poly] if poly.area > 1e-6 else []

            # Solve exact half-plane in local coordinates via Sutherland-Hodgman on exterior ring
            # (Caller passes convex triangle intersected with poly; handle arbitrary rings via clip box)
            def _clip_ring_halfplane(ring_coords: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
                out_r: List[Tuple[float, float]] = []
                n = len(ring_coords)
                if n < 3:
                    return out_r
                for i_e in range(n):
                    p0 = (float(ring_coords[i_e][0]), float(ring_coords[i_e][1]))
                    p1 = (float(ring_coords[(i_e + 1) % n][0]), float(ring_coords[(i_e + 1) % n][1]))
                    d0 = _bary_interp_z(p0[0], p0[1], a, b, c) - z_cut
                    d1 = _bary_interp_z(p1[0], p1[1], a, b, c) - z_cut
                    in0 = d0 >= 0.0
                    in1 = d1 >= 0.0
                    if in0 and in1:
                        out_r.append(p1)
                    elif in0 and not in1:
                        if abs(d0 - d1) > 1e-12:
                            t = d0 / (d0 - d1)
                            out_r.append((p0[0] + t * (p1[0] - p0[0]), p0[1] + t * (p1[1] - p0[1])))
                    elif (not in0) and in1:
                        if abs(d1 - d0) > 1e-12:
                            t = d0 / (d0 - d1)
                            out_r.append((p0[0] + t * (p1[0] - p0[0]), p0[1] + t * (p1[1] - p0[1])))
                        out_r.append(p1)
                return out_r

            # Exact analytical half-plane polygon covering poly's bounding box for arbitrary concave/holed polys
            minx, miny, maxx, maxy = poly.bounds
            pad = max(1.0, max(maxx - minx, maxy - miny)) * 0.5
            bbox_ring = [
                (minx - pad, miny - pad),
                (maxx + pad, miny - pad),
                (maxx + pad, maxy + pad),
                (minx - pad, maxy + pad),
            ]
            hp_ring = _clip_ring_halfplane(bbox_ring)
            if len(hp_ring) < 3:
                return []
            hp_poly = Polygon(hp_ring)
            if not hp_poly.is_valid:
                hp_poly = hp_poly.buffer(0)
            clipped = poly.intersection(hp_poly)
            out_polys: List[Polygon] = []
            for pg in _extract_polygons(clipped):
                # Discard sliver strips whose max height above z_cut is <= eps
                c_vals = [_bary_interp_z(float(px), float(py), a, b, c) - z_cut for px, py in list(pg.exterior.coords)[:-1]]
                if pg.area > 1e-6 and max(c_vals) > eps:
                    out_polys.append(pg)
            return out_polys

        # Exact per-triangle plane-clipped cut regions (deepest floor wins on overlaps)
        # Never relies on single-point representative_point()!
        cut_by_tri: Dict[int, List[Tuple[Polygon, float]]] = {}
        eff_items: List[Tuple[Polygon, float]] = []
        claimed_global = None
        for poly, target_z in excav_items:
            eff_poly = poly if claimed_global is None else poly.difference(claimed_global)
            cand_polys = _extract_polygons(eff_poly)
            if not cand_polys:
                continue
            block_cuts: List[Polygon] = []
            for cpg in cand_polys:
                for ti_raw in src_tree.query(cpg):
                    ti = int(ti_raw)
                    tpg = src_tri_polys[ti]
                    inter = cpg.intersection(tpg)
                    for ipg in _extract_polygons(inter):
                        a, b, c = src_tri_data[ti]
                        above_pieces = _clip_poly_above_plane(ipg, a, b, c, target_z)
                        for apg in above_pieces:
                            cut_by_tri.setdefault(ti, []).append((apg, target_z))
                            block_cuts.append(apg)
            if block_cuts:
                # Merge co-planar contiguous cut pieces for this block to eliminate internal seams
                merged_blk = unary_union(block_cuts)
                for mpg in _extract_polygons(merged_blk):
                    eff_items.append((mpg, target_z))
                claimed_global = merged_blk if claimed_global is None else unary_union([claimed_global, merged_blk])

        if not eff_items:
            zs = [v[2] for v in src_verts]
            n_v = len(src_verts)
            valid_src_tris = [
                [int(t[0]), int(t[1]), int(t[2])]
                for t in src_tris
                if len(t) >= 3 and 0 <= int(t[0]) < n_v and 0 <= int(t[1]) < n_v and 0 <= int(t[2]) < n_v
            ]
            out_v_early = [[round(x, 3), round(y, 3), round(z, 3)] for x, y, z in src_verts]
            return {
                "period_id": frame["period_id"],
                "period_name": frame["period_name"],
                "source_surface_id": source.surface_id,
                "source_surface_name": source.name,
                "vertices": out_v_early,
                "triangles": valid_src_tris,
                "vertex_count": len(out_v_early),
                "triangle_count": len(valid_src_tris),
                "depressed_vertex_count": 0,
                "min_rl": round(min(zs), 3) if zs else None,
                "max_rl": round(max(zs), 3) if zs else None,
                "manifold_audit": self._audit_mesh_manifold(out_v_early, valid_src_tris),
            }

        # Canonical 2D/3D vertex registry (1 mm snapping across terrain, floors & walls)
        out_verts: List[List[float]] = []
        v_cache: Dict[Tuple[int, int, int], int] = {}
        out_tris: List[List[int]] = []
        pillar_zs: Dict[Tuple[int, int], set] = {}

        def _tri_area_3d(v0: List[float], v1: List[float], v2: List[float]) -> float:
            abx, aby, abz = v1[0] - v0[0], v1[1] - v0[1], v1[2] - v0[2]
            acx, acy, acz = v2[0] - v0[0], v2[1] - v0[1], v2[2] - v0[2]
            cx = aby * acz - abz * acy
            cy = abz * acx - abx * acz
            cz = abx * acy - aby * acx
            return 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz)

        def _emit_v(x: float, y: float, z: float) -> int:
            key = (int(round(x * 1000.0)), int(round(y * 1000.0)), int(round(z * 1000.0)))
            idx = v_cache.get(key)
            if idx is None:
                idx = len(out_verts)
                out_verts.append([key[0] / 1000.0, key[1] / 1000.0, key[2] / 1000.0])
                v_cache[key] = idx
            pillar_zs.setdefault((key[0], key[1]), set()).add(key[2])
            return idx

        def _emit_tri(i0: int, i1: int, i2: int) -> bool:
            if i0 == i1 or i1 == i2 or i2 == i0:
                return False
            if _tri_area_3d(out_verts[i0], out_verts[i1], out_verts[i2]) <= 1e-8:
                return False
            out_tris.append([i0, i1, i2])
            return True

        # Pass 1: Build terrain remainder polygons per hit triangle AND collect ALL canonical 2D split vertices
        terrain_rem_by_tri: Dict[int, List[Polygon]] = {}
        split_pts_2d: List[Tuple[float, float]] = []
        split_seen: set = set()

        def _reg_split(px: float, py: float) -> Tuple[float, float]:
            kx, ky = int(round(px * 1000.0)), int(round(py * 1000.0))
            sx, sy = kx / 1000.0, ky / 1000.0
            if (kx, ky) not in split_seen:
                split_seen.add((kx, ky))
                split_pts_2d.append((sx, sy))
            return (sx, sy)

        def _snap_poly_coords(pg: Polygon) -> List[Polygon]:
            """Snap coordinates to 1 mm grid, repair via buffer(0), THEN register split vertices."""
            def _qpt(x: float, y: float) -> Tuple[float, float]:
                return (int(round(x * 1000.0)) / 1000.0, int(round(y * 1000.0)) / 1000.0)

            ext = [_qpt(float(x), float(y)) for x, y in list(pg.exterior.coords)[:-1]]
            if len(ext) < 3:
                return []
            ext.append(ext[0])
            holes = []
            for h in pg.interiors:
                hc = [_qpt(float(x), float(y)) for x, y in list(h.coords)[:-1]]
                if len(hc) >= 3:
                    hc.append(hc[0])
                    holes.append(hc)
            sp = Polygon(ext, holes)
            if not sp.is_valid:
                sp = sp.buffer(0)
            valid_polys = _extract_polygons(sp)
            # Register ALL vertices strictly AFTER buffer(0) cleanup (GEO-9-01)
            for vp in valid_polys:
                for x, y in list(vp.exterior.coords)[:-1]:
                    _reg_split(float(x), float(y))
                for h in vp.interiors:
                    for x, y in list(h.coords)[:-1]:
                        _reg_split(float(x), float(y))
            return valid_polys

        for ti, cut_list in cut_by_tri.items():
            tpg = src_tri_polys[ti]
            cut_union = unary_union([cp for cp, _ in cut_list])
            rem = tpg.difference(cut_union)
            rems: List[Polygon] = []
            for pg in _extract_polygons(rem):
                rems.extend(_snap_poly_coords(pg))
            terrain_rem_by_tri[ti] = rems

        snapped_eff_items: List[Tuple[Polygon, float]] = []
        for pg, tz in eff_items:
            for mpg in _snap_poly_coords(pg):
                snapped_eff_items.append((mpg, tz))
        eff_items = snapped_eff_items

        # Register all source triangle corners that touch cut zone too
        for ti in cut_by_tri.keys():
            a, b, c = src_tri_data[ti]
            _reg_split(a[0], a[1])
            _reg_split(b[0], b[1])
            _reg_split(c[0], c[1])

        split_tree = STRtree([Point(p) for p in split_pts_2d]) if split_pts_2d else None

        def _subdivide_ring_ccw(coords: List[Tuple[float, float]], want_ccw: bool) -> List[Tuple[float, float]]:
            if len(coords) < 4:
                return coords
            ring = [(_reg_split(float(p[0]), float(p[1]))) for p in coords[:-1]]
            # Remove consecutive duplicates after snapping
            dedup: List[Tuple[float, float]] = []
            for p in ring:
                if not dedup or p != dedup[-1]:
                    dedup.append(p)
            if len(dedup) >= 2 and dedup[0] == dedup[-1]:
                dedup.pop()
            if len(dedup) < 3:
                return []

            signed_a = sum(
                dedup[k][0] * dedup[(k + 1) % len(dedup)][1] - dedup[(k + 1) % len(dedup)][0] * dedup[k][1]
                for k in range(len(dedup))
            )
            if (want_ccw and signed_a < 0.0) or ((not want_ccw) and signed_a > 0.0):
                dedup.reverse()

            out_r: List[Tuple[float, float]] = []
            n = len(dedup)
            for idx_e in range(n):
                p0 = dedup[idx_e]
                p1 = dedup[(idx_e + 1) % n]
                out_r.append(p0)
                if split_tree is None:
                    continue
                # Canonicalize edge direction before t_min filtering so shared neighbor edges match symmetrically (Round-2 M1)
                reversed_dir = p0 > p1
                a_p, b_p = (p1, p0) if reversed_dir else (p0, p1)
                x0, y0 = a_p
                x1, y1 = b_p
                dx, dy = x1 - x0, y1 - y0
                elen = math.hypot(dx, dy)
                if elen <= 1e-6:
                    continue
                seg = LineString([(x0, y0), (x1, y1)])
                # Metric endpoint margin (M4): prevents T-junctions on long terrain edges
                t_min = min(0.25, 1e-4 / elen)
                mids: List[Tuple[float, float, float, float]] = []
                for ci in split_tree.query(seg.buffer(1.5e-3)):
                    px, py = split_pts_2d[int(ci)]
                    if (px, py) == a_p or (px, py) == b_p:
                        continue
                    t_p = ((px - x0) * dx + (py - y0) * dy) / (elen * elen)
                    if t_min < t_p < 1.0 - t_min:
                        d_perp = seg.distance(Point(px, py))
                        if d_perp <= 5e-4:
                            mids.append((t_p, d_perp, px, py))
                mids.sort(key=lambda sp: sp[0])
                kept: List[Tuple[float, float, float, float]] = []
                for sp in mids:
                    if not kept or sp[0] - kept[-1][0] > t_min:
                        kept.append(sp)
                    elif sp[1] < kept[-1][1]:
                        kept[-1] = sp
                interior_pts = [(px, py) for _, _, px, py in kept]
                if reversed_dir:
                    interior_pts.reverse()
                for ip in interior_pts:
                    if ip != out_r[-1]:
                        out_r.append(ip)
            out_r.append(out_r[0])
            return out_r

        def _subdivide_polygon(pg: Polygon) -> List[Polygon]:
            ext = _subdivide_ring_ccw(list(pg.exterior.coords), want_ccw=True)
            if len(ext) < 4:
                return []
            holes = []
            for h in pg.interiors:
                hc = _subdivide_ring_ccw(list(h.coords), want_ccw=False)
                if len(hc) >= 4:
                    holes.append(hc)
            sp = Polygon(ext, holes)
            if not sp.is_valid:
                sp = sp.buffer(0)
            return _extract_polygons(sp)

        def _terrain_z_at(px: float, py: float, a: Tuple[float, float, float], b: Tuple[float, float, float], c: Tuple[float, float, float]) -> float:
            sk = (int(round(px * 1000.0)), int(round(py * 1000.0)))
            exact = src_v_z.get(sk)
            return exact if exact is not None else _bary_interp_z(px, py, a, b, c)

        # Pass 2: Emit conformal terrain mesh (both clipped hit triangles AND untouched neighbors touching splits)
        for ti, (a, b, c) in enumerate(src_tri_data):
            if ti in terrain_rem_by_tri:
                for pg in terrain_rem_by_tri[ti]:
                    for spg in _subdivide_polygon(pg):
                        for p0, p1, p2 in _triangulate_polygon_cdt(spg):
                            z0 = _terrain_z_at(p0[0], p0[1], a, b, c)
                            z1 = _terrain_z_at(p1[0], p1[1], a, b, c)
                            z2 = _terrain_z_at(p2[0], p2[1], a, b, c)
                            _emit_tri(_emit_v(p0[0], p0[1], z0), _emit_v(p1[0], p1[1], z1), _emit_v(p2[0], p2[1], z2))
            else:
                # Check if any split vertex lies on an edge of this untouched triangle to eliminate T-junctions
                tpg = Polygon([(a[0], a[1]), (b[0], b[1]), (c[0], c[1])])
                sub_list = _subdivide_polygon(tpg)
                if len(sub_list) == 1 and len(sub_list[0].exterior.coords) == 4:
                    # Emit at canonical snapped XY preserving exact source ridge/valley Z
                    sa = _reg_split(a[0], a[1])
                    sb = _reg_split(b[0], b[1])
                    sc = _reg_split(c[0], c[1])
                    _emit_tri(
                        _emit_v(sa[0], sa[1], _terrain_z_at(sa[0], sa[1], a, b, c)),
                        _emit_v(sb[0], sb[1], _terrain_z_at(sb[0], sb[1], a, b, c)),
                        _emit_v(sc[0], sc[1], _terrain_z_at(sc[0], sc[1], a, b, c)),
                    )
                else:
                    for spg in sub_list:
                        for p0, p1, p2 in _triangulate_polygon_cdt(spg):
                            z0 = _terrain_z_at(p0[0], p0[1], a, b, c)
                            z1 = _terrain_z_at(p1[0], p1[1], a, b, c)
                            z2 = _terrain_z_at(p2[0], p2[1], a, b, c)
                            _emit_tri(_emit_v(p0[0], p0[1], z0), _emit_v(p1[0], p1[1], z1), _emit_v(p2[0], p2[1], z2))

        # Pass 3: Subdivide ALL floor polygons onto the exact same canonical split vertices,
        # build exact quantized shared-edge floor map (M5), emit floor caps & vertical bench walls
        sub_eff_items: List[Tuple[Polygon, float]] = []
        for pg, target_z in eff_items:
            for spg in _subdivide_polygon(pg):
                sub_eff_items.append((spg, target_z))

        def _q2(px: float, py: float) -> Tuple[int, int]:
            return (int(round(px * 1000.0)), int(round(py * 1000.0)))

        edge_floors: Dict[Tuple[Tuple[int, int], Tuple[int, int]], List[Tuple[int, float]]] = {}
        sub_eff_rings: List[List[Tuple[int, List[Tuple[float, float]]]]] = []
        for f_idx, (pg, target_z) in enumerate(sub_eff_items):
            p_rings: List[Tuple[int, List[Tuple[float, float]]]] = []
            for r_idx, ring in enumerate([pg.exterior] + list(pg.interiors)):
                rc = list(ring.coords)
                if len(rc) < 2:
                    continue
                is_ext = r_idx == 0
                signed_a = sum(
                    float(rc[k][0]) * float(rc[k + 1][1]) - float(rc[k + 1][0]) * float(rc[k][1])
                    for k in range(len(rc) - 1)
                )
                if (is_ext and signed_a < 0.0) or ((not is_ext) and signed_a > 0.0):
                    rc = list(reversed(rc))
                rc_pts = [(float(p[0]), float(p[1])) for p in rc]
                p_rings.append((r_idx, rc_pts))
                for i in range(len(rc_pts) - 1):
                    k0, k1 = _q2(*rc_pts[i]), _q2(*rc_pts[i + 1])
                    if k0 == k1:
                        continue
                    ek = (k0, k1) if k0 < k1 else (k1, k0)
                    edge_floors.setdefault(ek, []).append((f_idx, target_z))
            sub_eff_rings.append(p_rings)

        # Pass 3A: Emit all floor caps first so pillar_zs captures every floor RL
        depressed_count = 0
        wall_panels: List[Tuple[Tuple[int, int], Tuple[int, int], float, float, float, float, int, int, int]] = []
        for f_idx, (pg, target_z) in enumerate(sub_eff_items):
            for p0, p1, p2 in _triangulate_polygon_cdt(pg):
                if _emit_tri(
                    _emit_v(p0[0], p0[1], target_z),
                    _emit_v(p1[0], p1[1], target_z),
                    _emit_v(p2[0], p2[1], target_z),
                ):
                    depressed_count += 1

            z_bot_mm = int(round(target_z * 1000.0))
            for _r_idx, rc_pts in sub_eff_rings[f_idx]:
                for i in range(len(rc_pts) - 1):
                    sx0, sy0 = rc_pts[i]
                    sx1, sy1 = rc_pts[i + 1]
                    k0, k1 = _q2(sx0, sy0), _q2(sx1, sy1)
                    if k0 == k1:
                        continue
                    ek = (k0, k1) if k0 < k1 else (k1, k0)
                    neighbors = [z_n for fi_n, z_n in edge_floors.get(ek, ()) if fi_n != f_idx]

                    opp_z_override: Optional[float] = None
                    adjacent_to_deeper = False
                    for other_z in neighbors:
                        if other_z <= target_z + 1e-4:
                            adjacent_to_deeper = True
                            break
                        opp_z_override = other_z if opp_z_override is None else min(opp_z_override, other_z)
                    if adjacent_to_deeper:
                        continue

                    if opp_z_override is not None:
                        top0 = opp_z_override
                        top1 = opp_z_override
                    else:
                        # Explicit None check (H1): never let valid datum-zero 0.0 RL become falsy!
                        qz0 = _query_src_z(sx0, sy0, target_z)
                        qz1 = _query_src_z(sx1, sy1, target_z)
                        top0 = max(target_z, qz0 if qz0 is not None else target_z)
                        top1 = max(target_z, qz1 if qz1 is not None else target_z)
                    h0 = top0 - target_z
                    h1 = top1 - target_z
                    if h0 <= 1e-4 and h1 <= 1e-4:
                        continue

                    top0_mm = int(round(top0 * 1000.0))
                    top1_mm = int(round(top1 * 1000.0))
                    pillar_zs.setdefault(k0, set()).update((z_bot_mm, top0_mm))
                    pillar_zs.setdefault(k1, set()).update((z_bot_mm, top1_mm))
                    wall_panels.append((k0, k1, sx0, sy0, sx1, sy1, z_bot_mm, top0_mm, top1_mm))

        # Pass 3B: Emit vertical wall panels via monotone two-pointer Z-chain zip (GEO-9-01)
        # Eliminates all vertical pillar T-junctions across staggered multi-RL adjacent blocks.
        for k0, k1, sx0, sy0, sx1, sy1, z_bot_mm, top0_mm, top1_mm in wall_panels:
            left_zs = sorted(z for z in pillar_zs.get(k0, ()) if z_bot_mm <= z <= top0_mm)
            right_zs = sorted(z for z in pillar_zs.get(k1, ()) if z_bot_mm <= z <= top1_mm)
            if not left_zs or left_zs[0] != z_bot_mm:
                left_zs.insert(0, z_bot_mm)
            if left_zs[-1] != top0_mm:
                left_zs.append(top0_mm)
            if not right_zs or right_zs[0] != z_bot_mm:
                right_zs.insert(0, z_bot_mm)
            if right_zs[-1] != top1_mm:
                right_zs.append(top1_mm)

            if len(left_zs) == 1 and len(right_zs) == 1:
                continue

            l_ids = [_emit_v(sx0, sy0, z / 1000.0) for z in left_zs]
            r_ids = [_emit_v(sx1, sy1, z / 1000.0) for z in right_zs]
            li = 0
            rj = 0
            nl = len(left_zs)
            nr = len(right_zs)
            span_l = max(1, top0_mm - z_bot_mm)
            span_r = max(1, top1_mm - z_bot_mm)
            while li < nl - 1 or rj < nr - 1:
                if li == nl - 1:
                    advance_left = False
                elif rj == nr - 1:
                    advance_left = True
                else:
                    tl_next = (left_zs[li + 1] - z_bot_mm) / span_l
                    tr_next = (right_zs[rj + 1] - z_bot_mm) / span_r
                    advance_left = tl_next <= tr_next
                if advance_left:
                    _emit_tri(l_ids[li + 1], r_ids[rj], l_ids[li])
                    li += 1
                else:
                    _emit_tri(l_ids[li], r_ids[rj + 1], r_ids[rj])
                    rj += 1

        manifold_audit = self._audit_mesh_manifold(out_verts, out_tris)
        min_rl = min((v[2] for v in out_verts), default=None)
        max_rl = max((v[2] for v in out_verts), default=None)
        return {
            "period_id": frame["period_id"],
            "period_name": frame["period_name"],
            "source_surface_id": source.surface_id,
            "source_surface_name": source.name,
            "vertices": out_verts,
            "triangles": out_tris,
            "vertex_count": len(out_verts),
            "triangle_count": len(out_tris),
            "depressed_vertex_count": depressed_count,
            "min_rl": round(min_rl, 3) if min_rl is not None and math.isfinite(min_rl) else None,
            "max_rl": round(max_rl, 3) if max_rl is not None and math.isfinite(max_rl) else None,
            "manifold_audit": manifold_audit,
        }

    @staticmethod
    def _audit_mesh_manifold(vertices: List[List[float]], triangles: List[List[int]]) -> Dict[str, Any]:
        """Audit EOP mesh for degenerate triangles, duplicate indices, non-manifold edges & T-junctions."""
        from shapely.strtree import STRtree

        deg = 0
        dup = 0
        edge_counts: Dict[Tuple[int, int], int] = {}
        edge_segs: List[Tuple[int, int, Tuple[float, float, float], Tuple[float, float, float]]] = []
        seen_edges: set = set()

        for t in triangles:
            i0, i1, i2 = t[0], t[1], t[2]
            if i0 == i1 or i1 == i2 or i2 == i0:
                dup += 1
                continue
            v0, v1, v2 = vertices[i0], vertices[i1], vertices[i2]
            abx, aby, abz = v1[0] - v0[0], v1[1] - v0[1], v1[2] - v0[2]
            acx, acy, acz = v2[0] - v0[0], v2[1] - v0[1], v2[2] - v0[2]
            cx = aby * acz - abz * acy
            cy = abz * acx - abx * acz
            cz = abx * acy - aby * acx
            if 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz) <= 1e-8:
                deg += 1
            for u, w in ((i0, i1), (i1, i2), (i2, i0)):
                ek = (u, w) if u < w else (w, u)
                edge_counts[ek] = edge_counts.get(ek, 0) + 1
                if ek not in seen_edges:
                    seen_edges.add(ek)
                    vu, vw = vertices[u], vertices[w]
                    edge_segs.append((u, w, (vu[0], vu[1], vu[2]), (vw[0], vw[1], vw[2])))

        non_manifold = sum(1 for c in edge_counts.values() if c > 2)
        boundary_edges = sum(1 for c in edge_counts.values() if c == 1)

        # Detect any vertex lying strictly on the 3D interior of an edge it doesn't belong to
        t_junctions = 0
        if vertices and edge_segs:
            from shapely.geometry import box as _sh_box
            seg_boxes = [
                _sh_box(min(a[0], b[0]) - 1e-3, min(a[1], b[1]) - 1e-3, max(a[0], b[0]) + 1e-3, max(a[1], b[1]) + 1e-3)
                for _, _, a, b in edge_segs
            ]
            tree = STRtree(seg_boxes)
            for vi, vp in enumerate(vertices):
                px, py, pz = vp[0], vp[1], vp[2]
                for ei in tree.query(Point(px, py)):
                    u, w, a, b = edge_segs[int(ei)]
                    if vi == u or vi == w:
                        continue
                    dx, dy, dz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
                    l2 = dx * dx + dy * dy + dz * dz
                    if l2 <= 1e-12:
                        continue
                    t_min = min(0.25, 1e-3 / math.sqrt(l2))
                    t_p = ((px - a[0]) * dx + (py - a[1]) * dy + (pz - a[2]) * dz) / l2
                    if t_min < t_p < 1.0 - t_min:
                        qx = a[0] + t_p * dx
                        qy = a[1] + t_p * dy
                        qz = a[2] + t_p * dz
                        dist = math.sqrt((px - qx) ** 2 + (py - qy) ** 2 + (pz - qz) ** 2)
                        if dist <= 1e-3:
                            t_junctions += 1
                            break

        return {
            "degenerate_triangles": deg,
            "duplicate_index_triangles": dup,
            "non_manifold_edges": non_manifold,
            "t_junction_count": t_junctions,
            "boundary_edges": boundary_edges,
            "is_conformal": (deg == 0 and dup == 0 and non_manifold == 0 and t_junctions == 0),
        }
