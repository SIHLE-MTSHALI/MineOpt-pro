"""Wave 51 (v2.062.000): Pillar 1B oracle tests for:
- ProcessingCircuit ORM + Alembic n0c4d5e6f7a8 round-trip
- All 4 generalized circuit physics modes + exact mass/elemental balance +
  post-separation derived formula re-evaluation (Cr_Fe_Ratio, LSF, etc.)
- Cross-tenant 403 guards on /flow/processing-circuits/* and /geology/*/quality-analytics
- Dynamic multi-quality Geology analytics (X/Y selector, correlation matrix,
  grade-tonnage cutoff curve, derived interval formulas, coal backward compat)
- Commodity-aware SAMREC (2016) / JORC (2012) reporting (SANS 10320 strictly
  for coal; ZERO SANS 10320 / Coal / CHPP on chromite/iron_ore JSON/CSV/HTML)
"""

from __future__ import annotations

import pathlib
import sqlite3
import uuid

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.domain.models_borehole import BoreholeCollar, BoreholeInterval
from app.domain.models_core import Site, User, UserSiteAccess
from app.domain.models_resource import QualityField
from app.main import app
from app.services.compliance_report_service import ComplianceReportService
from app.services.processing_circuit_service import simulate_circuit
from app.services.seam_modeling_service import SeamModelingService
from app.services.security import UserContext, get_current_user


REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


@pytest.fixture()
def db_session():
    eng = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=eng)
    SessionLocal = sessionmaker(bind=eng)
    sess = SessionLocal()
    try:
        yield sess
    finally:
        sess.close()
        eng.dispose()


def _admin_ctx() -> UserContext:
    return UserContext(
        user_id="w51-admin",
        username="w51-admin",
        email="w51@example.com",
        roles=["admin"],
        site_access=["*"],
        session_id="sess-w51",
        token_exp=9999999999,
        is_admin=True,
    )


