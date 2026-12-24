"""
Wave 4 Re-Audit Independent Oracle Tests (Issue #138 -> v2.10.0).

Covers findings #1-#8 (Budget calendar/DCF/tax/depreciation/loss-carryforward/MC/actuals/bools)
and #13-#15 (Compliance report strict schedule scoping, provenance/readiness, illustrative banners).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Site
from app.domain.models_reconciliation import ActualProductionRecord
from app.domain.models_resource import ActivityArea, MaterialType, Resource
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_shift_scheduling import EquipmentUnit, ShiftAssignment
from app.main import app
from app.services.budget_service import BudgetService
from app.services.compliance_report_service import (
    ILLUSTRATIVE_DISCLAIMER_BANNER,
    ComplianceReportService,
)


@pytest.fixture()
def db_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionLocal()
    try:
        yield db, SessionLocal
    finally:
        db.close()
        engine.dispose()


def _seed_site_and_periods(db, site_id: str, n_periods: int = 5):
    db.add(Site(site_id=site_id, name=f"Site {site_id}", time_zone="UTC", crs_epsg=32613))
    cal = Calendar(calendar_id=f"cal-{site_id}", site_id=site_id, name="Quarterly Cal")
    db.add(cal)
    base_dt = datetime(2026, 1, 1, tzinfo=timezone.utc)
    periods = []
    for i in range(n_periods):
        p = Period(
            period_id=f"p-{site_id}-{i}",
            calendar_id=cal.calendar_id,
            name=f"P{i}",
            start_datetime=base_dt + timedelta(days=90 * i),
            end_datetime=base_dt + timedelta(days=90 * (i + 1)),
            duration_hours=2160.0,
        )
        db.add(p)
        periods.append(p)
    db.commit()
    return periods


def _api_client(SessionLocal):
    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    client.post("/auth/register", json={"username": "w4_admin", "password": "StrongPassword!404"})
    from tests.conftest import grant_role_in_db

    grant_role_in_db(SessionLocal, "w4_admin", "admin")
    tok = client.post(
        "/auth/token",
        data={"username": "w4_admin", "password": "StrongPassword!404"},
    ).json()["access_token"]
    return client, {"Authorization": f"Bearer {tok}"}


# ---------------------------------------------------------------------------
# Finding #1: Leading idle periods preserved, CAPEX index aligned, out-of-horizon flagged
# ---------------------------------------------------------------------------
def test_01_budget_leading_idle_periods_capex_alignment_and_out_of_horizon_warning(db_session):
    db, _ = db_session
    periods = _seed_site_and_periods(db, "w4-lead", n_periods=5)
    db.add(MaterialType(material_type_id="m-coal-1", site_id="w4-lead", name="Coal", category="Coal"))
    db.add(ScheduleVersion(version_id="sv-lead", site_id="w4-lead", name="Delayed Start", status="Draft"))
    # Tasks ONLY in P2 and P3 (P0 and P1 are leading pre-strip/idle periods)
    db.add(Task(
        task_id="t-p2", schedule_version_id="sv-lead", period_id=periods[2].period_id,
        planned_quantity=100_000.0, material_type_id="m-coal-1", kpi_tags={"is_coal": True},
    ))
    db.add(Task(
        task_id="t-p3", schedule_version_id="sv-lead", period_id=periods[3].period_id,
        planned_quantity=100_000.0, material_type_id="m-coal-1", kpi_tags={"is_coal": True},
    ))
    db.commit()

    svc = BudgetService(db)
    sc = svc.create_scenario(
        "w4-lead",
        {
            "name": "Leading Idle Test",
            "discount_rate_pct": 12.0,
            "periods_per_year": 4.0,
            "capex_items": [
                {"item": "Early Box Cut", "period_index": 0, "amount": 1_000_000.0},
                {"item": "Mid Upgrade", "period_index": 2, "amount": 500_000.0},
                {"item": "Post Horizon Plant", "period_index": 9, "amount": 2_000_000.0},
            ],
        },
    )

    ev = svc.evaluate_scenario(sc.scenario_id)
    assert len(ev["periods"]) == 4  # P0, P1, P2, P3
    assert [p["period_index"] for p in ev["periods"]] == [0, 1, 2, 3]
    assert [p["period_name"] for p in ev["periods"]] == ["P0", "P1", "P2", "P3"]
    assert ev["provenance"]["leading_zero_volume_periods_preserved"] == 2
    assert ev["provenance"]["zero_volume_periods_preserved"] == 2

    # Third Deep Audit FIN-01: elapsed-time discounting over exact 90-day period timestamps
    el_yrs_2 = (periods[2].start_datetime - periods[0].start_datetime).total_seconds() / (365.25 * 86400.0)
    assert ev["periods"][0]["capex"] == pytest.approx(1_000_000.0)
    assert ev["periods"][0]["discount_factor"] == pytest.approx(1.0, abs=1e-6)
    assert ev["periods"][2]["capex"] == pytest.approx(500_000.0)
    assert ev["periods"][2]["discount_factor"] == pytest.approx((1.0 + 0.12) ** el_yrs_2, abs=1e-5)

    # Out-of-horizon CAPEX must NOT be silently dropped
    assert ev["kpis"]["excluded_out_of_horizon_capex"] == pytest.approx(2_000_000.0)
    assert len(ev["unallocated_capex_items"]) == 1
    assert ev["unallocated_capex_items"][0]["period_index"] == 9
    assert any("OUT_OF_HORIZON_CAPEX" in w and "Post Horizon Plant" in w for w in ev["warnings"])
    assert ev["is_bankable"] is False

    # Negative period_index rejected
    sc_neg = svc.create_scenario(
        "w4-lead",
        {"name": "Neg Capex", "capex_items": [{"item": "Bad", "period_index": -1, "amount": 100.0}]},
    )
    with pytest.raises(ValueError, match="INVALID_CAPEX_PERIOD"):
        svc.evaluate_scenario(sc_neg.scenario_id)


# ---------------------------------------------------------------------------
# Findings #2 & #3: ActivityArea non-bankable flag & unstaffed labor warning
# ---------------------------------------------------------------------------
def test_02_03_budget_activity_areas_non_bankable_and_unstaffed_labor_warning(db_session):
    db, _ = db_session
    _seed_site_and_periods(db, "w4-area", n_periods=4)
    db.add(ActivityArea(
        area_id="aa-1",
        site_id="w4-area",
        name="Unscheduled Block",
        slice_states=[
            {"slice_index": 0, "is_coal": False, "tonnes": 460_000.0, "volume_bcm": 200_000.0},
            {"slice_index": 1, "is_coal": True, "tonnes": 200_000.0},
        ],
    ))
    db.commit()

    svc = BudgetService(db)
    sc = svc.create_scenario(
        "w4-area",
        {"name": "Area Fallback", "capex_items": [{"item": "Init", "period_index": 0, "amount": 100_000.0}]},
    )
    ev = svc.evaluate_scenario(sc.scenario_id)
    assert ev["is_bankable"] is False
    assert ev["valuation_basis"] == "illustrative_levelized_non_bankable"
    assert ev["provenance"]["timing_basis"] == "synthetic_uniform_levelized"
    assert any("NON_BANKABLE_TIMING" in w for w in ev["warnings"])
    assert any("UNSTAFFED_LABOR_ASSUMPTION" in w for w in ev["warnings"])

    csv_out = svc.export_csv(sc.scenario_id)
    html_out = svc.export_html(sc.scenario_id)
    assert "non-bankable" in csv_out.lower()
    assert "NON_BANKABLE_TIMING" in csv_out
    assert "VALUATION NOTICE" in html_out

    # Now test schedule-tasks site: unstaffed -> non-bankable; staffed -> bankable
    periods2 = _seed_site_and_periods(db, "w4-staff", n_periods=2)
    db.add(MaterialType(material_type_id="m-c2", site_id="w4-staff", name="Coal", category="Coal"))
    db.add(ScheduleVersion(version_id="sv-s2", site_id="w4-staff", name="Staffed Plan", status="Draft"))
    db.add(Task(
        task_id="t-s2", schedule_version_id="sv-s2", period_id=periods2[0].period_id,
        planned_quantity=100_000.0, material_type_id="m-c2", kpi_tags={"is_coal": True},
    ))
    db.commit()
    sc2 = svc.create_scenario(
        "w4-staff",
        {"name": "Staff Test", "labor_cost_per_shift_hour": 100.0, "capex_items": [{"item": "Init", "period_index": 0, "amount": 50_000.0}]},
    )
    ev_unstaffed = svc.evaluate_scenario(sc2.scenario_id)
    assert ev_unstaffed["is_bankable"] is False
    assert ev_unstaffed["kpis"]["labor_cost_modeled"] is False
    assert any("UNSTAFFED_LABOR_ASSUMPTION" in w for w in ev_unstaffed["warnings"])

    db.add(Resource(
        resource_id="res-w4-1",
        site_id="w4-staff",
        name="Shovel Fleet 1",
        resource_type="Excavator",
    ))
    db.add(EquipmentUnit(
        unit_id="eq-w4-1",
        site_id="w4-staff",
        resource_id="res-w4-1",
        unit_code="EX01",
        name="Excavator 01",
    ))
    db.add(ShiftAssignment(
        assignment_id="sa-1",
        site_id="w4-staff",
        period_id=periods2[0].period_id,
        equipment_unit_id="eq-w4-1",
        planned_productive_hours=200.0,
    ))
    db.commit()
    ev_staffed = svc.evaluate_scenario(sc2.scenario_id)
    assert ev_staffed["is_bankable"] is True
    assert ev_staffed["valuation_basis"] == "schedule_driven"
    assert ev_staffed["kpis"]["labor_cost_modeled"] is True
    assert ev_staffed["periods"][0]["labor_cost"] == pytest.approx(20_000.0)


# ---------------------------------------------------------------------------
# Finding #4: Strict yield validation without silent 10% floor
# ---------------------------------------------------------------------------
def test_04_budget_strict_yield_and_parameter_validation_no_silent_clamp(db_session):
    db, SessionLocal = db_session
    periods = _seed_site_and_periods(db, "w4-yld", n_periods=2)
    db.add(MaterialType(material_type_id="m-cy", site_id="w4-yld", name="Coal", category="Coal"))
    db.add(ScheduleVersion(version_id="sv-y", site_id="w4-yld", name="Yield Plan", status="Draft"))
    db.add(Task(
        task_id="t-y", schedule_version_id="sv-y", period_id=periods[0].period_id,
        planned_quantity=100_000.0, material_type_id="m-cy", kpi_tags={"is_coal": True},
    ))
    db.commit()

    svc = BudgetService(db)
    # 5% yield MUST stay 5% (never bumped to 10%)
    sc_low = svc.create_scenario(
        "w4-yld",
        {"name": "Low Yield", "chpp_yield_pct": 5.0, "capex_items": [{"item": "None", "period_index": 0, "amount": 0.0}]},
    )
    ev = svc.evaluate_scenario(sc_low.scenario_id)
    assert ev["kpis"]["effective_yield_pct"] == pytest.approx(5.0)
    assert ev["kpis"]["total_saleable_tonnes"] == pytest.approx(5_000.0)
    assert ev["kpis"]["yield_clamped"] is False

    # 0% and 120% yield MUST raise ValueError
    with pytest.raises(ValueError, match="INVALID_BUDGET_PARAMETER"):
        svc.create_scenario("w4-yld", {"name": "Zero Yield", "chpp_yield_pct": 0.0})
    with pytest.raises(ValueError, match="INVALID_BUDGET_PARAMETER"):
        svc.create_scenario("w4-yld", {"name": "Over Yield", "chpp_yield_pct": 120.0})

    # Verify HTTP 422 via router
    client, headers = _api_client(SessionLocal)
    try:
        r0 = client.post(
            "/budget/site/w4-yld/scenarios",
            json={"name": "Bad Zero", "chpp_yield_pct": 0.0},
            headers=headers,
        )
        assert r0.status_code == 422
        r120 = client.post(
            "/budget/site/w4-yld/scenarios",
            json={"name": "Bad Over", "chpp_yield_pct": 120.0},
            headers=headers,
        )
        assert r120.status_code == 422
        ru = client.put(
            f"/budget/scenarios/{sc_low.scenario_id}",
            json={"chpp_yield_pct": 120.0},
            headers=headers,
        )
        assert ru.status_code == 422
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Findings #5 & #7: Exact depreciation + tax-loss carry-forward & MC deterministic identity
# ---------------------------------------------------------------------------
def test_05_07_budget_depreciation_loss_carryforward_and_mc_deterministic_identity(db_session):
    db, _ = db_session
    periods = _seed_site_and_periods(db, "w4-tax", n_periods=4)
    db.add(MaterialType(material_type_id="m-ct", site_id="w4-tax", name="Coal", category="Coal"))
    db.add(ScheduleVersion(version_id="sv-t", site_id="w4-tax", name="Tax Plan", status="Draft"))
    # P0 low coal (causes negative EBIT with $1M depreciation -> tax-loss CF)
    # P1-P3 profitable coal
    qtys = [10_000.0, 50_000.0, 50_000.0, 50_000.0]
    for i, q in enumerate(qtys):
        db.add(Task(
            task_id=f"t-tax-{i}", schedule_version_id="sv-t", period_id=periods[i].period_id,
            planned_quantity=q, material_type_id="m-ct", kpi_tags={"is_coal": True},
        ))
    db.commit()

    svc = BudgetService(db)
    sc = svc.create_scenario(
        "w4-tax",
        {
            "name": "Tax Oracle",
            "export_price_per_t": 100.0,
            "domestic_price_per_t": 100.0,
            "export_split_pct": 100.0,
            "royalty_pct": 0.0,
            "waste_mining_cost_per_bcm": 0.0,
            "coal_mining_cost_per_t": 0.0,
            "drill_blast_cost_per_bcm": 0.0,
            "haulage_cost_per_t_km": 0.0,
            "avg_haul_distance_km": 0.0,
            "chpp_processing_cost_per_t": 0.0,
            "chpp_yield_pct": 100.0,
            "rehab_closure_cost_per_bcm": 0.0,
            "fixed_overhead_per_period": 500_000.0,
            "labor_cost_per_shift_hour": 0.0,
            "discount_rate_pct": 10.0,
            "corporate_tax_pct": 30.0,
            "periods_per_year": 4.0,
            "capex_items": [
                {"item": "Dragline", "period_index": 0, "amount": 4_000_000.0, "useful_life_periods": 4},
            ],
        },
    )

    ev = svc.evaluate_scenario(sc.scenario_id)
    assert ev["kpis"]["tax_methodology"] == "straight_line_depreciation_with_loss_carryforward"

    # Independent hand oracle
    r_per = (1.0 + 0.10) ** 0.25 - 1.0
    loss_cf = 0.0
    expected_npv = 0.0
    for i, q in enumerate(qtys):
        rev = q * 100.0
        opex = 500_000.0
        ebitda = rev - opex
        capex = 4_000_000.0 if i == 0 else 0.0
        depr = 1_000_000.0
        ebit = ebitda - depr
        if ebit < 0:
            loss_app = 0.0
            loss_cf += -ebit
            taxable = 0.0
        else:
            loss_app = min(ebit, loss_cf)
            loss_cf -= loss_app
            taxable = ebit - loss_app
        tax = taxable * 0.30
        fcf = ebitda - tax - capex
        el_yrs_i = (periods[i].start_datetime - periods[0].start_datetime).total_seconds() / (365.25 * 86400.0)
        expected_npv += fcf / ((1.0 + 0.10) ** el_yrs_i)

        row = ev["periods"][i]
        assert row["depreciation"] == pytest.approx(depr, abs=1e-2)
        assert row["ebit"] == pytest.approx(ebit, abs=1e-2)
        assert row["loss_carryforward_applied"] == pytest.approx(loss_app, abs=1e-2)
        assert row["loss_carryforward_closing"] == pytest.approx(loss_cf, abs=1e-2)
        assert row["taxable_income"] == pytest.approx(taxable, abs=1e-2)
        assert row["tax"] == pytest.approx(tax, abs=1e-2)
        assert row["free_cashflow"] == pytest.approx(fcf, abs=1e-2)

    assert ev["kpis"]["npv"] == pytest.approx(expected_npv, abs=1e-2)
    assert ev["kpis"]["lom_depreciation"] == pytest.approx(4_000_000.0, abs=1e-2)
    assert ev["kpis"]["closing_tax_loss_carryforward"] == pytest.approx(0.0, abs=1e-2)

    # Zero-volatility Monte Carlo MUST reproduce deterministic NPV identically
    mc = svc.run_monte_carlo(
        sc.scenario_id,
        iterations=50,
        price_vol_pct=0.0,
        opex_vol_pct=0.0,
        yield_vol_pct=0.0,
        capex_vol_pct=0.0,
        seed=7,
    )
    assert mc["assumptions"]["effective_iterations"] == 50
    assert mc["assumptions"]["price_sigma_pct"] == 0.0
    assert mc["assumptions"]["physical_yield_bounds"] == [0.0, 1.0]
    assert mc["assumptions"]["tax_methodology"] == "straight_line_depreciation_with_loss_carryforward"
    assert mc["mean_npv"] == pytest.approx(ev["kpis"]["npv"], abs=0.05)
    assert mc["p10_npv"] == pytest.approx(ev["kpis"]["npv"], abs=0.05)
    assert mc["p50_npv"] == pytest.approx(ev["kpis"]["npv"], abs=0.05)
    assert mc["p90_npv"] == pytest.approx(ev["kpis"]["npv"], abs=0.05)

    # Negative volatility rejected (no silent floor)
    with pytest.raises(ValueError, match="INVALID_BUDGET_PARAMETER"):
        svc.run_monte_carlo(sc.scenario_id, iterations=50, price_vol_pct=-5.0)


# ---------------------------------------------------------------------------
# Findings #6 & #8: Single-basis actuals filter, strict boolean parsing, waste density
# ---------------------------------------------------------------------------
def test_06_08_budget_actuals_source_type_filter_strict_bool_and_waste_density(db_session):
    db, _ = db_session
    periods = _seed_site_and_periods(db, "w4-act", n_periods=2)
    db.add(MaterialType(
        material_type_id="m-ob-dense",
        site_id="w4-act",
        name="Hard Sandstone",
        category="Waste",
        default_density=2.65,
    ))
    db.add(ScheduleVersion(version_id="sv-act", site_id="w4-act", name="Actuals Plan", status="Draft"))
    # String "false" MUST parse as waste (NOT coal), and haulage MUST use 26,500 t (NOT 10,000 * 2.30 = 23,000 t)
    db.add(Task(
        task_id="t-ob-str",
        schedule_version_id="sv-act",
        period_id=periods[0].period_id,
        planned_quantity=26_500.0,
        material_type_id="m-ob-dense",
        kpi_tags={"is_coal": "false"},
    ))
    # Mixed actuals sources in same period -> default survey ONLY (no double counting or lab_assay)
    for idx, (src, val) in enumerate([
        ("survey", 50_000.0),
        ("weighbridge", 51_000.0),
        ("plant_feed", 48_000.0),
        ("lab_assay", 14.5),
    ]):
        db.add(ActualProductionRecord(
            record_id=f"rec-{idx}",
            site_id="w4-act",
            period_id=periods[0].period_id,
            source_type=src,
            actual_tonnes=val,
        ))
    db.commit()

    svc = BudgetService(db)
    sc = svc.create_scenario(
        "w4-act",
        {
            "name": "Actuals & Density",
            "haulage_cost_per_t_km": 1.0,
            "avg_haul_distance_km": 2.0,
            "waste_mining_cost_per_bcm": 0.0,
            "drill_blast_cost_per_bcm": 0.0,
            "rehab_closure_cost_per_bcm": 0.0,
            "fixed_overhead_per_period": 0.0,
            "capex_items": [{"item": "None", "period_index": 0, "amount": 0.0}],
        },
    )
    ev = svc.evaluate_scenario(sc.scenario_id)
    row = ev["periods"][0]
    assert row["rom_coal_tonnes"] == 0.0
    assert row["waste_tonnes"] == pytest.approx(26_500.0)
    assert row["waste_bcm"] == pytest.approx(10_000.0)
    assert row["haulage_cost"] == pytest.approx(26_500.0 * 2.0 * 1.0)
    assert row["actual_tonnes"] == pytest.approx(50_000.0)
    assert ev["provenance"]["actuals_source_type"] == "survey"
    assert ev["provenance"]["actuals_records_included"] == 1
    assert ev["provenance"]["actuals_records_excluded_other_sources"] == 3

    # lab_assay cannot be selected as a tonnage basis
    with pytest.raises(ValueError, match="INVALID_BUDGET_PARAMETER"):
        svc.evaluate_scenario(sc.scenario_id, actuals_source_type="lab_assay")


# ---------------------------------------------------------------------------
# Findings #13, #14, #15: Compliance strict schedule scoping, provenance & banners
# ---------------------------------------------------------------------------
def test_13_14_15_compliance_strict_schedule_provenance_and_banners(db_session):
    db, SessionLocal = db_session
    _seed_site_and_periods(db, "w4-comp-a", n_periods=1)
    _seed_site_and_periods(db, "w4-comp-b", n_periods=1)
    db.add(ScheduleVersion(version_id="sv-comp-a", site_id="w4-comp-a", name="Site A Plan", status="Draft"))
    db.add(ScheduleVersion(version_id="sv-comp-b", site_id="w4-comp-b", name="Site B Plan", status="Draft"))
    db.commit()

    client, headers = _api_client(SessionLocal)
    try:
        # #13: Explicit nonexistent schedule_version_id -> 404 (no silent fallback)
        r_miss = client.post(
            "/reporting/site/w4-comp-a/compliance-report",
            json={"standard": "DUAL_JORC_SAMREC", "schedule_version_id": "does-not-exist"},
            headers=headers,
        )
        assert r_miss.status_code == 404

        # #13: Cross-site schedule_version_id -> 404
        r_cross = client.post(
            "/reporting/site/w4-comp-a/compliance-report",
            json={"standard": "DUAL_JORC_SAMREC", "schedule_version_id": "sv-comp-b"},
            headers=headers,
        )
        assert r_cross.status_code == 404

        # #14 & #15: Empty site report provenance, honest Table 1, and illustrative banner
        r_ok = client.post(
            "/reporting/site/w4-comp-a/compliance-report",
            json={"standard": "DUAL_JORC_SAMREC"},
            headers=headers,
        )
        assert r_ok.status_code == 200
        rep = r_ok.json()
        assert rep["readiness_status"] == "INCOMPLETE_DRAFT"
        assert rep["is_statutory_compliant"] is False
        assert rep["disclaimer_banner"] == ILLUSTRATIVE_DISCLAIMER_BANNER

        prov = rep["data_provenance"]
        assert prov["drillhole_collars"] == "not_assessed"
        assert prov["quality_fields"] == "not_assessed"
        assert prov["geological_loss_pct"] == "default"
        assert prov["rpeee_statement"] == "not_assessed"

        all_criteria = [c for sec in rep["table_1"] for c in sec["criteria"]]
        all_text = " ".join(c["commentary"] for c in all_criteria)
        assert "Ash, CV, Moisture, RD" not in all_text
        assert "no selective high-grade cutting" not in all_text.lower()
        assert all(c["status"] != "Data Populated" for c in all_criteria)

        # CSV row 1 and HTML banner both carry verbatim disclaimer
        csv_out = ComplianceReportService.render_csv(rep)
        first_line = csv_out.splitlines()[0]
        assert ILLUSTRATIVE_DISCLAIMER_BANNER in first_line
        import html as _html

        html_out = ComplianceReportService.render_html(rep)
        assert ILLUSTRATIVE_DISCLAIMER_BANNER in _html.unescape(html_out)
        assert "illustrative-banner" in html_out
    finally:
        app.dependency_overrides.clear()
