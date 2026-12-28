"""Seventh Deep Audit — Wave 36 (v2.47.0): Reports, Reconciliation, Budget, Compliance & Schedule Exports."""

from __future__ import annotations

from datetime import datetime, timedelta
import io
import json
import uuid
import xml.etree.ElementTree as ET
import zipfile

import ezdxf
from fastapi.testclient import TestClient
import openpyxl
import pytest

from app.database import SessionLocal
from app.domain.models_budget import MineBudgetScenario
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Role, Site, User
from app.domain.models_flow import FlowNetwork, FlowNode, StockpileConfig, WashPlantConfig
from app.domain.models_reconciliation import ActualProductionRecord
from app.domain.models_resource import ActivityArea, Resource
from app.domain.models_schedule_results import DecisionExplanation, FlowResult, InventoryBalance
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_shift_scheduling import EquipmentUnit, ShiftAssignment
from app.domain.models_wash_table import WashPlantOperatingPoint
from app.main import app
from app.services.auth_service import AuthService
from app.services.budget_service import BudgetService, _compute_irr_detailed
from app.services.compliance_report_service import ComplianceReportService
from app.services.reconciliation_service import ReconciliationService
from app.services.report_generator_service import ReportGeneratorService
from app.services.security import session_manager


def _admin_headers(db):
    uid = f"w36-adm-{uuid.uuid4().hex[:8]}"
    uname = f"w36_adm_{uuid.uuid4().hex[:6]}"
    u = User(
        user_id=uid,
        username=uname,
        email=f"{uname}@example.com",
        password_hash=AuthService.get_password_hash("StrongPass!123"),
        is_active=True,
    )
    db.add(u)
    db.flush()
    role = db.query(Role).filter(Role.name == "admin").first()
    if role is None:
        role = Role(role_id=f"role-{uuid.uuid4().hex[:6]}", name="admin", permissions=["ALL"])
        db.add(role)
        db.flush()
    u.roles.append(role)
    db.commit()
    sess = session_manager.create_session(db, user_id=uid, ip_address="127.0.0.1", user_agent="pytest")
    tok = AuthService.create_access_token(
        {"sub": uname, "user_id": uid, "roles": ["admin"], "session_id": sess.session_id}
    )
    return {"Authorization": f"Bearer {tok}"}


