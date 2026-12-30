"""Wave 48 (v2.059.000) oracle tests for Ninth Deep Audit findings:
- FIN-9-01: Scale-invariant XIRR/IRR solver, relative residual check, tangent-root rejection, overflow guard
- EXP-9-01: Canonical cumulative Excavation Progress & DXF Z-slices on full and filtered period subsets
- EXP-9-05: Shared DST-aware durations (23h NY spring-forward, 25h London fall-back) across Playback4D, XLSX, CSV ZIP, MSP XML
- Missed gaps: XLSX Sheet 2 None strip ratio on waste-only periods, GeoJSON CCW exterior rings + progress fields, HTML deck top_rl ordering
"""

from __future__ import annotations

import io
import json
import re
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime

import openpyxl
import pytest

from app.database import SessionLocal
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Site
from app.domain.models_resource import ActivityArea, MaterialType, Resource
from app.domain.models_scheduling import ScheduleVersion, Task
from app.services.budget_service import _compute_irr_detailed
from app.services.playback_4d_service import Playback4DService
from app.services.schedule_export_service import ScheduleExportService


@pytest.fixture()
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


def _make_two_period_block(
    db,
    *,
    tz: str = "UTC",
    p1_start: datetime = datetime(2026, 3, 8, 0, 0),
    p1_end: datetime = datetime(2026, 3, 9, 0, 0),
    p2_start: datetime = datetime(2026, 3, 9, 0, 0),
    p2_end: datetime = datetime(2026, 3, 10, 0, 0),
    p1_stored_hrs: float = 24.0,
    p2_stored_hrs: float = 24.0,
    p1_qty: float = 400.0,
    p2_qty: float = 600.0,
    reserve_tonnes: float = 2000.0,
    is_waste: bool = False,
    cw_polygon: bool = False,
):
    site = Site(site_id=str(uuid.uuid4()), name=f"W48-{uuid.uuid4().hex[:6]}", time_zone=tz)
    cal = Calendar(calendar_id=str(uuid.uuid4()), site_id=site.site_id, name="Main", timezone=tz, is_default=True)
    db.add_all([site, cal])
    db.flush()

    p1 = Period(
        period_id=str(uuid.uuid4()),
        calendar_id=cal.calendar_id,
        name="P1",
        start_datetime=p1_start,
        end_datetime=p1_end,
        duration_hours=p1_stored_hrs,
        sequence=1,
    )
    p2 = Period(
        period_id=str(uuid.uuid4()),
        calendar_id=cal.calendar_id,
        name="P2",
        start_datetime=p2_start,
        end_datetime=p2_end,
        duration_hours=p2_stored_hrs,
        sequence=2,
    )
    mat = MaterialType(
        material_type_id=str(uuid.uuid4()),
        site_id=site.site_id,
        name="Overburden" if is_waste else "Thermal Coal",
        category="Waste" if is_waste else "Coal",
    )
    poly = [[0, 0], [0, 50], [50, 50], [50, 0]] if cw_polygon else [[0, 0], [50, 0], [50, 50], [0, 50]]
    area = ActivityArea(
        area_id=str(uuid.uuid4()),
        site_id=site.site_id,
        name="Waste Cut A" if is_waste else "Block A",
        bench_level="100mRL",
        slice_states=[{"index": 0, "status": "unmined", "quantity": reserve_tonnes}],
        geometry={"polygon": poly, "top_rl": 110.0, "bottom_rl": 100.0},
    )
    res_obj = Resource(resource_id=str(uuid.uuid4()), site_id=site.site_id, name="EX1", resource_type="Excavator")
    sv = ScheduleVersion(version_id=str(uuid.uuid4()), site_id=site.site_id, name="V1", status="Draft")
    db.add_all([p1, p2, mat, area, res_obj, sv])
    db.flush()

    t1 = Task(
        task_id=str(uuid.uuid4()),
        schedule_version_id=sv.version_id,
        period_id=p1.period_id,
        activity_area_id=area.area_id,
        material_type_id=mat.material_type_id,
        resource_id=res_obj.resource_id,
        planned_quantity=p1_qty,
        start_datetime=p1_start,
        end_datetime=p1_end,
    )
    t2 = Task(
        task_id=str(uuid.uuid4()),
        schedule_version_id=sv.version_id,
        period_id=p2.period_id,
        activity_area_id=area.area_id,
        material_type_id=mat.material_type_id,
        resource_id=res_obj.resource_id,
        planned_quantity=p2_qty,
        start_datetime=p2_start,
        end_datetime=p2_end,
    )
    db.add_all([t1, t2])
    db.flush()
    return site, cal, p1, p2, area, sv, t1, t2