def test_alembic_migration_n0c4d5e6f7a8_roundtrip(tmp_path):
    db_file = tmp_path / "wave51_mig.db"
    cfg = Config(str(REPO_ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "backend" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")

    command.upgrade(cfg, "m9b3c4d5e6f7")
    command.upgrade(cfg, "n0c4d5e6f7a8")

    con = sqlite3.connect(str(db_file))
    try:
        tbls = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "processing_circuits" in tbls
        cols = {r[1] for r in con.execute("PRAGMA table_info(processing_circuits)").fetchall()}
        assert {"circuit_id", "site_id", "node_id", "name", "circuit_type", "parameters"}.issubset(cols)
    finally:
        con.close()

    command.downgrade(cfg, "m9b3c4d5e6f7")
    command.upgrade(cfg, "n0c4d5e6f7a8")


def test_processing_circuit_four_modes_mass_balance_and_derived_ratios():
    cr_fields = [
        QualityField(name="Cr2O3", field_type="base", display_precision=2),
        QualityField(name="FeO", field_type="base", display_precision=2),
        QualityField(
            name="Cr_Fe_Ratio",
            field_type="derived",
            formula_expression="(Cr2O3 * 0.6842) / (FeO * 0.7773)",
            display_precision=3,
        ),
    ]

    # 1. Gravity/DMS Tromp with invert_partition=True (heavy chromite reports to SINK product)
    dms = simulate_circuit(
        circuit_type="gravity_dms_tromp",
        feed_tonnes=100000.0,
        feed_quality={},
        parameters={
            "cutpoint_rd": 3.20,
            "ep_imperfection": 0.04,
            "invert_partition": True,
            "fractions": [
                {"rd": 2.75, "mass_pct": 30.0, "quality": {"Cr2O3": 12.0, "FeO": 16.0}},
                {"rd": 3.30, "mass_pct": 30.0, "quality": {"Cr2O3": 36.0, "FeO": 21.0}},
                {"rd": 3.90, "mass_pct": 40.0, "quality": {"Cr2O3": 46.0, "FeO": 20.0}},
            ],
        },
        site_quality_fields=cr_fields,
    )
    assert dms["mass_balance_error_t"] < 0.01
    assert dms["product_quality"]["Cr2O3"] > dms["reject_quality"]["Cr2O3"]
    expected_ratio = (dms["product_quality"]["Cr2O3"] * 0.6842) / (dms["product_quality"]["FeO"] * 0.7773)
    assert dms["product_quality"]["Cr_Fe_Ratio"] == pytest.approx(expected_ratio, abs=0.01)

    # 2. Grade-recovery curve with exact elemental closure
    gr = simulate_circuit(
        circuit_type="grade_recovery_curve",
        feed_tonnes=50000.0,
        feed_quality={"Cr2O3": 32.0, "FeO": 20.0},
        parameters={
            "key_grade_field": "Cr2O3",
            "curve": [
                {"feed_grade": 25.0, "mass_pull_pct": 50.0, "recovery_pct": 78.0},
                {"feed_grade": 35.0, "mass_pull_pct": 66.0, "recovery_pct": 86.0},
            ],
            "gangue_recovery_pct": {"FeO": 55.0},
        },
        site_quality_fields=cr_fields,
    )
    assert gr["mass_balance_error_t"] < 0.01
    # Check elemental Cr2O3 conservation: feed_t * feed_g == prod_t * prod_g + rej_t * rej_g
    feed_cr_t = 50000.0 * 32.0 / 100.0
    out_cr_t = (gr["product_tonnes"] * gr["product_quality"]["Cr2O3"] + gr["reject_tonnes"] * gr["reject_quality"]["Cr2O3"]) / 100.0
    assert out_cr_t == pytest.approx(feed_cr_t, rel=1e-3)
    assert "Cr_Fe_Ratio" in gr["product_quality"]

    # 3. Size fraction split (exact mass conservation across Lump / Fines / Ultrafines)
    sz = simulate_circuit(
        circuit_type="size_fraction_split",
        feed_tonnes=10000.0,
        feed_quality={"Fe": 61.0, "SiO2": 5.5},
        parameters={
            "streams": [
                {"name": "Lump", "mass_pct": 45.0, "grade_factors": {"Fe": 1.03, "SiO2": 0.90}},
                {"name": "Fines", "mass_pct": 40.0, "grade_factors": {"Fe": 0.98, "SiO2": 1.05}},
                {"name": "Ultrafines", "mass_pct": 15.0, "is_reject": True, "grade_factors": {"Fe": 0.85, "SiO2": 1.30}},
            ]
        },
    )
    assert sz["mass_balance_error_t"] < 0.01
    assert sum(s["tonnes"] for s in sz["streams"]) == pytest.approx(10000.0, abs=0.01)

    # 4. Direct shipping blend
    dso = simulate_circuit(
        circuit_type="direct_shipping_blend",
        feed_tonnes=20000.0,
        feed_quality={"Fe": 62.5, "Moisture": 6.0},
        parameters={"dust_loss_pct": 2.0, "moisture_delta_pct": -0.5},
    )
    assert dso["product_tonnes"] == pytest.approx(19600.0, abs=0.01)
    assert dso["reject_tonnes"] == pytest.approx(400.0, abs=0.01)
    assert dso["product_quality"]["Moisture"] == pytest.approx(5.5, abs=1e-4)

    # Invalid circuit type fails loudly
    with pytest.raises(ValueError, match="Unsupported circuit_type"):
        simulate_circuit("magic_alchemy", 100.0, {}, {})


def test_dynamic_quality_analytics_chromite_and_coal_compat(db_session):
    # Chromite site with derived Cr_Fe_Ratio
    cr_site = Site(site_id=str(uuid.uuid4()), name="LG6 Mine", commodity_profile="chromite")
    db_session.add(cr_site)
    db_session.flush()
    db_session.add_all([
        QualityField(site_id=cr_site.site_id, name="Cr2O3", field_type="base", is_key_grade=True),
        QualityField(site_id=cr_site.site_id, name="FeO", field_type="base"),
        QualityField(site_id=cr_site.site_id, name="SiO2", field_type="base"),
        QualityField(site_id=cr_site.site_id, name="Cr_Fe_Ratio", field_type="derived", formula_expression="(Cr2O3 * 0.6842) / (FeO * 0.7773)"),
    ])
    for i in range(6):
        c = BoreholeCollar(
            collar_id=str(uuid.uuid4()),
            site_id=cr_site.site_id,
            hole_id=f"CR{i}",
            easting=1000.0 + i * 100.0,
            northing=2000.0 + i * 50.0,
            elevation=1200.0,
        )
        db_session.add(c)
        db_session.flush()
        db_session.add(BoreholeInterval(
            interval_id=str(uuid.uuid4()),
            collar_id=c.collar_id,
            from_depth=10.0,
            to_depth=12.0 + i * 0.2,
            seam_name="LG6",
            quality_vector={"Cr2O3": 36.0 + i * 1.5, "FeO": 22.0 - i * 0.4, "SiO2": 8.0 - i * 0.5},
        ))
    db_session.commit()

    res = SeamModelingService(db_session).get_quality_analytics(cr_site.site_id, x_field="SiO2", y_field="Cr2O3")
    assert res["commodity_profile"] == "chromite"
    assert res["x_field"] == "SiO2"
    assert res["y_field"] == "Cr2O3"
    assert "Cr_Fe_Ratio" in res["available_fields"]
    assert res["regression"]["r_squared"] == pytest.approx(1.0, abs=0.01)
    assert res["correlation_matrix"]["Cr2O3"]["SiO2"] == pytest.approx(-1.0, abs=0.01)
    assert len(res["grade_tonnage"]) == 6
    assert res["seam_stats"][0]["field_means"]["Cr_Fe_Ratio"] > 1.0


def test_commodity_aware_samrec_jorc_sans10320_strictly_coal(db_session):
    coal_site = Site(site_id=str(uuid.uuid4()), name="Highveld Coal", commodity_profile="coal")
    cr_site = Site(site_id=str(uuid.uuid4()), name="Bushveld Chromite", commodity_profile="chromite")
    db_session.add_all([coal_site, cr_site])
    db_session.commit()

    svc = ComplianceReportService(db_session)

    # Coal MUST preserve SANS 10320, Coal, and CHPP
    coal_rep = svc.generate_report(coal_site.site_id, standard="SAMREC_2016")
    assert "SANS 10320" in coal_rep["report_title"]
    coal_html = svc.render_html(coal_rep)
    assert "SANS 10320" in coal_html
    assert "CHPP" in coal_html

    # Chromite MUST NOT contain SANS 10320, Coal, or CHPP in titles/narrative/CSV/HTML
    cr_rep = svc.generate_report(cr_site.site_id, standard="SAMREC_2016")
    assert cr_rep["commodity_profile"] == "chromite"
    assert "SANS 10320" not in cr_rep["report_title"]
    assert "Coal" not in cr_rep["report_title"]
    cr_csv = svc.render_csv(cr_rep)
    assert "SANS 10320" not in cr_csv
    assert "CHPP" not in cr_csv
    assert "Category/Reef" in cr_csv
    cr_html = svc.render_html(cr_rep)
    assert "SANS 10320" not in cr_html
    assert "CHPP" not in cr_html
    assert "Chromite Ore" in cr_html
    assert "Concentrator" in cr_html
    assert "<th>Reef</th>" in cr_html
    for sec in cr_rep["table_1"]:
        assert "SANS 10320" not in sec["title"]
        for c in sec["criteria"]:
            assert "SANS 10320" not in c["commentary"]
            assert "CHPP" not in c["commentary"]


def test_wave51_api_crud_and_cross_tenant_403(db_session):
    site_a = Site(site_id=str(uuid.uuid4()), name="Site A", commodity_profile="iron_ore")
    site_b = Site(site_id=str(uuid.uuid4()), name="Site B", commodity_profile="coal")
    db_session.add_all([site_a, site_b])
    db_session.flush()
    ua = User(user_id="ua", username="ua", email="ua@example.com", password_hash="x", is_active=True)
    db_session.add(ua)
    db_session.flush()
    db_session.add(UserSiteAccess(user_id="ua", site_id=site_a.site_id, access_level="write"))
    db_session.commit()

    app.dependency_overrides[get_db] = lambda: (yield db_session)
    app.dependency_overrides[get_current_user] = _admin_ctx
    try:
        client = TestClient(app)
        # Admin creates circuit on site A
        r_cr = client.post(
            "/flow/processing-circuits",
            json={
                "site_id": site_a.site_id,
                "name": "Primary Deslime",
                "circuit_type": "direct_shipping_blend",
                "parameters": {"dust_loss_pct": 1.0},
            },
        )
        assert r_cr.status_code == 201, r_cr.text
        cid = r_cr.json()["circuit_id"]

        r_sim = client.post(
            "/flow/processing-circuits/simulate",
            json={"circuit_id": cid, "feed_tonnes": 1000.0, "feed_quality": {"Fe": 62.0}},
        )
        assert r_sim.status_code == 200
        assert r_sim.json()["product_tonnes"] == pytest.approx(990.0, abs=0.01)

        # Switch to user scoped ONLY to site A -> cross-tenant 403 on site B
        app.dependency_overrides[get_current_user] = lambda: UserContext(
            user_id="ua",
            username="ua",
            email="ua@example.com",
            roles=["planner"],
            site_access=[site_a.site_id],
            session_id="sa",
            token_exp=9999999999,
            is_admin=False,
        )
        assert client.get(f"/flow/processing-circuits/site/{site_b.site_id}").status_code == 403
        assert client.get(f"/geology/site/{site_b.site_id}/quality-analytics").status_code == 403
        assert client.post(
            "/flow/processing-circuits/simulate",
            json={"site_id": site_b.site_id, "circuit_type": "direct_shipping_blend", "feed_tonnes": 100.0},
        ).status_code == 403

        # Delete circuit on site A succeeds
        assert client.delete(f"/flow/processing-circuits/{cid}").status_code == 200
    finally:
        app.dependency_overrides.clear()