def test_fin7_02_03_04_05_reports_planned_vs_actual_and_equipment_util():
    db = SessionLocal()
    try:
        sid = f"w36-rep-{uuid.uuid4().hex[:6]}"
        db.add(Site(site_id=sid, name="Wave 36 Report Mine", time_zone="UTC"))
        db.flush()
        cal = Calendar(site_id=sid, name="W36 Cal", is_default=True, timezone="UTC")
        db.add(cal)
        db.flush()
        t0 = datetime(2026, 1, 1)
        p1 = Period(
            calendar_id=cal.calendar_id, name="2026-Q1",
            start_datetime=t0, end_datetime=t0 + timedelta(days=90),
            duration_hours=2160.0, working_hours=1800.0, is_working_period=True, sequence=1,
        )
        p2 = Period(
            calendar_id=cal.calendar_id, name="2026-Q2",
            start_datetime=t0 + timedelta(days=90), end_datetime=t0 + timedelta(days=180),
            duration_hours=2160.0, working_hours=1800.0, is_working_period=True, sequence=2,
        )
        p_maint = Period(
            calendar_id=cal.calendar_id, name="2026-MAINT",
            start_datetime=t0 + timedelta(days=180), end_datetime=t0 + timedelta(days=190),
            duration_hours=240.0, working_hours=0.0, is_working_period=False, is_maintenance_window=True, sequence=3,
        )
        sv = ScheduleVersion(site_id=sid, name="W36 Plan", status="Draft")
        res = Resource(site_id=sid, name="EX-360", resource_type="Excavator", base_rate=600.0)
        db.add_all([p1, p2, p_maint, sv, res])
        db.flush()

        db.add_all([
            Task(
                schedule_version_id=sv.version_id, period_id=p1.period_id,
                resource_id=res.resource_id, planned_quantity=1000.0,
                start_datetime=t0, end_datetime=t0 + timedelta(hours=12),
                kpi_tags={"is_coal": False},
            ),
            Task(
                schedule_version_id=sv.version_id, period_id=p2.period_id,
                resource_id=res.resource_id, planned_quantity=600.0,
                start_datetime=t0 + timedelta(days=90), end_datetime=t0 + timedelta(days=90, hours=12),
                kpi_tags={"is_coal": True},
            ),
            # p1 weighbridge 480t (MUST NOT vanish when p2 has a survey!)
            ActualProductionRecord(
                site_id=sid, source_type="weighbridge", record_date=datetime(2026, 2, 1),
                period_id=p1.period_id, actual_tonnes=480.0,
            ),
            # p2 survey 580t with explicit period_id
            ActualProductionRecord(
                site_id=sid, source_type="survey", record_date=datetime(2026, 4, 15),
                period_id=p2.period_id, actual_tonnes=580.0,
            ),
            # p2 survey 123t with period_id=None MUST date-match into p2!
            ActualProductionRecord(
                site_id=sid, source_type="survey", record_date=datetime(2026, 4, 20),
                period_id=None, actual_tonnes=123.0,
            ),
            # Unplanned period (p_maint) actual 100t -> variance_percent=None, status="no_plan"
            ActualProductionRecord(
                site_id=sid, source_type="weighbridge", record_date=datetime(2026, 7, 2),
                period_id=p_maint.period_id, actual_tonnes=100.0,
            ),
        ])
        db.commit()

        rgs = ReportGeneratorService(db)
        # FIN-7-02 & FIN-7-03: planned_vs_actual
        pva = rgs.generate_report("planned_vs_actual", sv.version_id)
        vt = next(s for s in pva.sections if s.section_id == "variance_table")
        rows_by_pid = {r[0]: r for r in vt.data["rows"]}
        assert rows_by_pid[p1.period_id][2] == pytest.approx(480.0)
        assert rows_by_pid[p1.period_id][6] == "weighbridge"
        assert rows_by_pid[p2.period_id][2] == pytest.approx(703.0)
        assert rows_by_pid[p2.period_id][6] == "survey"
        assert rows_by_pid[p_maint.period_id][4] == "N/A"
        assert rows_by_pid[p_maint.period_id][5] == "no_plan"
        assert pva.summary["total_actual"] == pytest.approx(1283.0)
        assert pva.summary["no_plan_periods"] == 1

        # FIN-7-04: HTML & pure print HTML render without KeyError: 0 or raw dict repr
        html_out = rgs.export_to_html(pva)
        assert "{'total_planned':" not in html_out
        assert "480.0" in html_out and "703.0" in html_out and "no_plan" in html_out
        print_html = rgs._generate_print_html(pva)
        assert "{'total_planned':" not in print_html
        assert "480.00" in print_html and "703.00" in print_html

        # FIN-7-05: equipment_utilisation uses effective_working_hours (12 / 1800 = 0.7%)
        eu = rgs.generate_report("equipment_utilisation", sv.version_id, period_ids=[p1.period_id])
        eu_row = eu.sections[0].data[0]
        assert eu_row["effective_available_hours"] == pytest.approx(1800.0)
        assert eu_row["utilisation_pct"] == pytest.approx(0.7)

        # Non-working maintenance period NEVER fabricates 12h / 100%
        sv_m = ScheduleVersion(site_id=sid, name="Maint Only", status="Draft")
        db.add(sv_m)
        db.flush()
        db.add(
            Task(
                schedule_version_id=sv_m.version_id, period_id=p_maint.period_id,
                resource_id=res.resource_id, planned_quantity=50.0,
                start_datetime=p_maint.start_datetime,
                end_datetime=p_maint.start_datetime + timedelta(hours=12),
            )
        )
        db.commit()
        eu_m = rgs.generate_report("equipment_utilisation", sv_m.version_id, period_ids=[p_maint.period_id])
        assert eu_m.sections[0].data[0]["utilisation_pct"] is None
        assert eu_m.summary["average_utilisation"] is None
    finally:
        db.close()