def _extract_dxf_z_bounds(dxf_text: str):
    """Extract all Z coordinate floats (group code 30/31/32/33) from 3DFACE entities."""
    lines = [ln.strip() for ln in dxf_text.splitlines()]
    zs = []
    i = 0
    in_face = False
    while i + 1 < len(lines):
        code, val = lines[i], lines[i + 1]
        i += 2
        if code == "0":
            in_face = val == "3DFACE"
        elif in_face and code in {"30", "31", "32", "33"}:
            zs.append(round(float(val), 4))
    return zs


def _shoelace_signed_area(ring):
    area = 0.0
    for i in range(len(ring) - 1):
        x1, y1 = ring[i][0], ring[i][1]
        x2, y2 = ring[i + 1][0], ring[i + 1][1]
        area += x1 * y2 - x2 * y1
    return 0.5 * area


def _parse_iso_duration_hours(dur_str: str) -> float:
    m = re.fullmatch(r"PT(\d+)H(\d+)M(\d+)S", dur_str.strip())
    assert m, f"Unexpected MSP duration string: {dur_str}"
    h, mn, s = map(int, m.groups())
    return h + mn / 60.0 + s / 3600.0


# ---------------------------------------------------------------------------
# FIN-9-01: Scale-invariant XIRR / tangent-root / overflow guard
# ---------------------------------------------------------------------------


def test_fin9_01_xirr_scale_invariance_and_ninth_audit_witness():
    """Exact Ninth Audit witness must converge identically across 0.01x, 1x, 100x scales."""
    base_cfs = [-1000.0, 2300.0, -1320.0]
    elapsed = [0.0, 1.0, 2.0]
    results = []
    for scale in (0.01, 1.0, 100.0):
        irr, status = _compute_irr_detailed([c * scale for c in base_cfs], elapsed_years=elapsed)
        assert status == "multiple_roots", f"Expected multiple_roots at {scale}x, got {status} (irr={irr})"
        assert irr is not None and abs(irr - 10.0) < 0.05, f"Expected ~10.0% at {scale}x, got {irr}"
        results.append(irr)
    assert max(results) - min(results) < 1e-6


def test_fin9_01_tangent_root_never_reported_converged():
    """Double root [100, -200, 100] has no sign change; must NOT report converged."""
    irr, status = _compute_irr_detailed([100.0, -200.0, 100.0], elapsed_years=[0.0, 1.0, 2.0])
    assert status != "converged", f"Tangent root falsely reported converged: irr={irr}, status={status}"
    assert status == "unresolved" or irr is None


def test_fin9_01_extreme_rate_overflow_returns_none():
    """Huge return over short elapsed time must never overflow or return nonsense > 1e12."""
    irr, status = _compute_irr_detailed([-1.0, 1e8], elapsed_years=[0.0, 0.001])
    # Either safely returns None / unresolvable or capped valid percentage <= 1e12
    if irr is not None:
        assert abs(irr) <= 1e12
    else:
        assert status in {"unresolved", "no_sign_change", "no_root_in_bracket", "non_finite_cashflows", "overflow"}


# ---------------------------------------------------------------------------
# EXP-9-01: Canonical cumulative progress & DXF Z-slices (full vs subsets)
# ---------------------------------------------------------------------------


