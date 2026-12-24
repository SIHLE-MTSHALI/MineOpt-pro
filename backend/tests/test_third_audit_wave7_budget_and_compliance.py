"""Third Deep Audit — Wave 7 (v2.19.0): Budget, Valuation, Reconciliation &
Compliance (FIN-01..10) independent oracle tests.
"""

from datetime import datetime, timedelta
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.domain import (
    ActivityArea,
    ActualProductionRecord,
    BoreholeCollar,
    Calendar,
    EquipmentUnit,
    MaterialType,
    MineBudgetScenario,
    Period,
    Resource,
    ScheduleVersion,
    ShiftAssignment,
    Site,
    Task,
)
from app.services.budget_service import BudgetService
from app.services.compliance_report_service import ComplianceReportService
from app.services.reconciliation_service import is_comparable_mine_survey_record


@pytest.fixture
def w7_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionLocal()
    db.add(Site(site_id="w7-site", name="Wave 7 Site"))
    db.commit()
    try:
        yield db
    finally:
        db.close()


def _base_scenario(**overrides):
    defaults = dict(
        scenario_id="w7-sc",
        site_id="w7-site",
        name="Base",
        export_split_pct=100.0,
        export_price_per_t=100.0,
        domestic_price_per_t=100.0,
        chpp_yield_pct=100.0,
        coal_mining_cost_per_t=20.0,
        waste_mining_cost_per_bcm=0.0,
        drill_blast_cost_per_bcm=0.0,
        avg_haul_distance_km=0.0,
        haulage_cost_per_t_km=0.0,
        chpp_processing_cost_per_t=0.0,
        rehab_closure_cost_per_bcm=0.0,
        fixed_overhead_per_period=0.0,
        labor_cost_per_shift_hour=0.0,
        royalty_pct=5.0,
        corporate_tax_pct=0.0,
        discount_rate_pct=12.0,
        periods_per_year=1,
        capex_items=[],
    )
    defaults.update(overrides)
    return MineBudgetScenario(**defaults)


def test_fin01_single_calendar_and_elapsed_time_discounting(w7_db):
    """2026 vs 2029 (3 years elapsed) MUST discount by 1.12^3 = 1.404928, ignoring unrelated site calendars."""
    cal_main = Calendar(calendar_id="w7-c1", site_id="w7-site", name="Main", is_default=True)
    cal_other = Calendar(calendar_id="w7-c2", site_id="w7-site", name="Alt", is_default=False)
    w7_db.add_all([cal_main, cal_other])
    w7_db.flush()
    w7_db.add_all([
        Period(period_id="p-2026", calendar_id="w7-c1", name="FY26", start_datetime=datetime(2026, 1, 1), end_datetime=datetime(2027, 1, 1), duration_hours=8760, sequence=1),
        Period(period_id="p-2029", calendar_id="w7-c1", name="FY29", start_datetime=datetime(2029, 1, 1), end_datetime=datetime(2030, 1, 1), duration_hours=8760, sequence=2),
        Period(period_id="p-alt", calendar_id="w7-c2", name="AltIdle", start_datetime=datetime(2027, 6, 1), end_datetime=datetime(2028, 6, 1), duration_hours=8760, sequence=1),
        ScheduleVersion(version_id="w7-sv", site_id="w7-site", name="S", status="Draft"),
        MaterialType(material_type_id="w7-coal", site_id="w7-site", name="Coal", category="Coal"),
        Task(task_id="t1", schedule_version_id="w7-sv", period_id="p-2026", material_type_id="w7-coal", planned_quantity=1000.0, kpi_tags={"is_coal": True}),
        Task(task_id="t2", schedule_version_id="w7-sv", period_id="p-2029", material_type_id="w7-coal", planned_quantity=1000.0, kpi_tags={"is_coal": True}),
        _base_scenario(schedule_version_id="w7-sv", royalty_pct=0.0, discount_rate_pct=12.0, periods_per_year=1),
    ])
    w7_db.commit()

    ev = BudgetService(w7_db).evaluate_scenario("w7-sc")
    assert len(ev["periods"]) == 2  # AltIdle period from cal_other NOT merged!
    assert ev["periods"][1]["discount_factor"] == pytest.approx(1.12 ** 3, rel=1e-3)


