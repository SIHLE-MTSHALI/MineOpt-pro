"""Verify unified Swiss flat-vector MineOpt Pro branding across all HTML & PDF report generators."""

from datetime import datetime, timezone
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.domain.models_core import Site
from app.main import app
from app.routers.auth_router import get_current_user
from app.services.budget_service import BudgetService
from app.services.compliance_report_service import ComplianceReportService
from app.services.report_generator_service import (
    GeneratedReport,
    ReportGeneratorService,
    ReportMetadata,
    ReportSection,
)


@pytest.fixture()
def isolated_db():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    LocalSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    db = LocalSession()
    try:
        yield db, LocalSession
    finally:
        db.close()
        eng.dispose()


def _assert_branded(html_doc: str) -> None:
    assert 'points="8,8 18,8' in html_doc
    assert "MINEOPT" in html_doc
    assert ">PRO<" in html_doc
    assert "#0F172A" in html_doc
    assert "#D97706" in html_doc or "#F59E0B" in html_doc
    assert "mo-letterhead" in html_doc
    assert "mo-footer" in html_doc


def test_all_four_report_engines_emit_flat_terraced_m_branding(isolated_db):
    db, LocalSession = isolated_db
    site_id = "brand-site-1"
    db.add(Site(site_id=site_id, name="Decker Brand Test <Site>", time_zone="UTC", crs_epsg=32613))
    db.commit()

    # 1. SAMREC / JORC Compliance Report
    comp_svc = ComplianceReportService(db)
    comp_rep = comp_svc.generate_report(site_id=site_id)
    comp_html = comp_svc.render_html(comp_rep)
    _assert_branded(comp_html)

    # 2. LOM Financial Budget Report (seeded with real ActivityArea volumes — no synthetic fallback)
    from app.domain.models_resource import ActivityArea
    db.add(ActivityArea(
        area_id="brand-area-1",
        site_id=site_id,
        name="Brand Test Strip",
        slice_states=[
            {"slice_index": 0, "is_coal": False, "tonnes": 4_600_000.0, "volume_bcm": 2_000_000.0},
            {"slice_index": 1, "is_coal": True, "tonnes": 600_000.0},
        ],
    ))
    db.commit()
    bud_svc = BudgetService(db)
    sc = bud_svc.list_scenarios(site_id)[0]
    bud_html = bud_svc.export_html(sc.scenario_id)
    _assert_branded(bud_html)

    # 3. Operational Schedule Report Generator (HTML + Print-PDF HTML)
    gen_svc = ReportGeneratorService(db)
    sample_rep = GeneratedReport(
        metadata=ReportMetadata(
            report_id="rep-1",
            report_type="daily_summary",
            title="Daily Shift Summary",
            generated_at=datetime.utcnow().isoformat(),
            schedule_version_id="ver-1",
            period_range=None,
            site_name="Decker Test Site",
        ),
        sections=[
            ReportSection(
                section_id="sec-1",
                title="Production",
                content_type="table",
                data=[{"Bench": "B1", "Tonnes": 12500}],
            )
        ],
        summary={"total_tonnes": 12500},
    )
    _assert_branded(gen_svc.export_to_html(sample_rep))
    _assert_branded(gen_svc._generate_print_html(sample_rep))

    # 4. Executive Mine Planning Pack endpoint
    def _override_db():
        s = LocalSession()
        try:
            yield s
        finally:
            s.close()

    from app.services.security import UserContext

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_user] = lambda: UserContext(
        user_id="test-admin",
        username="test_admin",
        email="admin@example.com",
        roles=["admin"],
        site_access=["*"],
        session_id="test-session",
        token_exp=datetime.now(timezone.utc),
        is_admin=True,
    )
    try:
        client = TestClient(app)
        resp = client.get(f"/reporting/site/{site_id}/executive-pack?format=html")
        assert resp.status_code == 200
        _assert_branded(resp.text)
    finally:
        app.dependency_overrides.clear()