def test_exp9_01_canonical_dxf_z_slices_full_and_filtered(db_session):
    """2000t reserve block [100..110], P1=400t ([108..110]), P2=600t ([105..108])."""
    _, _, p1, p2, _, sv, _, _ = _make_two_period_block(
        db_session,
        p1_qty=400.0,
        p2_qty=600.0,
        reserve_tonnes=2000.0,
    )
    svc = ScheduleExportService(db_session)

    # Full export
    full_bytes, _, _ = svc.export(sv.version_id, fmt="dxf")
    full_zs = _extract_dxf_z_bounds(full_bytes.decode("utf-8"))
    assert full_zs, "Full DXF must contain 3DFACE slices"
    assert min(full_zs) == pytest.approx(105.0, abs=0.05)
    assert max(full_zs) == pytest.approx(110.0, abs=0.05)

    # P1-only export
    p1_bytes, _, _ = svc.export(sv.version_id, fmt="dxf", period_ids=[p1.period_id])
    p1_zs = _extract_dxf_z_bounds(p1_bytes.decode("utf-8"))
    assert min(p1_zs) == pytest.approx(108.0, abs=0.05)
    assert max(p1_zs) == pytest.approx(110.0, abs=0.05)

    # P2-only export must STILL show canonical [105..108], NOT reset to [107..110]
    p2_bytes, _, _ = svc.export(sv.version_id, fmt="dxf", period_ids=[p2.period_id])
    p2_zs = _extract_dxf_z_bounds(p2_bytes.decode("utf-8"))
    assert min(p2_zs) == pytest.approx(105.0, abs=0.05)
    assert max(p2_zs) == pytest.approx(108.0, abs=0.05)


# ---------------------------------------------------------------------------
# EXP-9-05: Shared DST-aware durations across Playback4D, XLSX, CSV ZIP, MSP XML
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "tz,p1_start,p1_end,p2_start,p2_end,expected_h",
    [
        (
            "America/New_York",
            datetime(2026, 3, 8, 0, 0),
            datetime(2026, 3, 9, 0, 0),
            datetime(2026, 3, 9, 0, 0),
            datetime(2026, 3, 10, 0, 0),
            23.0,
        ),
        (
            "Europe/London",
            datetime(2026, 10, 25, 0, 0),
            datetime(2026, 10, 26, 0, 0),
            datetime(2026, 10, 26, 0, 0),
            datetime(2026, 10, 27, 0, 0),
            25.0,
        ),
    ],
)
def test_exp9_05_dst_duration_parity_all_exports(
    db_session, tz, p1_start, p1_end, p2_start, p2_end, expected_h
):
    """Deliberately stale Period.duration_hours=24 must be superseded by 23h/25h DST duration everywhere."""
    _, _, _, _, _, sv, t1, _ = _make_two_period_block(
        db_session,
        tz=tz,
        p1_start=p1_start,
        p1_end=p1_end,
        p2_start=p2_start,
        p2_end=p2_end,
        p1_stored_hrs=24.0,
        p2_stored_hrs=24.0,
    )
    playback = Playback4DService(db_session).build_playback_4d(sv.version_id)
    assert playback["periods"][0]["duration_hours"] == pytest.approx(expected_h, abs=0.01)

    svc = ScheduleExportService(db_session)

    # MSP XML
    xml_bytes, _, _ = svc.export(sv.version_id, fmt="msp_xml")
    root = ET.fromstring(xml_bytes)
    ns = {"m": "http://schemas.microsoft.com/project"}
    durs = [
        _parse_iso_duration_hours(el.text)
        for el in root.findall(".//m:Task[m:OutlineLevel='2']/m:Duration", ns)
        if el.text
    ]
    assert durs, f"No OutlineLevel=2 tasks found in MSP XML for {tz}"
    assert any(abs(v - expected_h) < 0.01 for v in durs), durs

    # CSV ZIP tasks.csv
    import csv as _csv

    zip_bytes, _, _ = svc.export(sv.version_id, fmt="csv_zip")
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        tasks_csv = zf.read("tasks.csv").decode("utf-8")
    rows = list(_csv.DictReader(io.StringIO(tasks_csv)))
    p1_rows = [r for r in rows if r.get("task_id") == t1.task_id]
    assert p1_rows, rows
    assert float(p1_rows[0]["duration_hours"]) == pytest.approx(expected_h, abs=0.01)

    # XLSX Sheet 3 (Task Schedule)
    xlsx_bytes, _, _ = svc.export(sv.version_id, fmt="xlsx")
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=True)
    ws_tasks = wb.worksheets[2]
    headers = [c.value for c in ws_tasks[1]]
    dur_col = next(idx for idx, h in enumerate(headers) if h and "duration" in str(h).lower())
    row_vals = [r[dur_col] for r in ws_tasks.iter_rows(min_row=2, values_only=True) if r[0]]
    assert any(v is not None and abs(float(v) - expected_h) < 0.01 for v in row_vals), row_vals


