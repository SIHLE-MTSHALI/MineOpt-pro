"""
Reporting Router - API endpoints for report generation and export

Provides endpoints for:
- Dashboard statistics
- Report generation (multiple types)
- Full report pack generation
- Export in JSON, CSV, HTML formats
"""

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse, HTMLResponse
from sqlalchemy.orm import Session
from sqlalchemy import func
from ..database import get_db
from ..domain import models_scheduling, models_resource, models_calendar
from ..services.compliance_report_service import ComplianceReportService
from ..services.report_branding import REPORT_BRAND_CSS, render_brand_footer, render_brand_header
from ..services.report_generator_service import ReportGeneratorService
from ..services.security import UserContext, get_current_user
from pydantic import BaseModel
from typing import List, Dict, Any, Optional

router = APIRouter(prefix="/reporting", tags=["Reporting"])


# =============================================================================
# Query Builder Endpoints
# =============================================================================

@router.get("/tables")
def get_available_tables(db: Session = Depends(get_db)):
    """Get list of available database tables for Query Builder."""
    return [
        {
            "tableName": "tasks",
            "columnCount": 8,
            "columns": [
                {"columnName": "task_id", "dataType": "string"},
                {"columnName": "resource_id", "dataType": "string"},
                {"columnName": "planned_quantity", "dataType": "number"},
                {"columnName": "actual_quantity", "dataType": "number"},
                {"columnName": "period_id", "dataType": "string"},
                {"columnName": "status", "dataType": "string"},
                {"columnName": "created_at", "dataType": "datetime"},
                {"columnName": "activity_area_id", "dataType": "string"}
            ]
        },
        {
            "tableName": "schedule_versions",
            "columnCount": 5,
            "columns": [
                {"columnName": "version_id", "dataType": "string"},
                {"columnName": "site_id", "dataType": "string"},
                {"columnName": "name", "dataType": "string"},
                {"columnName": "status", "dataType": "string"},
                {"columnName": "created_at", "dataType": "datetime"}
            ]
        },
        {
            "tableName": "resources",
            "columnCount": 6,
            "columns": [
                {"columnName": "resource_id", "dataType": "string"},
                {"columnName": "name", "dataType": "string"},
                {"columnName": "resource_type", "dataType": "string"},
                {"columnName": "base_rate", "dataType": "number"},
                {"columnName": "cost_per_hour", "dataType": "number"},
                {"columnName": "site_id", "dataType": "string"}
            ]
        },
        {
            "tableName": "activity_areas",
            "columnCount": 6,
            "columns": [
                {"columnName": "area_id", "dataType": "string"},
                {"columnName": "name", "dataType": "string"},
                {"columnName": "bench_level", "dataType": "string"},
                {"columnName": "elevation_rl", "dataType": "number"},
                {"columnName": "priority", "dataType": "number"},
                {"columnName": "is_locked", "dataType": "boolean"}
            ]
        },
        {
            "tableName": "periods",
            "columnCount": 5,
            "columns": [
                {"columnName": "period_id", "dataType": "string"},
                {"columnName": "calendar_id", "dataType": "string"},
                {"columnName": "start_datetime", "dataType": "datetime"},
                {"columnName": "end_datetime", "dataType": "datetime"},
                {"columnName": "group_shift", "dataType": "string"}
            ]
        },
        {
            "tableName": "flow_nodes",
            "columnCount": 5,
            "columns": [
                {"columnName": "node_id", "dataType": "string"},
                {"columnName": "name", "dataType": "string"},
                {"columnName": "node_type", "dataType": "string"},
                {"columnName": "capacity", "dataType": "number"},
                {"columnName": "network_id", "dataType": "string"}
            ]
        }
    ]