def test_fin7_06_07_08_reconciliation_irr_breakeven_and_compliance():
    db = SessionLocal()
    try:
        # FIN-7-07: Exact roots of [-100, 207.25945, -107.388316] are y=0.97 (3.09%) and y=0.96 (4.17%)
        irr_p, st_p = _compute_irr_detailed([-100.0, 207.25945, -107.388316], periods_per_year=1.0)
        assert st_p == "multiple_roots", f"Expected multiple_roots (periodic), got {(irr_p, st_p)}"
        assert irr_p == pytest.approx(3.09, abs=0.05)

        irr_d, st_d = _compute_irr_detailed(
            [-100.0, 207.25945, -107.388316],
            periods_per_year=1.0,
            elapsed_years=[0.0, 1.0, 2.0],
        )
        assert st_d == "multiple_roots", f"Expected multiple_roots (dated), got {(irr_d, st_d)}"
        assert irr_d == pytest.approx(3.09, abs=0.05)

        # Round-1/2/3 audit guards: 100-period, trailing/leading zeros, duplicate timestamps, 200-period overflow, NaN/Inf, degenerate dates
        long_cfs = [-1000.0] + [20.0] * 99
        irr_long, st_long = _compute_irr_detailed(long_cfs, periods_per_year=4.0)
        assert st_long == "converged" and irr_long is not None
        assert _compute_irr_detailed([-100.0, 200.0] + [0.0] * 90, periods_per_year=1.0) == (100.0, "converged")
        assert _compute_irr_detailed([0.0] * 400 + [-100.0, 200.0], periods_per_year=1.0) == (100.0, "converged")
        assert _compute_irr_detailed([0.0, -100.0, 200.0], periods_per_year=1.0, elapsed_years=[0.0, 200.0, 200.0]) == (None, "no_sign_change")
        assert _compute_irr_detailed([0.0, -100.0, 200.0], periods_per_year=1.0, elapsed_years=[0.0, 200.0, 201.0]) == (100.0, "converged")
        assert _compute_irr_detailed([-100.0, 50.0, 100.0, -100.0], periods_per_year=1.0, elapsed_years=[0.0, 1.0, 200.0, 200.0]) == (-50.0, "converged")
        irr_200, st_200 = _compute_irr_detailed([-100.0, 2000.0] + [1.0] * 200, periods_per_year=1.0)
        assert st_200 == "converged" and irr_200 is not None and irr_200 > 1000.0
        assert _compute_irr_detailed([-100.0, float("nan"), 200.0]) == (None, "non_finite_cashflows")
        assert _compute_irr_detailed([-100.0, float("inf"), 200.0]) == (None, "non_finite_cashflows")
        assert _compute_irr_detailed([-100.0, 150.0], elapsed_years=[0.5, 0.5]) == (None, "degenerate_dates")
        assert _compute_irr_detailed([-100.0, 100.0, 0.0], elapsed_years=[0.0, 1e-12, 10.0]) == (None, "degenerate_dates")
        assert _compute_irr_detailed([-100.0, 100.0, 50.0, -50.0], elapsed_years=[0.0, 1e-12, 10.0, 10.0]) == (None, "degenerate_dates")
        assert _compute_irr_detailed([0.1, 0.2, -0.3, -100.0], elapsed_years=[0.0, 0.0, 0.0, 1.0]) == (None, "no_sign_change")

        # Two isolated sites: ensure WashPlantConfig auto-seed is strictly site-scoped
        s_a = f"w36-a-{uuid.uuid4().hex[:6]}"
        s_b = f"w36-b-{uuid.uuid4().hex[:6]}"
        db.add_all([Site(site_id=s_a, name="Site A"), Site(site_id=s_b, name="Site B")])
        db.flush()
        net_b = FlowNetwork(site_id=s_b, name="Net B")
        db.add(net_b)
        db.flush()
        node_b = FlowNode(network_id=net_b.network_id, name="CHPP B", node_type="WashPlant")
        db.add(node_b)
        db.flush()
        db.add(WashPlantConfig(node_id=node_b.node_id, yield_adjustment_factor=0.6))
        cal_a = Calendar(site_id=s_a, name="Cal A", is_default=True)
        db.add(cal_a)
        db.flush()
        p_a = Period(
            calendar_id=cal_a.calendar_id, name="P1",
            start_datetime=datetime(2026, 1, 1), end_datetime=datetime(2026, 4, 1),
            duration_hours=2160.0, is_working_period=True, sequence=1,
        )
        sv_a = ScheduleVersion(site_id=s_a, name="Plan A", status="Draft")
        area_a = ActivityArea(site_id=s_a, name="Blk1")
        db.add_all([p_a, sv_a, area_a])
        db.flush()
        db.add_all([
            Task(schedule_version_id=sv_a.version_id, period_id=p_a.period_id, activity_area_id=area_a.area_id, planned_quantity=10000.0, kpi_tags={"is_coal": True}),
            Task(schedule_version_id=sv_a.version_id, period_id=p_a.period_id, activity_area_id=area_a.area_id, planned_quantity=46000.0, kpi_tags={"is_coal": False}),
        ])
        db.commit()

        bs = BudgetService(db)
        sc_a = bs.list_scenarios(s_a, auto_seed=True)[0]
        # Site A has NO WashPlantConfig, so it must NOT inherit Site B's 0.6 factor (86.5 * 0.6 = 51.9)
        assert sc_a.chpp_yield_pct == pytest.approx(86.5)

        # Breakeven strip ratio identity: if waste haulage cost is properly excluded from margin_before_waste,
        # increasing haulage distance lowers breakeven SR consistently!
        sc_b = MineBudgetScenario(
            site_id=s_a, name="BE Test", schedule_version_id=sv_a.version_id,
            avg_haul_distance_km=5.0, haulage_cost_per_t_km=1.0,
            waste_mining_cost_per_bcm=2.0, drill_blast_cost_per_bcm=1.0, rehab_closure_cost_per_bcm=0.5,
            export_price_per_t=100.0, domestic_price_per_t=100.0, chpp_yield_pct=100.0,
            royalty_pct=0.0, fixed_overhead_per_period=0.0, coal_mining_cost_per_t=5.0, chpp_processing_cost_per_t=0.0,
        )
        db.add(sc_b)
        db.commit()
        ev = bs.evaluate_scenario(sc_b.scenario_id, calendar_id=cal_a.calendar_id)
        # Revenue/t_rom = 100, non-waste opex/t_rom = coal_mining (5) + coal_haul (5*1) = 10 -> margin = 90
        # waste_unit_cost = (2 + 1 + 0.5) + 2.30 * 5 * 1 = 15.0 -> breakeven SR = 90 / 15 = 6.00!
        assert ev["kpis"]["breakeven_strip_ratio"] == pytest.approx(6.0, abs=0.05)

        # FIN-7-06: Fresh short survey vs older weighbridge -> NO negative lag STALE_SURVEY_COVERAGE
        rs = ReconciliationService(db)
        with pytest.raises(ValueError, match="INVALID_TONNES"):
            rs.import_actuals_csv(s_a, b"source_type,record_date,tonnes\nsurvey,2026-02-01,nan\n")
        with pytest.raises(ValueError, match="INVALID_TONNES"):
            rs.import_actuals_csv(s_a, b"source_type,record_date,tonnes\nsurvey,2026-02-01,-10\n")
        with pytest.raises(ValueError, match="INVALID_ASSAY_VALUE"):
            rs.import_actuals_csv(s_a, b"source_type,record_date,tonnes,ash\nsurvey,2026-02-01,100,inf\n")
        with pytest.raises(ValueError, match="MALFORMED_CSV_ROW"):
            rs.import_actuals_csv(s_a, b"source_type,record_date,tonnes\nsurvey,2026-02-01,100,extra\n")
        with pytest.raises(ValueError, match="INVALID_SOURCE_TYPE"):
            rs.import_actuals_csv(s_a, b"source_type,record_date,tonnes\nsurveey,2026-02-01,100\n")
        with pytest.raises(ValueError, match="INVALID_TONNES"):
            rs.import_actuals_csv(s_a, b"source_type,record_date,tonnes\nsurvey,2026-02-01,abc\n")
        with pytest.raises(ValueError, match="INVALID_RECORD_DATE"):
            rs.import_actuals_csv(s_a, b"source_type,record_date,tonnes\nsurvey,,100\n")

        # First check: fresh short survey (Feb 20-25) vs older weighbridge (Jan 5-Feb 10) -> NO STALE_SURVEY_COVERAGE (negative lag)
        db.add_all([
            ActualProductionRecord(site_id=s_a, source_type="weighbridge", record_date=datetime(2026, 1, 5), actual_tonnes=200.0),
            ActualProductionRecord(site_id=s_a, source_type="weighbridge", record_date=datetime(2026, 2, 10), actual_tonnes=200.0),
            ActualProductionRecord(site_id=s_a, source_type="survey", record_date=datetime(2026, 2, 20), actual_tonnes=150.0),
            ActualProductionRecord(site_id=s_a, source_type="survey", record_date=datetime(2026, 2, 25), actual_tonnes=150.0),
        ])
        db.commit()
        k_fresh = rs.compute_kpis(s_a, schedule_version_id=sv_a.version_id, start_date=datetime(2026, 1, 1), end_date=datetime(2026, 4, 1))
        assert not any("STALE_SURVEY_COVERAGE" in w for w in k_fresh["warnings"]), k_fresh["warnings"]
        assert any("PARTIAL_SURVEY_SPAN" in w for w in k_fresh["warnings"]), k_fresh["warnings"]

        # Second check: add fresher plant_feed (Mar 20) -> STALE_WEIGHBRIDGE_COVERAGE emitted
        db.add(ActualProductionRecord(site_id=s_a, source_type="plant_feed", record_date=datetime(2026, 3, 20), actual_tonnes=300.0))
        db.commit()
        k = rs.compute_kpis(s_a, schedule_version_id=sv_a.version_id, start_date=datetime(2026, 1, 1), end_date=datetime(2026, 4, 1))
        assert any("STALE_WEIGHBRIDGE_COVERAGE" in w for w in k["warnings"]), k["warnings"]

        # FIN-7-08 & Reserves <= MTIS: compliance HTML renders all 12 factors & aligned defaults (4.0 / 0.5)
        cs = ComplianceReportService(db)
        comp = cs.generate_report(site_id=s_a, standard="SAMREC_2016")
        assert comp["modifying_factors"]["bow_depth_m"] == pytest.approx(4.0)
        assert comp["modifying_factors"]["min_mining_thickness_m"] == pytest.approx(0.5)
        comp_html = cs.render_html(comp)
        for token in ["Waste 2.30 t/m3", "BOW 4.00m", "Min Thk 0.50m", "Density 2.35 t/m3", "Measured &le; 450m"]:
            assert token in comp_html, f"Missing '{token}' in compliance HTML"
    finally:
        db.close()


