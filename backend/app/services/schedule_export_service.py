"""Multi-Format Stakeholder Schedule Export Suite (Wave 30 / v2.41.0).

Reuses ``Playback4DService`` so every exported format shares identical
canonicalized ActivityArea polygons, 5-state excavation classifications,
coal/waste/strip-ratio KPIs, quality vectors, and stockpile balances with
the 3D viewport.

Supported formats:
  - ``html_deck``: Offline interactive HTML presentation deck w/ live 2D SVG pit scrubber
  - ``pdf``: Branded multi-page Board-Pack PDF (WeasyPrint + pure-Python PDF 1.4 fallback)
  - ``xlsx``: 7-sheet native-chart Excel workbook (openpyxl)
  - ``dxf``: 3D CAD R2010+ DXF layered by period & material (ezdxf)
  - ``geojson``: RFC 7946 FeatureCollection w/ schedule, bench & quality properties
  - ``msp_xml``: Microsoft Project MSPDI XML w/ summary periods, tasks & resources
  - ``csv_zip``: Formula-sanitized ZIP bundle (tasks, periods, benches, flows, inventory, decisions, manifest)
"""

from __future__ import annotations

import csv
import datetime
import html as _html
import io
import json
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from ..domain.models_core import Site
from ..domain.models_flow import FlowNetwork, FlowNode
from ..domain.models_resource import Resource
from ..domain.models_schedule_results import DecisionExplanation, FlowResult
from ..domain.models_scheduling import ScheduleVersion, Task
from ..domain.models_shift_scheduling import EquipmentUnit, ShiftAssignment
from ..domain.models_wash_table import WashPlantOperatingPoint
from .csv_safety import sanitize_csv_cell
from .material_classification import parse_strict_bool
from .playback_4d_service import Playback4DService
from .report_branding import REPORT_BRAND_CSS, render_brand_footer, render_brand_header

SUPPORTED_FORMATS: List[Dict[str, Any]] = [
    {
        "format": "html_deck",
        "label": "Interactive HTML Stakeholder Deck",
        "ext": "html",
        "mime": "text/html",
        "audience": "executive",
        "offline": True,
    },
    {
        "format": "pdf",
        "label": "Board-Pack PDF Report",
        "ext": "pdf",
        "mime": "application/pdf",
        "audience": "executive",
        "offline": True,
    },
    {
        "format": "xlsx",
        "label": "7-Sheet Excel Workbook (.xlsx)",
        "ext": "xlsx",
        "mime": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "audience": "operations",
        "offline": True,
    },
    {
        "format": "dxf",
        "label": "3D CAD Layers (.dxf)",
        "ext": "dxf",
        "mime": "application/dxf",
        "audience": "technical",
        "offline": True,
    },
    {
        "format": "geojson",
        "label": "GIS Polygons (.geojson)",
        "ext": "geojson",
        "mime": "application/geo+json",
        "audience": "technical",
        "offline": True,
    },
    {
        "format": "msp_xml",
        "label": "MS Project Schedule (.xml)",
        "ext": "xml",
        "mime": "application/xml",
        "audience": "operations",
        "offline": True,
    },
    {
        "format": "csv_zip",
        "label": "Complete CSV Bundle (.zip)",
        "ext": "zip",
        "mime": "application/zip",
        "audience": "technical",
        "offline": True,
    },
]


def _safe_filename(raw: str, ext: str) -> str:
    base = os.path.basename(str(raw or "schedule").replace("\\", "/")).strip()
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._-") or "schedule"
    return f"{slug[:64]}.{ext}"


def _esc(val: Any) -> str:
    return _html.escape("" if val is None else str(val), quote=True)


def _safe_weasyprint_url_fetcher(url: str, *args, **kwargs):
    raise ValueError(f"Blocked external or local URL fetch during PDF export: {url}")


