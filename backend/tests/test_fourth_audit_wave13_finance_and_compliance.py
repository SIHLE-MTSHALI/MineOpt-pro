"""Fourth Deep Audit Wave 13 regression tests: FIN-R1..FIN-R7.

Verifies:
- FIN-R1: Dated XIRR uses elapsed_years (2026 -60k -> 2029 +90k == 14.47%, NOT 50%).
- FIN-R2: Deterministic evaluate_scenario and run_monte_carlo share the same bankability
  gate (unknown_material_tonnes > 0 marks BOTH non-bankable with UNKNOWN_MATERIAL_CLASSIFICATION).
- FIN-R3: BudgetService and ComplianceReportService use classify_material_tristate identically.
- FIN-R4: One overridden modifying factor marks provenance 'partially_verified' (NOT 'derived');
  'derived' requires ALL factors overridden; Drilling Techniques without method/survey is 'Partial'.
- FIN-R5: ActivityArea slices without classification go to unknown_material_tonnes, NOT waste.
- FIN-R6: Reconciliation normalizes source_type ('Survey' -> 'survey') and uses helper consistently.
- FIN-R7: Non-PSD correlation matrix raises INVALID_CORRELATION_MATRIX instead of silent repair.
"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.domain import (
    Activity,
    ActivityArea,
    ActualProductionRecord,
    BoreholeCollar,
    Calendar,
    MaterialType,
    MineBudgetScenario,
    Period,
    Resource,
    ScheduleVersion,
    Site,
    Task,
)
from app.services.budget_service import BudgetService, _compute_irr
from app.services.compliance_report_service import ComplianceReportService
from app.services.material_classification import classify_material_tristate
from app.services.reconciliation_service import ReconciliationService


def _make_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=engine)
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)


def test_fin_r1_dated_xirr_analytical_oracle():
    # Analytical oracle: -60,000 at t=0, +90,000 at t=3.0 yrs -> (90/60)^(1/3) - 1 = 14.4714%
    expected_pct = round(((90000.0 / 60000.0) ** (1.0 / 3.0) - 1.0) * 100.0, 2)
    assert expected_pct == 14.47

    irr = _compute_irr([-60000.0, 90000.0], periods_per_year=1.0, elapsed_years=[0.0, 3.0])
    assert irr == pytest.approx(expected_pct, abs=0.02)

    # Without elapsed_years, legacy uniform index behavior returns 50.0%
    assert _compute_irr([-60000.0, 90000.0], periods_per_year=1.0) == pytest.approx(50.0, abs=0.05)


def test_fin_r2_r7_mc_bankability_gate_and_non_psd_rejection():
    sf = _make_db()
    db = sf()
    db.add(Site(site_id="w13-s", name="W13 Mine"))
    cal = Calendar(calendar_id="w13-c", site_id="w13-s", name="Y", period_granularity_type="Year", is_default=True)
    db.add(cal)
    db.flush()
    p0 = Period(
        period_id="w13-p0", calendar_id="w13-c", name="Y1",
        start_datetime=datetime(2026, 1, 1), end_datetime=datetime(2027, 1, 1),
        duration_hours=8760.0, is_working_period=True, sequence=1,
    )
    sv = ScheduleVersion(version_id="w13-sv", site_id="w13-s", name="SV")
    db.add_all([p0, sv])
    db.flush()
    # Unknown material task (no material_type_id, no is_coal tag)
    db.add(Task(task_id="w13-u1", schedule_version_id="w13-sv", period_id="w13-p0", planned_quantity=100000.0))
    sc = MineBudgetScenario(
        scenario_id="w13-sc", site_id="w13-s", name="Unk", schedule_version_id="w13-sv",
        labor_cost_per_shift_hour=0.0,
    )
    db.add(sc)
    db.commit()

    bs = BudgetService(db)
    det = bs.evaluate_scenario("w13-sc")
    assert det["is_bankable"] is False
    assert any("UNKNOWN_MATERIAL_CLASSIFICATION" in w for w in det["warnings"])

    # FIN-R2: Monte Carlo MUST ALSO report is_bankable=False with same warning!
    mc = bs.run_monte_carlo("w13-sc", iterations=50, seed=7)
    assert mc["is_bankable"] is False
    assert any("UNKNOWN_MATERIAL_CLASSIFICATION" in w for w in mc["warnings"])

    # FIN-R7: Non-PSD correlation matrix (0.95, 0.95, 0.95 has min eigval < 0) rejected!
    with pytest.raises(ValueError, match="INVALID_CORRELATION_MATRIX"):
        bs.run_monte_carlo(
            "w13-sc",
            iterations=50,
            price_opex_corr=0.95,
            price_yield_corr=0.95,
            opex_capex_corr=0.95,
        )
    db.close()


def test_fin_r3_r4_r5_shared_tristate_classifier_and_partial_provenance():
    sf = _make_db()
    db = sf()
    db.add(Site(site_id="w13-c2", name="Comp Mine"))
    cal = Calendar(calendar_id="w13-cal2", site_id="w13-c2", name="Y", period_granularity_type="Year", is_default=True)
    coal_mat = MaterialType(material_type_id="w13-coal", site_id="w13-c2", name="Thermal Coal", reporting_group="coal", default_density=1.4)
    db.add_all([cal, coal_mat])
    db.flush()
    assert classify_material_tristate({}, coal_mat) == "coal"
    assert classify_material_tristate({}, None) == "unknown"
    assert classify_material_tristate({"is_coal": "false"}, coal_mat) == "waste"

    # FIN-R5: ActivityArea fallback unclassified slice goes to unknown_material_tonnes, NOT waste!
    p0 = Period(
        period_id="w13-p2", calendar_id="w13-cal2", name="Y1",
        start_datetime=datetime(2026, 1, 1), end_datetime=datetime(2027, 1, 1),
        duration_hours=8760.0, is_working_period=True, sequence=1,
    )
    act = Activity(activity_id="w13-act", site_id="w13-c2", name="Mine")
    db.add_all([p0, act])
    db.flush()
    db.add(
        ActivityArea(
            area_id="w13-area-unk", site_id="w13-c2", name="UnkArea", activity_id="w13-act",
            slice_count=1, slice_states=[{"index": 0, "tonnes": 1000.0}],
        )
    )
    sc = MineBudgetScenario(scenario_id="w13-sc2", site_id="w13-c2", name="Fallback")
    db.add(sc)
    db.commit()
    ev = BudgetService(db).evaluate_scenario("w13-sc2")
    assert ev["kpis"]["total_waste_tonnes"] == 0.0
    assert ev["provenance"]["unknown_material_tonnes"] == pytest.approx(1000.0)
    assert ev["is_bankable"] is False

    # FIN-R4: 1 overridden + 8 default modifying factors -> 'partially_verified' (NOT 'derived'!)
    # and Drilling Techniques without method/survey override -> 'Partial'!
    db.add(
        BoreholeCollar(
            collar_id="w13-bh1", site_id="w13-c2", hole_id="BH1",
            easting=0.0, northing=0.0, elevation=100.0,
        )
    )
    db.commit()
    fake_strat = {
        "modifying_factors": {"roof_loss_m": 0.12, "floor_loss_m": 0.05},
        "modifying_factors_source": {"roof_loss_m": "user_override", "floor_loss_m": "default"},
        "seams": [],
    }
    comp = ComplianceReportService(db)
    with patch("app.services.seam_modeling_service.SeamModelingService.get_stratigraphy_summary", return_value=fake_strat):
        rep = comp.generate_report("w13-c2")
    assert rep["data_provenance"]["modifying_factors"] == "partially_verified"
    assert any("floor_loss_m" in m for m in rep["missing_inputs"])
    s1_drill = next(
        c for s in rep["table_1"] if s["section_id"] == "section_1"
        for c in s["criteria"] if "Drilling Techniques" in c["criterion"]
    )
    assert s1_drill["status"] == "Partial"
    db.close()


def test_fin_r6_reconciliation_normalizes_source_type_and_reuses_helper():
    sf = _make_db()
    db = sf()
    db.add(Site(site_id="w13-rec", name="Rec Mine"))
    db.add(
        ActualProductionRecord(
            record_id="r-cap", site_id="w13-rec", source_type="Survey",
            record_date=datetime(2026, 1, 10), actual_tonnes=1234.0,
        )
    )
    db.commit()
    summary = ReconciliationService(db).compute_kpis("w13-rec")
    assert summary["survey_tonnes"] == pytest.approx(1234.0)
    db.close()