def test_fin05_breakeven_no_royalty_double_counting(w7_db):
    """1000t, price=100, royalty=5%, non-royalty cost=20 -> AISC=25, breakeven=20/0.95=21.05."""
    cal = Calendar(calendar_id="w7-c5", site_id="w7-site", name="C", is_default=True)
    w7_db.add_all([
        cal,
        Period(period_id="p5", calendar_id="w7-c5", name="Y1", start_datetime=datetime(2026, 1, 1), end_datetime=datetime(2027, 1, 1), duration_hours=8760, sequence=1),
        ScheduleVersion(version_id="sv5", site_id="w7-site", name="S", status="Draft"),
        MaterialType(material_type_id="m5", site_id="w7-site", name="Coal", category="Coal"),
        Task(task_id="t5", schedule_version_id="sv5", period_id="p5", material_type_id="m5", planned_quantity=1000.0, kpi_tags={"is_coal": True}),
        _base_scenario(scenario_id="sc5", schedule_version_id="sv5", royalty_pct=5.0, coal_mining_cost_per_t=20.0, discount_rate_pct=0.0),
    ])
    w7_db.commit()

    ev = BudgetService(w7_db).evaluate_scenario("sc5")
    assert ev["kpis"]["aisc_per_saleable_t"] == pytest.approx(25.0)
    assert ev["kpis"]["non_royalty_cost_per_saleable_t"] == pytest.approx(20.0)
    assert ev["kpis"]["breakeven_price_per_t"] == pytest.approx(21.05, abs=0.01)


def test_fin02_03_04_06_labor_mc_actuals_and_unknown_material(w7_db):
    cal = Calendar(calendar_id="w7-c6", site_id="w7-site", name="C", is_default=True)
    w7_db.add_all([
        cal,
        Period(period_id="p6", calendar_id="w7-c6", name="Y1", start_datetime=datetime(2026, 1, 1), end_datetime=datetime(2027, 1, 1), duration_hours=8760, sequence=1),
        ScheduleVersion(version_id="sv6", site_id="w7-site", name="S", status="Draft"),
        Resource(resource_id="r6", site_id="w7-site", name="EX1", resource_type="Excavator"),
        EquipmentUnit(unit_id="u6", site_id="w7-site", resource_id="r6", unit_code="EX6", name="EX6"),
        # FIN-02: zero-hour shift assignment MUST NOT satisfy labor bankability!
        ShiftAssignment(assignment_id="sa0", site_id="w7-site", period_id="p6", equipment_unit_id="u6", planned_productive_hours=0.0, status="Unmanned"),
        # FIN-06: task with NO material type and NO is_coal tag -> unknown material!
        Task(task_id="t-unk", schedule_version_id="sv6", period_id="p6", planned_quantity=5000.0, kpi_tags={}),
        # FIN-04: survey record with node_id & no area_id (stockpile rehandle) excluded!
        ActualProductionRecord(record_id="a-sp", site_id="w7-site", period_id="p6", source_type="survey", node_id="sp-1", area_id=None, actual_tonnes=25000.0, record_date=datetime(2026, 6, 1)),
        ActualProductionRecord(record_id="a-mn", site_id="w7-site", period_id="p6", source_type="survey", node_id=None, area_id="ar-1", actual_tonnes=60000.0, record_date=datetime(2026, 6, 1)),
        _base_scenario(scenario_id="sc6", schedule_version_id="sv6", labor_cost_per_shift_hour=50.0, royalty_pct=0.0, discount_rate_pct=0.0),
    ])
    w7_db.commit()

    # FIN-04 shared helper
    rec_sp = w7_db.query(ActualProductionRecord).filter_by(record_id="a-sp").first()
    rec_mn = w7_db.query(ActualProductionRecord).filter_by(record_id="a-mn").first()
    assert is_comparable_mine_survey_record(rec_sp) is False
    assert is_comparable_mine_survey_record(rec_mn) is True

    svc = BudgetService(w7_db)
    ev = svc.evaluate_scenario("sc6")
    # FIN-02 & FIN-06: non-bankable with clear warnings
    assert ev["is_bankable"] is False
    assert ev["provenance"]["labor_modeled"] is False
    assert ev["provenance"]["unknown_material_tonnes"] == pytest.approx(5000.0)
    assert any("UNKNOWN_MATERIAL" in w for w in ev["warnings"])
    assert any("UNSTAFFED_LABOR" in w for w in ev["warnings"])
    # FIN-04: only the 60,000t mine survey record included (not 25,000t stockpile node)
    assert ev["provenance"]["actuals_records_included"] == 1
    assert ev["periods"][0]["actual_tonnes"] == pytest.approx(60000.0)

    # FIN-03: Monte Carlo uses positive lognormal multipliers with clip_counts disclosed
    mc = svc.run_monte_carlo("sc6", iterations=500, price_vol_pct=60.0, opex_vol_pct=60.0, capex_vol_pct=60.0)
    assert mc["assumptions"]["distribution"] == "correlated_multivariate_lognormal_factors"
    assert mc["clip_counts"]["price"] == 0
    assert mc["clip_counts"]["opex"] == 0
    assert mc["clip_counts"]["capex"] == 0