def _pdf_escape_text(text: str) -> str:
    cleaned = "".join(ch if 32 <= ord(ch) <= 126 else " " for ch in str(text or ""))
    return cleaned.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _build_minimal_pdf(lines: List[str], title: str) -> bytes:
    """Pure-Python valid PDF 1.4 fallback when WeasyPrint native libs (Pango/Cairo) are absent."""
    page_size = 46
    chunks = [lines[i : i + page_size] for i in range(0, max(1, len(lines)), page_size)]
    objects: List[bytes] = []

    # 1: Catalog, 2: Pages (placeholder), 3: Font Helvetica, 4: Font Helvetica-Bold
    objects.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    objects.append(b"")  # placeholder for Pages
    objects.append(b"3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n")
    objects.append(b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>\nendobj\n")

    page_ids: List[int] = []
    for p_idx, chunk in enumerate(chunks):
        content_parts = [
            "0.059 0.090 0.165 rg 0 770 612 22 re f",
            "0.851 0.467 0.024 rg 0 767 612 3 re f",
            "1 1 1 rg BT /F2 11 Tf 36 777 Td (" + _pdf_escape_text(f"MineOpt Pro — {title} (Page {p_idx + 1}/{len(chunks)})") + ") Tj ET",
            "0.12 0.16 0.23 rg",
        ]
        y = 740
        for ln in chunk:
            font = "/F2 10 Tf" if ln.startswith("## ") else "/F1 8.5 Tf"
            txt = ln[3:] if ln.startswith("## ") else ln
            content_parts.append(f"BT {font} 36 {y} Td ({_pdf_escape_text(txt[:108])}) Tj ET")
            y -= 14.5
        stream_data = "\n".join(content_parts).encode("latin-1", errors="replace")
        content_id = len(objects) + 1
        objects.append(
            f"{content_id} 0 obj\n<< /Length {len(stream_data)} >>\nstream\n".encode("ascii")
            + stream_data
            + b"\nendstream\nendobj\n"
        )
        page_id = len(objects) + 1
        page_ids.append(page_id)
        objects.append(
            f"{page_id} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {content_id} 0 R >>\nendobj\n".encode("ascii")
        )

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[1] = f"2 0 obj\n<< /Type /Pages /Kids [ {kids} ] /Count {len(page_ids)} >>\nendobj\n".encode("ascii")

    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for obj in objects:
        offsets.append(buf.tell())
        buf.write(obj)
    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    buf.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.write(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return buf.getvalue()


def weasyprint_available() -> bool:
    try:
        from weasyprint import HTML  # noqa: F401
        return True
    except Exception:
        return False


def _ensure_ccw(pts: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    """Deduplicate consecutive identical points and enforce counter-clockwise 2D winding."""
    dedup: List[Tuple[float, float]] = []
    for p in pts:
        if not dedup or (abs(p[0] - dedup[-1][0]) > 1e-9 or abs(p[1] - dedup[-1][1]) > 1e-9):
            dedup.append(p)
    if len(dedup) > 2 and abs(dedup[0][0] - dedup[-1][0]) <= 1e-9 and abs(dedup[0][1] - dedup[-1][1]) <= 1e-9:
        dedup.pop()
    if len(dedup) < 3:
        return []
    area2 = sum(
        dedup[i][0] * dedup[(i + 1) % len(dedup)][1]
        - dedup[(i + 1) % len(dedup)][0] * dedup[i][1]
        for i in range(len(dedup))
    )
    if abs(area2) <= 1e-12:
        return []
    return dedup if area2 > 0.0 else list(reversed(dedup))


def _svg_pit_map_html(areas: List[Dict[str, Any]], area_states: Dict[str, Dict[str, Any]], width: int = 560, height: int = 240) -> str:
    """Render a static 2D SVG pit progression snapshot for PDF/HTML embedding."""
    all_pts: List[Tuple[float, float]] = []
    for a in areas:
        for p in a.get("polygon") or []:
            all_pts.append((float(p[0]), float(p[1])))
    if not all_pts:
        return f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}"><rect width="100%" height="100%" fill="#0f172a" rx="6"/><text x="{width/2}" y="{height/2}" fill="#94a3b8" text-anchor="middle" font-size="12">No spatial polygon areas</text></svg>'
    mnx = min(p[0] for p in all_pts)
    mxx = max(p[0] for p in all_pts)
    mny = min(p[1] for p in all_pts)
    mxy = max(p[1] for p in all_pts)
    pad = 16
    span_x = max(1.0, mxx - mnx)
    span_y = max(1.0, mxy - mny)
    scale = min((width - 2 * pad) / span_x, (height - 2 * pad) / span_y)
    ox = (width - span_x * scale) * 0.5
    oy = (height - span_y * scale) * 0.5

    color_map = {
        "active_coal": ("#f59e0b", "#fef3c7", 0.95),
        "active_waste": ("#06b6d4", "#cffafe", 0.92),
        "partial": ("#fb923c", "#fca5a5", 0.85),
        "mined": ("#1e293b", "#64748b", 0.45),
        "future": ("#334155", "#475569", 0.35),
    }
    polys = []
    # Sort ascending by top_rl so lower benches draw first and upper benches render cleanly on top
    ordered_areas = sorted(areas, key=lambda a: (float(a.get("top_rl") or 0.0), str(a.get("area_id") or "")))
    for a in ordered_areas:
        pts = a.get("polygon") or []
        if len(pts) < 3:
            continue
        st = (area_states.get(a["area_id"]) or {}).get("state", "future")
        fill, stroke, op = color_map.get(st, color_map["future"])
        coord_str = " ".join(f"{ox + (p[0] - mnx) * scale:.1f},{height - (oy + (p[1] - mny) * scale):.1f}" for p in pts)
        polys.append(f'<polygon points="{coord_str}" fill="{fill}" fill-opacity="{op}" stroke="{stroke}" stroke-width="0.9"/>')
    return (
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f'style="background:#0f172a;border-radius:6px;display:block;width:100%;height:auto;">'
        + "".join(polys)
        + "</svg>"
    )


def _svg_tonnage_bar_chart(frames: List[Dict[str, Any]], width: int = 640, height: int = 190) -> str:
    if not frames:
        return ""
    max_t = max(1.0, max(float(f["kpis"]["period_total_t"]) for f in frames))
    pad_l, pad_b, pad_t, pad_r = 44, 28, 12, 12
    cw = width - pad_l - pad_r
    ch = height - pad_t - pad_b
    n = len(frames)
    bw = max(4.0, (cw / max(1, n)) * 0.72)
    step = cw / max(1, n)
    bars = []
    for i, f in enumerate(frames):
        pc = float(f["kpis"]["period_coal_t"])
        pw = float(f["kpis"]["period_waste_t"])
        hc = (pc / max_t) * ch
        hw = (pw / max_t) * ch
        x = pad_l + i * step + (step - bw) * 0.5
        yc = pad_t + ch - hc
        yw = yc - hw
        bars.append(f'<rect x="{x:.1f}" y="{yc:.1f}" width="{bw:.1f}" height="{hc:.1f}" fill="#f59e0b"/>')
        bars.append(f'<rect x="{x:.1f}" y="{yw:.1f}" width="{bw:.1f}" height="{hw:.1f}" fill="#06b6d4"/>')
        if n <= 16 or i % max(1, n // 12) == 0:
            lbl = _esc(f["period_name"][:7])
            bars.append(f'<text x="{x + bw/2:.1f}" y="{height - 10}" font-size="8" fill="#64748b" text-anchor="middle">{lbl}</text>')
    return (
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" style="width:100%;height:auto;">'
        f'<line x1="{pad_l}" y1="{pad_t+ch}" x2="{width-pad_r}" y2="{pad_t+ch}" stroke="#cbd5e1"/>'
        f'<text x="{pad_l-4}" y="{pad_t+8}" font-size="8" fill="#64748b" text-anchor="end">{max_t/1000:.0f}kt</text>'
        f'<text x="{pad_l-4}" y="{pad_t+ch}" font-size="8" fill="#64748b" text-anchor="end">0</text>'
        + "".join(bars)
        + "</svg>"
    )


class ScheduleExportService:
    """Builds multi-format stakeholder & engineering exports for a ScheduleVersion."""

    def __init__(self, db: Session):
        self.db = db

    def _collect_bundle(
        self,
        version_id: str,
        period_ids: Optional[List[str]] = None,
        include_chpp: bool = True,
        include_shifts: bool = True,
    ) -> Dict[str, Any]:
        sv = self.db.query(ScheduleVersion).filter(ScheduleVersion.version_id == version_id).first()
        if not sv:
            raise ValueError(f"Schedule version '{version_id}' not found")
        site = self.db.query(Site).filter(Site.site_id == sv.site_id).first()
        pb = Playback4DService(self.db).build_playback_4d(version_id)

        if period_ids is not None and not period_ids:
            raise ValueError("period_ids cannot be blank; omit period_ids to export the active schedule horizon.")
        all_pb_pids = [p["period_id"] for p in pb["periods"]]
        if period_ids:
            req_pset = set(period_ids)
            valid_pset = set(all_pb_pids)
            unknown_pids = sorted(req_pset - valid_pset)
            if unknown_pids:
                raise ValueError(
                    f"Period ID(s) not found in schedule version '{version_id}': {', '.join(unknown_pids)}"
                )
            active_pids = [pid for pid in all_pb_pids if pid in req_pset]
            active_pset = set(active_pids)
            pb["periods"] = [p for p in pb["periods"] if p["period_id"] in active_pset]
            pb["period_frames"] = [f for f in pb["period_frames"] if f["period_id"] in active_pset]
        else:
            active_pids = list(all_pb_pids)
            active_pset = set(active_pids)

        # EXP-8-02: Always filter bundle records by active_pids (horizon/playback period set),
        # preventing out-of-horizon tasks/flows/decisions/wp_ops/areas from leaking into exports.
        if active_pids:
            tasks = (
                self.db.query(Task)
                .filter(Task.schedule_version_id == version_id, Task.period_id.in_(active_pids))
                .all()
            )
            flows = (
                self.db.query(FlowResult)
                .filter(FlowResult.schedule_version_id == version_id, FlowResult.period_id.in_(active_pids))
                .all()
            )
            decs = (
                self.db.query(DecisionExplanation)
                .filter(DecisionExplanation.schedule_version_id == version_id, DecisionExplanation.period_id.in_(active_pids))
                .all()
            )
        else:
            tasks = []
            flows = []
            decs = []

        # EXP-8-02 / EXP-9-01: Recompute period-subset rollup KPIs while PRESERVING canonical
        # Playback4DService per-area cumulative progress (cum_mined_tonnes, mined_fraction, prev_top_rl, current_top_rl, state).
        subset_total_t = sum(float(f["kpis"]["period_total_t"]) for f in pb["period_frames"])
        cum_coal = cum_waste = cum_total = 0.0
        for f in pb["period_frames"]:
            cum_coal += float(f["kpis"]["period_coal_t"])
            cum_waste += float(f["kpis"]["period_waste_t"])
            cum_total += float(f["kpis"]["period_total_t"])
            f["kpis"]["cum_coal_t"] = round(cum_coal, 2)
            f["kpis"]["cum_waste_t"] = round(cum_waste, 2)
            f["kpis"]["cum_total_t"] = round(cum_total, 2)
            f["kpis"]["cum_strip_ratio"] = round(cum_waste / cum_coal, 3) if cum_coal > 0.0 else None
            f["kpis"]["pct_complete"] = round((cum_total / subset_total_t) * 100.0, 2) if subset_total_t > 0.0 else 0.0
            active_cnt = partial_cnt = mined_cnt = 0
            for _aid, st in (f.get("area_states") or {}).items():
                pt_st = float(st.get("period_tonnes") or 0.0)
                stv = st.get("state")
                if pt_st > 1e-6:
                    active_cnt += 1
                    if stv == "partial":
                        partial_cnt += 1
                elif stv == "partial":
                    partial_cnt += 1
                elif stv == "mined":
                    mined_cnt += 1
            f["kpis"]["active_area_count"] = active_cnt
            f["kpis"]["partial_area_count"] = partial_cnt
            f["kpis"]["mined_area_count"] = mined_cnt

        # EXP-9-05: Compute shared DST-aware task durations once across XLSX, CSV ZIP, and MSP XML
        from ..domain.models_calendar import Calendar as _Cal, Period as _Per
        from .time_contract import (
            period_utc_bounds as _p_utc_bounds,
            resolve_site_timezone as _resolve_site_tz,
            to_utc_aware as _to_utc_aware,
        )
        site_default_tz = _resolve_site_tz(self.db, sv.site_id)
        period_by_id: Dict[str, _Per] = {}
        cal_tz_by_id: Dict[str, str] = {}
        all_task_pids = sorted({t.period_id for t in tasks if t.period_id})
        if all_task_pids:
            p_rows = self.db.query(_Per).filter(_Per.period_id.in_(all_task_pids)).all()
            cal_ids = sorted({p_row.calendar_id for p_row in p_rows if p_row.calendar_id})
            cal_by_id = (
                {c.calendar_id: c for c in self.db.query(_Cal).filter(_Cal.calendar_id.in_(cal_ids)).all()}
                if cal_ids
                else {}
            )
            for p_row in p_rows:
                period_by_id[p_row.period_id] = p_row
                if p_row.calendar_id not in cal_tz_by_id:
                    cal_row = cal_by_id.get(p_row.calendar_id)
                    cal_tz_by_id[p_row.calendar_id] = (
                        _resolve_site_tz(self.db, sv.site_id, calendar=cal_row)
                        if cal_row is not None
                        else site_default_tz
                    )

        def _compute_task_dur_hours(t_obj: Task) -> float:
            tags = t_obj.kpi_tags if isinstance(t_obj.kpi_tags, dict) else None
            if tags and isinstance(tags.get("start_utc"), str) and isinstance(tags.get("end_utc"), str):
                try:
                    su_t = datetime.datetime.fromisoformat(tags["start_utc"].replace("Z", "+00:00"))
                    eu_t = datetime.datetime.fromisoformat(tags["end_utc"].replace("Z", "+00:00"))
                    if su_t.tzinfo is None:
                        su_t = su_t.replace(tzinfo=datetime.timezone.utc)
                    if eu_t.tzinfo is None:
                        eu_t = eu_t.replace(tzinfo=datetime.timezone.utc)
                    return max(0.0, (eu_t - su_t).total_seconds() / 3600.0)
                except ValueError:
                    pass
            p_obj = period_by_id.get(t_obj.period_id) if t_obj.period_id else None
            t_tz = cal_tz_by_id.get(p_obj.calendar_id, site_default_tz) if p_obj is not None else site_default_tz
            if t_obj.start_datetime is not None and t_obj.end_datetime is not None:
                if (
                    p_obj is not None
                    and t_obj.start_datetime == p_obj.start_datetime
                    and t_obj.end_datetime == p_obj.end_datetime
                ):
                    p_su, p_eu = _p_utc_bounds(p_obj, t_tz)
                    if p_su is not None and p_eu is not None:
                        return max(0.0, (p_eu - p_su).total_seconds() / 3600.0)
                s_u = _to_utc_aware(t_obj.start_datetime, t_tz, strict_dst=False)
                e_u = _to_utc_aware(t_obj.end_datetime, t_tz, strict_dst=False)
                return max(0.0, (e_u - s_u).total_seconds() / 3600.0)
            if p_obj is not None:
                p_su, p_eu = _p_utc_bounds(p_obj, t_tz)
                if p_su is not None and p_eu is not None:
                    return max(0.0, (p_eu - p_su).total_seconds() / 3600.0)
                return max(0.0, float(p_obj.calculated_duration_hours or 0.0))
            return 0.0

        task_duration_map: Dict[str, float] = {t.task_id: round(_compute_task_dur_hours(t), 4) for t in tasks}

        resources = {r.resource_id: r for r in self.db.query(Resource).filter(Resource.site_id == sv.site_id).all()}

        node_map = {
            n.node_id: n.name
            for n in (
                self.db.query(FlowNode)
                .join(FlowNetwork, FlowNode.network_id == FlowNetwork.network_id)
                .filter(FlowNetwork.site_id == sv.site_id)
                .all()
            )
        }
        if include_chpp and active_pids:
            wp_ops = (
                self.db.query(WashPlantOperatingPoint)
                .filter(
                    WashPlantOperatingPoint.schedule_version_id == version_id,
                    WashPlantOperatingPoint.period_id.in_(active_pids),
                )
                .all()
            )
        else:
            wp_ops = []

        # EXP-8-04 (Option A): Version-scoped shifts.csv with explicit manifest disclosure on legacy fallback.
        shifts_scope = "excluded"
        excluded_untagged_shift_count = 0
        if include_shifts and active_pids:
            ver_shifts = (
                self.db.query(ShiftAssignment)
                .filter(
                    ShiftAssignment.site_id == sv.site_id,
                    ShiftAssignment.period_id.in_(active_pids),
                    ShiftAssignment.schedule_version_id == version_id,
                )
                .all()
            )
            legacy_shifts = (
                self.db.query(ShiftAssignment)
                .filter(
                    ShiftAssignment.site_id == sv.site_id,
                    ShiftAssignment.period_id.in_(active_pids),
                    ShiftAssignment.schedule_version_id.is_(None),
                )
                .all()
            )
            if ver_shifts:
                shifts = ver_shifts
                shifts_scope = "version_scoped"
                excluded_untagged_shift_count = len(legacy_shifts)
            else:
                shifts = legacy_shifts
                shifts_scope = "legacy_site_level_untagged" if legacy_shifts else "none"
        else:
            shifts = []

        equip = {
            e.unit_id: f"{e.unit_code} ({e.name})"
            for e in self.db.query(EquipmentUnit).filter(EquipmentUnit.site_id == sv.site_id).all()
        }

        has_horizon = bool(
            getattr(sv, "horizon_start_period_id", None) or getattr(sv, "horizon_end_period_id", None)
        )
        # Filter areas to active subset whenever period_ids or horizon bounds are active (even if tasks == [])
        if period_ids or has_horizon:
            used_area_ids = {t.activity_area_id for t in tasks if t.activity_area_id}
            active_areas = [a for a in pb["areas"] if a["area_id"] in used_area_ids]
        else:
            active_areas = list(pb["areas"])

        def _bench_sort_key(bl: str) -> Tuple[int, float, str]:
            m = re.search(r"-?\d+(?:\.\d+)?", str(bl or ""))
            if m:
                return (1, float(m.group(0)), str(bl or ""))
            return (0, float("-inf"), str(bl or ""))

        # Bench summary aligned strictly with Playback4DService coal/waste classification (EXP-8-02 / W43-M2)
        from ..domain.models_resource import MaterialType as _MaterialType
        mat_cat_map = {
            m.material_type_id: (m.category or "")
            for m in self.db.query(_MaterialType).filter(_MaterialType.site_id == sv.site_id).all()
        }
        area_map = {a["area_id"]: a for a in pb["areas"]}
        bench_agg: Dict[str, Dict[str, Any]] = {}
        for t in tasks:
            a = area_map.get(t.activity_area_id)
            bl = a["bench_level"] if a else "Unassigned"
            tags = t.kpi_tags if isinstance(t.kpi_tags, dict) else {}
            parsed_coal = parse_strict_bool(tags.get("is_coal")) if "is_coal" in tags else None
            mat_cat = mat_cat_map.get(t.material_type_id, "") if t.material_type_id else ""
            if parsed_coal is not None:
                is_c = parsed_coal
            elif t.material_type_id and t.material_type_id in mat_cat_map:
                # Strict exact parity with Playback4DService: (m.category or "").strip().lower() == "coal"
                is_c = (mat_cat.strip().lower() == "coal")
            else:
                is_c = bool(a and a["is_coal"])
            qty = max(0.0, float(t.planned_quantity or 0.0))
            rec = bench_agg.setdefault(
                bl,
                {"bench_level": bl, "coal_t": 0.0, "waste_t": 0.0, "task_count": 0, "areas": set(), "categories": set()},
            )
            if is_c:
                rec["coal_t"] += qty
            else:
                rec["waste_t"] += qty
            rec["task_count"] += 1
            if mat_cat:
                rec["categories"].add(mat_cat)
            if t.activity_area_id:
                rec["areas"].add(t.activity_area_id)
        bench_rows = [
            {
                "bench_level": v["bench_level"],
                "area_count": len(v["areas"]),
                "task_count": v["task_count"],
                "coal_t": round(v["coal_t"], 2),
                "waste_t": round(v["waste_t"], 2),
                "total_t": round(v["coal_t"] + v["waste_t"], 2),
                "strip_ratio": round(v["waste_t"] / v["coal_t"], 3) if v["coal_t"] > 0 else None,
                "material_categories": sorted(v["categories"]),
            }
            for v in sorted(bench_agg.values(), key=lambda x: _bench_sort_key(x["bench_level"]), reverse=True)
        ]

        coal_total = sum(float(f["kpis"]["period_coal_t"]) for f in pb["period_frames"])
        waste_total = sum(float(f["kpis"]["period_waste_t"]) for f in pb["period_frames"])
        return {
            "version": sv,
            "site": site,
            "playback": pb,
            "active_areas": active_areas,
            "period_filter": active_pids if period_ids else None,
            "area_progress_scope": "canonical_full_schedule",
            "period_kpis_scope": "filtered_subset" if period_ids else "full_schedule",
            "has_horizon": has_horizon,
            "shifts_scope": shifts_scope,
            "excluded_untagged_shift_count": excluded_untagged_shift_count,
            "tasks": tasks,
            "task_duration_map": task_duration_map,
            "resources": resources,
            "flows": flows,
            "decisions": decs,
            "node_map": node_map,
            "wp_ops": wp_ops,
            "shifts": shifts,
            "equip_map": equip,
            "bench_rows": bench_rows,
            "area_map": area_map,
            "kpis": {
                "coal_total_t": round(coal_total, 2),
                "waste_total_t": round(waste_total, 2),
                "total_t": round(coal_total + waste_total, 2),
                "overall_sr": round(waste_total / coal_total, 3) if coal_total > 0 else None,
                "period_count": len(pb["period_frames"]),
                "task_count": len(tasks),
                "area_count": len(active_areas),
                "chpp_product_t": round(sum(float(o.product_tonnes or 0.0) for o in wp_ops), 2),
            },
            "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }

    def export(
        self,
        version_id: str,
        fmt: str,
        period_ids: Optional[List[str]] = None,
        include_chpp: bool = True,
        include_shifts: bool = True,
        theme: str = "light",
        audience: str = "executive",
    ) -> Tuple[bytes, str, str]:
        bundle = self._collect_bundle(version_id, period_ids, include_chpp, include_shifts)
        sv = bundle["version"]
        base_name = f"{sv.name}_{version_id[:8]}"
        norm_fmt = (fmt or "").strip().lower()

        if norm_fmt == "html_deck":
            data = self._render_html_deck(bundle, theme=theme, audience=audience)
            return data.encode("utf-8"), "text/html; charset=utf-8", _safe_filename(base_name + "_deck", "html")
        if norm_fmt == "pdf":
            data = self._render_pdf(bundle)
            return data, "application/pdf", _safe_filename(base_name + "_board_pack", "pdf")
        if norm_fmt == "xlsx":
            data = self._render_xlsx(bundle)
            return (
                data,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                _safe_filename(base_name + "_schedule", "xlsx"),
            )
        if norm_fmt == "dxf":
            data = self._render_dxf(bundle)
            return data, "application/dxf", _safe_filename(base_name + "_pit_3d", "dxf")
        if norm_fmt == "geojson":
            data = self._render_geojson(bundle)
            return data, "application/geo+json", _safe_filename(base_name + "_pit", "geojson")
        if norm_fmt == "msp_xml":
            data = self._render_msp_xml(bundle)
            return data, "application/xml; charset=utf-8", _safe_filename(base_name + "_msproject", "xml")
        if norm_fmt == "csv_zip":
            data = self._render_csv_zip(bundle)
            return data, "application/zip", _safe_filename(base_name + "_bundle", "zip")

        raise ValueError(f"Unsupported export format '{fmt}'. Expected one of: {[f['format'] for f in SUPPORTED_FORMATS]}")

    def _render_html_deck(self, b: Dict[str, Any], theme: str = "light", audience: str = "executive") -> str:
        sv = b["version"]
        site_name = b["site"].name if b["site"] else sv.site_id
        pb = b["playback"]
        k = b["kpis"]
        frames = pb["period_frames"]
        areas = b.get("active_areas", pb["areas"])
        is_dark = (theme or "").lower() == "dark"
        bg = "#0b1220" if is_dark else "#f8fafc"
        card = "#111827" if is_dark else "#ffffff"
        fg = "#f1f5f9" if is_dark else "#0f172a"
        muted = "#94a3b8" if is_dark else "#475569"
        border = "#1e293b" if is_dark else "#e2e8f0"

        deck_payload = (
            json.dumps(
                {
                    "areas": [
                        {
                            "area_id": a["area_id"],
                            "name": a["name"],
                            "bench_level": a["bench_level"],
                            "is_coal": a["is_coal"],
                            "top_rl": a["top_rl"],
                            "polygon": a["polygon"],
                        }
                        for a in sorted(areas, key=lambda x: (float(x.get("top_rl") or 0.0), str(x.get("area_id") or "")))
                    ],
                    "frames": [
                        {
                            "name": f["period_name"],
                            "kpis": f["kpis"],
                            "states": {aid: st["state"] for aid, st in f["area_states"].items()},
                            "progress": {
                                aid: {
                                    "state": st["state"],
                                    "mined_fraction": st.get("mined_fraction"),
                                    "cum_mined_tonnes": st.get("cum_mined_tonnes"),
                                    "current_top_rl": st.get("current_top_rl"),
                                }
                                for aid, st in f["area_states"].items()
                            },
                        }
                        for f in frames
                    ],
                },
                default=str,
            )
            .replace("<", "\\u003c")
            .replace("\u2028", "\\u2028")
            .replace("\u2029", "\\u2029")
        )

        p_rows = "".join(
            f"<tr><td>{_esc(f['period_name'])}</td>"
            f"<td class='n'>{f['kpis']['period_coal_t']:,.1f}</td>"
            f"<td class='n'>{f['kpis']['period_waste_t']:,.1f}</td>"
            f"<td class='n'>{f['kpis']['period_total_t']:,.1f}</td>"
            f"<td class='n'>{f'{f['kpis']['period_strip_ratio']:.2f}' if f['kpis']['period_strip_ratio'] is not None else '—'}</td>"
            f"<td class='n'>{f['kpis']['pct_complete']:.1f}%</td></tr>"
            for f in frames
        )
        b_rows = "".join(
            f"<tr><td>{_esc(r['bench_level'])}</td><td class='n'>{r['area_count']}</td>"
            f"<td class='n'>{r['coal_t']:,.1f}</td><td class='n'>{r['waste_t']:,.1f}</td>"
            f"<td class='n'>{f'{r['strip_ratio']:.2f}' if r['strip_ratio'] is not None else '—'}</td></tr>"
            for r in b["bench_rows"]
        )
        header_html = render_brand_header(
            title=f"Stakeholder Schedule Deck — {sv.name}",
            category=f"{audience.title()} Presentation Deck",
            meta_pairs=[[
                ("Site", site_name),
                ("Status", sv.status),
                ("Generated", f"{b['generated_at'][:19]} UTC"),
            ]],
            doc_ref=f"VER {sv.version_id[:8].upper()}",
        )
        footer_html = render_brand_footer(f"{site_name} · {sv.name}")
        sr_str = f"{k['overall_sr']:.2f}" if k["overall_sr"] is not None else "—"

        return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none';"/>
<title>MineOpt Pro — {_esc(sv.name)} Stakeholder Deck</title>
<style>
{REPORT_BRAND_CSS}
body {{ background:{bg}; color:{fg}; max-width:1120px; margin:0 auto; padding:24px; font-family:Inter,system-ui,-apple-system,sans-serif; }}
.kpi-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:12px; margin:16px 0; }}
.card {{ background:{card}; border:1px solid {border}; border-radius:10px; padding:14px 16px; }}
.kpi-label {{ font-size:11px; color:{muted}; text-transform:uppercase; letter-spacing:.04em; }}
.kpi-val {{ font-size:22px; font-weight:700; margin-top:4px; font-variant-numeric:tabular-nums; }}
.scrubber {{ display:flex; align-items:center; gap:10px; margin-bottom:10px; flex-wrap:wrap; }}
.btn {{ background:#d97706; color:#fff; border:none; border-radius:6px; padding:6px 12px; cursor:pointer; font-weight:600; font-size:12px; }}
.legend {{ display:flex; gap:14px; font-size:11px; color:{muted}; margin-top:8px; flex-wrap:wrap; }}
.sw {{ display:inline-block; width:10px; height:10px; border-radius:2px; margin-right:4px; vertical-align:middle; }}
.n {{ text-align:right; font-variant-numeric:tabular-nums; }}
table {{ width:100%; border-collapse:collapse; font-size:12px; margin-top:8px; }}
th, td {{ border-bottom:1px solid {border}; padding:7px 8px; }}
th {{ text-align:left; font-weight:600; color:{muted}; }}
</style>
</head>
<body>
{header_html}
<div class="kpi-grid">
  <div class="card"><div class="kpi-label">Total Material</div><div class="kpi-val">{k['total_t']/1000:,.1f} kt</div></div>
  <div class="card"><div class="kpi-label">Coal Tonnes</div><div class="kpi-val" style="color:#d97706">{k['coal_total_t']/1000:,.1f} kt</div></div>
  <div class="card"><div class="kpi-label">Waste / Overburden</div><div class="kpi-val" style="color:#0891b2">{k['waste_total_t']/1000:,.1f} kt</div></div>
  <div class="card"><div class="kpi-label">Strip Ratio</div><div class="kpi-val">{sr_str}</div></div>
  <div class="card"><div class="kpi-label">Periods</div><div class="kpi-val">{k['period_count']}</div></div>
  <div class="card"><div class="kpi-label">CHPP Product</div><div class="kpi-val">{k['chpp_product_t']/1000:,.1f} kt</div></div>
</div>

<div class="card" style="margin-bottom:16px">
  <h2 style="margin-top:0">Interactive 4D Pit Progression Map</h2>
  <div class="scrubber">
    <button class="btn" id="playBtn" type="button">Play</button>
    <input id="periodRange" type="range" min="0" max="{max(0, len(frames)-1)}" value="0" style="flex:1;min-width:160px;accent-color:#d97706"/>
    <strong id="periodTitle" style="font-size:13px">—</strong>
    <span id="periodStats" style="font-size:12px;color:{muted};font-variant-numeric:tabular-nums"></span>
  </div>
  <svg id="pitSvg" viewBox="0 0 800 320" style="width:100%;height:auto;background:#0f172a;border-radius:8px;display:block"></svg>
  <div class="legend">
    <span><i class="sw" style="background:#f59e0b"></i>Active Coal</span>
    <span><i class="sw" style="background:#06b6d4"></i>Active Waste</span>
    <span><i class="sw" style="background:#fb923c"></i>Partial Cut</span>
    <span><i class="sw" style="background:#1e293b;border:1px solid #64748b"></i>Mined Out</span>
    <span><i class="sw" style="background:#334155"></i>Future Bench</span>
  </div>
</div>

<div class="card" style="margin-bottom:16px">
  <h2 style="margin-top:0">Coal vs. Waste Production Profile</h2>
  {_svg_tonnage_bar_chart(frames, width=880, height=200)}
</div>

<div class="card" style="margin-bottom:16px">
  <h2 style="margin-top:0">Period Schedule Summary</h2>
  <table><thead><tr><th>Period</th><th class="n">Coal (t)</th><th class="n">Waste (t)</th><th class="n">Total (t)</th><th class="n">SR</th><th class="n">Cum %</th></tr></thead><tbody>{p_rows}</tbody></table>
</div>

<div class="card">
  <h2 style="margin-top:0">Bench Summary</h2>
  <table><thead><tr><th>Bench</th><th class="n">Blocks</th><th class="n">Coal (t)</th><th class="n">Waste (t)</th><th class="n">SR</th></tr></thead><tbody>{b_rows}</tbody></table>
</div>
{footer_html}
<script>
const DECK = {deck_payload};
const COLORS = {{
  active_coal: ['#f59e0b', '#fef3c7', 0.95],
  active_waste: ['#06b6d4', '#cffafe', 0.92],
  partial: ['#fb923c', '#fca5a5', 0.85],
  mined: ['#1e293b', '#64748b', 0.45],
  future: ['#334155', '#475569', 0.35],
}};
const svg = document.getElementById('pitSvg');
const range = document.getElementById('periodRange');
const playBtn = document.getElementById('playBtn');
const titleEl = document.getElementById('periodTitle');
const statsEl = document.getElementById('periodStats');

const SVG_NS = 'http://www.w3.org/2000/svg';
function svgMessage(text) {{
  const t = document.createElementNS(SVG_NS, 'text');
  t.setAttribute('x', '400');
  t.setAttribute('y', '160');
  t.setAttribute('fill', '#94a3b8');
  t.setAttribute('text-anchor', 'middle');
  t.setAttribute('font-size', '14');
  t.textContent = text;
  svg.replaceChildren(t);
}}
function render(idx) {{
  const f = DECK.frames[idx];
  if (!f) {{
    svgMessage('No scheduled periods');
    return;
  }}
  titleEl.textContent = `P${{idx + 1}}/${{DECK.frames.length}} · ${{f.name}}`;
  const sr = f.kpis.period_strip_ratio != null ? f.kpis.period_strip_ratio.toFixed(2) : '—';
  statsEl.textContent = `Coal: ${{(f.kpis.period_coal_t/1000).toFixed(1)}}kt · Waste: ${{(f.kpis.period_waste_t/1000).toFixed(1)}}kt · SR: ${{sr}} · Cum: ${{f.kpis.pct_complete.toFixed(1)}}%`;
  let pts = [];
  for (const a of DECK.areas) for (const p of (a.polygon || [])) pts.push(p);
  if (!pts.length) {{
    svgMessage('No spatial polygons');
    return;
  }}
  const mnx = Math.min(...pts.map(p => p[0])), mxx = Math.max(...pts.map(p => p[0]));
  const mny = Math.min(...pts.map(p => p[1])), mxy = Math.max(...pts.map(p => p[1]));
  const pad = 22, W = 800, H = 320;
  const sx = Math.max(1, mxx - mnx), sy = Math.max(1, mxy - mny);
  const sc = Math.min((W - 2*pad)/sx, (H - 2*pad)/sy);
  const ox = (W - sx*sc)*0.5, oy = (H - sy*sc)*0.5;
  const frag = document.createDocumentFragment();
  for (const a of DECK.areas) {{
    if (!a.polygon || a.polygon.length < 3) continue;
    const st = f.states[a.area_id] || 'future';
    const [fill, stroke, op] = COLORS[st] || COLORS.future;
    const d = a.polygon.map(p => `${{(ox + (p[0]-mnx)*sc).toFixed(1)}},${{(H - (oy + (p[1]-mny)*sc)).toFixed(1)}}`).join(' ');
    const poly = document.createElementNS(SVG_NS, 'polygon');
    poly.setAttribute('points', d);
    poly.setAttribute('fill', fill);
    poly.setAttribute('fill-opacity', String(op));
    poly.setAttribute('stroke', stroke);
    poly.setAttribute('stroke-width', '1');
    const title = document.createElementNS(SVG_NS, 'title');
    title.textContent = `${{a.name}} (${{a.bench_level}}) — ${{st}}`;
    poly.appendChild(title);
    frag.appendChild(poly);
  }}
  svg.replaceChildren(frag);
}}
let timer = null;
range.addEventListener('input', () => render(Number(range.value)));
playBtn.addEventListener('click', () => {{
  if (timer) {{ clearInterval(timer); timer = null; playBtn.textContent = 'Play'; return; }}
  playBtn.textContent = 'Pause';
  timer = setInterval(() => {{
    const next = (Number(range.value) + 1) % Math.max(1, DECK.frames.length);
    range.value = String(next);
    render(next);
  }}, 900);
}});
render(0);
</script>
</body></html>"""

    def _render_pdf(self, b: Dict[str, Any]) -> bytes:
        sv = b["version"]
        pb = b["playback"]
        k = b["kpis"]
        frames = pb["period_frames"]
        areas = b.get("active_areas", pb["areas"])
        site_name = b["site"].name if b["site"] else sv.site_id

        if weasyprint_available():
            try:
                from weasyprint import HTML

                snaps = []
                if frames:
                    pick_idxs = sorted({0, len(frames) // 2, len(frames) - 1})
                    for idx in pick_idxs:
                        fr = frames[idx]
                        snaps.append(
                            f'<div style="flex:1;min-width:170px">'
                            f'<div style="font-size:10px;font-weight:600;margin-bottom:4px">P{idx+1}: {_esc(fr["period_name"])} ({fr["kpis"]["pct_complete"]:.0f}%)</div>'
                            + _svg_pit_map_html(areas, fr["area_states"], width=240, height=140)
                            + "</div>"
                        )
                p_rows = "".join(
                    f"<tr><td>{_esc(f['period_name'])}</td><td class='n'>{f['kpis']['period_coal_t']:,.1f}</td>"
                    f"<td class='n'>{f['kpis']['period_waste_t']:,.1f}</td><td class='n'>{f['kpis']['pct_complete']:.1f}%</td></tr>"
                    for f in frames
                )
                doc_html = (
                    f"<!doctype html><html><head><meta charset='utf-8'><style>@page{{size:A4;margin:14mm;}}{REPORT_BRAND_CSS}</style></head><body>"
                    + render_brand_header(
                        title=f"Board-Pack Schedule Report — {sv.name}",
                        category="Executive Board Pack",
                        meta_lines=[f"Site: {site_name} · Status: {sv.status}"],
                        doc_ref=f"VER {sv.version_id[:8].upper()}",
                    )
                    + f"<h2>1. Executive KPIs</h2><table><tr><th>Total (t)</th><th>Coal (t)</th><th>Waste (t)</th><th>Strip Ratio</th></tr>"
                    f"<tr><td class='n'>{k['total_t']:,.1f}</td><td class='n'>{k['coal_total_t']:,.1f}</td>"
                    f"<td class='n'>{k['waste_total_t']:,.1f}</td><td class='n'>{f'{k['overall_sr']:.2f}' if k['overall_sr'] is not None else '—'}</td></tr></table>"
                    f"<h2>2. Pit Progression Snapshots</h2><div style='display:flex;gap:10px'>{''.join(snaps)}</div>"
                    f"<h2>3. Production Profile</h2>{_svg_tonnage_bar_chart(frames)}"
                    f"<h2>4. Period Summary</h2><table><tr><th>Period</th><th class='n'>Coal (t)</th><th class='n'>Waste (t)</th><th class='n'>Cum %</th></tr>{p_rows}</table>"
                    + render_brand_footer(f"{site_name} · {sv.name}")
                    + "</body></html>"
                )
                return HTML(string=doc_html, url_fetcher=_safe_weasyprint_url_fetcher).write_pdf()
            except Exception:
                pass

        # Clean pure-Python PDF 1.4 fallback when native Cairo/Pango is absent
        sr_str = f"{k['overall_sr']:.2f}" if k["overall_sr"] is not None else "N/A"
        lines = [
            f"## Board-Pack Schedule Report: {sv.name}",
            f"Site: {site_name} | Status: {sv.status} | Generated: {b['generated_at'][:19]} UTC",
            "",
            "## 1. Executive Summary",
            f"Total Material: {k['total_t']:,.1f} t  |  Coal: {k['coal_total_t']:,.1f} t  |  Waste: {k['waste_total_t']:,.1f} t",
            f"Overall Strip Ratio: {sr_str}  |  Periods: {k['period_count']}  |  Tasks: {k['task_count']}",
            "",
            "## 2. Period Schedule",
            f"{'Period':<20} {'Coal (t)':>14} {'Waste (t)':>14} {'Total (t)':>14} {'Cum %':>8}",
        ]
        for f in frames:
            lines.append(
                f"{f['period_name'][:20]:<20} {f['kpis']['period_coal_t']:>14,.1f} "
                f"{f['kpis']['period_waste_t']:>14,.1f} {f['kpis']['period_total_t']:>14,.1f} "
                f"{f['kpis']['pct_complete']:>7.1f}%"
            )
        lines.append("")
        lines.append("## 3. Bench Summary")
        for r in b["bench_rows"]:
            lines.append(
                f"{r['bench_level'][:20]:<20} Blocks={r['area_count']:<4} "
                f"Coal={r['coal_t']:>12,.1f}t  Waste={r['waste_t']:>12,.1f}t"
            )
        return _build_minimal_pdf(lines, title=sv.name)

    def _render_xlsx(self, b: Dict[str, Any]) -> bytes:
        from openpyxl import Workbook
        from openpyxl.chart import BarChart, LineChart, Reference
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter

        wb = Workbook()
        hdr_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
        hdr_font = Font(color="FFFFFF", bold=True, size=10)
        accent_fill = PatternFill(start_color="D97706", end_color="D97706", fill_type="solid")

        def _style_header(ws, row_idx: int, ncols: int):
            # EXP-7-02: Assign freeze_panes as an A1 coordinate string — never call ws.cell(row_idx + 1, 1),
            # which instantiates an empty cell and shifts openpyxl max_row / chart data ranges!
            ws.freeze_panes = f"A{row_idx + 1}"
            for c in range(1, ncols + 1):
                cell = ws.cell(row=row_idx, column=c)
                cell.fill = hdr_fill
                cell.font = hdr_font

        def _autofit(ws):
            for col_idx, col_cells in enumerate(ws.columns, start=1):
                mx = max((len(str(cell.value or "")) for cell in col_cells), default=10)
                ws.column_dimensions[get_column_letter(col_idx)].width = min(42, max(12, mx + 3))

        def _safe_append(ws, values):
            row_idx = ws.max_row + 1 if not (ws.max_row == 1 and ws.max_column == 1 and ws.cell(1, 1).value is None) else 1
            for c_idx, raw in enumerate(values, start=1):
                if isinstance(raw, str):
                    val = sanitize_csv_cell(raw)
                    cell = ws.cell(row=row_idx, column=c_idx, value=val)
                    cell.data_type = "s"
                    if val != raw:
                        cell.quotePrefix = True
                else:
                    ws.cell(row=row_idx, column=c_idx, value=raw)

        sv = b["version"]
        pb = b["playback"]
        k = b["kpis"]
        frames = pb["period_frames"]

        # Sheet 1: Executive Summary
        ws1 = wb.active
        ws1.title = "1. Executive Summary"
        _safe_append(ws1, ["MineOpt Pro — Schedule Export Pack", sv.name])
        ws1.cell(row=1, column=1).fill = accent_fill
        ws1.cell(row=1, column=1).font = Font(color="FFFFFF", bold=True, size=12)
        _safe_append(ws1, ["Metric", "Value"])
        _style_header(ws1, 2, 2)
        for lbl, val in [
            ("Site", b["site"].name if b["site"] else sv.site_id),
            ("Schedule Version", sv.name),
            ("Status", sv.status),
            ("Total Material (t)", k["total_t"]),
            ("Coal (t)", k["coal_total_t"]),
            ("Waste / Overburden (t)", k["waste_total_t"]),
            ("Overall Strip Ratio", k["overall_sr"] if k["overall_sr"] is not None else "N/A"),
            ("Periods", k["period_count"]),
            ("Tasks", k["task_count"]),
            ("CHPP Product (t)", k["chpp_product_t"]),
        ]:
            _safe_append(ws1, [lbl, val])
        _autofit(ws1)

        # Sheet 2: Period Schedule (+ native BarChart & LineChart)
        ws2 = wb.create_sheet("2. Period Schedule")
        _safe_append(ws2, ["Period", "Start", "End", "Coal (t)", "Waste (t)", "Total (t)", "Strip Ratio", "Cum Total (t)", "Cum %"])
        _style_header(ws2, 1, 9)
        for f in frames:
            _safe_append(ws2, [
                f["period_name"],
                (f["start_datetime"] or "")[:10],
                (f["end_datetime"] or "")[:10],
                f["kpis"]["period_coal_t"],
                f["kpis"]["period_waste_t"],
                f["kpis"]["period_total_t"],
                f["kpis"]["period_strip_ratio"],
                f["kpis"]["cum_total_t"],
                f["kpis"]["pct_complete"],
            ])
        if frames:
            header_row = 1
            data_start_row = 2
            data_end_row = header_row + len(frames)

            def _make_stacked_bar():
                ch = BarChart()
                ch.type = "col"
                ch.grouping = "stacked"
                ch.overlap = 100
                ch.title = "Coal vs Waste by Period (t)"
                ch.add_data(Reference(ws2, min_col=4, max_col=5, min_row=header_row, max_row=data_end_row), titles_from_data=True)
                ch.set_categories(Reference(ws2, min_col=1, min_row=data_start_row, max_row=data_end_row))
                ch.height = 9
                ch.width = 18
                return ch

            ws2.add_chart(_make_stacked_bar(), "K2")
            ws1.add_chart(_make_stacked_bar(), "D2")

            sr_line = LineChart()
            sr_line.title = "Cumulative % Complete"
            sr_line.add_data(Reference(ws2, min_col=9, max_col=9, min_row=header_row, max_row=data_end_row), titles_from_data=True)
            sr_line.set_categories(Reference(ws2, min_col=1, min_row=data_start_row, max_row=data_end_row))
            sr_line.height = 8
            sr_line.width = 18
            ws2.add_chart(sr_line, "K20")
        _autofit(ws2)

        # Sheet 3: Task Detail
        ws3 = wb.create_sheet("3. Task Detail")
        _safe_append(ws3, ["Task ID", "Period ID", "Area", "Resource", "Type", "Planned (t)", "Duration (h)", "Status"])
        _style_header(ws3, 1, 8)
        for t in b["tasks"]:
            a_name = (b["area_map"].get(t.activity_area_id) or {}).get("name", t.activity_area_id or "")
            r_obj = b["resources"].get(t.resource_id)
            _safe_append(ws3, [
                t.task_id[:12],
                t.period_id or "",
                a_name,
                r_obj.name if r_obj else (t.resource_id or ""),
                t.task_type or "",
                float(t.planned_quantity or 0.0),
                b["task_duration_map"].get(t.task_id, float(t.duration_hours or 0.0)),
                t.status or "",
            ])
        _autofit(ws3)

        # Sheet 4: Bench & Pit Summary
        ws4 = wb.create_sheet("4. Bench & Pit Summary")
        _safe_append(ws4, ["Bench Level", "Blocks", "Tasks", "Coal (t)", "Waste (t)", "Total (t)", "Strip Ratio"])
        _style_header(ws4, 1, 7)
        for r in b["bench_rows"]:
            _safe_append(ws4, [
                r["bench_level"],
                r["area_count"],
                r["task_count"],
                r["coal_t"],
                r["waste_t"],
                r["total_t"],
                r["strip_ratio"] if r["strip_ratio"] is not None else "N/A",
            ])
        _autofit(ws4)

        # Sheet 5: Material Flow & Stockpiles
        ws5 = wb.create_sheet("5. Material Flow & Stockpiles")
        _safe_append(ws5, ["Period ID", "From Node", "To Node", "Tonnes", "Cost", "Benefit", "Net Value"])
        _style_header(ws5, 1, 7)
        for fl in b["flows"]:
            _safe_append(ws5, [
                fl.period_id or "",
                b["node_map"].get(fl.from_node_id, fl.from_node_id or ""),
                b["node_map"].get(fl.to_node_id, fl.to_node_id or ""),
                float(fl.tonnes or 0.0),
                float(fl.cost or 0.0),
                float(fl.benefit or 0.0),
                float(fl.net_value or 0.0),
            ])
        _autofit(ws5)

        # Sheet 6: Wash Plant (CHPP)
        ws6 = wb.create_sheet("6. Wash Plant (CHPP)")
        _safe_append(ws6, ["Period ID", "Feed (t)", "Product (t)", "Reject (t)", "Yield %"])
        _style_header(ws6, 1, 5)
        for op in b["wp_ops"]:
            feed_t = float(getattr(op, "feed_tonnes", None) or 0.0)
            prod_t = float(op.product_tonnes or 0.0)
            rej_t = float(op.reject_tonnes or 0.0)
            yld = round(prod_t / feed_t * 100.0, 2) if feed_t > 0 else 0.0
            _safe_append(ws6, [op.period_id or "", feed_t, prod_t, rej_t, yld])
        _autofit(ws6)

        # Sheet 7: Shift & Equipment
        # Note: Row 2 is a WORKBOOK_SCOPE metadata summary row documenting shifts_scope and
        # excluded_untagged_shift_count even when zero shift assignment rows exist.
        ws7 = wb.create_sheet("7. Shift & Equipment")
        _safe_append(ws7, ["Period ID", "Schedule Version ID", "Scope", "Equipment Unit", "Status", "Productive Hours"])
        _style_header(ws7, 1, 6)
        _safe_append(ws7, [
            "WORKBOOK_SCOPE",
            b["version"].version_id,
            b.get("shifts_scope", "none"),
            f"excluded_untagged={b.get('excluded_untagged_shift_count', 0)}",
            "SUMMARY",
            0.0,
        ])
        for sh in b["shifts"]:
            _safe_append(ws7, [
                sh.period_id or "",
                sh.schedule_version_id or "",
                b.get("shifts_scope", "none"),
                b["equip_map"].get(sh.equipment_unit_id, sh.equipment_unit_id or ""),
                sh.status or "",
                float(sh.planned_productive_hours or 0.0),
            ])
        _autofit(ws7)

        out = io.BytesIO()
        wb.save(out)
        return out.getvalue()

    def _render_dxf(self, b: Dict[str, Any]) -> bytes:
        import ezdxf
        from shapely.geometry import Polygon as ShapelyPolygon
        from shapely.ops import triangulate

        doc = ezdxf.new("R2010")
        msp = doc.modelspace()
        pb = b["playback"]
        frames = pb["period_frames"]
        areas = b.get("active_areas", pb["areas"])

        def _cap_triangles(pts_2d: List[Tuple[float, float]]) -> List[List[Tuple[float, float]]]:
            if len(pts_2d) < 3:
                return []
            if len(pts_2d) == 3:
                return [pts_2d]
            try:
                sp = ShapelyPolygon(pts_2d)
                if not sp.is_valid:
                    sp = sp.buffer(0)
                if sp.is_empty:
                    return []
                from shapely import constrained_delaunay_triangles

                tris_geom = constrained_delaunay_triangles(sp)
                out = []
                for g in getattr(tris_geom, "geoms", [tris_geom]):
                    if g.geom_type == "Polygon" and len(g.exterior.coords) >= 4:
                        coords = _ensure_ccw([(float(c[0]), float(c[1])) for c in list(g.exterior.coords)[:3]])
                        if len(coords) == 3:
                            out.append(coords)
                if out:
                    return out
            except Exception:
                pass
            try:
                sp = ShapelyPolygon(pts_2d)
                if not sp.is_valid:
                    sp = sp.buffer(0)
                out_fb = []
                for t in triangulate(sp):
                    if sp.contains(t.centroid) and t.intersection(sp).area >= 0.99 * t.area:
                        coords = _ensure_ccw([(float(c[0]), float(c[1])) for c in list(t.exterior.coords)[:3]])
                        if len(coords) == 3:
                            out_fb.append(coords)
                return out_fb
            except Exception:
                return []

        def _emit_3d_solid(layer_name: str, pts_2d: List[Tuple[float, float]], z_top: float, z_bot: float, label: str, color: int) -> None:
            if layer_name not in doc.layers:
                doc.layers.add(layer_name, color=color)
            if z_bot >= z_top:
                z_bot = z_top - 1.0
            ccw = _ensure_ccw(pts_2d)
            if len(ccw) < 3:
                return
            # Top (+Z outward) and bottom (-Z outward) 3DFACE caps
            for tri in _cap_triangles(ccw):
                msp.add_3dface(
                    [(tri[0][0], tri[0][1], z_top), (tri[1][0], tri[1][1], z_top), (tri[2][0], tri[2][1], z_top)],
                    dxfattribs={"layer": layer_name},
                )
                msp.add_3dface(
                    [(tri[0][0], tri[0][1], z_bot), (tri[2][0], tri[2][1], z_bot), (tri[1][0], tri[1][1], z_bot)],
                    dxfattribs={"layer": layer_name},
                )
            # Outward-facing vertical perimeter side wall 3DFACE quads (for CCW base ring)
            n_pts = len(ccw)
            for i in range(n_pts):
                x0, y0 = ccw[i]
                x1, y1 = ccw[(i + 1) % n_pts]
                msp.add_3dface(
                    [(x0, y0, z_top), (x0, y0, z_bot), (x1, y1, z_bot), (x1, y1, z_top)],
                    dxfattribs={"layer": layer_name},
                )
            # 3D crest & toe polylines
            crest_3d = [(x, y, z_top) for x, y in ccw] + [(ccw[0][0], ccw[0][1], z_top)]
            toe_3d = [(x, y, z_bot) for x, y in ccw] + [(ccw[0][0], ccw[0][1], z_bot)]
            msp.add_polyline3d(crest_3d, dxfattribs={"layer": layer_name})
            msp.add_polyline3d(toe_3d, dxfattribs={"layer": layer_name})
            cx = sum(p[0] for p in ccw) / n_pts
            cy = sum(p[1] for p in ccw) / n_pts
            safe_dxf_text = re.sub(r"[\r\n\x00-\x1f\x7f]+", " ", label).strip()
            msp.add_text(
                safe_dxf_text,
                height=3.0,
                dxfattribs={"layer": layer_name, "insert": (cx, cy, z_top)},
            )

        for a in areas:
            poly = a.get("polygon") or []
            if len(poly) < 3:
                continue
            pts_2d = _ensure_ccw([(float(p[0]), float(p[1])) for p in poly])
            if len(pts_2d) < 3:
                continue
            z_top = float(a["top_rl"])
            z_bot = float(a["bottom_rl"])
            mat_tag = "COAL" if a["is_coal"] else "WASTE"
            color = 40 if a["is_coal"] else 140
            # Emit monotonic incremental phased 3D cut slices strictly inside [z_bot, z_top] (EXP-8-03 / H2)
            actual_depth = max(0.0, z_top - z_bot)
            active_entries: List[Tuple[int, float]] = []
            for f_idx, fr in enumerate(frames):
                st = (fr.get("area_states") or {}).get(a["area_id"]) or {}
                pt = float(st.get("period_tonnes") or 0.0)
                if pt > 0.0 or st.get("state") in {"active_coal", "active_waste"}:
                    active_entries.append((f_idx, max(0.0, pt)))

            if active_entries:
                if actual_depth > 1e-6:
                    # EXP-9-01: Emit canonical Playback4DService cumulative RL slices [current_top_rl, prev_top_rl]
                    for f_idx, _pt in active_entries:
                        fr = frames[f_idx]
                        st = (fr.get("area_states") or {}).get(a["area_id"]) or {}
                        raw_top = float(st.get("prev_top_rl", z_top))
                        raw_bot = float(st.get("current_top_rl", raw_top))
                        rt = round(min(z_top, max(z_bot, raw_top)), 4)
                        rb = round(min(rt, max(z_bot, raw_bot)), 4)
                        if rb < rt:
                            p_num = int(fr.get("period_index", f_idx)) + 1
                            layer_name = f"SCHED_P{p_num:02d}_{mat_tag}"
                            _emit_3d_solid(
                                layer_name,
                                pts_2d,
                                rt,
                                rb,
                                f"{a['name']} ({a['bench_level']}) P{p_num}",
                                color,
                            )
                # Skip degenerate/reversed RL scheduled areas instead of fabricating a 1m SCHED_UNSCHED solid (W43-L2)
            else:
                if z_bot < z_top:
                    layer_name = f"SCHED_UNSCHED_{mat_tag}"
                    _emit_3d_solid(
                        layer_name,
                        pts_2d,
                        z_top,
                        z_bot,
                        f"{a['name']} ({a['bench_level']})",
                        color,
                    )

        sbuf = io.StringIO()
        doc.write(sbuf)
        return sbuf.getvalue().encode("utf-8")

    def _render_geojson(self, b: Dict[str, Any]) -> bytes:
        import math
        from .crs_service import CRSService, PYPROJ_AVAILABLE

        pb = b["playback"]
        frames = pb["period_frames"]
        areas = b.get("active_areas", pb["areas"])
        site = b.get("site")
        src_epsg: Optional[int] = int(site.crs_epsg) if (site is not None and getattr(site, "crs_epsg", None) is not None) else None
        src_wkt: Optional[str] = (getattr(site, "crs_wkt", None) or "").strip() or None if site is not None else None

        transformer = None
        crs_meta: Dict[str, Any] = {}
        epsg_err: Optional[str] = None
        if src_epsg == 4326:
            crs_meta = {"source_epsg": 4326, "reprojected_to": None, "rfc7946_wgs84": True}
        elif src_epsg is not None and PYPROJ_AVAILABLE:
            try:
                transformer = CRSService()._get_transformer(src_epsg, 4326)
                crs_meta = {"source_epsg": src_epsg, "reprojected_to": "EPSG:4326", "rfc7946_wgs84": True}
            except Exception as exc:
                epsg_err = str(exc)

        # EXP-8-06: Fall through to valid crs_wkt when EPSG transform init fails
        if transformer is None and src_epsg != 4326 and src_wkt and PYPROJ_AVAILABLE:
            try:
                from pyproj import CRS, Transformer

                transformer = Transformer.from_crs(CRS.from_wkt(src_wkt), CRS.from_epsg(4326), always_xy=True)
                crs_meta = {
                    "source_epsg": src_epsg,
                    "source_wkt": True,
                    "reprojected_to": "EPSG:4326",
                    "rfc7946_wgs84": True,
                }
                if epsg_err:
                    crs_meta["warning"] = f"EPSG:{src_epsg} init failed ({epsg_err}); used crs_wkt fallback."
            except Exception as exc:
                crs_meta = {
                    "source_epsg": src_epsg,
                    "source_wkt": True,
                    "reprojected_to": None,
                    "rfc7946_wgs84": False,
                    "warning": (
                        f"EPSG:{src_epsg} init failed ({epsg_err}); WKT fallback also failed: {exc}"
                        if epsg_err
                        else f"Failed to initialize WKT -> EPSG:4326 transform: {exc}"
                    ),
                }
        elif not crs_meta:
            if src_epsg is not None or src_wkt:
                crs_meta = {
                    "source_epsg": src_epsg,
                    "source_wkt": bool(src_wkt),
                    "reprojected_to": None,
                    "rfc7946_wgs84": False,
                    "warning": (
                        f"Failed to initialize EPSG:{src_epsg} -> EPSG:4326 transform: {epsg_err}"
                        if epsg_err
                        else "pyproj unavailable; coordinates exported in source projected CRS instead of WGS84."
                    ),
                }
            else:
                crs_meta = {
                    "source_epsg": None,
                    "reprojected_to": None,
                    "rfc7946_wgs84": False,
                    "warning": "Local unprojected mine coordinates; configure site crs_epsg for RFC 7946 WGS84.",
                }

        # Aggregate tonnage-weighted quality & active planned tonnes per area across exported tasks
        area_qual_acc: Dict[str, Dict[str, float]] = {}
        area_task_tonnes: Dict[str, float] = {}
        for t in b["tasks"]:
            aid = t.activity_area_id
            if not aid:
                continue
            qty = max(0.0, float(t.planned_quantity or 0.0))
            area_task_tonnes[aid] = area_task_tonnes.get(aid, 0.0) + qty
            qv = t.expected_quality_vector if isinstance(t.expected_quality_vector, dict) else {}
            if qty <= 0.0 or not qv:
                continue
            acc = area_qual_acc.setdefault(aid, {"ash_num": 0.0, "ash_den": 0.0, "cv_num": 0.0, "cv_den": 0.0})
            ash_raw = qv.get("Ash") if qv.get("Ash") is not None else qv.get("ash_pct")
            cv_raw = qv.get("CV") if qv.get("CV") is not None else qv.get("cv_mj_kg")
            if ash_raw is not None and math.isfinite(float(ash_raw)):
                acc["ash_num"] += float(ash_raw) * qty
                acc["ash_den"] += qty
            if cv_raw is not None and math.isfinite(float(cv_raw)):
                acc["cv_num"] += float(cv_raw) * qty
                acc["cv_den"] += qty

        is_filtered = bool(b.get("period_filter") or b.get("has_horizon"))
        last_frame = frames[-1] if frames else None
        features = []
        for a in areas:
            poly = a.get("polygon") or []
            if len(poly) < 3:
                continue
            ring: List[List[float]] = []
            for p in poly:
                x, y = float(p[0]), float(p[1])
                if transformer is not None:
                    lon, lat = transformer.transform(x, y)
                    lon_f, lat_f = float(lon), float(lat)
                    if not (math.isfinite(lon_f) and math.isfinite(lat_f)):
                        raise ValueError(
                            f"GeoJSON reprojection produced non-finite coordinate ({lon_f}, {lat_f}) "
                            f"for area '{a['name']}' from ({x}, {y})."
                        )
                    ring.append([round(lon_f, 8), round(lat_f, 8)])
                else:
                    if not (math.isfinite(x) and math.isfinite(y)):
                        raise ValueError(
                            f"GeoJSON coordinate ({x}, {y}) for area '{a['name']}' is non-finite."
                        )
                    ring.append([x, y])
            ring_ccw = _ensure_ccw([(pt[0], pt[1]) for pt in ring])
            if len(ring_ccw) < 3:
                continue
            ring = [[p_xy[0], p_xy[1]] for p_xy in ring_ccw]
            if ring[0] != ring[-1]:
                ring.append(list(ring[0]))
            st = (last_frame["area_states"].get(a["area_id"]) if last_frame else {}) or {}
            qa = area_qual_acc.get(a["area_id"])
            ash_val = round(qa["ash_num"] / qa["ash_den"], 3) if (qa and qa["ash_den"] > 0) else st.get("ash_pct")
            cv_val = round(qa["cv_num"] / qa["cv_den"], 3) if (qa and qa["cv_den"] > 0) else st.get("cv_mj_kg")
            if is_filtered:
                planned_t_out = round(area_task_tonnes.get(a["area_id"], 0.0), 2)
                active_pidxs = [
                    int(fr.get("period_index", fi))
                    for fi, fr in enumerate(frames)
                    if float(((fr.get("area_states") or {}).get(a["area_id"]) or {}).get("period_tonnes") or 0.0) > 0.0
                    or ((fr.get("area_states") or {}).get(a["area_id"]) or {}).get("state") in {"active_coal", "active_waste"}
                ]
                first_pi = min(active_pidxs) if active_pidxs else None
                last_pi = max(active_pidxs) if active_pidxs else None
            else:
                planned_t_out = a["total_planned_tonnes"]
                first_pi = st.get("first_mined_period_idx")
                last_pi = st.get("last_mined_period_idx")
            features.append({
                "type": "Feature",
                "geometry": {"type": "Polygon", "coordinates": [ring]},
                "properties": {
                    "area_id": a["area_id"],
                    "name": a["name"],
                    "bench_level": a["bench_level"],
                    "material": "Coal" if a["is_coal"] else "Waste",
                    "top_rl": a["top_rl"],
                    "bottom_rl": a["bottom_rl"],
                    "planned_tonnes": planned_t_out,
                    "first_period_idx": first_pi,
                    "last_period_idx": last_pi,
                    "state": st.get("state", "future"),
                    "mined_fraction": st.get("mined_fraction", 0.0),
                    "cum_mined_tonnes": st.get("cum_mined_tonnes", 0.0),
                    "current_top_rl": st.get("current_top_rl", a["top_rl"]),
                    "ash_pct": ash_val,
                    "cv_mj_kg": cv_val,
                },
            })
        fc = {
            "type": "FeatureCollection",
            "name": b["version"].name,
            "crs_metadata": crs_meta,
            "features": features,
        }
        return json.dumps(fc, indent=2, allow_nan=False).encode("utf-8")

    def _render_msp_xml(self, b: Dict[str, Any]) -> bytes:
        def _xml_safe(val: Any) -> str:
            return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", str(val or ""))

        ns = "http://schemas.microsoft.com/project"
        ET.register_namespace("", ns)
        proj = ET.Element(f"{{{ns}}}Project")
        ET.SubElement(proj, f"{{{ns}}}Name").text = _xml_safe(b["version"].name)
        ET.SubElement(proj, f"{{{ns}}}CreationDate").text = _xml_safe(b["generated_at"][:19])
        cal_el = ET.SubElement(proj, f"{{{ns}}}Calendars")
        c1 = ET.SubElement(cal_el, f"{{{ns}}}Calendar")
        ET.SubElement(c1, f"{{{ns}}}UID").text = "1"
        ET.SubElement(c1, f"{{{ns}}}Name").text = _xml_safe(b["playback"].get("calendar_name") or "MineOpt Calendar")

        tasks_el = ET.SubElement(proj, f"{{{ns}}}Tasks")
        uid = 1
        period_uid_map: Dict[str, int] = {}
        tasks_by_period: Dict[str, List[Task]] = {}
        for t in b["tasks"]:
            if t.period_id:
                tasks_by_period.setdefault(t.period_id, []).append(t)

        res_uid_map: Dict[str, int] = {}
        resources_el = ET.SubElement(proj, f"{{{ns}}}Resources")
        r_uid = 1
        for rid, res in b["resources"].items():
            res_uid_map[rid] = r_uid
            r_el = ET.SubElement(resources_el, f"{{{ns}}}Resource")
            ET.SubElement(r_el, f"{{{ns}}}UID").text = str(r_uid)
            ET.SubElement(r_el, f"{{{ns}}}Name").text = _xml_safe(res.name)
            r_uid += 1

        assignments_el = ET.SubElement(proj, f"{{{ns}}}Assignments")
        a_uid = 1
        for p in b["playback"]["periods"]:
            p_uid = uid
            pid_key = p["period_id"]
            period_uid_map[pid_key] = p_uid
            t_el = ET.SubElement(tasks_el, f"{{{ns}}}Task")
            ET.SubElement(t_el, f"{{{ns}}}UID").text = str(p_uid)
            ET.SubElement(t_el, f"{{{ns}}}ID").text = str(p_uid)
            ET.SubElement(t_el, f"{{{ns}}}Name").text = _xml_safe(p["name"])
            ET.SubElement(t_el, f"{{{ns}}}OutlineLevel").text = "1"
            ET.SubElement(t_el, f"{{{ns}}}Summary").text = "1"
            if p["start_datetime"]:
                ET.SubElement(t_el, f"{{{ns}}}Start").text = p["start_datetime"][:19]
            if p["end_datetime"]:
                ET.SubElement(t_el, f"{{{ns}}}Finish").text = p["end_datetime"][:19]
            uid += 1
            for task in tasks_by_period.get(p["period_id"], []):
                c_el = ET.SubElement(tasks_el, f"{{{ns}}}Task")
                ET.SubElement(c_el, f"{{{ns}}}UID").text = str(uid)
                ET.SubElement(c_el, f"{{{ns}}}ID").text = str(uid)
                a_name = (b["area_map"].get(task.activity_area_id) or {}).get("name", task.task_type or "Task")
                ET.SubElement(c_el, f"{{{ns}}}Name").text = _xml_safe(f"{a_name} ({float(task.planned_quantity or 0):,.0f}t)")
                ET.SubElement(c_el, f"{{{ns}}}OutlineLevel").text = "2"
                ET.SubElement(c_el, f"{{{ns}}}Summary").text = "0"
                # EXP-9-05: Shared DST-aware task duration matching XLSX & CSV ZIP (incl. 0h parity)
                raw_hrs = b["task_duration_map"].get(task.task_id)
                if raw_hrs is None:
                    raw_hrs = float(p["duration_hours"] or 0.0)
                total_mins = max(0, int(round(float(raw_hrs) * 60.0)))
                d_h, d_m = divmod(total_mins, 60)
                ET.SubElement(c_el, f"{{{ns}}}Duration").text = f"PT{d_h}H{d_m}M0S"
                t_start = task.start_datetime.isoformat()[:19] if task.start_datetime else (p["start_datetime"][:19] if p["start_datetime"] else None)
                t_end = task.end_datetime.isoformat()[:19] if task.end_datetime else (p["end_datetime"][:19] if p["end_datetime"] else None)
                if t_start:
                    ET.SubElement(c_el, f"{{{ns}}}Start").text = t_start
                if t_end:
                    ET.SubElement(c_el, f"{{{ns}}}Finish").text = t_end
                if task.resource_id and task.resource_id in res_uid_map:
                    as_el = ET.SubElement(assignments_el, f"{{{ns}}}Assignment")
                    ET.SubElement(as_el, f"{{{ns}}}UID").text = str(a_uid)
                    ET.SubElement(as_el, f"{{{ns}}}TaskUID").text = str(uid)
                    ET.SubElement(as_el, f"{{{ns}}}ResourceUID").text = str(res_uid_map[task.resource_id])
                    a_uid += 1
                uid += 1

        return ET.tostring(proj, encoding="utf-8", xml_declaration=True)

    def _render_csv_zip(self, b: Dict[str, Any]) -> bytes:
        def _csv_bytes(headers: List[str], rows: List[List[Any]]) -> bytes:
            s = io.StringIO()
            w = csv.writer(s)
            w.writerow([sanitize_csv_cell(h) for h in headers])
            for r in rows:
                w.writerow([sanitize_csv_cell(v) for v in r])
            return s.getvalue().encode("utf-8")

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(
                "periods.csv",
                _csv_bytes(
                    ["period_id", "name", "start", "end", "coal_t", "waste_t", "total_t", "strip_ratio", "cum_pct"],
                    [
                        [
                            f["period_id"], f["period_name"], f["start_datetime"] or "", f["end_datetime"] or "",
                            f["kpis"]["period_coal_t"], f["kpis"]["period_waste_t"], f["kpis"]["period_total_t"],
                            f["kpis"]["period_strip_ratio"] if f["kpis"]["period_strip_ratio"] is not None else "",
                            f["kpis"]["pct_complete"],
                        ]
                        for f in b["playback"]["period_frames"]
                    ],
                ),
            )
            zf.writestr(
                "tasks.csv",
                _csv_bytes(
                    ["task_id", "period_id", "area_id", "resource_id", "task_type", "planned_tonnes", "duration_hours", "status"],
                    [
                        [
                            t.task_id, t.period_id or "", t.activity_area_id or "", t.resource_id or "",
                            t.task_type or "", float(t.planned_quantity or 0.0),
                            b["task_duration_map"].get(t.task_id, float(t.duration_hours or 0.0)), t.status or "",
                        ]
                        for t in b["tasks"]
                    ],
                ),
            )
            zf.writestr(
                "bench_summary.csv",
                _csv_bytes(
                    ["bench_level", "area_count", "task_count", "coal_t", "waste_t", "total_t", "strip_ratio"],
                    [
                        [
                            r["bench_level"], r["area_count"], r["task_count"], r["coal_t"],
                            r["waste_t"], r["total_t"], r["strip_ratio"] if r["strip_ratio"] is not None else "",
                        ]
                        for r in b["bench_rows"]
                    ],
                ),
            )
            zf.writestr(
                "flows.csv",
                _csv_bytes(
                    ["period_id", "from_node", "to_node", "tonnes", "cost", "benefit", "net_value"],
                    [
                        [
                            fl.period_id or "",
                            b["node_map"].get(fl.from_node_id, fl.from_node_id or ""),
                            b["node_map"].get(fl.to_node_id, fl.to_node_id or ""),
                            float(fl.tonnes or 0.0), float(fl.cost or 0.0),
                            float(fl.benefit or 0.0), float(fl.net_value or 0.0),
                        ]
                        for fl in b["flows"]
                    ],
                ),
            )
            zf.writestr(
                "decisions.csv",
                _csv_bytes(
                    ["explanation_id", "period_id", "decision_type", "summary_text", "total_penalty"],
                    [
                        [d.explanation_id, d.period_id or "", d.decision_type, d.summary_text or "", float(d.total_penalty or 0.0)]
                        for d in b["decisions"]
                    ],
                ),
            )
            inv_rows = []
            for f in b["playback"]["period_frames"]:
                for nid, st in f["stockpile_balances"].items():
                    util_val = st["utilization_pct"] if st["utilization_pct"] is not None else ""
                    inv_rows.append([f["period_id"], nid, st["opening_tonnes"], st["additions_tonnes"], st["reclaim_tonnes"], st["closing_tonnes"], util_val])
            zf.writestr(
                "inventory.csv",
                _csv_bytes(["period_id", "node_id", "opening_t", "additions_t", "reclaim_t", "closing_t", "util_pct"], inv_rows),
            )
            exported_files = ["periods.csv", "tasks.csv", "bench_summary.csv", "flows.csv", "inventory.csv", "decisions.csv"]
            if b["wp_ops"]:
                zf.writestr(
                    "chpp.csv",
                    _csv_bytes(
                        ["period_id", "plant_node_id", "feed_t", "product_t", "reject_t", "yield_pct", "cutpoint_rd"],
                        [
                            [
                                op.period_id or "",
                                op.plant_node_id or "",
                                float(getattr(op, "feed_tonnes", None) or 0.0),
                                float(op.product_tonnes or 0.0),
                                float(op.reject_tonnes or 0.0),
                                round(
                                    float(op.product_tonnes or 0.0) / float(getattr(op, "feed_tonnes", None) or 0.0) * 100.0,
                                    2,
                                )
                                if float(getattr(op, "feed_tonnes", None) or 0.0) > 0
                                else 0.0,
                                op.selected_rd_cutpoint if op.selected_rd_cutpoint is not None else "",
                            ]
                            for op in b["wp_ops"]
                        ],
                    ),
                )
                exported_files.append("chpp.csv")
            if b["shifts"]:
                zf.writestr(
                    "shifts.csv",
                    _csv_bytes(
                        ["period_id", "schedule_version_id", "shifts_scope", "equipment_unit", "status", "productive_hours"],
                        [
                            [
                                sh.period_id or "",
                                sh.schedule_version_id or "",
                                b.get("shifts_scope", "none"),
                                b["equip_map"].get(sh.equipment_unit_id, sh.equipment_unit_id or ""),
                                sh.status or "",
                                float(sh.planned_productive_hours or 0.0),
                            ]
                            for sh in b["shifts"]
                        ],
                    ),
                )
                exported_files.append("shifts.csv")
            zf.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "schedule_version_id": b["version"].version_id,
                        "schedule_version_name": b["version"].name,
                        "generated_at": b["generated_at"],
                        "period_filter": b.get("period_filter"),
                        "area_progress_scope": b.get("area_progress_scope", "canonical_full_schedule"),
                        "period_kpis_scope": b.get("period_kpis_scope", "full_schedule"),
                        "shifts_scope": b.get("shifts_scope", "none"),
                        "excluded_untagged_shift_count": b.get("excluded_untagged_shift_count", 0),
                        "kpis": b["kpis"],
                        "files": exported_files,
                    },
                    indent=2,
                ),
            )
        return buf.getvalue()