def test_wave36_exports_period_filter_xlsx_geojson_3d_dxf_msp_csv():
    db = SessionLocal()
    client = TestClient(app)
    try:
        sid = f"w36-exp-{uuid.uuid4().hex[:6]}"
        # Projected South Africa UTM 35S (EPSG:32735)
        db.add(Site(site_id=sid, name="Wave 36 Export Mine", crs_epsg=32735, time_zone="UTC"))
        db.flush()
        hdrs = _admin_headers(db)

        # EXP-7-08: nonexistent version returns 404 on /export/formats
        assert client.get(f"/schedule/versions/no-such-version-{uuid.uuid4().hex[:6]}/export/formats", headers=hdrs).status_code == 404

        cal = Calendar(site_id=sid, name="W36 Exp Cal", is_default=True, timezone="UTC")
        db.add(cal)
        db.flush()
        t0 = datetime(2026, 1, 1)
        p1 = Period(calendar_id=cal.calendar_id, name="2026-Q1", start_datetime=t0, end_datetime=t0 + timedelta(days=10), duration_hours=240.0, working_hours=200.0, is_working_period=True, sequence=1)
        p2 = Period(calendar_id=cal.calendar_id, name="2026-Q2", start_datetime=t0 + timedelta(days=10), end_datetime=t0 + timedelta(days=20), duration_hours=240.0, working_hours=200.0, is_working_period=True, sequence=2)
        p3 = Period(calendar_id=cal.calendar_id, name="2026-Q3", start_datetime=t0 + timedelta(days=20), end_datetime=t0 + timedelta(days=30), duration_hours=240.0, working_hours=200.0, is_working_period=True, sequence=3)
        db.add_all([p1, p2, p3])
        db.flush()

        res = Resource(site_id=sid, name="EX-1", resource_type="Excavator", base_rate=500.0)
        db.add(res)
        db.flush()
        eq = EquipmentUnit(site_id=sid, resource_id=res.resource_id, unit_code="EX01", name="Ex 01")
        # Valid EPSG:32735 coords in Mpumalanga, South Africa (~29E, -26S)
        a1 = ActivityArea(
            site_id=sid, name="Blk1", bench_level="B1100", elevation_rl=1100.0,
            geometry={"polygon": [[700000, 7120000], [700100, 7120000], [700100, 7120100], [700000, 7120100]], "top_rl": 1100.0, "bottom_rl": 1085.0},
            slice_count=1, slice_states=[{"slice_index": 0, "tonnes": 1000.0, "is_coal": True}],
        )
        net = FlowNetwork(site_id=sid, name="W36 Net")
        db.add_all([eq, a1, net])
        db.flush()
        n_pit = FlowNode(network_id=net.network_id, name="Pit", node_type="Source")
        n_rom = FlowNode(network_id=net.network_id, name="ROM", node_type="Stockpile", capacity_tonnes=5000.0)
        n_chpp = FlowNode(network_id=net.network_id, name="CHPP", node_type="WashPlant")
        db.add_all([n_pit, n_rom, n_chpp])
        db.flush()
        db.add(StockpileConfig(node_id=n_rom.node_id, max_capacity_tonnes=5000.0))

        sv = ScheduleVersion(site_id=sid, name="W36 Export Plan", status="Draft")
        db.add(sv)
        db.flush()

        # Multi-period block active in p1 (02:00-04:00) AND p2 (05:00-07:00) with distinct qualities
        db.add_all([
            Task(
                schedule_version_id=sv.version_id, period_id=p1.period_id, activity_area_id=a1.area_id,
                resource_id=res.resource_id, planned_quantity=400.0,
                start_datetime=datetime(2026, 1, 1, 2, 0, 0), end_datetime=datetime(2026, 1, 1, 4, 0, 0),
                kpi_tags={"is_coal": True}, expected_quality_vector={"Ash": 10.0, "CV": 26.0},
            ),
            Task(
                schedule_version_id=sv.version_id, period_id=p2.period_id, activity_area_id=a1.area_id,
                resource_id=res.resource_id, planned_quantity=600.0,
                start_datetime=datetime(2026, 1, 11, 5, 0, 0), end_datetime=datetime(2026, 1, 11, 7, 0, 0),
                kpi_tags={"is_coal": True}, expected_quality_vector={"Ash": 20.0, "CV": 22.0},
            ),
            FlowResult(schedule_version_id=sv.version_id, period_id=p1.period_id, from_node_id=n_pit.node_id, to_node_id=n_rom.node_id, tonnes=400.0),
            FlowResult(schedule_version_id=sv.version_id, period_id=p2.period_id, from_node_id=n_pit.node_id, to_node_id=n_rom.node_id, tonnes=600.0),
            DecisionExplanation(schedule_version_id=sv.version_id, period_id=p1.period_id, decision_type="Routing", summary_text="P1 route"),
            DecisionExplanation(schedule_version_id=sv.version_id, period_id=p2.period_id, decision_type="Routing", summary_text="P2 route"),
            WashPlantOperatingPoint(schedule_version_id=sv.version_id, period_id=p1.period_id, plant_node_id=n_chpp.node_id, selected_rd_cutpoint=1.55, feed_tonnes=400.0, product_tonnes=320.0, reject_tonnes=80.0, yield_fraction=0.8),
            WashPlantOperatingPoint(schedule_version_id=sv.version_id, period_id=p2.period_id, plant_node_id=n_chpp.node_id, selected_rd_cutpoint=1.55, feed_tonnes=600.0, product_tonnes=480.0, reject_tonnes=120.0, yield_fraction=0.8),
            ShiftAssignment(site_id=sid, period_id=p1.period_id, equipment_unit_id=eq.unit_id, planned_productive_hours=8.0, status="Assigned"),
            ShiftAssignment(site_id=sid, period_id=p2.period_id, equipment_unit_id=eq.unit_id, planned_productive_hours=10.0, status="Assigned"),
            InventoryBalance(schedule_version_id=sv.version_id, period_id=p1.period_id, node_id=n_rom.node_id, opening_tonnes=0.0, additions_tonnes=0.0, reclaim_tonnes=0.0, closing_tonnes=0.0),
        ])
        db.commit()

        # FLOW-7-05: Bogus period_id returns 404
        assert client.get(f"/schedule/versions/{sv.version_id}/export?format=csv_zip&period_ids=bogus-pid", headers=hdrs).status_code == 404

        # FLOW-7-05 & EXP-7-05: Period-filtered CSV ZIP excludes p2 data & preserves 0.0 util
        r_zip = client.get(f"/schedule/versions/{sv.version_id}/export?format=csv_zip&period_ids={p1.period_id}", headers=hdrs)
        assert r_zip.status_code == 200
        zf = zipfile.ZipFile(io.BytesIO(r_zip.content))
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["kpis"]["chpp_product_t"] == pytest.approx(320.0)
        assert "chpp.csv" in manifest["files"] and "shifts.csv" in manifest["files"]
        assert p2.period_id not in zf.read("flows.csv").decode("utf-8")
        assert p2.period_id not in zf.read("decisions.csv").decode("utf-8")
        assert p2.period_id not in zf.read("chpp.csv").decode("utf-8")
        assert p2.period_id not in zf.read("shifts.csv").decode("utf-8")
        inv_text = zf.read("inventory.csv").decode("utf-8")
        assert ",0.0" in inv_text, f"Expected explicit 0.0 utilization in inventory.csv, got: {inv_text}"

        # EXP-7-02: XLSX has NO blank row 2 and chart ranges include ALL 3 periods (A2:A4, D1:E4)
        r_xlsx = client.get(f"/schedule/versions/{sv.version_id}/export?format=xlsx", headers=hdrs)
        assert r_xlsx.status_code == 200
        wb = openpyxl.load_workbook(io.BytesIO(r_xlsx.content))
        ws2 = wb["2. Period Schedule"]
        assert ws2["A2"].value == "2026-Q1"
        assert ws2["A3"].value == "2026-Q2"
        assert ws2["A4"].value == "2026-Q3"
        assert ws2.max_row == 4
        assert ws2.freeze_panes == "A2"
        chart_xml = str(ws2._charts[0].series[0].val.numRef.f)
        assert "$4" in chart_xml, f"Chart omitted Q3 row 4: {chart_xml}"

        # EXP-7-03: GeoJSON reprojected to WGS84 lon/lat + lifetime weighted quality (0.4*10 + 0.6*20 = 16.0)
        r_geo = client.get(f"/schedule/versions/{sv.version_id}/export?format=geojson", headers=hdrs)
        assert r_geo.status_code == 200
        fc = json.loads(r_geo.content.decode("utf-8"))
        assert fc["crs_metadata"]["rfc7946_wgs84"] is True
        assert fc["crs_metadata"]["source_epsg"] == 32735
        lon, lat = fc["features"][0]["geometry"]["coordinates"][0][0]
        assert 28.0 < lon < 30.0 and -27.0 < lat < -25.0
        assert fc["features"][0]["properties"]["ash_pct"] == pytest.approx(16.0)
        assert fc["features"][0]["properties"]["cv_mj_kg"] == pytest.approx(23.6)

        # EXP-7-04: DXF contains true 3DFACE solids on BOTH SCHED_P01_COAL and SCHED_P02_COAL
        r_dxf = client.get(f"/schedule/versions/{sv.version_id}/export?format=dxf", headers=hdrs)
        assert r_dxf.status_code == 200
        doc = ezdxf.read(io.StringIO(r_dxf.content.decode("utf-8")))
        layers = {l.dxf.name for l in doc.layers}
        assert "SCHED_P01_COAL" in layers and "SCHED_P02_COAL" in layers
        faces = [e for e in doc.modelspace() if e.dxftype() == "3DFACE"]
        assert len(faces) >= 8, f"Expected 3DFACE solids, found {len(faces)}"

        # SOL-7-05: MSP XML exports actual task times (02:00-04:00), NOT parent period bounds
        r_xml = client.get(f"/schedule/versions/{sv.version_id}/export?format=msp_xml", headers=hdrs)
        assert r_xml.status_code == 200
        root = ET.fromstring(r_xml.content)
        ns = {"m": "http://schemas.microsoft.com/project"}
        starts = [el.text for el in root.findall(".//m:Task/m:Start", ns)]
        finishes = [el.text for el in root.findall(".//m:Task/m:Finish", ns)]
        assert "2026-01-01T02:00:00" in starts
        assert "2026-01-01T04:00:00" in finishes

        # Round-1 audit: filtered DXF for p2 keeps layer SCHED_P02_COAL (not P01) and outward wall normals
        r_dxf_p2 = client.get(f"/schedule/versions/{sv.version_id}/export?format=dxf&period_ids={p2.period_id}", headers=hdrs)
        assert r_dxf_p2.status_code == 200
        doc_p2 = ezdxf.read(io.StringIO(r_dxf_p2.content.decode("utf-8")))
        p2_layers = {l.dxf.name for l in doc_p2.layers}
        assert "SCHED_P02_COAL" in p2_layers and "SCHED_P01_COAL" not in p2_layers
        # Verify south wall (y=7120000) normal points outward (-Y)
        checked_south = False
        for e in doc_p2.modelspace():
            if e.dxftype() != "3DFACE":
                continue
            pts = [tuple(e.dxf.get(k)) for k in ("vtx0", "vtx1", "vtx2", "vtx3")]
            if all(abs(p[1] - 7120000.0) < 1e-6 for p in pts):
                u = (pts[1][0] - pts[0][0], pts[1][1] - pts[0][1], pts[1][2] - pts[0][2])
                v = (pts[2][0] - pts[0][0], pts[2][1] - pts[0][1], pts[2][2] - pts[0][2])
                ny = u[2] * v[0] - u[0] * v[2]
                assert ny < 0.0, f"Expected outward -Y normal on south wall, got ny={ny}"
                checked_south = True
        assert checked_south

        # Round-1 audit: filtered HTML deck omits unscheduled extra area
        a_extra = ActivityArea(
            site_id=sid, name="UnschedExtra", bench_level="B1050", elevation_rl=1050.0,
            geometry={"polygon": [[700200, 7120200], [700300, 7120200], [700300, 7120300], [700200, 7120300]], "top_rl": 1050.0, "bottom_rl": 1040.0},
            slice_count=1, slice_states=[{"slice_index": 0, "tonnes": 100.0, "is_coal": False}],
        )
        db.add(a_extra)
        db.commit()
        r_html_p1 = client.get(f"/schedule/versions/{sv.version_id}/export?format=html_deck&period_ids={p1.period_id}", headers=hdrs)
        assert r_html_p1.status_code == 200
        assert "UnschedExtra" not in r_html_p1.text

        # Round-1 audit: MSP XML fractional 1.5h task emits PT1H30M0S
        t_frac = Task(
            schedule_version_id=sv.version_id, period_id=p3.period_id, activity_area_id=a1.area_id,
            resource_id=res.resource_id, planned_quantity=50.0,
            start_datetime=datetime(2026, 1, 21, 1, 0, 0), end_datetime=datetime(2026, 1, 21, 2, 30, 0),
            kpi_tags={"is_coal": True},
        )
        db.add(t_frac)
        db.commit()
        r_xml_f = client.get(f"/schedule/versions/{sv.version_id}/export?format=msp_xml&period_ids={p3.period_id}", headers=hdrs)
        assert r_xml_f.status_code == 200
        assert "PT1H30M0S" in r_xml_f.text
    finally:
        db.close()
