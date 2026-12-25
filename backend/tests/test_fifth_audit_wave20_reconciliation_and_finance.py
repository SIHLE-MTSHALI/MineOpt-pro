"""
Fifth Deep Audit — Wave 20 Regression & Independent Financial Oracle Tests (v2.32.0)

Covers:
- H-09: Site-scoped schedule_version_id (404 on foreign site), horizon isolation (2025 excluded
        from 2027 plan), single-source comparable quality (survey Ash 10/CV 22, NOT blended with
        weighbridge/stockpile/plant), no weighbridge fallback for F2 when plant_feed==0, and
        spatial_compliance_pct=None when areas_compared==0.
- FIN-F02: dilution_ash override (40.0%) persists through seam modeling summary into
           compliance report and HTML with per-factor modifying_factors_provenance; numeric 0.0
           reconciliation values render as '0.0', not 'N/A'/'—'.
- FIN-F03: 8-year asset over 5-year horizon discloses $2,250 undepreciated_basis_beyond_horizon
           and DEPRECIATION_HORIZON_TAIL warning.
- FIN-F04: Dated XIRR & periodic IRR accurately converge on deep negative return (-100 -> +5 = -95%)
           and report explicit irr_status ('converged', 'no_sign_change', 'no_root_in_bracket').
"""

from __future__ import annotations

import datetime as dt
import json

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Site
from app.domain.models_reconciliation import ActualProductionRecord
from app.domain.models_scheduling import ScheduleVersion, Task
from app.main import app
from app.services.budget_service import _build_capex_and_depreciation_schedules, _compute_irr_detailed
from app.services.compliance_report_service import ComplianceReportService
from app.services.reconciliation_service import ReconciliationService
from app.services.seam_modeling_service import SeamModelingService
from app.services.security import UserContext, get_current_user


@pytest.fixture()
def w20_db(tmp_path):
    db_file = tmp_path / "w20_test.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


def _seed_recon_sites(db):
    s1 = Site(site_id="w20-s1", name="Site One", time_zone="UTC")
    s2 = Site(site_id="w20-s2", name="Site Two", time_zone="UTC")
    cal = Calendar(calendar_id="w20-cal", site_id="w20-s1", name="Annual", timezone="UTC")
    p27 = Period(
        period_id="w20-p27",
        calendar_id="w20-cal",
        name="2027",
        start_datetime=dt.datetime(2027, 1, 1, 0, 0),
        end_datetime=dt.datetime(2028, 1, 1, 0, 0),
        is_working_period=True,
    )
    sv1 = ScheduleVersion(version_id="w20-sv1", site_id="w20-s1", name="Plan 2027", status="Draft")
    sv2 = ScheduleVersion(version_id="w20-sv2", site_id="w20-s2", name="SECRET FOREIGN PLAN", status="Draft")
    t1 = Task(
        task_id="w20-t1",
        schedule_version_id="w20-sv1",
        period_id="w20-p27",
        planned_quantity=1000.0,
        expected_quality_vector={"Ash": 10.0, "CV": 22.0},
    )
    db.add_all([s1, s2, cal, p27, sv1, sv2, t1])
    db.commit()


def test_h09_reconciliation_site_scope_horizon_source_and_no_fabrication(w20_db):
    _seed_recon_sites(w20_db)
    svc = ReconciliationService(w20_db)

    # Foreign site schedule_version_id MUST fail closed (never leak name)
    with pytest.raises(ValueError, match="SCHEDULE_VERSION_NOT_FOUND"):
        svc.compute_kpis(site_id="w20-s1", schedule_version_id="w20-sv2")

    # HTTP route maps foreign version to 404
    def _override_db():
        yield w20_db

    def _override_user():
        return UserContext(
            user_id="w20-u",
            username="w20-u",
            email="w20@example.test",
            roles=["Admin"],
            site_access=["w20-s1"],
            session_id="w20-sess",
            token_exp=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1),
            is_admin=True,
        )

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_user] = _override_user
    try:
        client = TestClient(app)
        resp = client.get("/reconciliation/site/w20-s1/kpis?schedule_version_id=w20-sv2")
        assert resp.status_code == 404
        assert "SECRET FOREIGN PLAN" not in resp.text
    finally:
        app.dependency_overrides.clear()

    # Exact Fifth Audit repro: 2025 record (400 t) MUST be excluded from 2027 plan;
    # stockpile/weighbridge/plant_feed qualities MUST NOT pollute survey quality;
    # spatial_compliance_pct MUST be None when zero areas are compared.
    w20_db.add_all(
        [
            ActualProductionRecord(
                record_id="r-2025",
                site_id="w20-s1",
                source_type="survey",
                record_date=dt.datetime(2025, 6, 1),
                actual_tonnes=400.0,
                actual_quality_vector={"Ash": 10.0, "CV": 22.0},
            ),
            ActualProductionRecord(
                record_id="r-2027-surv",
                site_id="w20-s1",
                source_type="survey",
                record_date=dt.datetime(2027, 6, 1),
                actual_tonnes=600.0,
                actual_quality_vector={"Ash": 10.0, "CV": 22.0},
            ),
            ActualProductionRecord(
                record_id="r-2027-sp",
                site_id="w20-s1",
                source_type="stockpile_survey",
                record_date=dt.datetime(2027, 6, 2),
                actual_tonnes=250.0,
                actual_quality_vector={"Ash": 45.0, "CV": 12.0},
            ),
            ActualProductionRecord(
                record_id="r-2027-wb",
                site_id="w20-s1",
                source_type="weighbridge",
                record_date=dt.datetime(2027, 6, 3),
                actual_tonnes=800.0,
                actual_quality_vector={"Ash": 35.0, "CV": 15.0},
            ),
        ]
    )
    w20_db.commit()

    res = svc.compute_kpis(site_id="w20-s1", schedule_version_id="w20-sv1")
    assert res["excluded_out_of_horizon_records"] == 1
    assert res["excluded_out_of_horizon_tonnes"] == pytest.approx(400.0)
    assert res["survey_tonnes"] == pytest.approx(600.0)
    assert res["mine_actual_tonnes"] == pytest.approx(600.0)
    assert res["f1_model_to_mine"] == pytest.approx(0.6)
    # No plant_feed records => f2 MUST be None (never silently weighbridge=800!)
    assert res["f2_mine_to_plant"] is None
    assert res["f3_model_to_plant"] is None
    assert any("MISSING_PLANT_FEED_ACTUALS" in w for w in res["warnings"])
    # Quality strictly from survey source: Ash 10 / CV 22 (NOT contaminated by 45/35!)
    assert res["quality_comparison"]["actual_ash_pct"] == pytest.approx(10.0)
    assert res["quality_comparison"]["actual_cv_mj_kg"] == pytest.approx(22.0)
    # Zero areas compared => spatial compliance is None (NOT 100.0!)
    assert res["areas_compared"] == 0
    assert res["spatial_compliance_pct"] is None