# ---------------------------------------------------------------------------
# Missed gaps: XLSX waste-only strip ratio, GeoJSON CCW, HTML deck top_rl sort
# ---------------------------------------------------------------------------


def test_wave48_xlsx_waste_only_strip_ratio_is_none(db_session):
    """Waste-only period must emit blank/None strip ratio in XLSX Sheet 2 instead of misleading 0.0."""
    _, _, _, _, _, sv, _, _ = _make_two_period_block(
        db_session, is_waste=True, p1_qty=1000.0, p2_qty=500.0
    )
    xlsx_bytes, _, _ = ScheduleExportService(db_session).export(sv.version_id, fmt="xlsx")
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=True)
    ws_p = wb.worksheets[1]
    headers = [str(c.value or "").lower() for c in ws_p[1]]
    sr_col = next(i for i, h in enumerate(headers) if "strip ratio" in h)
    for row in ws_p.iter_rows(min_row=2, values_only=True):
        if row[0]:
            assert row[sr_col] is None, f"Expected None strip ratio for waste-only row, got {row[sr_col]}"


def test_wave48_geojson_enforces_ccw_and_progress_fields(db_session):
    """CW input polygon must be exported CCW (positive signed area) with progress metadata."""
    _, _, _, _, _, sv, _, _ = _make_two_period_block(db_session, cw_polygon=True, reserve_tonnes=2000.0)
    gj_bytes, _, _ = ScheduleExportService(db_session).export(sv.version_id, fmt="geojson")
    fc = json.loads(gj_bytes.decode("utf-8"))
    feats = fc.get("features", [])
    assert feats, "GeoJSON must have features"
    props = feats[0]["properties"]
    for key in ("state", "mined_fraction", "cum_mined_tonnes", "current_top_rl"):
        assert key in props, f"Missing GeoJSON property: {key}"
    ring = feats[0]["geometry"]["coordinates"][0]
    assert _shoelace_signed_area(ring) > 0, "Exterior GeoJSON ring must be CCW"


def test_wave48_html_deck_sorts_areas_by_top_rl_ascending(db_session):
    """Upper benches must appear after lower benches in HTML deck SVG payload (top_rl ascending)."""
    site, cal, p1, _, _, sv, _, _ = _make_two_period_block(db_session)
    high_area = ActivityArea(
        area_id=str(uuid.uuid4()),
        site_id=site.site_id,
        name="Upper Bench 150",
        bench_level="150mRL",
        slice_states=[{"index": 0, "status": "unmined", "quantity": 1000.0}],
        geometry={"polygon": [[0, 0], [50, 0], [50, 50], [0, 50]], "top_rl": 150.0, "bottom_rl": 140.0},
    )
    mat = db_session.query(MaterialType).filter(MaterialType.site_id == site.site_id).first()
    res_obj = db_session.query(Resource).filter(Resource.site_id == site.site_id).first()
    db_session.add(high_area)
    db_session.flush()
    db_session.add(
        Task(
            task_id=str(uuid.uuid4()),
            schedule_version_id=sv.version_id,
            period_id=p1.period_id,
            activity_area_id=high_area.area_id,
            material_type_id=mat.material_type_id,
            resource_id=res_obj.resource_id,
            planned_quantity=200.0,
            start_datetime=p1.start_datetime,
            end_datetime=p1.end_datetime,
        )
    )
    db_session.flush()
    html_bytes, _, _ = ScheduleExportService(db_session).export(sv.version_id, fmt="html_deck")
    html = html_bytes.decode("utf-8")
    low_pos = html.find('"top_rl": 110.0')
    high_pos = html.find('"top_rl": 150.0')
    assert low_pos != -1 and high_pos != -1, "Deck payload must include top_rl"
    assert low_pos < high_pos, "Lower bench (110m) must precede upper bench (150m) for painter's order"


