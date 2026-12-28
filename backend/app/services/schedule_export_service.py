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
    for a in areas:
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

        if period_ids:
            pset = set(period_ids)
            pb["periods"] = [p for p in pb["periods"] if p["period_id"] in pset]
            pb["period_frames"] = [f for f in pb["period_frames"] if f["period_id"] in pset]

        tasks_q = self.db.query(Task).filter(Task.schedule_version_id == version_id)
        if period_ids:
            tasks_q = tasks_q.filter(Task.period_id.in_(period_ids))
        tasks = tasks_q.all()

        resources = {r.resource_id: r for r in self.db.query(Resource).filter(Resource.site_id == sv.site_id).all()}
        flows = self.db.query(FlowResult).filter(FlowResult.schedule_version_id == version_id).all()
        decs = self.db.query(DecisionExplanation).filter(DecisionExplanation.schedule_version_id == version_id).all()
        node_map = {
            n.node_id: n.name
            for n in (
                self.db.query(FlowNode)
                .join(FlowNetwork, FlowNode.network_id == FlowNetwork.network_id)
                .filter(FlowNetwork.site_id == sv.site_id)
                .all()
            )
        }
        wp_ops = (
            self.db.query(WashPlantOperatingPoint)
            .filter(WashPlantOperatingPoint.schedule_version_id == version_id)
            .all()
            if include_chpp
            else []
        )
        shifts = (
            self.db.query(ShiftAssignment)
            .filter(ShiftAssignment.site_id == sv.site_id)
            .all()
            if include_shifts
            else []
        )
        equip = {
            e.unit_id: f"{e.unit_code} ({e.name})"
            for e in self.db.query(EquipmentUnit).filter(EquipmentUnit.site_id == sv.site_id).all()
        }

        # Bench summary
        area_map = {a["area_id"]: a for a in pb["areas"]}
        bench_agg: Dict[str, Dict[str, Any]] = {}
        for t in tasks:
            a = area_map.get(t.activity_area_id)
            bl = a["bench_level"] if a else "Unassigned"
            is_c = bool((t.kpi_tags or {}).get("is_coal")) if isinstance(t.kpi_tags, dict) and "is_coal" in t.kpi_tags else bool(a and a["is_coal"])
            qty = max(0.0, float(t.planned_quantity or 0.0))
            rec = bench_agg.setdefault(bl, {"bench_level": bl, "coal_t": 0.0, "waste_t": 0.0, "task_count": 0, "areas": set()})
            if is_c:
                rec["coal_t"] += qty
            else:
                rec["waste_t"] += qty
            rec["task_count"] += 1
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
            }
            for v in sorted(bench_agg.values(), key=lambda x: x["bench_level"], reverse=True)
        ]

        coal_total = sum(float(f["kpis"]["period_coal_t"]) for f in pb["period_frames"])
        waste_total = sum(float(f["kpis"]["period_waste_t"]) for f in pb["period_frames"])
        return {
            "version": sv,
            "site": site,
            "playback": pb,
            "tasks": tasks,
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
                "area_count": len(pb["areas"]),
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
        areas = pb["areas"]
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
                            "polygon": a["polygon"],
                        }
                        for a in areas
                    ],
                    "frames": [
                        {
                            "name": f["period_name"],
                            "kpis": f["kpis"],
                            "states": {aid: st["state"] for aid, st in f["area_states"].items()},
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
            meta_lines=[
                f"<strong>Site:</strong> {_esc(site_name)} &middot; <strong>Status:</strong> {_esc(sv.status)} &middot; <strong>Generated:</strong> {_esc(b['generated_at'][:19])} UTC"
            ],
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
        areas = pb["areas"]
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
                        meta_lines=[f"Site: {_esc(site_name)} · Status: {_esc(sv.status)}"],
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
            ws.freeze_panes = ws.cell(row=row_idx + 1, column=1)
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
                f["kpis"]["period_strip_ratio"] if f["kpis"]["period_strip_ratio"] is not None else 0.0,
                f["kpis"]["cum_total_t"],
                f["kpis"]["pct_complete"],
            ])
        if frames:
            nrows = len(frames) + 1
            def _make_stacked_bar():
                ch = BarChart()
                ch.type = "col"
                ch.grouping = "stacked"
                ch.overlap = 100
                ch.title = "Coal vs Waste by Period (t)"
                ch.add_data(Reference(ws2, min_col=4, max_col=5, min_row=1, max_row=nrows), titles_from_data=True)
                ch.set_categories(Reference(ws2, min_col=1, min_row=2, max_row=nrows))
                ch.height = 9
                ch.width = 18
                return ch

            ws2.add_chart(_make_stacked_bar(), "K2")
            ws1.add_chart(_make_stacked_bar(), "D2")

            sr_line = LineChart()
            sr_line.title = "Cumulative % Complete"
            sr_line.add_data(Reference(ws2, min_col=9, max_col=9, min_row=1, max_row=nrows), titles_from_data=True)
            sr_line.set_categories(Reference(ws2, min_col=1, min_row=2, max_row=nrows))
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
                float(t.duration_hours or 0.0),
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
        ws7 = wb.create_sheet("7. Shift & Equipment")
        _safe_append(ws7, ["Period ID", "Equipment Unit", "Status", "Productive Hours"])
        _style_header(ws7, 1, 4)
        for sh in b["shifts"]:
            _safe_append(ws7, [
                sh.period_id or "",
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

        doc = ezdxf.new("R2010")
        msp = doc.modelspace()
        pb = b["playback"]
        last_frame = pb["period_frames"][-1] if pb["period_frames"] else None

        for a in pb["areas"]:
            poly = a.get("polygon") or []
            if len(poly) < 3:
                continue
            st = (last_frame["area_states"].get(a["area_id"]) if last_frame else {}) or {}
            p_idx = st.get("first_mined_period_idx")
            mat_tag = "COAL" if a["is_coal"] else "WASTE"
            layer_name = f"SCHED_P{(p_idx + 1):02d}_{mat_tag}" if p_idx is not None else f"SCHED_UNSCHED_{mat_tag}"
            if layer_name not in doc.layers:
                doc.layers.add(layer_name, color=40 if a["is_coal"] else 140)
            z_top = float(a["top_rl"])
            pts_2d = [(float(p[0]), float(p[1])) for p in poly]
            msp.add_lwpolyline(pts_2d, close=True, dxfattribs={"layer": layer_name, "elevation": z_top})
            cx = sum(p[0] for p in pts_2d) / len(pts_2d)
            cy = sum(p[1] for p in pts_2d) / len(pts_2d)
            safe_dxf_text = re.sub(r"[\r\n\x00-\x1f\x7f]+", " ", f"{a['name']} ({a['bench_level']})").strip()
            msp.add_text(
                safe_dxf_text,
                height=3.0,
                dxfattribs={"layer": layer_name, "insert": (cx, cy, z_top)},
            )

        sbuf = io.StringIO()
        doc.write(sbuf)
        return sbuf.getvalue().encode("utf-8")

    def _render_geojson(self, b: Dict[str, Any]) -> bytes:
        pb = b["playback"]
        last_frame = pb["period_frames"][-1] if pb["period_frames"] else None
        features = []
        for a in pb["areas"]:
            poly = a.get("polygon") or []
            if len(poly) < 3:
                continue
            ring = [[float(p[0]), float(p[1])] for p in poly]
            if ring[0] != ring[-1]:
                ring.append(list(ring[0]))
            st = (last_frame["area_states"].get(a["area_id"]) if last_frame else {}) or {}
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
                    "planned_tonnes": a["total_planned_tonnes"],
                    "first_period_idx": st.get("first_mined_period_idx"),
                    "last_period_idx": st.get("last_mined_period_idx"),
                    "ash_pct": st.get("ash_pct"),
                    "cv_mj_kg": st.get("cv_mj_kg"),
                },
            })
        fc = {
            "type": "FeatureCollection",
            "name": b["version"].name,
            "features": features,
        }
        return json.dumps(fc, indent=2).encode("utf-8")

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
            period_uid_map[p["period_id"]] = p_uid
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
                hrs = int(round(float(task.duration_hours or p["duration_hours"] or 8)))
                ET.SubElement(c_el, f"{{{ns}}}Duration").text = f"PT{max(1, hrs)}H0M0S"
                if p["start_datetime"]:
                    ET.SubElement(c_el, f"{{{ns}}}Start").text = p["start_datetime"][:19]
                if p["end_datetime"]:
                    ET.SubElement(c_el, f"{{{ns}}}Finish").text = p["end_datetime"][:19]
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
                            float(t.duration_hours or 0.0), t.status or "",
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
                    inv_rows.append([f["period_id"], nid, st["opening_tonnes"], st["additions_tonnes"], st["reclaim_tonnes"], st["closing_tonnes"], st["utilization_pct"] or ""])
            zf.writestr(
                "inventory.csv",
                _csv_bytes(["period_id", "node_id", "opening_t", "additions_t", "reclaim_t", "closing_t", "util_pct"], inv_rows),
            )
            zf.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "schedule_version_id": b["version"].version_id,
                        "schedule_version_name": b["version"].name,
                        "generated_at": b["generated_at"],
                        "kpis": b["kpis"],
                        "files": ["periods.csv", "tasks.csv", "bench_summary.csv", "flows.csv", "inventory.csv", "decisions.csv"],
                    },
                    indent=2,
                ),
            )
        return buf.getvalue()