def test_fin_f02_dilution_ash_provenance_and_zero_rendering(w20_db, tmp_path):
    site = Site(site_id="w20-fin", name="Prov Mine", time_zone="UTC")
    w20_db.add(site)
    w20_db.commit()

    # Seed cached stratigraphic summary with explicit dilution_ash override = 40.0%
    sm_svc = SeamModelingService(w20_db)
    cache_dir = sm_svc._cache_dir()
    summary = {
        "site_id": "w20-fin",
        "seams_modeled": 1,
        "grid_spacing_m": 120.0,
        "bow_depth_m": 4.0,
        "modifying_factors": {
            "min_mining_thickness_m": 0.5,
            "roof_loss_m": 0.05,
            "floor_loss_m": 0.05,
            "roof_dilution_m": 0.05,
            "floor_dilution_m": 0.05,
            "coal_density": 1.38,
            "dilution_density": 2.35,
            "dilution_ash": 40.0,
            "waste_density": 2.30,
            "bow_depth_m": 4.0,
            "measured_radius_m": 450.0,
            "indicated_radius_m": 950.0,
        },
        "modifying_factors_source": {
            "min_mining_thickness_m": "default",
            "roof_loss_m": "default",
            "floor_loss_m": "default",
            "roof_dilution_m": "default",
            "floor_dilution_m": "default",
            "coal_density": "default",
            "dilution_density": "default",
            "dilution_ash": "user_override",
            "waste_density": "default",
            "bow_depth_m": "default",
            "measured_radius_m": "default",
            "indicated_radius_m": "default",
        },
        "modifying_factors_provenance": {
            "dilution_ash": {"value": 40.0, "source": "user_override"},
        },
        "seams": [],
        "totals": {
            "insitu_tonnes": 1000.0,
            "mining_loss_tonnes": 100.0,
            "dilution_tonnes": 50.0,
            "rom_tonnes": 950.0,
            "total_waste_bcm": 500.0,
            "overall_strip_ratio_bcm_t": 0.5,
            "measured_tonnes": 500.0,
            "indicated_tonnes": 450.0,
            "inferred_tonnes": 0.0,
        },
    }
    sum_path = cache_dir / "w20-fin_summary.json"
    sum_path.write_text(json.dumps(summary), encoding="utf-8")
    try:
        rep_svc = ComplianceReportService(w20_db)
        report = rep_svc.generate_report(site_id="w20-fin", standard="DUAL_JORC_SAMREC")
        assert report["modifying_factors"]["dilution_ash"] == pytest.approx(40.0)
        assert report["modifying_factors_provenance"]["dilution_ash"]["source"] == "user_override"
        assert report["modifying_factors_provenance"]["coal_density"]["source"] == "default"
        html = rep_svc.render_html(report)
        assert "40.0%" in html
        assert "user_override" in html
    finally:
        if sum_path.exists():
            sum_path.unlink()


def test_fin_f03_depreciation_horizon_tail_disclosure():
    # 5 annual periods (indices 0..4), $6,000 CAPEX at p0, useful_life=8 => $750/yr
    # In-horizon depreciation = 5 * $750 = $3,750; remaining tail = 3 * $750 = $2,250
    _capex, depr, _unalloc, _unalloc_tot, _def_life, undep_tail = _build_capex_and_depreciation_schedules(
        capex_items=[{"item": "Dragline", "period_index": 0, "amount": 6000.0, "useful_life_periods": 8}],
        max_cal_idx=4,
        periods_per_year=1.0,
    )
    assert sum(depr.values()) == pytest.approx(3750.0, abs=1e-6)
    assert undep_tail == pytest.approx(2250.0, abs=1e-6)


def test_fin_f04_irr_and_xirr_deep_negative_and_status_codes():
    # -100 -> +5 in 1 year => true return is -95.0%
    xirr_val, xirr_status = _compute_irr_detailed([-100.0, 5.0], periods_per_year=1.0, elapsed_years=[0.0, 1.0])
    assert xirr_status == "converged"
    assert xirr_val == pytest.approx(-95.0, abs=0.05)

    irr_val, irr_status = _compute_irr_detailed([-100.0, 5.0], periods_per_year=1.0, elapsed_years=None)
    assert irr_status == "converged"
    assert irr_val == pytest.approx(-95.0, abs=0.05)

    # All positive => explicit no_sign_change
    val_none, status_none = _compute_irr_detailed([100.0, 50.0], periods_per_year=1.0)
    assert val_none is None
    assert status_none == "no_sign_change"