def test_fin9_01_extreme_scale_invariance_1e_6_to_1e6():
    """Wave 48 R1-H4: XIRR must be strictly scale-invariant from 1e-6x to 1e6x."""
    base_cfs = [-1000.0, 2300.0, -1320.0]
    elapsed = [0.0, 1.0, 2.0]
    vals = []
    for scale in (1e-6, 1e-3, 1.0, 1e3, 1e6):
        irr, status = _compute_irr_detailed([c * scale for c in base_cfs], elapsed_years=elapsed)
        assert status == "multiple_roots", f"scale={scale}: status={status}, irr={irr}"
        assert irr is not None and abs(irr - 10.0) < 0.05
        vals.append(irr)
    assert max(vals) - min(vals) < 1e-6


def test_fin9_01_triple_root_converges_cleanly():
    """Wave 48 R1-H5: Odd-multiplicity triple root [-1, 3, -3, 1] at r=0 must converge (not unresolved)."""
    irr, status = _compute_irr_detailed([-1.0, 3.0, -3.0, 1.0], elapsed_years=[0.0, 1.0, 2.0, 3.0])
    assert status == "converged", f"Expected converged for triple root, got {status} (irr={irr})"
    assert irr is not None and abs(irr - 0.0) < 0.05


def test_wave48_geojson_skips_degenerate_polygon_and_manifest_scopes(db_session):
    """Wave 48 R1-H1 & R1-M6: Degenerate polygon must not crash GeoJSON; manifest discloses scope."""
    site, _, p1, p2, _, sv, _, _ = _make_two_period_block(db_session)
    bad = ActivityArea(
        area_id=str(uuid.uuid4()),
        site_id=site.site_id,
        name="Degenerate",
        bench_level="100mRL",
        slice_states=[{"index": 0, "status": "unmined", "quantity": 10.0}],
        geometry={"polygon": [[0, 0], [0, 0], [1, 1]], "top_rl": 110.0, "bottom_rl": 100.0},
    )
    mat = db_session.query(MaterialType).filter(MaterialType.site_id == site.site_id).first()
    res_obj = db_session.query(Resource).filter(Resource.site_id == site.site_id).first()
    db_session.add(bad)
    db_session.flush()
    db_session.add(
        Task(
            task_id=str(uuid.uuid4()),
            schedule_version_id=sv.version_id,
            period_id=p1.period_id,
            activity_area_id=bad.area_id,
            material_type_id=mat.material_type_id,
            resource_id=res_obj.resource_id,
            planned_quantity=10.0,
            start_datetime=None,
            end_datetime=None,
        )
    )
    db_session.flush()
    svc = ScheduleExportService(db_session)
    gj_bytes, _, _ = svc.export(sv.version_id, fmt="geojson")
    fc = json.loads(gj_bytes.decode("utf-8"))
    assert all(f["properties"]["name"] != "Degenerate" for f in fc.get("features", []))

    zip_bytes, _, _ = svc.export(sv.version_id, fmt="csv_zip", period_ids=[p2.period_id])
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
    assert manifest["area_progress_scope"] == "canonical_full_schedule"
    assert manifest["period_kpis_scope"] == "filtered_subset"