def test_fin07_08_09_compliance_strict_bool_provenance_and_qaqc(w7_db):
    cal = Calendar(calendar_id="w7-c7", site_id="w7-site", name="C", is_default=True)
    w7_db.add_all([
        cal,
        Period(period_id="p7", calendar_id="w7-c7", name="Y1", start_datetime=datetime(2026, 1, 1), end_datetime=datetime(2027, 1, 1), duration_hours=8760, sequence=1),
        ScheduleVersion(version_id="sv7", site_id="w7-site", name="S", status="Draft"),
        # FIN-07: string "false" MUST count as waste, NOT coal!
        Task(task_id="t7", schedule_version_id="sv7", period_id="p7", planned_quantity=100000.0, kpi_tags={"is_coal": "false"}),
        # FIN-09: collar present with NO assay quality fields -> QA/QC MUST be "Partial", not "Data Populated"!
        BoreholeCollar(collar_id="bh1", site_id="w7-site", hole_id="BH01", easting=0.0, northing=0.0, elevation=100.0, total_depth=50.0),
    ])
    w7_db.commit()

    rep = ComplianceReportService(w7_db).generate_report(site_id="w7-site", schedule_version_id="sv7")
    s1_criteria = {c["criterion"]: c for c in rep["table_1"][0]["criteria"]}
    qa_crit = s1_criteria["Verification, QA/QC & Database Integrity"]
    assert qa_crit["status"] == "Partial"
    assert "incomplete" in qa_crit["commentary"].lower()
    # FIN-08: without verified user overrides, modifying_factors provenance is default_unverified
    assert rep["data_provenance"]["modifying_factors"] == "default_unverified"
    # FIN-07: "false" task counted as 0t coal, 100,000t waste
    s4_mining = rep["table_1"][3]["criteria"][0]["commentary"]
    assert "0.0 t coal" in s4_mining and "100,000.0 t waste" in s4_mining


def test_fin10_compare_scenarios_partitions_bankable_first(w7_db):
    cal = Calendar(calendar_id="w7-c10", site_id="w7-site", name="C", is_default=True)
    w7_db.add_all([
        cal,
        Period(period_id="p10", calendar_id="w7-c10", name="Y1", start_datetime=datetime(2026, 1, 1), end_datetime=datetime(2027, 1, 1), duration_hours=8760, sequence=1),
        ScheduleVersion(version_id="sv10", site_id="w7-site", name="S", status="Draft"),
        ScheduleVersion(version_id="sv10-empty", site_id="w7-site", name="Empty", status="Draft"),
        MaterialType(material_type_id="m10", site_id="w7-site", name="Coal", category="Coal"),
        Resource(resource_id="r10", site_id="w7-site", name="EX", resource_type="Excavator"),
        EquipmentUnit(unit_id="u10", site_id="w7-site", resource_id="r10", unit_code="EX10", name="EX10"),
        ShiftAssignment(assignment_id="sa10", site_id="w7-site", period_id="p10", equipment_unit_id="u10", planned_productive_hours=100.0, status="Assigned"),
        Task(task_id="t10", schedule_version_id="sv10", period_id="p10", material_type_id="m10", planned_quantity=1000.0, kpi_tags={"is_coal": True}),
        ActivityArea(area_id="aa10", site_id="w7-site", name="HugeSynth", slice_states=[{"slice_index": 0, "tonnes": 100000.0, "is_coal": True}]),
        _base_scenario(scenario_id="sc-bank", name="BankableSmall", schedule_version_id="sv10", export_price_per_t=50.0, discount_rate_pct=0.0, royalty_pct=0.0),
        _base_scenario(scenario_id="sc-nonbank", name="NonBankableHuge", schedule_version_id="sv10-empty", export_price_per_t=500.0, discount_rate_pct=0.0, royalty_pct=0.0),
    ])
    w7_db.commit()

    cmp_res = BudgetService(w7_db).compare_scenarios("w7-site")
    assert cmp_res["bankable_count"] == 1
    assert cmp_res["non_bankable_count"] == 1
    assert cmp_res["scenarios"][0]["scenario_id"] == "sc-bank"
    assert cmp_res["scenarios"][1]["scenario_id"] == "sc-nonbank"