@router.post("/query")
def execute_query(
    query: dict,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Execute a bounded, site-scoped query against allowlisted reporting tables."""
    from ..services.security import filter_query_by_site

    table_name = query.get("from_table", "tasks")
    columns = query.get("select_columns", ["*"])
    raw_limit = query.get("limit", 100)
    try:
        limit = max(1, min(500, int(raw_limit)))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="limit must be an integer between 1 and 500") from exc

    allowed_tables = {
        "tasks": (
            models_scheduling.Task,
            [
                "task_id", "schedule_version_id", "period_id", "resource_id",
                "activity_area_id", "activity_id", "material_type_id",
                "planned_quantity", "planned_duration_hours", "task_type", "status",
            ],
        ),
        "schedule_versions": (
            models_scheduling.ScheduleVersion,
            ["version_id", "site_id", "name", "status", "created_at", "published_at"],
        ),
        "resources": (
            models_resource.Resource,
            ["resource_id", "site_id", "name", "resource_type", "base_rate", "base_rate_units", "hourly_cost"],
        ),
        "activity_areas": (
            models_resource.ActivityArea,
            ["area_id", "site_id", "name", "bench_level", "phase_name", "is_active"],
        ),
        "periods": (
            models_calendar.Period,
            ["period_id", "calendar_id", "name", "start_datetime", "end_datetime", "duration_hours", "is_working_period"],
        ),
    }

    if table_name not in allowed_tables:
        raise HTTPException(status_code=400, detail=f"Table '{table_name}' not available")

    model, allowed_cols = allowed_tables[table_name]
    if not isinstance(columns, list) or not columns:
        raise HTTPException(status_code=400, detail="select_columns must be a non-empty list")
    if columns == ["*"]:
        selected_cols = allowed_cols
    else:
        bad_cols = [c for c in columns if c not in allowed_cols]
        if bad_cols:
            raise HTTPException(status_code=400, detail=f"Disallowed columns: {bad_cols}")
        selected_cols = list(columns)

    q = db.query(model)
    if table_name == "tasks":
        q = filter_query_by_site(
            q.join(
                models_scheduling.ScheduleVersion,
                models_scheduling.Task.schedule_version_id == models_scheduling.ScheduleVersion.version_id,
            ),
            models_scheduling.ScheduleVersion.site_id,
            current_user,
        )
    elif table_name == "periods":
        q = filter_query_by_site(
            q.join(
                models_calendar.Calendar,
                models_calendar.Period.calendar_id == models_calendar.Calendar.calendar_id,
            ),
            models_calendar.Calendar.site_id,
            current_user,
        )
    else:
        q = filter_query_by_site(q, model.site_id, current_user)

    results = q.limit(limit).all()

    rows = []
    for r in results:
        row = {}
        for col in selected_cols:
            val = getattr(r, col, None)
            if hasattr(val, "isoformat"):
                val = val.isoformat()
            row[col] = val
        rows.append(row)

    return {
        "columns": selected_cols,
        "rows": rows,
        "rowCount": len(rows),
    }


# =============================================================================
# Pydantic Models
# =============================================================================

class ReportRequest(BaseModel):
    """Request for generating a report."""
    schedule_version_id: str
    period_ids: Optional[List[str]] = None
    options: Optional[Dict] = None


class ReportPackRequest(BaseModel):
    """Request for generating full report pack."""
    schedule_version_id: str
    period_ids: Optional[List[str]] = None


class ComplianceReportRequest(BaseModel):
    """Request for generating SAMREC (2016) / JORC (2012) compliance report."""
    standard: str = "DUAL_JORC_SAMREC"
    format: str = "json"
    schedule_version_id: Optional[str] = None
    cp_metadata: Optional[Dict[str, Any]] = None
    modifying_overrides: Optional[Dict[str, Any]] = None
    section_overrides: Optional[Dict[str, str]] = None


# =============================================================================
# Dashboard Statistics (Legacy)
# =============================================================================

@router.get("/dashboard/{schedule_version_id}")
def get_dashboard_stats(schedule_version_id: str, db: Session = Depends(get_db)):
    """Get dashboard statistics for a schedule version."""
    tasks = db.query(models_scheduling.Task)\
        .filter(models_scheduling.Task.schedule_version_id == schedule_version_id)\
        .all()
    
    total_tons = 0
    coal_tons = 0
    waste_tons = 0
    
    area_ids = [t.activity_area_id for t in tasks if t.activity_area_id]
    areas = (
        db.query(models_resource.ActivityArea)
        .filter(models_resource.ActivityArea.area_id.in_(area_ids))
        .all()
        if area_ids
        else []
    )
    area_map = {a.area_id: a for a in areas}

    mat_ids = [t.material_type_id for t in tasks if t.material_type_id]
    mats = (
        db.query(models_resource.MaterialType)
        .filter(models_resource.MaterialType.material_type_id.in_(mat_ids))
        .all()
        if mat_ids
        else []
    )
    mat_map = {m.material_type_id: m for m in mats}

    period_ids = [t.period_id for t in tasks if t.period_id]
    periods = (
        db.query(models_calendar.Period)
        .filter(models_calendar.Period.period_id.in_(period_ids))
        .all()
        if period_ids
        else []
    )
    period_map = {p.period_id: p for p in periods}

    production_by_period: Dict[str, Dict[str, Any]] = {}

    for task in tasks:
        qty = task.planned_quantity or 0
        total_tons += qty

        from ..services.budget_service import _parse_strict_bool

        is_coal = False
        if isinstance(task.kpi_tags, dict) and "is_coal" in task.kpi_tags:
            parsed_coal = _parse_strict_bool(task.kpi_tags["is_coal"])
            is_coal = bool(parsed_coal) if parsed_coal is not None else False
        elif task.material_type_id and task.material_type_id in mat_map:
            m = mat_map[task.material_type_id]
            cat_name = f"{m.category or ''} {m.name or ''}".lower()
            is_coal = any(k in cat_name for k in ("coal", "ore", "rom", "seam"))
        elif task.activity_area_id and task.activity_area_id in area_map:
            area = area_map[task.activity_area_id]
            if area.slice_states and len(area.slice_states) > 0:
                first_sl = area.slice_states[0] if isinstance(area.slice_states[0], dict) else {}
                mat_name = str(first_sl.get("material_name", first_sl.get("material_type", ""))).lower()
                if any(k in mat_name for k in ("coal", "ore", "rom")):
                    is_coal = True
        
        if is_coal:
            coal_tons += qty
        else:
            waste_tons += qty
            
        p_id = task.period_id
        if p_id and p_id in period_map:
            period = period_map[p_id]
            p_label = f"{period.group_day} {period.group_shift}"
            
            if p_label not in production_by_period:
                production_by_period[p_label] = {
                    "name": p_label, "coal": 0, "waste": 0, 
                    "total": 0, "sort_dt": period.start_datetime
                }
            
            production_by_period[p_label]["total"] += qty
            if is_coal:
                production_by_period[p_label]["coal"] += qty
            else:
                production_by_period[p_label]["waste"] += qty
                
    stipping_ratio = round(waste_tons / coal_tons, 2) if coal_tons > 0 else 0
    sorted_periods = sorted(production_by_period.values(), key=lambda x: x["sort_dt"])
    chart_data = [{k:v for k,v in item.items() if k != 'sort_dt'} for item in sorted_periods]

    return {
        "total_tons": total_tons,
        "coal_tons": coal_tons,
        "waste_tons": waste_tons,
        "stripping_ratio": stipping_ratio,
        "chart_data": chart_data
    }


# =============================================================================
# Report Generation Endpoints
# =============================================================================

@router.get("/types")
def get_report_types():
    """Get list of available report types."""
    return {
        "report_types": [
            {"type": "daily_summary", "name": "Daily Plan Summary"},
            {"type": "shift_plan", "name": "Shift Plan Document"},
            {"type": "equipment_utilisation", "name": "Equipment Utilisation Report"},
            {"type": "production_by_material", "name": "Production by Material/Seam"},
            {"type": "haulage_routes", "name": "Haulage Route Tonnes Report"},
            {"type": "stockpile_balance", "name": "ROM & Product Stockpile Balance"},
            {"type": "plant_performance", "name": "Plant Performance Report"},
            {"type": "quality_compliance", "name": "Quality Compliance Report"},
            {"type": "planned_vs_actual", "name": "Planned vs Actual Reconciliation"}
        ]
    }


@router.post("/generate/{report_type}")
def generate_report(
    report_type: str,
    request: ReportRequest,
    db: Session = Depends(get_db)
):
    """Generate a specific report type."""
    service = ReportGeneratorService(db)
    report = service.generate_report(
        report_type=report_type,
        schedule_version_id=request.schedule_version_id,
        period_ids=request.period_ids,
        options=request.options
    )
    
    return {
        "metadata": {
            "report_id": report.metadata.report_id,
            "report_type": report.metadata.report_type,
            "title": report.metadata.title,
            "generated_at": report.metadata.generated_at
        },
        "sections": [
            {
                "section_id": s.section_id,
                "title": s.title,
                "content_type": s.content_type,
                "data": s.data
            }
            for s in report.sections
        ],
        "summary": report.summary
    }


@router.post("/pack")
def generate_report_pack(
    request: ReportPackRequest,
    db: Session = Depends(get_db)
):
    """Generate full report pack with all standard reports."""
    service = ReportGeneratorService(db)
    reports = service.generate_full_pack(
        schedule_version_id=request.schedule_version_id,
        period_ids=request.period_ids
    )
    
    return {
        "pack_id": f"pack-{request.schedule_version_id[:8]}",
        "report_count": len(reports),
        "reports": [
            {
                "report_type": r.metadata.report_type,
                "title": r.metadata.title,
                "section_count": len(r.sections),
                "summary": r.summary
            }
            for r in reports
        ]
    }


# =============================================================================
# Export Endpoints
# =============================================================================

ALLOWED_REPORT_TYPES = {
    "daily_summary",
    "shift_plan",
    "equipment_utilisation",
    "production_by_material",
    "haulage_routes",
    "stockpile_balance",
    "plant_performance",
    "quality_compliance",
    "planned_vs_actual",
}


def _validate_report_type(report_type: str) -> str:
    if report_type not in ALLOWED_REPORT_TYPES:
        raise HTTPException(status_code=400, detail="Unsupported report type")
    return report_type


@router.post("/export/json/{report_type}")
def export_report_json(
    report_type: str,
    request: ReportRequest,
    db: Session = Depends(get_db)
):
    """Export a report as JSON."""
    safe_type = _validate_report_type(report_type)
    service = ReportGeneratorService(db)
    report = service.generate_report(
        report_type=safe_type,
        schedule_version_id=request.schedule_version_id,
        period_ids=request.period_ids
    )
    
    json_content = service.export_to_json(report)
    return PlainTextResponse(
        content=json_content,
        media_type="application/json",
        headers={"Content-Disposition": f"attachment; filename={safe_type}.json"}
    )


@router.post("/export/csv/{report_type}")
def export_report_csv(
    report_type: str,
    request: ReportRequest,
    db: Session = Depends(get_db)
):
    """Export a report as CSV."""
    safe_type = _validate_report_type(report_type)
    service = ReportGeneratorService(db)
    report = service.generate_report(
        report_type=safe_type,
        schedule_version_id=request.schedule_version_id,
        period_ids=request.period_ids
    )
    
    csv_content = service.export_to_csv(report)
    return PlainTextResponse(
        content=csv_content,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={safe_type}.csv"}
    )


@router.post("/export/html/{report_type}")
def export_report_html(
    report_type: str,
    request: ReportRequest,
    db: Session = Depends(get_db)
):
    """Export a report as HTML (for PDF conversion)."""
    safe_type = _validate_report_type(report_type)
    service = ReportGeneratorService(db)
    report = service.generate_report(
        report_type=safe_type,
        schedule_version_id=request.schedule_version_id,
        period_ids=request.period_ids
    )
    
    html_content = service.export_to_html(report)
    return HTMLResponse(content=html_content)


@router.post("/export/pdf/{report_type}")
def export_report_pdf(
    report_type: str,
    request: ReportRequest,
    db: Session = Depends(get_db)
):
    """
    Export a report as PDF.
    
    Generates a professionally styled PDF document suitable for printing.
    Requires WeasyPrint to be installed.
    """
    from fastapi.responses import Response
    
    safe_type = _validate_report_type(report_type)
    service = ReportGeneratorService(db)
    report = service.generate_report(
        report_type=safe_type,
        schedule_version_id=request.schedule_version_id,
        period_ids=request.period_ids,
        options=request.options
    )
    
    try:
        pdf_bytes = service.export_to_pdf(report)
    except ImportError:
        raise HTTPException(
            status_code=501,
            detail="PDF export not available. WeasyPrint is not installed."
        )
    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Failed to generate PDF report"
        )
    
    safe_ver = "".join(c for c in request.schedule_version_id[:8] if c.isalnum() or c in "-_") or "report"
    filename = f"{safe_type}_{safe_ver}.pdf"
    
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


# =============================================================================
# Quick Summary Endpoints
# =============================================================================

@router.get("/summary/production/{schedule_version_id}")
def get_production_summary(schedule_version_id: str, db: Session = Depends(get_db)):
    """Get quick production summary."""
    service = ReportGeneratorService(db)
    report = service.generate_report(
        'production_by_material', schedule_version_id, None, None
    )
    return report.summary


@router.get("/summary/equipment/{schedule_version_id}")
def get_equipment_summary(schedule_version_id: str, db: Session = Depends(get_db)):
    """Get quick equipment utilisation summary."""
    service = ReportGeneratorService(db)
    report = service.generate_report(
        'equipment_utilisation', schedule_version_id, None, None
    )
    return report.summary


@router.get("/summary/plant/{schedule_version_id}")
def get_plant_summary(schedule_version_id: str, db: Session = Depends(get_db)):
    """Get quick plant performance summary."""
    service = ReportGeneratorService(db)
    report = service.generate_report(
        'plant_performance', schedule_version_id, None, None
    )
    return report.summary


@router.get("/site/{site_id}/executive-pack")
def get_executive_pack(
    site_id: str,
    schedule_version_id: Optional[str] = Query(default=None),
    format: str = Query("json", pattern="^(json|html|csv)$"),
    db: Session = Depends(get_db),
):
    """Generate a consolidated Executive Mine Plan Pack across geology, scheduling, haulage, CHPP, and reconciliation."""
    from datetime import datetime, timezone
    import html as html_lib
    from ..domain.models_borehole import BoreholeCollar
    from ..domain.models_core import Site
    from ..domain.models_surface import Surface
    from ..domain.models_wash_table import WashPlantOperatingPoint
    from ..services.haulage_service import HaulageService
    from ..services.reconciliation_service import ReconciliationService

    site = db.query(Site).filter(Site.site_id == site_id).first()
    if not site:
        raise HTTPException(status_code=404, detail="Site not found")

    sv = None
    if schedule_version_id:
        sv = (
            db.query(models_scheduling.ScheduleVersion)
            .filter(models_scheduling.ScheduleVersion.version_id == schedule_version_id)
            .first()
        )
    if not sv:
        sv = (
            db.query(models_scheduling.ScheduleVersion)
            .filter(models_scheduling.ScheduleVersion.site_id == site_id)
            .order_by(models_scheduling.ScheduleVersion.created_at.desc())
            .first()
        )

    tasks = (
        db.query(models_scheduling.Task)
        .filter(models_scheduling.Task.schedule_version_id == sv.version_id)
        .all()
        if sv
        else []
    )
    total_t = sum(float(t.planned_quantity or 0.0) for t in tasks)
    coal_t = sum(float(t.planned_quantity or 0.0) for t in tasks if (t.kpi_tags or {}).get("is_coal"))
    waste_t = max(0.0, total_t - coal_t)
    sr = round(waste_t / coal_t, 3) if coal_t > 0 else None

    haul = HaulageService(db).size_site_truck_fleet(
        site_id=site_id, schedule_version_id=sv.version_id if sv else None
    )
    wp_ops = (
        db.query(WashPlantOperatingPoint)
        .filter(WashPlantOperatingPoint.schedule_version_id == sv.version_id)
        .all()
        if sv
        else []
    )
    recon = ReconciliationService(db).compute_kpis(
        site_id=site_id, schedule_version_id=sv.version_id if sv else None
    )

    pack = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "site": {"site_id": site.site_id, "name": site.name, "crs_epsg": site.crs_epsg},
        "geology_inventory": {
            "boreholes": db.query(BoreholeCollar).filter(BoreholeCollar.site_id == site_id).count(),
            "surfaces": db.query(Surface).filter(Surface.site_id == site_id).count(),
        },
        "schedule": {
            "version_id": sv.version_id if sv else None,
            "version_name": sv.name if sv else None,
            "status": sv.status if sv else None,
            "task_count": len(tasks),
            "total_tonnes": round(total_t, 2),
            "coal_tonnes": round(coal_t, 2),
            "waste_tonnes": round(waste_t, 2),
            "stripping_ratio": sr,
        },
        "haulage": {
            "peak_trucks_required": haul.get("peak_trucks_required", 0),
            "total_haulage_cost": haul.get("total_haulage_cost", 0.0),
            "route_name": haul.get("route_name"),
        },
        "chpp": {
            "operating_points": len(wp_ops),
            "total_product_tonnes": round(sum(float(o.product_tonnes or 0.0) for o in wp_ops), 2),
            "total_reject_tonnes": round(sum(float(o.reject_tonnes or 0.0) for o in wp_ops), 2),
        },
        "reconciliation": {
            "f1_model_to_mine": recon.get("f1_model_to_mine"),
            "f2_mine_to_plant": recon.get("f2_mine_to_plant"),
            "f3_model_to_plant": recon.get("f3_model_to_plant"),
            "spatial_compliance_pct": recon.get("spatial_compliance_pct"),
        },
    }

    if format == "json":
        return pack

    if format == "csv":
        from ..services.csv_safety import sanitize_csv_cell
        import csv as _csv
        import io as _io

        buf = _io.StringIO()
        w = _csv.writer(buf)
        raw_rows = [
            ["Section", "Metric", "Value"],
            ["Site", "Name", pack["site"]["name"]],
            ["Geology", "Boreholes", pack["geology_inventory"]["boreholes"]],
            ["Geology", "Surfaces", pack["geology_inventory"]["surfaces"]],
            ["Schedule", "Version", pack["schedule"]["version_name"] or "None"],
            ["Schedule", "Total Tonnes", pack["schedule"]["total_tonnes"]],
            ["Schedule", "Coal Tonnes", pack["schedule"]["coal_tonnes"]],
            ["Schedule", "Waste Tonnes", pack["schedule"]["waste_tonnes"]],
            ["Schedule", "Stripping Ratio", pack["schedule"]["stripping_ratio"] or ""],
            ["Haulage", "Peak Trucks", pack["haulage"]["peak_trucks_required"]],
            ["Haulage", "Total Cost", pack["haulage"]["total_haulage_cost"]],
            ["CHPP", "Product Tonnes", pack["chpp"]["total_product_tonnes"]],
            ["Reconciliation", "F1 Model-to-Mine", pack["reconciliation"]["f1_model_to_mine"] or ""],
            ["Reconciliation", "F2 Mine-to-Plant", pack["reconciliation"]["f2_mine_to_plant"] or ""],
            ["Reconciliation", "F3 Model-to-Plant", pack["reconciliation"]["f3_model_to_plant"] or ""],
        ]
        for rr in raw_rows:
            w.writerow([sanitize_csv_cell(c) for c in rr])
        return PlainTextResponse(
            content=buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename=executive_pack_{site_id[:8]}.csv"},
        )

    site_name = html_lib.escape(pack["site"]["name"])
    header_html = render_brand_header(
        title=f"Executive Mine Planning Pack — {pack['site']['name']}",
        category="Executive Operations Pack",
        meta_lines=[
            f"<strong>Generated:</strong> {html_lib.escape(str(pack['generated_at']))} &middot; <strong>Schedule Version:</strong> {html_lib.escape(str(pack['schedule']['version_name'] or 'None'))}"
        ],
        doc_ref=f"Site {site_id[:8].upper()}",
    )
    footer_html = render_brand_footer(f"Schedule: {pack['schedule']['version_name'] or 'Baseline'}")
    html_doc = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>MineOpt Pro Executive Pack — {site_name}</title>
<style>@page {{ size: A4; margin: 14mm; }} {REPORT_BRAND_CSS}</style></head>
<body>{header_html}
<h2>1. Geology & Spatial Inventory</h2>
<table><tr><th>Boreholes</th><th>Surfaces</th></tr>
<tr><td>{pack['geology_inventory']['boreholes']}</td><td>{pack['geology_inventory']['surfaces']}</td></tr></table>
<h2>2. Production Schedule & Haulage</h2>
<table><tr><th>Total (t)</th><th>Coal (t)</th><th>Waste (t)</th><th>Stripping Ratio</th><th>Peak Haul Trucks</th></tr>
<tr><td class="n">{pack['schedule']['total_tonnes']:,.1f}</td><td class="n">{pack['schedule']['coal_tonnes']:,.1f}</td>
<td class="n">{pack['schedule']['waste_tonnes']:,.1f}</td><td class="n">{pack['schedule']['stripping_ratio'] or '—'}</td>
<td class="n">{pack['haulage']['peak_trucks_required']}</td></tr></table>
<h2>3. CHPP & Reconciliation (F1 / F2 / F3)</h2>
<table><tr><th>CHPP Product (t)</th><th>CHPP Reject (t)</th><th>F1 Model-to-Mine</th><th>F2 Mine-to-Plant</th><th>F3 Overall</th></tr>
<tr><td class="n">{pack['chpp']['total_product_tonnes']:,.1f}</td><td class="n">{pack['chpp']['total_reject_tonnes']:,.1f}</td>
<td class="n">{pack['reconciliation']['f1_model_to_mine'] or '—'}</td>
<td class="n">{pack['reconciliation']['f2_mine_to_plant'] or '—'}</td>
<td class="n">{pack['reconciliation']['f3_model_to_plant'] or '—'}</td></tr></table>
{footer_html}
</body></html>"""
    return HTMLResponse(
        content=html_doc,
        headers={"Content-Disposition": f"attachment; filename=executive_pack_{site_id[:8]}.html"},
    )


@router.post("/site/{site_id}/compliance-report")
def generate_compliance_report(
    site_id: str,
    payload: ComplianceReportRequest,
    db: Session = Depends(get_db),
):
    """Generate a SAMREC (2016) / SANS 10320 & JORC (2012) Table 1 compliant Coal Technical Report."""
    svc = ComplianceReportService(db)
    try:
        report = svc.generate_report(
            site_id=site_id,
            standard=payload.standard,
            schedule_version_id=payload.schedule_version_id,
            cp_metadata=payload.cp_metadata,
            modifying_overrides=payload.modifying_overrides,
            section_overrides=payload.section_overrides,
        )
    except ValueError as exc:
        msg = str(exc)
        code = 404 if "not found" in msg.lower() else 422
        raise HTTPException(status_code=code, detail=msg) from exc

    fmt = (payload.format or "json").strip().lower()
    if fmt == "html":
        return HTMLResponse(
            content=svc.render_html(report),
            headers={"Content-Disposition": f"attachment; filename=samrec_jorc_report_{site_id[:8]}.html"},
        )
    if fmt == "csv":
        return PlainTextResponse(
            content=svc.render_csv(report),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename=samrec_jorc_report_{site_id[:8]}.csv"},
        )
    return report

