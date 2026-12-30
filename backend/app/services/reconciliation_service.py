"""
Operational Reconciliation & Auto-Depletion Service (Phase 7).

Provides:
- Field survey cut/fill auto-depletion against ActivityArea mining blocks
- Weighbridge / plant feed / lab assay CSV ingestion
- F1 (Model-to-Mine), F2 (Mine-to-Plant), F3 (Model-to-Plant) reconciliation math
- Audited stockpile survey volume/tonnage adjustments
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import io
import json
import math
from typing import Any, Dict, List, Optional
import uuid

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from ..domain.models_calendar import Period
from ..domain.models_core import AuditLog, Site
from ..domain.models_flow import FlowNetwork, FlowNode, StockpileConfig
from ..domain.models_reconciliation import ActualProductionRecord, ReconciliationSnapshot
from ..domain.models_resource import ActivityArea
from ..domain.models_scheduling import ScheduleVersion, Task
from .surface_service import get_surface_service
from .time_contract import (
    actual_utc_instant,
    elapsed_hours_between,
    parse_to_local_and_utc,
    period_utc_bounds,
    resolve_site_timezone,
    site_now_local_naive,
    to_site_local_naive,
    to_utc_aware,
)


def _polygon_area_2d(pts: List[List[float]]) -> float:
    if len(pts) < 3:
        return 0.0
    area = 0.0
    for i in range(len(pts)):
        x1, y1 = float(pts[i][0]), float(pts[i][1])
        x2, y2 = float(pts[(i + 1) % len(pts)][0]), float(pts[(i + 1) % len(pts)][1])
        area += x1 * y2 - x2 * y1
    return abs(area) * 0.5


def _area_centroid_footprint(area: ActivityArea) -> Dict[str, float]:
    geom = area.geometry or {}
    cx = cy = 0.0
    footprint = 10000.0
    top_z = float(area.elevation_rl) if area.elevation_rl is not None else 0.0

    if isinstance(geom, dict):
        if isinstance(geom.get("vertices"), list) and geom["vertices"]:
            verts = [v for v in geom["vertices"] if isinstance(v, (list, tuple)) and len(v) >= 2]
            if verts:
                cx = sum(float(v[0]) for v in verts) / len(verts)
                cy = sum(float(v[1]) for v in verts) / len(verts)
                pa = _polygon_area_2d(verts)
                if pa > 1.0:
                    footprint = pa
                if area.elevation_rl is None:
                    zs = [float(v[2]) for v in verts if len(v) > 2]
                    if zs:
                        top_z = sum(zs) / len(zs)
        elif isinstance(geom.get("position"), (list, tuple)) and len(geom["position"]) >= 2:
            pos = geom["position"]
            size = geom.get("size") or [100.0, 10.0, 100.0]
            # Three.js world coordinates use [X_east, Y_elev, Z_north] (Y-up!).
            cx = float(pos[0])
            cy = float(pos[2]) if len(pos) > 2 else float(pos[1])
            footprint = max(
                1.0,
                float(size[0] or 100.0) * float((size[2] if len(size) > 2 else size[1]) or 100.0),
            )
            if area.elevation_rl is None:
                top_z = float(pos[1]) if len(pos) > 2 else 0.0
    return {"cx": cx, "cy": cy, "footprint_m2": footprint, "top_z": top_z}


def _idw_elevation(points: List[List[float]], x: float, y: float) -> Optional[float]:
    if not points:
        return None
    num = 0.0
    den = 0.0
    for pt in points:
        if len(pt) < 3:
            continue
        dx = float(pt[0]) - x
        dy = float(pt[1]) - y
        d2 = dx * dx + dy * dy
        if d2 < 1e-6:
            return float(pt[2])
        w = 1.0 / d2
        num += w * float(pt[2])
        den += w
    return (num / den) if den > 0 else None


def is_comparable_mine_survey_record(rec: ActualProductionRecord) -> bool:
    """Shared basis helper (FIN-04, SIX-15): strictly exclude stockpile/rehandle & dual-tagged records."""
    src = (getattr(rec, "source_type", None) or "").strip().lower()
    if src != "survey":
        return False
    return getattr(rec, "node_id", None) is None


class ReconciliationService:
    def __init__(self, db: Session):
        self.db = db

    def survey_deplete(
        self,
        site_id: str,
        period_id: Optional[str] = None,
        surface_id: Optional[str] = None,
        survey_points: Optional[List[List[float]]] = None,
        density_t_m3: float = 1.45,
        record_date: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        if not self.db.query(Site).filter(Site.site_id == site_id).first():
            raise ValueError("Site not found")

        tin = None
        surf_service = None
        if surface_id:
            surf_service = get_surface_service(self.db)
            tin = surf_service.load_surface(surface_id)
            if not tin:
                raise ValueError("Survey surface not found")

        if tin is None and not survey_points:
            raise ValueError("Provide either surface_id or survey_points for survey depletion")

        areas = (
            self.db.query(ActivityArea)
            .filter(ActivityArea.site_id == site_id, ActivityArea.is_locked.is_(False))
            .all()
        )
        site_tz = resolve_site_timezone(self.db, site_id, period_id=period_id)
        if record_date is not None:
            rdate, rdate_utc = parse_to_local_and_utc(record_date, site_tz, strict_dst=False)
        elif period_id:
            per = self.db.query(Period).filter(Period.period_id == period_id).first()
            if per is not None and per.start_datetime is not None:
                rdate = to_site_local_naive(per.start_datetime, site_tz)
                p_su, _p_eu = period_utc_bounds(per, site_tz)
                rdate_utc = p_su
            else:
                rdate = site_now_local_naive(site_tz)
                rdate_utc = datetime.now(timezone.utc).replace(tzinfo=None)
        else:
            rdate = site_now_local_naive(site_tz)
            rdate_utc = datetime.now(timezone.utc).replace(tzinfo=None)
        total_depleted = 0.0
        blocks_updated: List[Dict[str, Any]] = []

        for area in areas:
            info = _area_centroid_footprint(area)
            if tin is not None and surf_service is not None:
                survey_z = surf_service.query_elevation(tin, info["cx"], info["cy"])
            else:
                survey_z = _idw_elevation(survey_points or [], info["cx"], info["cy"])
            if survey_z is None:
                continue

            cut_depth = max(0.0, info["top_z"] - float(survey_z))
            if cut_depth <= 0.01:
                continue

            raw_cut_tonnes = cut_depth * info["footprint_m2"] * float(density_t_m3)
            slices = list(area.slice_states) if isinstance(area.slice_states, list) else []
            depleted_from_slices = 0.0

            if slices:
                rem_to_cut = raw_cut_tonnes
                new_slices = []
                for sl in slices:
                    if not isinstance(sl, dict):
                        new_slices.append(sl)
                        continue
                    sl_copy = dict(sl)
                    qty = float(sl_copy.get("tonnes", sl_copy.get("quantity", 0.0)) or 0.0)
                    st = str(sl_copy.get("status", "")).lower()
                    if st not in {"mined", "complete", "completed"} and qty > 1e-6 and rem_to_cut > 1e-6:
                        take = min(qty, rem_to_cut)
                        new_qty = max(0.0, qty - take)
                        sl_copy["tonnes"] = round(new_qty, 3)
                        if "quantity" in sl_copy:
                            sl_copy["quantity"] = round(new_qty, 3)
                        if new_qty <= 1e-3:
                            sl_copy["status"] = "Mined"
                        depleted_from_slices += take
                        rem_to_cut -= take
                    new_slices.append(sl_copy)
                area.slice_states = new_slices
                flag_modified(area, "slice_states")
                logged_tonnes = depleted_from_slices if depleted_from_slices > 0 else raw_cut_tonnes
            else:
                logged_tonnes = raw_cut_tonnes

            if logged_tonnes <= 0.01:
                continue

            self.db.add(
                ActualProductionRecord(
                    record_id=str(uuid.uuid4()),
                    site_id=site_id,
                    period_id=period_id,
                    source_type="survey",
                    record_date=rdate,
                    record_timestamp_utc=rdate_utc,
                    area_id=area.area_id,
                    actual_tonnes=round(logged_tonnes, 2),
                    actual_quality_vector={},
                    notes=f"Auto-depleted from survey (cut {cut_depth:.2f}m @ {density_t_m3} t/m3)",
                )
            )
            total_depleted += logged_tonnes
            blocks_updated.append(
                {
                    "area_id": area.area_id,
                    "area_name": area.name,
                    "cut_depth_m": round(cut_depth, 2),
                    "depleted_tonnes": round(logged_tonnes, 2),
                    "survey_rl": round(float(survey_z), 2),
                }
            )

        self.db.commit()
        return {
            "site_id": site_id,
            "blocks_depleted": len(blocks_updated),
            "total_depleted_tonnes": round(total_depleted, 2),
            "blocks": blocks_updated,
        }

    def import_actuals_csv(self, site_id: str, csv_bytes: bytes) -> Dict[str, Any]:
        if not self.db.query(Site).filter(Site.site_id == site_id).first():
            raise ValueError("Site not found")

        text = csv_bytes.decode("utf-8-sig", errors="replace").strip()
        if not text:
            raise ValueError("Uploaded CSV file is empty")
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise ValueError("CSV missing header row")

        areas = {
            a.name.strip().lower(): a.area_id
            for a in self.db.query(ActivityArea).filter(ActivityArea.site_id == site_id).all()
        }
        net_ids = [
            n.network_id
            for n in self.db.query(FlowNetwork).filter(FlowNetwork.site_id == site_id).all()
        ]
        nodes = (
            {
                n.name.strip().lower(): n.node_id
                for n in self.db.query(FlowNode).filter(FlowNode.network_id.in_(net_ids)).all()
            }
            if net_ids
            else {}
        )

        by_source: Dict[str, float] = {}
        count = 0
        try:
            for row in reader:
                if None in row:
                    raise ValueError(
                        "MALFORMED_CSV_ROW: Row contains more columns than the CSV header."
                    )
                norm = {
                    str(k or "").strip().lower(): (str(v).strip() if v is not None else "")
                    for k, v in row.items()
                }
                tonnes_raw = norm.get("tonnes") or norm.get("actual_tonnes") or norm.get("qty") or ""
                if not tonnes_raw:
                    continue
                try:
                    tonnes = float(tonnes_raw)
                except ValueError as exc:
                    raise ValueError(
                        f"INVALID_TONNES: tonnage '{tonnes_raw}' must be a finite non-negative number."
                    ) from exc
                if not math.isfinite(tonnes) or tonnes < 0.0:
                    raise ValueError(
                        f"INVALID_TONNES: tonnage '{tonnes_raw}' must be a finite non-negative number."
                    )
                raw_src = (norm.get("source_type") or norm.get("source") or "").strip().lower()
                if not raw_src:
                    src = "weighbridge"
                elif raw_src in {"survey", "weighbridge", "plant_feed", "lab_assay"}:
                    src = raw_src
                else:
                    raise ValueError(
                        f"INVALID_SOURCE_TYPE: unrecognized source_type '{raw_src}'. "
                        "Expected one of survey, weighbridge, plant_feed, lab_assay."
                    )

                row_period_id = norm.get("period_id") or None
                p_chk = None
                if row_period_id:
                    p_chk = self.db.query(Period).filter(Period.period_id == row_period_id).first()
                    if p_chk is None:
                        raise ValueError(f"PERIOD_NOT_FOUND: period_id '{row_period_id}' not found")
                    from ..domain.models_calendar import Calendar as _Cal

                    c_chk = self.db.query(_Cal).filter(_Cal.calendar_id == p_chk.calendar_id).first()
                    if c_chk is None or c_chk.site_id != site_id:
                        raise ValueError(f"PERIOD_SITE_MISMATCH: period_id '{row_period_id}' does not belong to site '{site_id}'")

                row_tz = resolve_site_timezone(self.db, site_id, period_id=row_period_id)
                date_str = norm.get("record_date") or norm.get("date")
                if date_str:
                    try:
                        rdate, rdate_utc = parse_to_local_and_utc(date_str.replace("Z", "+00:00"), row_tz, strict_dst=True)
                    except ValueError as exc:
                        raise ValueError(
                            f"INVALID_RECORD_DATE: invalid record_date '{date_str}' in CSV row ({exc})"
                        ) from exc
                elif p_chk is not None and p_chk.start_datetime is not None:
                    rdate = to_site_local_naive(p_chk.start_datetime, row_tz)
                    rdate_utc, _ = period_utc_bounds(p_chk, row_tz)
                else:
                    raise ValueError(
                        "INVALID_RECORD_DATE: record_date is required when period_id is omitted."
                    )

                loc_name = (norm.get("area_or_node") or norm.get("area_name") or norm.get("node_name") or "").lower()
                explicit_area = norm.get("area_id") or None
                explicit_node = norm.get("node_id") or None
                if explicit_area and explicit_node:
                    raise ValueError(
                        f"DUAL_TAGGED_LOCATION: Row cannot specify both area_id='{explicit_area}' "
                        f"and node_id='{explicit_node}' (SIX-15)."
                    )
                if explicit_area or explicit_node:
                    if explicit_area and explicit_area not in set(areas.values()):
                        raise ValueError(f"AREA_SITE_MISMATCH: area_id '{explicit_area}' does not belong to site '{site_id}'")
                    if explicit_node and explicit_node not in set(nodes.values()):
                        raise ValueError(f"NODE_SITE_MISMATCH: node_id '{explicit_node}' does not belong to site '{site_id}'")
                    area_id = explicit_area
                    node_id = explicit_node
                elif src == "survey":
                    area_id = areas.get(loc_name)
                    node_id = None if area_id else nodes.get(loc_name)
                else:
                    node_id = nodes.get(loc_name)
                    area_id = None if node_id else areas.get(loc_name)

                # Wave 50: ingest ALL dynamic numeric quality columns (not just Ash/CV/Moisture/Sulphur)
                qvec: Dict[str, float] = {}
                _canonical_q_aliases = {
                    "ash": "Ash",
                    "cv": "CV",
                    "moisture": "Moisture",
                    "sulphur": "Sulphur",
                    "sulfur": "Sulphur",
                }
                _meta_cols = {
                    "tonnes", "actual_tonnes", "qty", "source_type", "source",
                    "period_id", "record_date", "date", "area_or_node", "area_name",
                    "node_name", "area_id", "node_id", "notes", "comment", "comments",
                    "material_type", "material_type_id", "site_id", "record_id",
                    "row", "row_number", "id", "batch", "batch_id", "truck_id",
                    "shift", "shift_no", "load_count", "loads",
                }
                orig_headers = {
                    str(k or "").strip().lower(): str(k or "").strip()
                    for k in row.keys()
                    if k is not None and str(k).strip()
                }
                for col_lower, raw_val in norm.items():
                    if not col_lower or col_lower in _meta_cols or raw_val == "":
                        continue
                    qk = _canonical_q_aliases.get(col_lower, orig_headers.get(col_lower, col_lower))
                    try:
                        qf = float(raw_val)
                    except ValueError:
                        # Non-numeric extra metadata columns are ignored cleanly; Inf/NaN are rejected below.
                        continue
                    if not math.isfinite(qf):
                        raise ValueError(
                            f"INVALID_ASSAY_VALUE: quality '{qk}' value '{raw_val}' must be finite."
                        )
                    qvec[qk] = qf

                self.db.add(
                    ActualProductionRecord(
                        record_id=str(uuid.uuid4()),
                        site_id=site_id,
                        period_id=norm.get("period_id") or None,
                        source_type=src,
                        record_date=rdate,
                        record_timestamp_utc=rdate_utc,
                        area_id=area_id,
                        node_id=node_id,
                        actual_tonnes=round(tonnes, 3),
                        actual_quality_vector=qvec,
                        notes=norm.get("notes") or None,
                    )
                )
                by_source[src] = round(by_source.get(src, 0.0) + tonnes, 2)
                count += 1

            if count == 0:
                raise ValueError("No valid actual production rows parsed from CSV")

            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        return {"site_id": site_id, "records_imported": count, "by_source": by_source}

    def compute_kpis(
        self,
        site_id: str,
        schedule_version_id: Optional[str] = None,
        save_snapshot: bool = False,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        sv = None
        if schedule_version_id:
            sv = (
                self.db.query(ScheduleVersion)
                .filter(
                    ScheduleVersion.version_id == schedule_version_id,
                    ScheduleVersion.site_id == site_id,
                )
                .first()
            )
            if sv is None:
                raise ValueError(
                    f"SCHEDULE_VERSION_NOT_FOUND: schedule_version_id '{schedule_version_id}' "
                    f"not found for site '{site_id}'"
                )
        if not sv:
            sv = (
                self.db.query(ScheduleVersion)
                .filter(ScheduleVersion.site_id == site_id)
                .order_by(ScheduleVersion.created_at.desc())
                .first()
            )

        planned_tonnes = 0.0
        planned_ash_num = 0.0
        planned_ash_den = 0.0
        planned_cv_num = 0.0
        planned_cv_den = 0.0
        planned_by_area: Dict[str, float] = {}
        horizon_start: Optional[datetime] = start_date
        horizon_end: Optional[datetime] = end_date
        warnings: List[str] = []

        site_tz = resolve_site_timezone(self.db, site_id)
        tasks: List[Task] = []
        period_map: Dict[str, Period] = {}
        if sv:
            tasks = self.db.query(Task).filter(Task.schedule_version_id == sv.version_id).all()
            period_ids = [t.period_id for t in tasks if t.period_id]
            if period_ids:
                periods = (
                    self.db.query(Period)
                    .filter(Period.period_id.in_(period_ids))
                    .all()
                )
                period_map = {p.period_id: p for p in periods}
                cal_ids_in_plan = sorted({p.calendar_id for p in periods if p.calendar_id})
                if len(cal_ids_in_plan) == 1:
                    site_tz = resolve_site_timezone(self.db, site_id, calendar_id=cal_ids_in_plan[0])
                elif len(cal_ids_in_plan) > 1:
                    warnings.append(
                        f"MIXED_CALENDAR_PLAN: Schedule references {len(cal_ids_in_plan)} calendars; "
                        f"using site default timezone '{site_tz}' for horizon comparison."
                    )

        def _local_naive(d: Optional[datetime]) -> Optional[datetime]:
            if d is None:
                return None
            return to_site_local_naive(d, site_tz)

        # SIX-13: Strictly reject reversed or zero-length reconciliation windows!
        if start_date is not None and end_date is not None:
            sd_chk = _local_naive(start_date)
            ed_chk = _local_naive(end_date)
            if sd_chk is not None and ed_chk is not None and sd_chk >= ed_chk:
                raise ValueError(
                    f"INVALID_HORIZON: start_date ({sd_chk.isoformat()}) must be strictly before "
                    f"end_date ({ed_chk.isoformat()})."
                )

        if sv:
            if period_map:
                starts = [p.start_datetime for p in period_map.values() if p.start_datetime is not None]
                ends = [p.end_datetime for p in period_map.values() if p.end_datetime is not None]
                if horizon_start is None and starts:
                    horizon_start = min(starts)
                if horizon_end is None and ends:
                    horizon_end = max(ends)

            hs_plan = _local_naive(horizon_start)
            he_plan = _local_naive(horizon_end)
            prorated_tasks = 0
            for t in tasks:
                qty = float(t.planned_quantity or 0.0)
                if qty <= 0.0:
                    continue
                p_obj = period_map.get(t.period_id) if t.period_id else None
                t_s = _local_naive(p_obj.start_datetime if p_obj else t.start_datetime)
                t_e = _local_naive(p_obj.end_datetime if p_obj else t.end_datetime)
                frac = 1.0
                if (hs_plan is not None or he_plan is not None) and t_s is not None and t_e is not None and t_e > t_s:
                    ov_s = max(t_s, hs_plan) if hs_plan is not None else t_s
                    ov_e = min(t_e, he_plan) if he_plan is not None else t_e
                    if ov_e <= ov_s:
                        continue
                    total_h = elapsed_hours_between(t_s, t_e, site_tz)
                    ov_h = elapsed_hours_between(ov_s, ov_e, site_tz)
                    if total_h <= 0.0:
                        continue
                    frac = max(0.0, min(1.0, ov_h / total_h))
                    if 0.0 < frac < 1.0 - 1e-6:
                        prorated_tasks += 1
                elif (hs_plan is not None or he_plan is not None) and t_s is not None:
                    if hs_plan is not None and t_s < hs_plan:
                        continue
                    if he_plan is not None and t_s >= he_plan:
                        continue
                eff_qty = qty * frac
                planned_tonnes += eff_qty
                if t.activity_area_id:
                    planned_by_area[t.activity_area_id] = planned_by_area.get(t.activity_area_id, 0.0) + eff_qty
                qv = t.expected_quality_vector or {}
                if isinstance(qv, dict):
                    if qv.get("Ash") is not None:
                        planned_ash_num += eff_qty * float(qv["Ash"])
                        planned_ash_den += eff_qty
                    if qv.get("CV") is not None:
                        planned_cv_num += eff_qty * float(qv["CV"])
                        planned_cv_den += eff_qty
            if prorated_tasks > 0:
                warnings.append(
                    f"PARTIAL_PLAN_PERIOD_PRORATED: {prorated_tasks} task(s) straddled the evaluation "
                    "horizon boundary and were prorated proportionally by elapsed overlap."
                )

        all_records = (
            self.db.query(ActualProductionRecord)
            .filter(ActualProductionRecord.site_id == site_id)
            .order_by(ActualProductionRecord.record_date.desc())
            .all()
        )

        def _to_utc_naive(d: Optional[datetime]) -> Optional[datetime]:
            if d is None:
                return None
            return to_utc_aware(d, site_tz, strict_dst=False).replace(tzinfo=None)

        hs = _to_utc_naive(horizon_start)
        he = _to_utc_naive(horizon_end)
        records: List[ActualProductionRecord] = []
        excluded_out_of_horizon_records = 0
        excluded_out_of_horizon_tonnes = 0.0
        for r in all_records:
            rd_utc = actual_utc_instant(r, site_tz)
            in_window = True
            if hs is not None and rd_utc is not None and rd_utc < hs:
                in_window = False
            if he is not None and rd_utc is not None and rd_utc >= he:
                in_window = False
            if in_window:
                records.append(r)
            else:
                excluded_out_of_horizon_records += 1
                excluded_out_of_horizon_tonnes += float(r.actual_tonnes or 0.0)

        if excluded_out_of_horizon_records > 0:
            warnings.append(
                f"EXCLUDED_OUT_OF_HORIZON_ACTUALS: {excluded_out_of_horizon_records} record(s) "
                f"({excluded_out_of_horizon_tonnes:,.1f} t) fall outside the evaluated schedule horizon "
                f"and were excluded from F1/F2/F3 and quality reconciliation."
            )

        survey_records = [r for r in records if is_comparable_mine_survey_record(r)]
        weigh_records = [r for r in records if (r.source_type or "").strip().lower() == "weighbridge"]
        plant_records = [r for r in records if (r.source_type or "").strip().lower() == "plant_feed"]

        survey_t = sum(float(r.actual_tonnes or 0.0) for r in survey_records)
        weigh_t = sum(float(r.actual_tonnes or 0.0) for r in weigh_records)
        plant_t = sum(float(r.actual_tonnes or 0.0) for r in plant_records)

        # SIX-14: Compute per-source date coverage & flag stale/partial survey vintages!
        def _cov_span(recs: List[ActualProductionRecord]) -> Optional[List[str]]:
            ds = sorted(d for r in recs if (d := actual_utc_instant(r, site_tz)) is not None)
            if not ds:
                return None
            return [ds[0].isoformat(), ds[-1].isoformat()]

        source_coverage_dates = {
            "survey": _cov_span(survey_records),
            "weighbridge": _cov_span(weigh_records),
            "plant_feed": _cov_span(plant_records),
        }

        # H-09: Use ONE comparable source for mine actual tonnage, quality, and spatial comparison.
        # FIN-7-06: Decouple lag vs span warnings and compare like-for-like sources (never negative lag).
        def _check_source_coverage(
            src_label: str,
            src_recs: List[ActualProductionRecord],
            ref_label: str,
            ref_recs: List[ActualProductionRecord],
        ) -> None:
            s_ds = sorted(d for r in src_recs if (d := actual_utc_instant(r, site_tz)) is not None)
            r_ds = sorted(d for r in ref_recs if (d := actual_utc_instant(r, site_tz)) is not None)
            if not s_ds or not r_ds:
                return
            lag_days = (r_ds[-1] - s_ds[-1]).total_seconds() / 86400.0
            if lag_days > 14.0:
                warnings.append(
                    f"STALE_{src_label.upper()}_COVERAGE: Latest {src_label} ({s_ds[-1].date().isoformat()}) lags "
                    f"{ref_label} ({r_ds[-1].date().isoformat()}) by {lag_days:.1f} day(s)."
                )
            s_span = max(0.0, (s_ds[-1] - s_ds[0]).total_seconds())
            r_span = max(0.0, (r_ds[-1] - r_ds[0]).total_seconds())
            if r_span > 86400.0 and s_span < 0.5 * r_span:
                cov_pct = (s_span / r_span) * 100.0
                warnings.append(
                    f"PARTIAL_{src_label.upper()}_SPAN: {src_label} date span covers only {cov_pct:.1f}% "
                    f"of the {ref_label} reporting span ({s_ds[0].date().isoformat()} to {s_ds[-1].date().isoformat()})."
                )

        if weigh_t > 0 and plant_t > 0:
            _check_source_coverage("weighbridge", weigh_records, "plant_feed", plant_records)
        if survey_t > 0:
            mine_source = "survey"
            mine_source_records = survey_records
            mine_actual_t = survey_t
            _check_source_coverage("survey", survey_records, "weighbridge/plant_feed", weigh_records + plant_records)
        else:
            mine_source = "weighbridge" if weigh_t > 0 else "none"
            mine_source_records = weigh_records
            mine_actual_t = weigh_t

        # H-09: NEVER silently substitute weighbridge data for missing plant_feed!
        plant_actual_t = plant_t
        if mine_actual_t > 0 and plant_actual_t <= 0:
            warnings.append(
                "MISSING_PLANT_FEED_ACTUALS: No plant_feed actual records found in horizon; "
                "F2 (Mine-to-Plant) and F3 (Model-to-Plant) cannot be calculated."
            )

        f1 = round(mine_actual_t / planned_tonnes, 4) if planned_tonnes > 0 and mine_actual_t > 0 else None
        f2 = round(plant_actual_t / mine_actual_t, 4) if mine_actual_t > 0 and plant_actual_t > 0 else None
        f3 = round(f1 * f2, 4) if (f1 is not None and f2 is not None) else None

        actual_ash_num = actual_ash_den = actual_cv_num = actual_cv_den = 0.0
        actual_by_area: Dict[str, float] = {}
        for r in mine_source_records:
            qty = float(r.actual_tonnes or 0.0)
            if r.area_id:
                actual_by_area[r.area_id] = actual_by_area.get(r.area_id, 0.0) + qty
            qv = r.actual_quality_vector or {}
            if isinstance(qv, dict):
                if qv.get("Ash") is not None and qty > 0:
                    actual_ash_num += qty * float(qv["Ash"])
                    actual_ash_den += qty
                if qv.get("CV") is not None and qty > 0:
                    actual_cv_num += qty * float(qv["CV"])
                    actual_cv_den += qty

        # Spatial compliance (% of compared blocks within +/-15% of plan); NEVER fabricate 100% when compared==0!
        compared = 0
        compliant = 0
        for aid, act_q in actual_by_area.items():
            plan_q = planned_by_area.get(aid)
            if plan_q and plan_q > 0:
                compared += 1
                if abs(act_q - plan_q) / plan_q <= 0.15:
                    compliant += 1
        spatial_comp = round((compliant / compared) * 100.0, 1) if compared > 0 else None

        p_ash = round(planned_ash_num / planned_ash_den, 2) if planned_ash_den > 0 else None
        a_ash = round(actual_ash_num / actual_ash_den, 2) if actual_ash_den > 0 else None
        p_cv = round(planned_cv_num / planned_cv_den, 2) if planned_cv_den > 0 else None
        a_cv = round(actual_cv_num / actual_cv_den, 2) if actual_cv_den > 0 else None

        if save_snapshot:
            self.db.add(
                ReconciliationSnapshot(
                    snapshot_id=str(uuid.uuid4()),
                    site_id=site_id,
                    schedule_version_id=sv.version_id if sv else None,
                    planned_tonnes=round(planned_tonnes, 2),
                    surveyed_tonnes=round(mine_actual_t, 2),
                    plant_tonnes=round(plant_actual_t, 2),
                    f1_model_to_mine=f1,
                    f2_mine_to_plant=f2,
                    f3_model_to_plant=f3,
                    spatial_compliance_pct=spatial_comp,
                    summary={
                        "planned_ash": p_ash,
                        "actual_ash": a_ash,
                        "planned_cv": p_cv,
                        "actual_cv": a_cv,
                        "mine_actual_source": mine_source,
                        "areas_compared": compared,
                        "excluded_out_of_horizon_records": excluded_out_of_horizon_records,
                    },
                )
            )
            self.db.commit()

        return {
            "site_id": site_id,
            "schedule_version_id": sv.version_id if sv else None,
            "schedule_version_name": sv.name if sv else None,
            "horizon_start": hs.isoformat() if hs else None,
            "horizon_end": he.isoformat() if he else None,
            "mine_actual_source": mine_source,
            "planned_tonnes": round(planned_tonnes, 2),
            "survey_tonnes": round(survey_t, 2),
            "weighbridge_tonnes": round(weigh_t, 2),
            "plant_feed_tonnes": round(plant_t, 2),
            "mine_actual_tonnes": round(mine_actual_t, 2),
            "f1_model_to_mine": f1,
            "f2_mine_to_plant": f2,
            "f3_model_to_plant": f3,
            "spatial_compliance_pct": spatial_comp,
            "areas_compared": compared,
            "excluded_out_of_horizon_records": excluded_out_of_horizon_records,
            "excluded_out_of_horizon_tonnes": round(excluded_out_of_horizon_tonnes, 2),
            "source_coverage_dates": source_coverage_dates,
            "warnings": warnings,
            "quality_comparison": {
                "source": mine_source,
                "planned_ash_pct": p_ash,
                "actual_ash_pct": a_ash,
                "ash_variance_pct": round(a_ash - p_ash, 2) if (a_ash is not None and p_ash is not None) else None,
                "planned_cv_mj_kg": p_cv,
                "actual_cv_mj_kg": a_cv,
                "cv_variance_mj_kg": round(a_cv - p_cv, 2) if (a_cv is not None and p_cv is not None) else None,
            },
            "recent_records": [
                {
                    "record_id": r.record_id,
                    "source_type": r.source_type,
                    "record_date": r.record_date.isoformat() if r.record_date else None,
                    "area_id": r.area_id,
                    "node_id": r.node_id,
                    "actual_tonnes": r.actual_tonnes,
                    "actual_quality_vector": r.actual_quality_vector or {},
                    "notes": r.notes,
                }
                for r in records[:25]
            ],
        }

    def adjust_stockpile(
        self,
        node_id: str,
        surveyed_tonnes: float,
        reason: str,
        adjusted_by: str = "engineer",
    ) -> Dict[str, Any]:
        node = self.db.query(FlowNode).filter(FlowNode.node_id == node_id).first()
        if not node:
            raise ValueError("Stockpile FlowNode not found")
        net = self.db.query(FlowNetwork).filter(FlowNetwork.network_id == node.network_id).first()
        site_id = net.site_id if net else None

        sc = self.db.query(StockpileConfig).filter(StockpileConfig.node_id == node_id).first()
        prev_tonnes = float(sc.current_inventory_tonnes or 0.0) if sc else 0.0
        if not sc:
            sc = StockpileConfig(node_id=node_id, current_inventory_tonnes=float(surveyed_tonnes))
            self.db.add(sc)
        else:
            sc.current_inventory_tonnes = float(surveyed_tonnes)

        delta = round(float(surveyed_tonnes) - prev_tonnes, 2)
        if site_id:
            self.db.add(
                ActualProductionRecord(
                    record_id=str(uuid.uuid4()),
                    site_id=site_id,
                    source_type="survey",
                    record_date=site_now_local_naive(resolve_site_timezone(self.db, site_id)),
                    node_id=node_id,
                    actual_tonnes=round(float(surveyed_tonnes), 2),
                    notes=f"Stockpile survey adjustment ({delta:+.1f} t): {reason}",
                )
            )
        self.db.add(
            AuditLog(
                log_id=str(uuid.uuid4()),
                action="STOCKPILE_SURVEY_ADJUST",
                resource_type="FlowNode",
                resource_id=node_id,
                site_id=site_id,
                username=adjusted_by,
                details=json.dumps(
                    {
                        "node_name": node.name,
                        "previous_tonnes": prev_tonnes,
                        "surveyed_tonnes": float(surveyed_tonnes),
                        "delta_tonnes": delta,
                        "reason": reason,
                    }
                ),
            )
        )
        self.db.commit()
        return {
            "node_id": node_id,
            "node_name": node.name,
            "previous_tonnes": prev_tonnes,
            "adjusted_tonnes": float(surveyed_tonnes),
            "delta_tonnes": delta,
            "reason": reason,
        }
